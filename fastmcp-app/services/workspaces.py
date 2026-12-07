import sys
import uuid
from pathlib import Path

from adapters.tmux import Tmux
from config import Config, load_config
from contracts import JsonObject
from exceptions import BusError
from locking import lock
from repositories.bus import Store
from services.profiles import Profiles
from utils.validation import clean_text, valid_name


def register_workspace(config: Config, store: Store, path: str | Path) -> JsonObject:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise BusError(f"Workspace file does not exist: {path}")
    configuration = load_config(path, config.state_dir, config.socket)
    name = configuration.default_workspace
    if name is None:
        raise BusError("A project workspace file must define [workspace] with a name")
    store.register_profile(name, path)
    return {"workspace": name, "path": str(path)}


def workspace_config(config: Config, store: Store, workspace: str) -> Config:
    path = store.profiles().get(workspace)
    if path is None:
        return config
    if not path.is_file():
        raise BusError(f"Registered workspace file is missing: {path}")
    configuration = load_config(path, config.state_dir, config.socket)
    if configuration.default_workspace != workspace:
        raise BusError(f"Workspace name in {path} no longer matches {workspace}")
    return configuration


def list_workspaces(config: Config, store: Store, tmux: Tmux) -> list[JsonObject]:
    running = set(tmux.sessions())
    results: list[JsonObject] = []
    for name in sorted(running | config.workspaces.keys() | store.profiles().keys()):
        item = {
            "name": name,
            "running": name in running,
        }
        try:
            profile = workspace_config(config, store, name).workspaces.get(name)
            item.update(
                configured=profile is not None,
                directory=str(profile.directory) if profile else None,
            )
        except BusError as error:
            item.update(configured=False, error=str(error))
        results.append(item)
    return results


def open_workspace(
    config: Config, store: Store, tmux: Tmux, workspace: str = "local", directory: str | None = None
) -> JsonObject:
    valid_name(workspace)
    if directory:
        manifest = Path(directory).expanduser().resolve() / "tmuxbus.toml"
        if manifest.is_file():
            configuration = load_config(manifest, config.state_dir, config.socket)
            if configuration.default_workspace != workspace:
                raise BusError("Directory's workspace name does not match the requested workspace")
            register_workspace(config, store, manifest)
    profile = workspace_config(config, store, workspace).workspaces.get(workspace)
    root = (
        Path(directory).expanduser().resolve()
        if directory
        else (profile.directory if profile else Path.home())
    )
    clean_text(str(root), "Directory")
    with lock(config.state_dir / "locks", f"workspace-{workspace}"):
        if workspace in tmux.sessions():
            created = False
        else:
            if not root.is_dir():
                raise BusError(f"Workspace directory does not exist: {root}")
            created = tmux.create(workspace, root)
    return {"workspace": workspace, "created": created}


def start_agents(
    config: Config,
    store: Store,
    tmux: Tmux,
    workspace: str,
    agents: list[str] | None = None,
    dry_run: bool = False,
) -> list[JsonObject]:
    configuration = workspace_config(config, store, workspace)
    profile = configuration.workspace(workspace)
    known = {agent.name: agent for agent in profile.agents}
    for name in agents or []:
        if name not in known:
            raise BusError(f"Unknown agent {workspace}/{name}; available: {', '.join(known)}")
    selected = [agent for agent in profile.agents if agents is None or agent.name in agents]
    if not selected:
        return []
    for agent in selected:
        if not agent.directory.is_dir():
            raise BusError(f"Agent directory does not exist: {agent.directory}")
        if agent.prompt and not agent.prompt.is_file():
            raise BusError(f"Prompt file does not exist: {agent.prompt}")
        Profiles(store).prepare(agent.command, agent.account)
    with lock(config.state_dir / "locks", f"workspace-{workspace}"):
        guests = {item["name"] for item in store.guests(workspace)}
        if guests & {agent.name for agent in selected}:
            raise BusError("An agent name is already registered as a guest")
        existing = {}
        for pane in tmux.panes():
            if pane.workspace == workspace:
                if pane.name in existing:
                    raise BusError(f"Duplicate agent registration: {workspace}/{pane.name}")
                existing[pane.name] = pane
        if not dry_run:
            tmux.create(workspace, profile.directory)
        results: list[JsonObject] = []
        for agent in selected:
            if agent.name in existing:
                results.append({"name": agent.name, "status": "already_running"})
                continue
            if dry_run:
                results.append(
                    {
                        "name": agent.name,
                        "status": "would_start",
                        "directory": str(agent.directory),
                        "command": list(agent.command),
                        "prompt": str(agent.prompt) if agent.prompt else None,
                        "account": agent.account or "default",
                        "role": agent.role,
                    }
                )
                continue
            launch = [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "cli.py"),
                "--config",
                str(configuration.path),
                "--state-dir",
                str(config.state_dir),
            ]
            if config.socket:
                launch += ["--socket", config.socket]
            launch += ["run-agent", workspace, agent.name]
            pane = tmux.spawn(workspace, agent, launch, f"tmuxbus-{uuid.uuid4().hex}")
            results.append({"name": agent.name, "status": "started", "pane": pane.id})
        return results
