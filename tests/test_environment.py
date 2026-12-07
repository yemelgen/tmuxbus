from pathlib import Path
from types import SimpleNamespace

import pytest

from cli import main
from commands.parser import parser
from config import default_config_path, default_state_dir, load_config, load_environment
from contracts import JsonObject
from tools.auth import BrowserOriginGuard


def test_dotenv_supplies_state_config_socket_and_server_settings(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "TMUXBUS_CONFIG=settings/workspaces.toml\n"
        "TMUXBUS_STATE_DIR=runtime\n"
        "TMUXBUS_SOCKET=runtime/tmux.sock\n"
        "TMUXBUS_HOST=localhost\n"
        "TMUXBUS_PORT=9876\n"
    )
    load_environment()
    config = load_config()
    assert config.path == tmp_path / "settings/workspaces.toml"
    assert config.state_dir == tmp_path / "runtime"
    assert config.socket == str(tmp_path / "runtime/tmux.sock")
    args = parser().parse_args(["serve"])
    assert args.host == "localhost"
    assert args.port == 9876


def test_exported_environment_overrides_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        "TMUXBUS_STATE_DIR=from-file\nTMUXBUS_PORT=9876\nTMUXBUS_API_TOKEN=file-token\n"
    )
    monkeypatch.setenv("TMUXBUS_STATE_DIR", "from-environment")
    monkeypatch.setenv("TMUXBUS_PORT", "8768")
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "environment-token")
    captured: JsonObject = {}
    monkeypatch.setattr(
        "server.create_server",
        lambda bus, token: SimpleNamespace(
            run=lambda **kwargs: captured.update(
                **kwargs, state_dir=bus.config.state_dir, token=token
            )
        ),
    )
    assert main(["serve"]) == 0
    assert captured["state_dir"] == tmp_path / "from-environment"
    assert captured["port"] == 8768
    assert captured["token"] == "environment-token"


def test_serve_guards_browser_origins_unless_a_token_is_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[JsonObject] = []
    monkeypatch.setattr(
        "server.create_server",
        lambda bus, token: SimpleNamespace(run=lambda **kwargs: started.append(kwargs)),
    )
    monkeypatch.setenv("TMUXBUS_ALLOWED_ORIGINS", "https://app.example.com")
    assert main(["serve"]) == 0
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "test-only-token")
    assert main(["serve"]) == 0
    guarded, authenticated = (options["middleware"] for options in started)
    assert [(guard.cls, guard.kwargs) for guard in guarded] == [
        (BrowserOriginGuard, {"allowed": frozenset({"https://app.example.com"})})
    ]
    assert authenticated == []


def test_explicit_flags_override_dotenv_and_exported_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("TMUXBUS_HOST=localhost\nTMUXBUS_PORT=9876\n")
    monkeypatch.setenv("TMUXBUS_PORT", "8768")
    captured: JsonObject = {}
    monkeypatch.setattr(
        "server.create_server",
        lambda bus, token: SimpleNamespace(
            run=lambda **kwargs: captured.update(**kwargs, state_dir=bus.config.state_dir)
        ),
    )
    explicit_state = tmp_path / "explicit"
    assert (
        main(
            [
                "serve",
                "--port",
                "8769",
                "--host",
                "127.0.0.1",
                "--state-dir",
                str(explicit_state),
            ]
        )
        == 0
    )
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8769
    assert captured["state_dir"] == explicit_state


def test_defaults_keep_xdg_locations_without_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    load_environment()
    assert default_config_path() == tmp_path / "xdg-config/tmuxbus/config.toml"
    assert default_state_dir() == tmp_path / "xdg-state/tmuxbus"
    assert load_config().socket is None


def test_tilde_in_environment_paths_expands_to_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMUXBUS_STATE_DIR", "~/custom-tmuxbus-state")
    assert default_state_dir() == Path.home() / "custom-tmuxbus-state"


def test_invalid_port_from_dotenv_is_a_configuration_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("TMUXBUS_PORT=not-a-number\n")
    with pytest.raises(SystemExit) as error:
        main(["serve"])
    assert error.value.code == 2
    assert "invalid int value" in capsys.readouterr().err
