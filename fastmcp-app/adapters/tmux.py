import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from exceptions import BusError
from locking import lock
from models.agents import Agent

_SELECTED = re.compile(r"^[\s│]*(?:❯|›)\s*\d+[.)]", re.MULTILINE)
_APPROVAL = re.compile(
    r"^[\s│]*(?:(?:❯|›)\s*)?(?:\d+[.)]\s*)?"
    r"(?:Yes|No), and (?:don.t ask again|tell [A-Za-z]+ what to do differently)",
    re.MULTILINE,
)
_PERMISSION = re.compile(
    r"^[\s│]*(?:(?:❯|›)\s*)?(?:"
    r"(?:do you want|would you like) to (?:proceed|continue|allow|approve|run)\b|"
    r"(?:allow|approve|grant permission)\b[^\n]*\?|"
    r"(?:permission|approval) (?:required|requested|request)\b|"
    r"(?:proceed|continue)\?\s*[\[(])",
    re.IGNORECASE | re.MULTILINE,
)
# tmux types an unknown key name as text. Reject typos before sending any input.
TERMINAL_KEY_PATTERN = (
    r"^(?:[CMS]-){0,3}(?:[^\x00-\x1f\x7f-\x9f]|Enter|Tab|BTab|Escape|Space|BSpace|"
    r"Up|Down|Left|Right|DC|IC|Home|End|PPage|NPage|PageUp|PageDown|PgUp|PgDn|F[1-9]|F1[0-2])$"
)
# Codex keeps Enter in its paste-suppression window for 120 ms after the last character.
_SUBMIT_DELAY = 0.5


class CommandRunner(Protocol):
    def __call__(
        self,
        args: list[str],
        *,
        capture_output: bool,
        text: bool,
        encoding: str,
        errors: str,
        timeout: int,
        check: bool,
    ) -> subprocess.CompletedProcess[str]: ...


@dataclass(frozen=True)
class Pane:
    id: str
    workspace: str
    name: str
    directory: str = ""
    command: str = ""
    scope: str = ""
    guest: bool = False
    account: str = "default"


@dataclass(frozen=True)
class KeyDelivery:
    text_sent: bool = False
    keys_sent: tuple[str, ...] = ()
    detail: str = ""


def _input_argument(value: str) -> str:
    # tmux parses a trailing semicolon as a command separator even in a single argv item.
    return value[:-1] + r"\;" if value.endswith(";") else value


