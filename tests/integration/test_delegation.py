import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from config import load_config
from services.bus import Bus


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")
def test_disposable_tmux_worker_executes_queued_delegation_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project with spaces"
    project.mkdir()
    fake = project / "claude"
    fake.write_text(
        f"#!{sys.executable}\nimport os,sys\n"
        "text=sys.stdin.read()\n"
        "assert 'supervisor has claimed' in text\n"
        "assert '--no-session-persistence' in sys.argv\n"
        "assert os.environ['TMUXBUS_API_TOKEN']=='integration-shared-placeholder'\n"
        "print('Disposable worker completed delegated research')\n"
    )
    fake.chmod(0o755)
    manifest = project / "tmuxbus.toml"
    manifest.write_text(
        '[workspace]\nname="delegation-test"\ndirectory="."\n'
        '[[workspace.agents]]\nname="worker"\ncontext_mode="per_task"\n'
        f"command=[{json.dumps(str(fake))}]\n"
    )
    state = project / "state"
    monkeypatch.setenv("TMUXBUS_CONFIG", str(manifest))
    monkeypatch.setenv("TMUXBUS_STATE_DIR", str(state))
    monkeypatch.setenv("TMUXBUS_PROFILES_DIR", str(project / "profiles"))
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "integration-shared-placeholder")
    # A short socket path that exists on both macOS and Linux.
    with tempfile.TemporaryDirectory(prefix="tb-delegation-", dir="/tmp") as temporary:
        socket = str(Path(temporary) / "s")
        tmux_binary = shutil.which("tmux")
        assert tmux_binary is not None
        prefix = [tmux_binary, "-S", socket]
        subprocess.run(
            [*prefix, "-f", "/dev/null", "new-session", "-d", "-s", "delegation-test", "/bin/sh"],
            check=True,
        )
        try:
            subprocess.run([*prefix, "set-option", "-g", "default-shell", "/bin/sh"], check=True)
            bus = Bus(load_config(manifest, state, socket))
            bus.register_guest("delegation-test", "chatgpt")
            bus.create_task("delegation-test", "E2E", "chatgpt")
            bus.assign_task(
                "delegation-test",
                "E2E",
                "chatgpt",
                "worker",
                "Research with the fake client",
                "e2e",
            )
            bus.start_agents("delegation-test", ["worker"])
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                task = bus.get_task("delegation-test", "E2E")
                if task["status"] == "waiting":
                    break
                time.sleep(0.05)
            assert task["status"] == "waiting", bus.read_agent_screen("delegation-test", "worker")
            assert task["last_run"]["status"] == "done"
            messages = bus.read_messages("delegation-test", "chatgpt")
            assert len(messages) == 1 and "Disposable worker completed" in messages[0]["body"]
        finally:
            subprocess.run([*prefix, "kill-server"], check=False, capture_output=True)
