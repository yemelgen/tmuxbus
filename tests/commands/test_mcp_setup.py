import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from adapters.client_config import target
from cli import main
from contracts import JsonObject
from exceptions import BusError
from services.bus import Bus
from services.mcp import setup
from services.profiles import Profiles


@pytest.fixture
def accounts(bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Profiles:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMUXBUS_PROFILES_DIR", str(tmp_path / "accounts"))
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("shutil.which", lambda client, **kwargs: f"/clients/{client}")
    return Profiles(bus.store)


@pytest.mark.parametrize("client", ["claude", "agy"])
def test_json_setup_preserves_other_servers_and_user_state_and_is_repeatable(
    accounts: Profiles, client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "private-test-token")
    config = target(accounts.prepare((client,), "default"))
    config.path.parent.mkdir(parents=True, exist_ok=True)
    original: JsonObject = {
        "account": {"keep": "native-login-state"},
        "projects": {"/example": {"mcpServers": {"tmuxbus": {"url": "project-setting"}}}},
        "mcpServers": {
            "other": {"command": "example"},
            "tmuxbus": {
                "url": "old",
                "disabled": True,
                "enabledTools": ["read_messages"],
                "headers": {"X-Gateway": "keep"},
            },
        },
    }
    config.path.write_text(json.dumps(original))
    result = setup(accounts, client, "default", "http://127.0.0.1:9876/mcp")
    assert result["errors"] == 0 and result["results"][0]["status"] == "configured"
    updated = json.loads(config.path.read_text())
    assert updated["account"] == original["account"]
    assert updated["projects"] == original["projects"]
    assert updated["mcpServers"]["other"] == original["mcpServers"]["other"]
    entry = updated["mcpServers"]["tmuxbus"]
    assert entry["disabled"] is True and entry["enabledTools"] == ["read_messages"]
    assert entry["headers"]["X-Gateway"] == "keep"
    assert entry["url" if client == "claude" else "serverUrl"] == result["url"]
    assert entry["headers"]["Authorization"] == (
        "Bearer ${TMUXBUS_API_TOKEN}" if client == "claude" else "Bearer private-test-token"
    )
    assert "private-test-token" not in json.dumps(result)
    assert config.path.stat().st_mode & 0o777 == 0o600
    contents = config.path.read_bytes()
    assert setup(accounts, client, "default", result["url"])["results"][0]["status"] == "unchanged"
    assert config.path.read_bytes() == contents
    monkeypatch.delenv("TMUXBUS_API_TOKEN")
    setup(accounts, client, "default", result["url"])
    assert json.loads(config.path.read_text())["mcpServers"]["tmuxbus"]["headers"] == {
        "X-Gateway": "keep"
    }


def test_all_accounts_are_planned_without_writing_client_or_project_files(
    accounts: Profiles,
) -> None:
    accounts.create("claude", "work")
    accounts.create("codex", "second")
    accounts.create("opencode", "work")
    existing = {path: path.read_bytes() for path in accounts.root.rglob("*") if path.is_file()}
    result = setup(accounts, dry_run=True)
    assert result["errors"] == 0
    assert {(row["client"], row["account"]) for row in result["results"]} == {
        ("claude", "default"),
        ("codex", "default"),
        ("opencode", "default"),
        ("agy", "default"),
        ("claude", "work"),
        ("codex", "second"),
        ("opencode", "work"),
    }
    assert all(row["status"] == "planned" for row in result["results"])
    assert not list(Path.home().rglob("*"))
    assert all(path.read_bytes() == content for path, content in existing.items())


@pytest.mark.parametrize("client", ["codex", "opencode"])
def test_native_writers_receive_user_scope_and_the_selected_account_environment(
    accounts: Profiles, client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = accounts.create(client, "work")
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "private-test-token")
    config = target(accounts.prepare((client,), "work"))
    original = (
        '# Existing native configuration\nmodel = "example"\n'
        if client == "codex"
        else '{// Existing native configuration\n"mcp":{"servers":{}}}'
    )
    config.path.write_text(original)
    calls = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        assert "private-test-token" not in json.dumps(command)
        assert kwargs["cwd"] != Path.home()
        assert kwargs["env"]["HOME"] == str(kwargs["cwd"])
        assert kwargs["env"]["TMUXBUS_API_TOKEN"] == "private-test-token"
        if client == "codex":
            assert kwargs["env"]["CODEX_HOME"] != profile["path"]
            output = Path(kwargs["env"]["CODEX_HOME"]) / "config.toml"
            assert command[-2:] == ["--bearer-token-env-var", "TMUXBUS_API_TOKEN"]
        else:
            assert kwargs["env"]["XDG_CONFIG_HOME"] != str(Path(str(profile["path"])) / "config")
            output = Path(kwargs["env"]["XDG_CONFIG_HOME"]) / "opencode/opencode.json"
            assert "--global" in command
            assert command[-2:] == ["--header", "Authorization=Bearer {env:TMUXBUS_API_TOKEN}"]
            assert (
                not {"OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT"}
                & kwargs["env"].keys()
            )
        assert output.read_text() == original
        if client == "codex":
            output.write_text(
                original + '[mcp_servers.tmuxbus]\nurl = "http://127.0.0.1:8767/mcp"\n'
            )
        else:
            output.write_text(
                '{// Existing native configuration\n"mcp":{"servers":{"tmuxbus":{"type":"remote","url":"http://127.0.0.1:8767/mcp"}}}}'
            )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("adapters.client_config.subprocess.run", run)
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", '{"mcp":{"servers":{}}}')
    result = setup(accounts, client, "work")
    assert result["errors"] == 0 and len(calls) == 1
    assert result["results"][0]["path"] == str(config.path)


def test_setup_continues_after_one_account_fails_without_exposing_native_diagnostics(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    accounts.create("codex", "work")

    def fail(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command, 2, stdout="secret-config", stderr="secret-token"
        )

    monkeypatch.setattr("adapters.client_config.subprocess.run", fail)
    result = setup(accounts)
    assert result["errors"] == 3  # Codex default/work and OpenCode default.
    rows = {(row["client"], row["account"]): row for row in result["results"]}
    assert rows["claude", "default"]["status"] == "configured"
    assert rows["agy", "default"]["status"] == "configured"
    assert "secret" not in json.dumps(result)


def test_invalid_json_and_missing_profile_directory_are_reported_without_overwriting(
    accounts: Profiles,
) -> None:
    path = Path.home() / ".claude.json"
    path.write_text('{"account":"keep", broken')
    profile = accounts.create("claude", "gone")
    profile_path = profile["path"]
    assert profile_path is not None
    Path(profile_path, ".claude.json").unlink()
    Path(profile_path).rmdir()
    result = setup(accounts, "claude")
    assert result["errors"] == 2
    assert path.read_text() == '{"account":"keep", broken'
    assert not Path(profile_path).exists()


def test_defaults_use_native_locations_even_from_an_isolated_parent(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline = tmp_path / "system-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "parent-profile/config"))
    monkeypatch.setenv("TMUXBUS_SYSTEM_XDG", json.dumps({"XDG_CONFIG_HOME": str(baseline)}))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "parent-profile/codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "parent-profile/claude"))
    result = setup(accounts, dry_run=True)
    paths = {row["client"]: Path(row["path"]) for row in result["results"]}
    assert paths["codex"] == Path.home() / ".codex/config.toml"
    assert paths["claude"] == Path.home() / ".claude.json"
    assert paths["opencode"] == baseline / "opencode/opencode.json"


def test_missing_clients_are_skipped_and_duplicate_paths_are_updated_once(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: None)
    assert all(row["status"] == "skipped" for row in setup(accounts)["results"])
    accounts.add("claude", "same", Path.home())
    (Path.home() / ".claude.json").write_text("{}")
    rows = setup(accounts, "claude")["results"]
    assert [row["status"] for row in rows] == ["configured", "skipped"]


def test_cli_setup_is_user_scoped_and_reports_partial_failure_with_nonzero_exit(
    accounts: Profiles,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "tmuxbus.toml").write_text('[workspace]\nname="example"\ndirectory="."\n')
    monkeypatch.chdir(project)
    args = ["--state-dir", str(accounts.store.path.parent), "mcp", "setup", "claude"]
    assert main([*args, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert not (project / ".mcp.json").exists()
    assert not accounts.store.profiles()
    (Path.home() / ".claude.json").write_text("broken")
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["errors"] == 1
    assert main([*args, "--url", "file:///tmp/config"]) == 1
    assert "absolute HTTP(S)" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp/mcp",
        "http://user:secret@example.test/mcp",
        "http://:secret@example.test/mcp",
        "http://localhost:0/mcp",
        "http://localhost:bad/mcp",
        "http://localhost/mcp#fragment",
    ],
)
def test_invalid_setup_url_is_rejected_before_writing(accounts: Profiles, url: str) -> None:
    with pytest.raises((BusError, ValueError)):
        setup(accounts, url=url)
    assert not list(Path.home().rglob("*"))


def test_native_timeout_reports_uncertain_delivery_without_replaying(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def timeout(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        raise subprocess.TimeoutExpired(command, 30)

    monkeypatch.setattr("adapters.client_config.subprocess.run", timeout)
    result = setup(accounts, "codex", "default")
    assert result["errors"] == 1 and len(calls) == 1
    assert "user configuration was not changed" in result["results"][0]["detail"]


def test_native_setup_does_not_overwrite_a_concurrent_user_edit(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = target(accounts.prepare(("codex",), "default"))
    config.path.parent.mkdir(parents=True)
    config.path.write_text('model = "initial"\n')

    def edit(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        config.path.write_text('model = "changed-by-user"\n')
        output = Path(kwargs["env"]["CODEX_HOME"]) / "config.toml"
        output.write_text('model = "staged-update"\n')
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("adapters.client_config.subprocess.run", edit)
    result = setup(accounts, "codex", "default")
    assert result["errors"] == 1
    assert "changed during setup" in result["results"][0]["detail"]
    assert config.path.read_text() == 'model = "changed-by-user"\n'


def test_failed_json_publication_preserves_the_original_and_cleans_temporary_files(
    accounts: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = Path.home() / ".claude.json"
    path.write_text('{"account":"keep"}')

    def fail(source: Path, destination: Path) -> Path:
        raise OSError("Simulated write failure")

    monkeypatch.setattr(Path, "replace", fail)
    result = setup(accounts, "claude", "default")
    assert result["errors"] == 1
    assert path.read_text() == '{"account":"keep"}'
    assert list(Path.home().iterdir()) == [path]


def test_setup_preserves_a_user_configuration_symlink(accounts: Profiles, tmp_path: Path) -> None:
    actual = tmp_path / "user-config.json"
    actual.write_text('{"account":"keep"}')
    link = Path.home() / ".claude.json"
    link.symlink_to(actual)
    assert setup(accounts, "claude", "default")["errors"] == 0
    assert link.is_symlink()
    assert json.loads(actual.read_text())["account"] == "keep"


def test_one_account_requires_an_explicit_client(accounts: Profiles) -> None:
    with pytest.raises(BusError, match="requires a client"):
        setup(accounts, account="work")