class Tmux:
    def __init__(
        self, state_dir: Path, socket: str | None = None, runner: CommandRunner = subprocess.run
    ) -> None:
        self.state_dir = state_dir
        self.prefix = ["tmux"] + (["-S", socket] if socket else [])
        self.runner = runner

    def run(self, *args: str, missing_ok: bool = False) -> str:
        try:
            result = self.runner(
                [*self.prefix, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BusError(f"Cannot run tmux: {error}") from error
        if result.returncode:
            message = result.stderr.strip()
            if missing_ok and any(
                phrase in message.lower()
                for phrase in (
                    "no server running",
                    "no sessions",
                    "no such file or directory",
                )
            ):
                return ""
            raise BusError(f"tmux: {message or 'command failed'}")
        return result.stdout.rstrip("\n")

    def sessions(self) -> list[str]:
        return self.run("list-sessions", "-F", "#{session_name}", missing_ok=True).splitlines()

    def panes(self) -> list[Pane]:
        output = self.run(
            "list-panes",
            "-a",
            "-F",
            "#{pane_id}\t#{session_name}\t#{@agent}\t#{pane_current_path}\t#{@command}\t#{@scope}"
            "\t#{@tmuxbus_guest}\t#{@tmuxbus_account}",
            missing_ok=True,
        )
        panes = []
        for line in output.splitlines():
            fields = line.split("\t", 7)
            if len(fields) >= 6 and fields[2]:
                panes.append(
                    Pane(
                        id=fields[0],
                        workspace=fields[1],
                        name=fields[2],
                        directory=fields[3],
                        command=fields[4],
                        scope=fields[5],
                        guest=len(fields) >= 7 and fields[6] == "1",
                        account=(fields[7] or "default") if len(fields) == 8 else "default",
                    )
                )
        return panes

    def find(self, workspace: str, agent: str) -> Pane | None:
        matches = [
            pane for pane in self.panes() if pane.workspace == workspace and pane.name == agent
        ]
        if len(matches) > 1:
            raise BusError(
                f"Multiple panes are registered as {workspace}/{agent}; refusing to guess"
            )
        return matches[0] if matches else None

    def create(self, workspace: str, directory: Path) -> bool:
        if workspace in self.sessions():
            return False
        self.run("new-session", "-d", "-s", workspace, "-n", "shell", "-c", str(directory))
        return True

    def attach(self, workspace: str) -> None:
        import os

        action = "switch-client" if os.environ.get("TMUX") else "attach-session"
        subprocess.run([*self.prefix, action, "-t", f"={workspace}"], check=True)

    def capture(self, pane: Pane, lines: int = 80) -> str:
        screen = self.run("capture-pane", "-p", "-J", "-t", pane.id, "-S", f"-{lines}")
        tail = "\n".join(screen.splitlines()[-lines:])
        return tail.encode("utf-8")[-65536:].decode("utf-8", errors="ignore")

    def check_input(self, pane: Pane, allow_starting: bool = False) -> tuple[bool, str]:
        """Check the registered target without interpreting the program's output."""
        status = self.run(
            "display-message",
            "-p",
            "-t",
            pane.id,
            "#{session_name}\t#{@agent}\t#{pane_in_mode}\t#{pane_dead}\t#{@tmuxbus_ready}"
            "\t#{@tmuxbus_task_worker}",
        )
        fields = status.split("\t")
        if fields[:4] != [pane.workspace, pane.name, "0", "0"]:
            return False, "pane changed, exited, or is in copy mode"
        if len(fields) > 4 and fields[4] == "0" and not allow_starting:
            return False, "agent is still starting"
        if len(fields) > 5 and fields[5] == "1":
            return False, "task worker collects assignments from SQLite"
        return True, ""

    def _check_notice(self, pane: Pane, allow_starting: bool) -> tuple[bool, str]:
        """Defer unsolicited notices when a dialog may have focus."""
        ready, reason = self.check_input(pane, allow_starting)
        if not ready:
            return False, reason
        screen = self.capture(pane, 20)
        if _SELECTED.search(screen) or _APPROVAL.search(screen) or _PERMISSION.search(screen):
            return False, "pane may be showing an approval or selection dialog"
        return True, ""

    def notice(self, pane: Pane, text: str, allow_starting: bool = False) -> tuple[bool, str]:
        with lock(self.state_dir / "locks", f"pane-{pane.id.lstrip('%')}"):
            ready, reason = self._check_notice(pane, allow_starting)
            if not ready:
                return False, reason
            self.run("send-keys", "-t", pane.id, "-l", "--", text)
            time.sleep(_SUBMIT_DELAY)
            ready, reason = self._check_notice(pane, allow_starting)
            if not ready:
                return False, reason
            self.run("send-keys", "-t", pane.id, "Enter")
            return True, ""

    def send_keys(self, pane: Pane, text: str, keys: list[str]) -> KeyDelivery:
        """Deliver literal text and keys while the same pane remains ready."""
        if not isinstance(text, str) or len(text) > 4096:
            raise BusError("Terminal text must be a string of at most 4096 characters")
        if any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in text):
            raise BusError("Terminal text cannot contain control characters; use named keys")
        if not isinstance(keys, list) or len(keys) > 16:
            raise BusError("Provide at most 16 terminal keys")
        for key in keys:
            if not isinstance(key, str) or not re.fullmatch(TERMINAL_KEY_PATTERN, key):
                raise BusError("Use one character or a supported tmux key per entry")
        if not text and not keys:
            raise BusError("Provide terminal text or at least one key")
        text_sent = False
        keys_sent: list[str] = []
        with lock(self.state_dir / "locks", f"pane-{pane.id.lstrip('%')}"):
            try:
                ready, reason = self.check_input(pane)
                if not ready:
                    return KeyDelivery(detail=reason)
                if text:
                    self.run("send-keys", "-t", pane.id, "-l", "--", _input_argument(text))
                    text_sent = True
                for key in keys:
                    time.sleep(_SUBMIT_DELAY)
                    ready, reason = self.check_input(pane)
                    if not ready:
                        return KeyDelivery(text_sent, tuple(keys_sent), reason)
                    self.run("send-keys", "-t", pane.id, "--", _input_argument(key))
                    keys_sent.append(key)
            except BusError as error:
                return KeyDelivery(text_sent, tuple(keys_sent), str(error))
        return KeyDelivery(text_sent, tuple(keys_sent))

    def metadata(self, pane: Pane, starting: bool = False) -> None:
        for key, value in (
            ("tmuxbus_ready", "0" if starting else "1"),
            ("agent", pane.name),
            ("command", pane.command),
            ("scope", pane.scope),
            ("tmuxbus_guest", "1" if pane.guest else "0"),
            ("tmuxbus_account", pane.account),
        ):
            self.run("set-option", "-p", "-t", pane.id, f"@{key}", value)

    def mark_ready(self, pane: Pane) -> None:
        self.run("set-option", "-p", "-t", pane.id, "@tmuxbus_ready", "1")

    def clear(self, pane: Pane) -> None:
        current = self.run("display-message", "-p", "-t", pane.id, "#{@agent}")
        if current == pane.name:
            for key in (
                "agent",
                "command",
                "scope",
                "tmuxbus_ready",
                "tmuxbus_task_worker",
                "tmuxbus_guest",
                "tmuxbus_account",
            ):
                self.run("set-option", "-pu", "-t", pane.id, f"@{key}")

    def spawn(self, workspace: str, agent: Agent, launch: list[str], gate: str) -> Pane:
        wait = shlex.join([*self.prefix, "wait-for", gate])
        # tmux exports SHELL as the pane's default-shell, which also runs this command.
        command = f'{wait} && {shlex.join(launch)}; exec "$SHELL" -l'
        pane_id = self.run(
            "new-window",
            "-d",
            "-P",
            "-F",
            "#{pane_id}",
            "-t",
            f"={workspace}:",
            "-n",
            agent.name,
            "-c",
            str(agent.directory),
            command,
        )
        pane = Pane(
            pane_id,
            workspace,
            agent.name,
            str(agent.directory),
            shlex.join(agent.command),
            agent.scope,
        )
        try:
            self.metadata(pane, starting=True)
        except BusError:
            self.run("kill-pane", "-t", pane.id)
            raise
        self.run("wait-for", "-S", gate)
        return pane
