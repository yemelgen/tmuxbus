import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from dotenv import load_dotenv

from exceptions import BusError
from models.agents import Agent, Guest, Workspace
from settings import (
    CONFIG_PATH,
    DEFAULT_HOST,
    DEFAULT_PORT,
    PROJECT_ROOT,
    STATE_DIRECTORY,
    XDG_CONFIG_FALLBACK,
    XDG_STATE_FALLBACK,
)
from utils.validation import agent_address, clean_text, valid_name


def load_environment() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def environment_path(name: str) -> Path | None:
    value = os.environ.get(name)
    if not value:
        return None
    path = Path(value).expanduser()
    return (PROJECT_ROOT / path).resolve() if not path.is_absolute() else path.resolve()


def default_config_path() -> Path:
    return environment_path("TMUXBUS_CONFIG") or (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / XDG_CONFIG_FALLBACK)) / CONFIG_PATH
    )


def default_state_dir() -> Path:
    return environment_path("TMUXBUS_STATE_DIR") or (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / XDG_STATE_FALLBACK)) / STATE_DIRECTORY
    )


@dataclass(frozen=True)
class Config:
    path: Path
    state_dir: Path
    socket: str | None = None
    workspaces: dict[str, Workspace] = field(default_factory=dict)
    default_workspace: str | None = None

    def workspace(self, name: str) -> Workspace:
        valid_name(name)
        if name not in self.workspaces:
            raise BusError(f"Workspace {name!r} has no profile in {self.path}")
        return self.workspaces[name]


def _path(value: str, base: Path) -> Path:
    if not isinstance(value, str) or not value:
        raise BusError("Directory and prompt paths must be nonempty strings")
    clean_text(value, "Path")
    path = Path(value).expanduser()
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


def discover_workspace(start: Path | None = None) -> Path | None:
    directory = (start or Path.cwd()).resolve()
    for candidate in (directory, *directory.parents):
        manifest = candidate / "tmuxbus.toml"
        if manifest.is_file():
            return manifest
    return None


def load_config(
    path: Path | None = None, state_dir: Path | None = None, socket: str | None = None
) -> Config:
    path = (path or default_config_path()).expanduser().resolve()
    state_dir = (state_dir or default_state_dir()).expanduser().resolve()
    data = {}
    if path.exists():
        try:
            data = tomllib.loads(path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise BusError(f"Cannot read {path}: {error}") from error
    if set(data) - {"workspaces", "workspace"} or {"workspaces", "workspace"} <= set(data):
        raise BusError("Use either [workspace] or [workspaces.<name>] in a configuration file")
    profiles = {"local": Workspace("local", Path.home())}
    default_workspace = None
    if "workspace" in data:
        raw_workspace = data["workspace"]
        if not isinstance(raw_workspace, dict):
            raise BusError("workspace must be a TOML table")
        default_workspace = valid_name(raw_workspace.get("name", ""))
        raw_workspaces = {
            default_workspace: {key: value for key, value in raw_workspace.items() if key != "name"}
        }
        raw_workspaces[default_workspace].setdefault("directory", ".")
    else:
        raw_workspaces = data.get("workspaces", {})
    if not isinstance(raw_workspaces, dict):
        raise BusError("workspaces must be a TOML table")
    for name, raw in raw_workspaces.items():
        valid_name(name)
        if not isinstance(raw, dict) or set(raw) - {"directory", "agents", "guests"}:
            raise BusError(f"Invalid workspace profile: {name}")
        directory = _path(raw.get("directory", "~"), path.parent)
        agents = []
        names = set()
        raw_agents = raw.get("agents", [])
        if not isinstance(raw_agents, list):
            raise BusError(f"{name}: agents must be an array of tables")
        for item in raw_agents:
            if not isinstance(item, dict) or set(item) - {
                "name",
                "command",
                "directory",
                "prompt",
                "scope",
                "context_mode",
                "account",
                "role",
            }:
                raise BusError(f"Invalid agent profile in {name}")
            role = valid_name(item["role"]) if "role" in item else ""
            agent_name = agent_address(item.get("name", ""), role)
            if agent_name in names:
                raise BusError(f"Duplicate agent {name}/{agent_name}")
            names.add(agent_name)
            command = item.get("command")
            if (
                not isinstance(command, list)
                or not command
                or any(not isinstance(arg, str) or not arg or "\0" in arg for arg in command)
            ):
                raise BusError(f"{name}/{agent_name}: command must be a nonempty array of strings")
            agent_directory = _path(item.get("directory", "."), directory)
            prompt = _path(item["prompt"], agent_directory) if item.get("prompt") else None
            scope = item.get("scope", "")
            if not isinstance(scope, str):
                raise BusError("Agent scope must be a string")
            context_mode = item.get("context_mode", "persistent")
            account = valid_name(item["account"]) if "account" in item else None
            if context_mode not in {"persistent", "per_task"}:
                raise BusError("context_mode must be persistent or per_task")
            if context_mode == "per_task":
                forbidden = {"-c", "--continue", "-r", "--resume", "--session-id", "--fork-session"}
                if Path(command[0]).name != "claude" or any(
                    arg.split("=", 1)[0] in forbidden for arg in command[1:]
                ):
                    raise BusError(
                        "per_task agents require Claude without conversation resume flags"
                    )
            agents.append(
                Agent(
                    agent_name,
                    tuple(command),
                    agent_directory,
                    prompt,
                    clean_text(scope, "Scope"),
                    context_mode,
                    account,
                    role,
                )
            )
        guests = []
        raw_guests = raw.get("guests", [])
        if not isinstance(raw_guests, list):
            raise BusError(f"{name}: guests must be an array of tables")
        for item in raw_guests:
            if not isinstance(item, dict) or set(item) - {"name", "scope"}:
                raise BusError(f"Invalid guest profile in {name}")
            guest_name = valid_name(item.get("name", ""))
            if guest_name in names:
                raise BusError(f"Duplicate agent or guest {name}/{guest_name}")
            names.add(guest_name)
            scope = item.get("scope", "")
            if not isinstance(scope, str) or len(scope) > 1000:
                raise BusError("Guest scope must be a string of at most 1000 characters")
            guests.append(Guest(guest_name, clean_text(scope, "Scope")))
        profiles[name] = Workspace(name, directory, tuple(agents), tuple(guests))
    selected_socket = (
        Path(socket).expanduser().resolve() if socket else environment_path("TMUXBUS_SOCKET")
    )
    return Config(
        path,
        state_dir,
        str(selected_socket) if selected_socket else None,
        profiles,
        default_workspace,
    )


@dataclass(frozen=True)
class EmbeddingSettings:
    model: Path
    executable: str = "llama-server"

    @classmethod
    def from_environment(cls) -> Self | None:
        model = environment_path("TMUXBUS_EMBEDDING_MODEL")
        if model is None:
            return None
        executable = os.environ.get("TMUXBUS_LLAMA_SERVER") or "llama-server"
        if Path(executable).is_absolute():
            executable = str(Path(executable).expanduser())
        elif "/" in executable:
            path = environment_path("TMUXBUS_LLAMA_SERVER")
            assert path is not None
            executable = str(path)
        return cls(model, executable)


def endpoint() -> str:
    host = os.environ.get("TMUXBUS_HOST") or DEFAULT_HOST
    if host == "0.0.0.0":
        host = DEFAULT_HOST
    if host in {"::", "::1"}:
        host = "[::1]"
    return f"http://{host}:{os.environ.get('TMUXBUS_PORT') or DEFAULT_PORT}/mcp"
