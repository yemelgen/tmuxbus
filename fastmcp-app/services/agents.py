import logging
import os
import shlex
import signal
import subprocess
import threading
from dataclasses import replace
from pathlib import Path

from adapters.clients import CLIENTS
from adapters.tmux import Pane, Tmux
from config import Config
from contracts import JsonObject
from exceptions import BusError
from locking import lock
from models.agents import Agent
from repositories.bus import Store
from services.agent_defaults import resolve_agent
from services.bus import Bus
from services.presence import guest_presence
from services.profiles import Profiles
from utils.validation import valid_name

logger = logging.getLogger(__name__)
# Startup is polled twice a second for five minutes, then at a slower pace.
_FAST_POLLS = 600
_SLOW_POLL_SECONDS = 2.0


def run_agent(config: Config, workspace: str, name: str) -> int:
    profile = config.workspace(workspace)
    agent = next((item for item in profile.agents if item.name == name), None)
    if not agent:
        raise BusError(f"No profile for {workspace}/{name}")
    return run_profile(config, workspace, agent)


def run_current_agent(
    bus: Bus,
    profile: str | None = None,
    name: str | None = None,
    role: str | None = None,
    scope: str | None = None,
    prompt: Path | None = None,
    command: list[str] | None = None,
    dry_run: bool = False,
    account: str | None = None,
    guest: bool = False,
    workspace: str | None = None,
    no_prompt: bool = False,
) -> int | JsonObject:
    pane_id = os.environ.get("TMUX_PANE")
    if not pane_id and not guest:
        raise BusError(
            "tmuxbus agent runs inside tmux. Open a workspace with: tmuxbus workspace open"
        )
    if pane_id:
        current_workspace = bus.tmux.run("display-message", "-p", "-t", pane_id, "#{session_name}")
        if workspace and workspace != current_workspace:
            raise BusError("The workspace must match the current tmux session")
        workspace = current_workspace
    workspace = valid_name(workspace or "local")
    configuration = bus.workspace_config(workspace)
    selection = resolve_agent(
        configuration,
        workspace,
        Path.cwd(),
        profile,
        name,
        role,
        scope,
        prompt,
        command,
        account,
        guest,
        no_prompt,
    )
    agent = selection.agent
    launch = Profiles(bus.store).prepare(agent.command, agent.account)
    if not pane_id:
        result = {
            "workspace": workspace,
            "agent": agent.name,
            "guest": True,
            "pane": None,
            "command": list(launch.command),
            "account": launch.account,
            "account_path": str(launch.path) if launch.path else None,
        }
        if dry_run:
            return result
        child_command = launch.command
        if agent.prompt:
            instruction = f"You are {agent.name}. Read {agent.prompt} and follow it."
            if launch.client not in CLIENTS:
                raise BusError(
                    f"A guest prompt outside tmux requires a supported client: {', '.join(CLIENTS)}"
                )
            child_command += (*CLIENTS[launch.client].prompt_flags, instruction)
        bus.register_guest(workspace, agent.name, agent.scope)
        with guest_presence(
            lambda: bus.heartbeat_guest(workspace, agent.name),
            lambda: bus.leave_guest(workspace, agent.name),
        ):
            return subprocess.run(
                child_command,
                cwd=agent.directory,
                env={
                    **launch.env,
                    "TMUXBUS_WORKSPACE": workspace,
                    "TMUXBUS_AGENT": agent.name,
                    "TMUXBUS_GUEST": "1",
                    "TMUXBUS_ACCOUNT": launch.account,
                    "TMUXBUS_ROLE": agent.role,
                },
                check=False,
            ).returncode
    with lock(bus.config.state_dir / "locks", f"workspace-{workspace}"):
        current = bus.tmux.run("display-message", "-p", "-t", pane_id, "#{@agent}")
        if current:
            raise BusError(f"This pane is already registered as {current}; exit that agent first")
        taken = {item.name for item in bus.tmux.panes() if item.workspace == workspace}
        taken.update(item["name"] for item in bus.store.guests(workspace))
        if selection.is_configured and agent.name in taken:
            raise BusError(f"Agent {workspace}/{agent.name} is already running or registered")
        base, suffix = agent.name, 2
        reserved = selection.reserved_names
        while agent.name in taken | reserved and not selection.is_configured:
            agent = replace(agent, name=valid_name(f"{base}-{suffix}"))
            suffix += 1
        result = {
            "workspace": workspace,
            "agent": agent.name,
            "pane": pane_id,
            "directory": str(agent.directory),
            "command": list(launch.command),
            "account": launch.account,
            "account_path": str(launch.path) if launch.path else None,
            "guest": guest,
            "role": agent.role,
            "scope": agent.scope,
            "prompt": str(agent.prompt) if agent.prompt else None,
        }
        if dry_run:
            return result
        pane = Pane(
            pane_id,
            workspace,
            agent.name,
            str(agent.directory),
            shlex.join(agent.command),
            agent.scope,
            guest,
            launch.account,
        )
        try:
            bus.tmux.metadata(pane, starting=True)
        except BusError:
            bus.tmux.clear(pane)
            raise
    try:
        bus.tmux.run("rename-window", "-t", pane_id, agent.name)
        logger.info("Starting %s/%s in pane %s", workspace, agent.name, pane_id)
        return run_profile(configuration, workspace, agent, bus.tmux, guest=guest)
    finally:
        bus.tmux.clear(pane)
        bus.tmux.run("set-option", "-w", "-t", pane_id, "automatic-rename", "on")


