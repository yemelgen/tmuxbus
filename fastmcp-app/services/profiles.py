import json
import os
import shlex
import sqlite3
import subprocess
from pathlib import Path

from adapters.client_config import seed
from adapters.clients import CLIENTS
from config import default_config_path, environment_path
from constants import XDG_KINDS
from exceptions import BusError
from locking import lock
from models.profiles import AccountProfile, Launch
from repositories import profiles as records
from repositories.bus import Store
from settings import PROFILES_DIRECTORY, XDG_DATA_FALLBACK
from utils.validation import clean_text, valid_name


class Profiles:
    def __init__(self, store: Store) -> None:
        self.store = store

    @property
    def root(self) -> Path:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / XDG_DATA_FALLBACK)
        return environment_path("TMUXBUS_PROFILES_DIR") or (
            data_home.expanduser().resolve() / PROFILES_DIRECTORY
        )

    def _validate(self, client: str, name: str) -> None:
        if client not in CLIENTS:
            raise BusError(f"Client must be one of: {', '.join(CLIENTS)}")
        valid_name(name)
        if name != "default" and not CLIENTS[client].supports_named_accounts:
            raise BusError(
                f"{client} supports only its native account. "
                "Named account isolation is unavailable. "
                f"Use: agent -a default {client}"
            )

    def get(self, client: str, name: str) -> AccountProfile:
        self._validate(client, name)
        if name == "default":
            return {"client": client, "name": "default", "path": None, "managed": False}
        with self.store.connection() as db:
            row = records.get(db, client, name)
        if row is None:
            raise BusError(
                f"No {client} account profile {name!r}. Run: "
                f"tmuxbus profile create {client} {name}, or "
                f"tmuxbus profile add {client} {name} --path PATH"
            )
        return row

    def list(self, client: str | None = None) -> list[AccountProfile]:
        if client:
            self._validate(client, "default")
        with self.store.connection() as db:
            rows = records.list_profiles(db, client)
        defaults = [self.get(item, "default") for item in ([client] if client else CLIENTS)]
        return defaults + rows

    def add(self, client: str, name: str, path: Path, managed: bool = False) -> AccountProfile:
        self._validate(client, name)
        if name == "default":
            raise BusError("The default profile always uses the client's system configuration")
        path = path.expanduser().resolve()
        clean_text(str(path), "Profile path")
        if not path.is_dir():
            raise BusError(
                f"Profile directory does not exist: {path}. To create it, run: "
                f"tmuxbus profile create {client} {name} --path {shlex.quote(str(path))}"
            )
        try:
            with self.store.connection() as db:
                row = records.add(db, client, name, str(path), managed)
                if row["path"] != str(path):
                    raise BusError(f"Profile {client}/{name} already points to {row['path']}")
        except sqlite3.IntegrityError as error:
            raise BusError(
                "This directory is already registered under another profile name"
            ) from error
        return self.get(client, name)

    def create(self, client: str, name: str, path: Path | None = None) -> AccountProfile:
        self._validate(client, name)
        if name == "default":
            raise BusError("The default profile already uses the client's system configuration")
        path = path.expanduser().resolve() if path else self.root / client / name
        clean_text(str(path), "Profile path")
        with lock(self.store.path.parent / "locks", f"profile-{client}-{name}"):
            with self.store.connection() as db:
                if records.get(db, client, name) is not None:
                    raise BusError(f"Profile {client}/{name} already exists")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                path.mkdir(mode=0o700)
            except FileExistsError as error:
                raise BusError(
                    f"Profile directory already exists: {path}. To register it unchanged, run: "
                    f"tmuxbus profile add {client} {name} --path {shlex.quote(str(path))}"
                ) from error
            seed(client, path)
            return self.add(client, name, path, managed=True)

    def remove(self, client: str, name: str) -> AccountProfile:
        """Unregister an account; its directory and client login state stay untouched."""
        self._validate(client, name)
        if name == "default":
            raise BusError(
                "The default profile always uses the client's system configuration "
                "and cannot be removed"
            )
        with lock(self.store.path.parent / "locks", f"profile-{client}-{name}"):
            with self.store.connection() as db:
                row = records.remove(db, client, name)
        if row is None:
            raise BusError(
                f"No {client} account profile {name!r}. Run: tmuxbus profile list {client}"
            )
        return row

    def prepare(self, command: tuple[str, ...], account: str | None = None) -> Launch:
        client = Path(command[0]).name
        env = dict(os.environ)
        xdg_keys = tuple(f"XDG_{kind.upper()}_HOME" for kind in XDG_KINDS)
        baseline: dict[str, str | None] = (
            json.loads(env["TMUXBUS_SYSTEM_XDG"])
            if env.get("TMUXBUS_SYSTEM_XDG")
            else {key: env.get(key) for key in xdg_keys}
        )
        for key in xdg_keys:
            value = baseline.get(key)
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        env["TMUXBUS_SYSTEM_XDG"] = json.dumps(baseline)
        env["TMUXBUS_STATE_DIR"] = str(self.store.path.parent)
        env["TMUXBUS_PROFILES_DIR"] = str(self.root)
        env["TMUXBUS_CONFIG"] = str(default_config_path())
        if client not in CLIENTS:
            if account:
                raise BusError(f"Account profiles require a supported client: {', '.join(CLIENTS)}")
            return Launch(command, env, client, "default", None)
        selected = self.get(client, account or "default")
        path = Path(selected["path"]) if selected["path"] else None
        if path and not path.is_dir():
            raise BusError(f"Account profile directory is missing: {path}")
        settings = CLIENTS[client]
        for key in settings.selectors:
            env.pop(key, None)
        if path:
            for key in settings.credentials:
                env.pop(key, None)
            if settings.account_variable:
                env[settings.account_variable] = str(path)
            elif client == "opencode":
                if any(part.split("=", 1)[0] == "--server" for part in command[1:]):
                    raise BusError("An OpenCode account profile uses its own private server")
                for kind in XDG_KINDS:
                    env[f"XDG_{kind.upper()}_HOME"] = str(path / kind)
                if "--standalone" not in command:
                    command = (*command, "--standalone")
        flags = tuple(flag for flag in settings.launch_flags if flag not in command)
        command = (command[0], *flags, *command[1:])
        return Launch(command, env, client, selected["name"], path)

    def login(self, client: str, name: str) -> int:
        self.get(client, name)
        command = CLIENTS[client].login
        launch = self.prepare(command, name)
        if client == "codex":
            launch = Launch(command, launch.env, client, name, launch.path)
        return subprocess.run(launch.command, env=launch.env, check=False).returncode
