"""Native client MCP configuration files."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from config import endpoint
from contracts import JsonObject
from exceptions import BusError
from models.mcp import MCPConfig
from models.profiles import Launch
from utils.jsonc import read_object, replace_object
from utils.toml import inline

_CONNECTION_FIELDS = {
    "type",
    "command",
    "args",
    "env",
    "environment",
    "cwd",
    "url",
    "serverUrl",
    "httpUrl",
    "headers",
    "http_headers",
    "env_http_headers",
    "bearer_token_env_var",
    "authProviderType",
    "oauth",
}


def _options(entry: JsonObject) -> JsonObject:
    return {key: value for key, value in entry.items() if key not in _CONNECTION_FIELDS}


def _server(data: JsonObject, path: tuple[str, ...]) -> JsonObject:
    value: object = data
    for key in path:
        if not isinstance(value, dict):
            raise BusError("Expected configuration objects along the server path")
        value = value.get(key, {})
    if not isinstance(value, dict):
        raise BusError("Expected a tmuxbus server object")
    return value


def _headers(entry: JsonObject, field: str) -> JsonObject:
    values = entry.get(field, {})
    if not isinstance(values, dict):
        raise BusError("Expected a server headers object")
    return {key: value for key, value in values.items() if key.casefold() != "authorization"}


def seed(client: str, path: Path) -> None:
    token = bool(os.environ.get("TMUXBUS_API_TOKEN"))
    server: JsonObject
    if client == "codex":
        target = path / "config.toml"
        text = f"[mcp_servers.tmuxbus]\nurl = {json.dumps(endpoint())}\n"
        if token:
            text += 'bearer_token_env_var = "TMUXBUS_API_TOKEN"\n'
    elif client == "claude":
        target = path / ".claude.json"
        server = {"type": "http", "url": endpoint()}
        if token:
            server["headers"] = {"Authorization": "Bearer ${TMUXBUS_API_TOKEN}"}
        text = json.dumps({"mcpServers": {"tmuxbus": server}}, indent=2) + "\n"
    elif client == "opencode":
        target = path / "config/opencode/opencode.json"
        server = {"type": "remote", "url": endpoint(), "oauth": False}
        if token:
            server["headers"] = {"Authorization": "Bearer {env:TMUXBUS_API_TOKEN}"}
        text = json.dumps({"mcp": {"servers": {"tmuxbus": server}}}, indent=2) + "\n"
    else:
        raise BusError(f"MCP configuration seeding is unavailable for {client}")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with target.open("x") as handle:
        handle.write(text)
    target.chmod(0o600)


def target(launch: Launch) -> MCPConfig:
    home = Path.home()
    if launch.client == "claude":
        path = (launch.path or home) / ".claude.json"
    elif launch.client == "codex":
        path = (launch.path or home / ".codex") / "config.toml"
    elif launch.client == "opencode":
        root = (
            launch.path / "config"
            if launch.path
            else Path(launch.env.get("XDG_CONFIG_HOME") or home / ".config")
        )
        path = root / "opencode/opencode.json"
        if path.with_suffix(".jsonc").exists():
            path = path.with_suffix(".jsonc")
    elif launch.client == "agy":
        path = home / ".gemini/config/mcp_config.json"
    else:
        raise BusError(f"MCP setup is unavailable for {launch.client}")
    return MCPConfig(launch.client, launch.account, path.expanduser().resolve(), launch.env)


def _json_config(config: MCPConfig, url: str) -> bool:
    path = config.path
    original = path.read_bytes() if path.exists() else None
    try:
        data = json.loads(original) if original and original.strip(b" \t\r\n") else {}
    except (ValueError, UnicodeError) as error:
        raise BusError(f"Invalid JSON configuration: {path}") from error
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise BusError(f"Expected an object with an mcpServers map: {path}")
    token = config.env.get("TMUXBUS_API_TOKEN")
    entry: JsonObject = (
        {"type": "http", "url": url} if config.client == "claude" else {"serverUrl": url}
    )
    if token:
        entry["headers"] = {
            "Authorization": "Bearer ${TMUXBUS_API_TOKEN}"
            if config.client == "claude"
            else f"Bearer {token}"
        }
    servers = data.setdefault("mcpServers", {})
    previous = servers.get("tmuxbus", {})
    if not isinstance(previous, dict):
        raise BusError(f"Expected a tmuxbus server object: {path}")
    entry = {**_options(previous), **entry}
    extra_headers = _headers(previous, "headers")
    if extra_headers:
        entry["headers"] = {**extra_headers, **entry.get("headers", {})}
    if servers.get("tmuxbus") == entry:
        path.chmod(0o600)
        return False
    servers["tmuxbus"] = entry
    updated = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return _publish(path, original, updated)


def _publish(path: Path, original: bytes | None, updated: bytes) -> bool:
    """Publish a private file only if the user's configuration has not changed."""
    if updated == original:
        path.chmod(0o600)
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        if (path.read_bytes() if path.exists() else None) != original:
            raise BusError(f"Configuration changed during setup; retry: {path}")
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return True