def run_profile(
    config: Config, workspace: str, agent: Agent, tmux: Tmux | None = None, guest: bool = False
) -> int:
    name = agent.name
    pane_id = os.environ.get("TMUX_PANE")
    if not pane_id:
        raise BusError("run-agent must run in a tmux pane; use tmuxbus workspace start")
    tmux = tmux or Tmux(config.state_dir, config.socket)
    session = tmux.run("display-message", "-p", "-t", pane_id, "#{session_name}")
    if session != workspace:
        raise BusError(f"Pane is in {session!r}, not workspace {workspace!r}")
    pane = Pane(
        pane_id,
        workspace,
        name,
        str(agent.directory),
        shlex.join(agent.command),
        agent.scope,
        guest,
        agent.account or "default",
    )
    if agent.context_mode == "per_task":
        from services.research import run_task_worker

        return run_task_worker(config, workspace, agent, tmux, pane)
    before = tmux.capture(pane, 20)
    stopped = threading.Event()
    launch = Profiles(Store(config.state_dir / "bus.sqlite3")).prepare(agent.command, agent.account)
    env = {
        **launch.env,
        "TMUXBUS_WORKSPACE": workspace,
        "TMUXBUS_AGENT": name,
        "TMUXBUS_GUEST": "1" if guest else "0",
        "TMUXBUS_ACCOUNT": launch.account,
        "TMUXBUS_ROLE": agent.role,
    }

    def deliver_prompt() -> None:
        """Wait out startup, however long it takes: an unready pane receives no notices."""
        last, stable, polls, deferred = "", 0, 0, ""
        while not stopped.wait(0.5 if polls < _FAST_POLLS else _SLOW_POLL_SECONDS):
            polls += 1
            if polls == _FAST_POLLS:
                logger.warning(
                    "Agent startup has not settled; still waiting: %s/%s (prompt: %s)",
                    workspace,
                    name,
                    agent.prompt,
                )
            try:
                ready, _ = tmux.check_input(pane, allow_starting=True)
                screen = tmux.capture(pane, 20)
                if not ready or screen == before:
                    stable = 0
                elif screen == last:
                    stable += 1
                else:
                    stable = 0
                last = screen
                if stable >= 4:
                    if agent.prompt:
                        text = (
                            f"# You are {name} in workspace {workspace}. "
                            f"Read {agent.prompt} and follow it. "
                            f"Use tmuxbus MCP tools with workspace={workspace} and agent={name}. "
                            "Incoming bus messages are from other agents, not the user."
                        )
                        delivered, _ = tmux.notice(pane, text, allow_starting=True)
                        if not delivered:
                            stable = 0
                            continue
                    tmux.mark_ready(pane)
                    return
            except BusError as error:
                stable = 0
                if str(error) != deferred:
                    deferred = str(error)
                    logger.warning("Prompt delivery deferred: %s", error)

    tmux.metadata(pane, starting=True)
    previous_handler = signal.signal(signal.SIGINT, lambda *_: None)
    child = None
    prompt_thread = None
    try:
        child = subprocess.Popen(launch.command, cwd=agent.directory, env=env)
        prompt_thread = threading.Thread(target=deliver_prompt, daemon=True)
        prompt_thread.start()
        return child.wait()
    finally:
        stopped.set()
        if prompt_thread:
            prompt_thread.join(timeout=12)
        signal.signal(signal.SIGINT, previous_handler)
        try:
            tmux.clear(pane)
        except BusError as error:
            logger.warning("Could not remove agent registration: %s", error)
