import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.paths import PROJECT_ROOT


@pytest.mark.parametrize("symlink", [False, True], ids=["direct", "chained-symlinks"])
@pytest.mark.parametrize(
    "script,args,expected",
    [
        ("manage.sh", ["--version"], "tmuxbus 0.1.0"),
        ("start-mcp.sh", ["--help"], "--port"),
        ("agent.sh", ["--help"], "--account"),
    ],
    ids=["management", "server", "agent"],
)
def test_launcher_works_from_another_directory_and_through_symlinks(
    tmp_path: Path,
    symlink: bool,
    script: str,
    args: list[str],
    expected: str,
) -> None:
    root = PROJECT_ROOT
    executable = root / script
    if symlink:
        links = tmp_path / "links with spaces"
        links.mkdir()
        first = links / "first"
        first.symlink_to(executable)
        second = links / "second"
        second.symlink_to("first")
        executable = second
    result = subprocess.run(
        [str(executable), *args],
        cwd=tmp_path,
        env={**os.environ, "TMUXBUS_PYTHON": sys.executable},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert expected in result.stdout


def test_launcher_loads_project_dotenv_from_another_directory(tmp_path: Path) -> None:
    root = PROJECT_ROOT
    checkout = tmp_path / "checkout with spaces"
    checkout.mkdir()
    shutil.copy2(root / "manage.sh", checkout / "manage.sh")
    shutil.copytree(root / "fastmcp-app", checkout / "fastmcp-app")
    (checkout / ".env").write_text(
        "TMUXBUS_CONFIG=settings/workspaces.toml\nTMUXBUS_STATE_DIR=runtime\n"
    )
    outside = tmp_path / "another directory"
    outside.mkdir()
    (outside / ".env").write_text("TMUXBUS_STATE_DIR=wrong-directory\n")
    env = {key: value for key, value in os.environ.items() if not key.startswith("TMUXBUS_")}
    env["TMUXBUS_PYTHON"] = sys.executable
    for args in (["init"], ["message", "inbox", "reader", "-w", "local"]):
        result = subprocess.run(
            [str(checkout / "manage.sh"), *args],
            cwd=outside,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
    assert (checkout / "settings/workspaces.toml").is_file()
    assert (checkout / "runtime/bus.sqlite3").is_file()
    assert not (outside / "wrong-directory").exists()


def test_cli_propagates_failure_exit_code(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "fastmcp-app/cli.py"),
            "--config",
            "/dev/null",
            "--state-dir",
            str(tmp_path),
            "workspace",
            "open",
            "-w",
            "bad:name",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