def configure(config: MCPConfig, url: str) -> bool:
    """Set only this client's tmuxbus entry and return whether its file changed."""
    if config.client in {"claude", "agy"}:
        return _json_config(config, url)
    binary = shutil.which(config.client, path=config.env.get("PATH"))
    if binary is None:
        raise BusError(f"Install {config.client} to update its configuration")
    original = config.path.read_bytes() if config.path.exists() else None
    with tempfile.TemporaryDirectory(prefix="tmuxbus-mcp-") as directory:
        staging = Path(directory)
        env = dict(config.env)
        env["HOME"] = str(staging)
        for kind in ("CONFIG", "DATA", "STATE", "CACHE"):
            env[f"XDG_{kind}_HOME"] = str(staging / kind.lower())
        command = [binary, "mcp", "add", "tmuxbus"]
        if config.client == "codex":
            env["CODEX_HOME"] = str(staging / "codex")
            output = staging / "codex/config.toml"
            command += ["--url", url]
            if env.get("TMUXBUS_API_TOKEN"):
                command += ["--bearer-token-env-var", "TMUXBUS_API_TOKEN"]
        elif config.client == "opencode":
            # Explicit file/content overrides must not redirect a user-level setup.
            for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR"):
                env.pop(name, None)
            output = staging / "config/opencode/opencode.json"
            command += ["--global", "--url", url]
            if env.get("TMUXBUS_API_TOKEN"):
                command += ["--header", "Authorization=Bearer {env:TMUXBUS_API_TOKEN}"]
        else:
            raise BusError(f"MCP setup is unavailable for {config.client}")
        if original is not None:
            output.parent.mkdir(parents=True, mode=0o700)
            output.write_bytes(original)
            output.chmod(0o600)
        try:
            completed = subprocess.run(
                command,
                env=env,
                cwd=staging,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise BusError(
                f"{config.client} MCP setup timed out; user configuration was not changed"
            ) from error
        if completed.returncode:
            # Native diagnostics may contain existing configuration or credentials.
            raise BusError(f"{config.client} MCP setup failed (exit {completed.returncode})")
        if not output.is_file():
            raise BusError(f"{config.client} did not produce an MCP configuration")
        updated = _preserve_options(config.client, original, output.read_bytes())
    return _publish(config.path, original, updated)


def _preserve_options(client: str, original: bytes | None, updated: bytes) -> bytes:
    if original is None and client == "codex":
        return updated
    if client == "codex":
        assert original is not None
        previous = _server(tomllib.loads(original.decode("utf-8")), ("mcp_servers", "tmuxbus"))
        options = _options(previous)
        # Connection headers other than Authorization can be required by a gateway.
        for field in ("http_headers", "env_http_headers"):
            headers = _headers(previous, field)
            if headers:
                options[field] = headers
        if not options:
            return updated
        text = updated.decode("utf-8")
        header = re.search(r"^\[mcp_servers\.tmuxbus\][^\n]*\n", text, re.MULTILINE)
        if header is None:
            raise BusError("Cannot preserve options in the native Codex server table")
        extra = "".join(f"{inline(key)} = {inline(value)}\n" for key, value in options.items())
        text = text[: header.end()] + extra + text[header.end() :]
        tomllib.loads(text)
        return text.encode("utf-8")
    before = read_object(original.decode("utf-8")) if original is not None else {}
    previous = _server(before, ("mcp", "servers", "tmuxbus"))
    text = updated.decode("utf-8")
    entry = _server(read_object(text), ("mcp", "servers", "tmuxbus"))
    headers = _headers(previous, "headers")
    entry = {**_options(previous), **entry}
    if headers:
        entry["headers"] = {**headers, **entry.get("headers", {})}
    entry["oauth"] = False
    return replace_object(text, ("mcp", "servers", "tmuxbus"), entry).encode("utf-8")
