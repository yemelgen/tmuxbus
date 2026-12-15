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
    raw_keys = tmp_path / "keys"
    marker = tmp_path / "must-not-exist"
    receiver = tmp_path / "receiver.py"
    receiver.write_text(
        "import json,pathlib,sys,tty\n"
        "print('What should I investigate?', flush=True)\n"
        "for line in sys.stdin:\n"
        f"    with pathlib.Path({str(received)!r}).open('a') as output:\n"
        "        output.write(json.dumps(line.rstrip('\\n')) + '\\n')\n"
        "    if not line.strip():\n"
        "        break\n"
        "    print('Do you want to continue reading?', flush=True)\n"
        "tty.setraw(sys.stdin.fileno())\n"
        "print('Next page', flush=True)\n"
        f"with pathlib.Path({str(raw_keys)!r}).open('wb', buffering=0) as output:\n"
        "    while key := sys.stdin.buffer.read(1):\n"
        "        output.write(key)\n"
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
            text = f"$(touch {shlex.quote(str(marker))}); Enter;"
            assert bus.send_keys("local", "worker", text, ["Enter"])["status"] == "sent"
            while "continue reading?" not in bus.tmux.capture(pane, 20):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert not bus.tmux.notice(pane, "notice")[0]
            assert bus.send_keys("local", "worker", keys=["Enter"])["status"] == "sent"
            while "Next page" not in bus.tmux.capture(pane, 20):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert [json.loads(line) for line in received.read_text().splitlines()] == [text, ""]
            assert not marker.exists()
            keys = ["k", "l", ";", "C-r", "F5"]
            assert bus.send_keys("local", "worker", keys=keys)["keys_sent"] == keys
            deadline = time.monotonic() + 5
            while not raw_keys.exists() or not raw_keys.read_bytes().endswith(b"~"):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert raw_keys.read_bytes() == b"kl;\x12\x1b[15~"
            subprocess.run([*prefix, "copy-mode", "-t", pane_id], check=True)
            assert bus.send_keys("local", "worker", "extra", ["Enter"])["status"] == "blocked"
            assert raw_keys.read_bytes() == b"kl;\x12\x1b[15~"
        finally:
            subprocess.run([*prefix, "kill-server"], check=False, capture_output=True)
