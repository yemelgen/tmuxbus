import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest

from adapters.client_config import configure
from exceptions import BusError
from models.mcp import MCPConfig
from utils.jsonc import read_object


@pytest.mark.parametrize("client", ["claude", "agy"])
@pytest.mark.parametrize("content", [b"", b" \n\t\r\n"], ids=["empty", "whitespace"])
def test_existing_empty_json_configuration_can_be_initialized(
    client: str, content: bytes, tmp_path: Path
) -> None:
    path = tmp_path / "config.json"
    path.write_bytes(content)
    config = MCPConfig(client, "default", path, {})
    assert configure(config, "http://127.0.0.1:8767/mcp")
    data = read_object(path.read_text())
    entry = data["mcpServers"]["tmuxbus"]
    assert entry["url" if client == "claude" else "serverUrl"] == "http://127.0.0.1:8767/mcp"
    assert path.stat().st_mode & 0o777 == 0o600
    assert not configure(config, "http://127.0.0.1:8767/mcp")


@pytest.mark.parametrize("client", ["codex", "opencode"])
def test_native_configuration_retains_tool_restrictions_and_other_settings(
    client: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if client == "codex":
        path = tmp_path / "config.toml"
        original = (
            '# Keep global comment\nmodel="example"\n[mcp_servers.tmuxbus]\n'
            'url="http://127.0.0.1:1/mcp"\nenabled=false\nenabled_tools=["read_messages"]\n'
            'startup_timeout_sec=9\n[mcp_servers.tmuxbus.http_headers]\nX-Gateway="keep"\n'
        )
    else:
        path = tmp_path / "opencode.jsonc"
        original = (
            '{// Keep global comment\n"mcp":{"servers":{"tmuxbus":'
            '{"type":"remote","url":"http://127.0.0.1:1/mcp","disabled":true,'
            '"timeout":9000,"headers":{"X-Gateway":"keep"}},'
            '"other":{"type":"remote","url":"http://127.0.0.1:1/other"}}}}'
        )
    path.write_text(original)
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: f"/clients/{client}")

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if client == "codex":
            output = Path(kwargs["env"]["CODEX_HOME"]) / "config.toml"
            output.write_text(
                '# Keep global comment\nmodel="example"\n[mcp_servers.tmuxbus]\nurl="http://127.0.0.1:8767/mcp"\n'
            )
        else:
            output = Path(kwargs["env"]["XDG_CONFIG_HOME"]) / "opencode/opencode.json"
            output.write_text(
                '{// Keep global comment\n"mcp":{"servers":{"tmuxbus":'
                '{"type":"remote","url":"http://127.0.0.1:8767/mcp"},'
                '"other":{"type":"remote","url":"http://127.0.0.1:1/other"}}}}'
            )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("adapters.client_config.subprocess.run", run)
    assert configure(MCPConfig(client, "default", path, {}), "http://127.0.0.1:8767/mcp")
    contents = path.read_text()
    assert "Keep global comment" in contents
    if client == "codex":
        data = tomllib.loads(contents)
        assert data["model"] == "example"
        entry = data["mcp_servers"]["tmuxbus"]
        assert entry["enabled"] is False and entry["enabled_tools"] == ["read_messages"]
        assert entry["startup_timeout_sec"] == 9
        assert entry["http_headers"] == {"X-Gateway": "keep"}
    else:
        data = read_object(contents)
        entry = data["mcp"]["servers"]["tmuxbus"]
        assert entry["disabled"] is True and entry["timeout"] == 9000
        assert entry["headers"] == {"X-Gateway": "keep"} and entry["oauth"] is False
        assert data["mcp"]["servers"]["other"]["url"] == "http://127.0.0.1:1/other"
        assert not path.with_suffix(".json").exists()


@pytest.mark.parametrize(
    "content", ["[]", '{"mcpServers":null}', '{"mcpServers":{"tmuxbus":{"headers":null}}}']
)
def test_invalid_user_configuration_is_rejected_without_changes(
    content: str, tmp_path: Path
) -> None:
    path = tmp_path / "config.json"
    path.write_text(content)
    with pytest.raises(BusError):
        configure(MCPConfig("claude", "default", path, {}), "http://127.0.0.1:8767/mcp")
    assert path.read_text() == content
