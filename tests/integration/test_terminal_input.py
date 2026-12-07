import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from adapters.tmux import Pane, Tmux
from services.bus import Bus


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")
def test_real_tmux_receives_literal_input_and_blocks_copy_mode(bus: Bus, tmp_path: Path) -> None:
    received = tmp_path / "received.jsonl"
    marker = tmp_path / "must-not-exist"
    receiver = tmp_path / "receiver.py"
    receiver.write_text(
        "import json,pathlib,sys\n"
        "print('What should I investigate?', flush=True)\n"
        "for line in sys.stdin:\n"
        f"    with pathlib.Path({str(received)!r}).open('a') as output:\n"
        "        output.write(json.dumps(line.rstrip('\\n')) + '\\n')\n"
        "    print('Received an answer', flush=True)\n"
    )
    with tempfile.TemporaryDirectory(prefix="tb-keys-", dir="/tmp") as temporary:
        socket = str(Path(temporary) / "s")
        prefix = ["tmux", "-S", socket]
        pane_id = subprocess.run(
            [
                *prefix,
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-P",
                "-F",
                "#{pane_id}",
                "-s",
                "local",
                "/bin/sh",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        try:
            subprocess.run([*prefix, "set-option", "-g", "default-shell", "/bin/sh"], check=True)
            subprocess.run(
                [
                    *prefix,
                    "respawn-pane",
                    "-k",
                    "-t",
                    pane_id,
                    shlex.join([sys.executable, "-u", str(receiver)]),
                ],
                check=True,
            )
            bus.tmux = Tmux(bus.config.state_dir, socket)
            pane = Pane(pane_id, "local", "worker")
            bus.tmux.metadata(pane)
            deadline = time.monotonic() + 5
            while "What should I investigate?" not in bus.tmux.capture(pane, 20):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            text = f"$(touch {shlex.quote(str(marker))}); Enter"
            assert bus.send_keys("local", "worker", text, ["Enter"])["status"] == "sent"
            while "Received an answer" not in bus.tmux.capture(pane, 20):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert json.loads(received.read_text().strip()) == text
            assert not marker.exists()
            subprocess.run([*prefix, "copy-mode", "-t", pane_id], check=True)
            assert bus.send_keys("local", "worker", "extra", ["Enter"])["status"] == "blocked"
            assert len(received.read_text().splitlines()) == 1
        finally:
            subprocess.run([*prefix, "kill-server"], check=False, capture_output=True)
