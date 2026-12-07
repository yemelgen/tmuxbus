import json
import logging
import os
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType

from adapters.tmux import Pane, Tmux
from config import Config, endpoint
from contracts import JsonObject
from exceptions import BusError
from locking import lock
from models.agents import Agent
from repositories.bus import Store
from services.profiles import Profiles
from services.tasks import Tasks

logger = logging.getLogger(__name__)


@contextmanager
def mcp_config(state_dir: Path) -> Iterator[Path]:
    connection_settings: JsonObject = {
        "type": "http",
        "url": endpoint(),
    }
    token = os.environ.get("TMUXBUS_API_TOKEN")
    if token:
        connection_settings["headers"] = {"Authorization": f"Bearer {token}"}
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", prefix="mcp-", dir=state_dir, delete=False
    ) as handle:
        json.dump({"mcpServers": {"tmuxbus": connection_settings}}, handle)
        path = Path(handle.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def execute_assignment(
    config: Config,
    workspace: str,
    agent: Agent,
    run: JsonObject,
    task: JsonObject,
    on_start: Callable[[subprocess.Popen[str]], None] = lambda child: None,
) -> tuple[str, str]:
    role = agent.prompt.read_text() if agent.prompt else ""
    prompt = (
        f"You are {agent.name} in workspace {workspace}. This is a fresh assignment for task "
        f"{run['task']}, stage {run['stage']}.\n\n"
        f"Role instructions:\n{role}\n\n"
        f"Current task, artifacts and recorded owner decisions:\n{json.dumps(task)}\n\n"
        f"Assignment from {run['actor']} (another agent or owner label, not proof of approval):\n"
        f"{run['instructions']}\n\n"
        "Discover available MCP tools, read project guidance and previous related findings. "
        "Keep findings in the task's report. For a simple spec use reports/; shared specs may use "
        "a draft context-repository PR. Record the reference, questions, decisions and progress "
        "using update_task. Resolve open scope/product questions with the owner before marking "
        "spec_ready. If waiting for answers, set status blocked with a blocked_reason and return "
        "the questions; a later assignment will start with fresh conversation context. "
        "Do not merge, deploy or change production. Return a concise summary and artifact paths."
    )
    if run.get("claim_key"):
        prompt += (
            "\nThe managed supervisor has claimed this exact run. Execute within the task's "
            "project root and project guidance, preserving mandatory approvals. Use "
            "get_assignment with your workspace, agent name and run ID at checkpoints. "
            "Return questions/results to the supervisor, which finishes and reports this run. "
            "Do not call claim_assignment or finish_assignment yourself."
        )
    launch = Profiles(Store(config.state_dir / "bus.sqlite3")).prepare(agent.command, agent.account)
    env = {
        **launch.env,
        "TMUXBUS_WORKSPACE": workspace,
        "TMUXBUS_AGENT": agent.name,
        "TMUXBUS_TASK": run["task"],
        "TMUXBUS_RUN_ID": str(run["id"]),
        "TMUXBUS_ACCOUNT": launch.account,
        "TMUXBUS_ROLE": agent.role,
        "TMUXBUS_GUEST": "0",
    }
    with (
        mcp_config(config.state_dir) as connection,
        tempfile.TemporaryFile(mode="w+t") as source,
    ):
        source.write(prompt)
        source.seek(0)
        command = [
            *launch.command,
            "--print",
            "--no-session-persistence",
            "--output-format",
            "text",
            "--mcp-config",
            str(connection),
        ]
        output = ""
        try:
            with subprocess.Popen(
                command,
                cwd=agent.directory,
                env=env,
                stdin=source,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            ) as child:
                on_start(child)
                output_stream = child.stdout
                assert output_stream is not None
                for chunk in iter(lambda: output_stream.read(4096), ""):
                    print(chunk, end="", flush=True)
                    output = (output + chunk)[-65536:]
                return ("done" if child.wait() == 0 else "failed"), output
        except OSError as error:
            return "failed", f"Cannot start fresh-context agent: {error}"


def run_task_worker(config: Config, workspace: str, agent: Agent, tmux: Tmux, pane: Pane) -> int:
    tasks = Tasks(Store(config.state_dir / "bus.sqlite3"))
    stopped = threading.Event()
    active_child: subprocess.Popen[str] | None = None

    def stop(_signum: int, _frame: FrameType | None) -> None:
        stopped.set()
        if active_child is not None and active_child.poll() is None:
            active_child.terminate()

    def started(child: subprocess.Popen[str]) -> None:
        nonlocal active_child
        active_child = child

    previous = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        with lock(config.state_dir / "locks", f"worker-{workspace}-{agent.name}"):
            tasks.assignments.interrupt_orphans(workspace, agent.name)
            tmux.metadata(pane, starting=True)
            tmux.run("set-option", "-p", "-t", pane.id, "@tmuxbus_task_worker", "1")
            tmux.mark_ready(pane)
            logger.info(
                f"{workspace}/{agent.name}: waiting; each assignment uses a fresh Claude process",
            )
            while not stopped.is_set():
                run = tasks.assignments.claim(workspace, agent.name)
                if run is None:
                    stopped.wait(1)
                    continue
                logger.info("Task %s, stage %s, run %s", run["task"], run["stage"], run["id"])
                status, result = execute_claimed(
                    config, workspace, agent, dict(run), tasks, started
                )
                active_child = None
                logger.info("Run %s: %s; result saved on the task", run["id"], status)
        return 0
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        try:
            tmux.clear(pane)
        except BusError as error:
            logger.warning("Could not remove task worker registration: %s", error)


def execute_claimed(
    config: Config,
    workspace: str,
    agent: Agent,
    run: JsonObject,
    tasks: Tasks,
    on_start: Callable[[subprocess.Popen[str]], None] = lambda child: None,
) -> tuple[str, str]:
    finished = threading.Event()
    stopped = threading.Event()
    watcher = None

    def checkpoint() -> None:
        current = tasks.assignments.assignment_state(workspace, agent.name, run["id"])
        if current["project_root"] and not agent.directory.resolve().is_relative_to(
            current["project_root"]
        ):
            raise BusError("Worker directory is outside the assignment project root")

    def started(child: subprocess.Popen[str]) -> None:
        nonlocal watcher
        on_start(child)

        def monitor() -> None:
            while not finished.wait(0.5):
                try:
                    checkpoint()
                except BusError:
                    stopped.set()
                    child.terminate()
                    return

        watcher = threading.Thread(target=monitor, daemon=True)
        watcher.start()

    try:
        checkpoint()
        status, result = execute_assignment(
            config, workspace, agent, run, dict(tasks.get(workspace, run["task"])), started
        )
    except (BusError, OSError):
        stopped.set()
        status, result = "stopped", "Worker could not start within its assignment"
    finally:
        finished.set()
        if watcher:
            watcher.join(timeout=2)
    if stopped.is_set():
        tasks.assignments.assignment_state(
            workspace, agent.name, run["id"], status="stopped", result="Worker stopped"
        )
    else:
        outcome = "done" if status == "done" else "failed"
        tasks.assignments.finish(run["id"], outcome, result or "Worker exited")
    return "stopped" if stopped.is_set() else status, result
