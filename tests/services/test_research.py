import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from services.bus import Bus
from services.research import execute_assignment, mcp_config


def test_each_assignment_uses_a_new_process_without_previous_task_context(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUXBUS_GUEST", "1")
    fake = tmp_path / "claude"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "run = os.environ['TMUXBUS_RUN_ID']\n"
        "pathlib.Path('run-' + run + '.json').write_text(json.dumps("
        "{'pid': os.getpid(), 'args': sys.argv[1:], 'prompt': sys.stdin.read(), "
        "'guest': os.environ['TMUXBUS_GUEST']}))\n"
        "print('result for ' + os.environ['TMUXBUS_TASK'])\n"
    )
    fake.chmod(0o755)
    agent = replace(
        bus.config.workspaces["my-project"].agents[0], command=(str(fake),), context_mode="per_task"
    )
    for run_id, name in [(1, "first-task"), (2, "second-task")]:
        status, result = execute_assignment(
            bus.config,
            "my-project",
            agent,
            {
                "id": run_id,
                "task": name,
                "stage": "research",
                "actor": "owner",
                "instructions": f"Investigate {name}",
            },
            {"name": name, "description": f"Private context for {name}"},
        )
        assert status == "done"
        assert name in result
    first = json.loads((tmp_path / "run-1.json").read_text())
    second = json.loads((tmp_path / "run-2.json").read_text())
    assert first["pid"] != second["pid"]
    assert "first-task" not in second["prompt"]
    assert "second-task" not in first["prompt"]
    for run in (first, second):
        assert run["guest"] == "0"
        assert "--print" in run["args"]
        assert "--no-session-persistence" in run["args"]
        assert "--resume" not in run["args"]
        assert "--continue" not in run["args"]
        connection = Path(run["args"][run["args"].index("--mcp-config") + 1])
        assert not connection.exists()


def test_bearer_configuration_is_private_and_removed_after_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "test-only-token")
    with mcp_config(tmp_path) as path:
        assert path.stat().st_mode & 0o777 == 0o600
        assert json.loads(path.read_text())["mcpServers"]["tmuxbus"]["headers"] == {
            "Authorization": "Bearer test-only-token"
        }
    assert not path.exists()
