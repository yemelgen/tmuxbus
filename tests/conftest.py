from dataclasses import replace
from pathlib import Path

import pytest

from config import Config
from models.agents import Agent, Workspace
from services.bus import Bus
from tests.harness.tmux import FakeTmux


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("config.PROJECT_ROOT", tmp_path)
    for name in (
        "TMUXBUS_CONFIG",
        "TMUXBUS_STATE_DIR",
        "TMUXBUS_HOST",
        "TMUXBUS_PORT",
        "TMUXBUS_SOCKET",
        "TMUXBUS_API_TOKEN",
        "TMUXBUS_ALLOWED_ORIGINS",
        "TMUXBUS_PROFILES_DIR",
        "TMUXBUS_SYSTEM_XDG",
        "TMUXBUS_EMBEDDING_MODEL",
        "TMUXBUS_LLAMA_SERVER",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def bus(tmp_path: Path) -> Bus:
    worker = Agent("worker", ("claude",), tmp_path)
    coordinator = replace(worker, name="coordinator")
    config = Config(
        tmp_path / "config.toml",
        tmp_path / "state",
        None,
        {
            "local": Workspace("local", tmp_path, (worker,)),
            "my-project": Workspace("my-project", tmp_path, (worker, coordinator)),
        },
    )
    fake = FakeTmux()
    return Bus(config, fake)


@pytest.fixture
def fake_tmux(bus: Bus) -> FakeTmux:
    assert isinstance(bus.tmux, FakeTmux)
    return bus.tmux
