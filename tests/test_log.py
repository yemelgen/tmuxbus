import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from log import CustomFormatter, StructuredLogFormatter
from tests.paths import PROJECT_ROOT


def test_console_symbols_do_not_change_structured_log_level() -> None:
    record = logging.LogRecord("tmuxbus.test", logging.WARNING, __file__, 1, "Retry %s", (3,), None)
    console = CustomFormatter("%(levelname)s %(message)s")
    assert console.format(record) == "[*] Retry 3"
    result = json.loads(StructuredLogFormatter().format(record))
    assert result["level"] == "WARNING"
    assert result["message"] == "Retry 3"


def test_logging_formats_application_fastmcp_and_uvicorn_consistently(tmp_path: Path) -> None:
    script = (
        "import logging; import fastmcp; from log import configure_logging; "
        "configure_logging(); "
        "[logging.getLogger(name).info('Ready') "
        "for name in ('service', 'fastmcp.server.server', 'uvicorn.access')]"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        env={
            **os.environ,
            "PYTHONPATH": str(PROJECT_ROOT / "fastmcp-app"),
            "LOG_DIR": str(tmp_path),
            "LOG_LEVEL": "INFO",
            "LOG_UNIT": "tmuxbus",
            "ENVIRONMENT": "test",
        },
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    for name in ("service", "fastmcp.server.server", "uvicorn.access"):
        assert f"{name}: Ready" in result.stderr
    assert result.stderr.count("[.]") == 3
    records = [json.loads(line) for line in (tmp_path / "tmuxbus.jsonl").read_text().splitlines()]
    assert len(records) == 3
    assert all(record["level"] == "INFO" and record["service"] == "tmuxbus" for record in records)
    assert all(record["environment"] == "test" for record in records)
