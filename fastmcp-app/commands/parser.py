"""Public CLI command groups and their arguments."""

import argparse
import os
from pathlib import Path
from typing import get_args

from adapters.clients import CLIENTS
from adapters.tmux import TerminalKey
from commands.base import CommandParser, command, integer, shared_options, subcommands, workspace
from models.tasks import STAGES, STATUSES
from settings import DEFAULT_HOST, DEFAULT_PORT
from version import __version__


def _arguments(parser: CommandParser, action: str) -> None:
    scoped = {
        "open",
        "start",
        "agents",
        "screen",
        "send-keys",
        "guest",
        "heartbeat",
        "leave",
        "send",
        "inbox",
        "ack",
        "retry",
        "tasks",
        "task",
    }
    explicit = {"screen", "send-keys", "guest", "heartbeat", "leave", "send", "inbox", "ack"}
    if action == "retry":
        parser.add_argument(
            "-w",
            "--workspace",
            default=argparse.SUPPRESS,
            help="Limit retries to one workspace (default: all workspaces)",
        )
    elif action in scoped:
        workspace(parser, required=action in explicit)
    if action == "open":
        parser.add_argument(
            "--directory",
            dest="directory",
            metavar="DIR",
            help="Directory for a workspace without a configured profile",
        )
        parser.add_argument("--detach", action="store_true", help="Create without attaching")
    elif action == "start":
        parser.add_argument("agents", nargs="*", metavar="AGENT", help="Start only these agents")
        parser.add_argument(
            "--dry-run", action="store_true", help="Show the launch plan without starting agents"
        )
    elif action in {"screen", "send-keys", "heartbeat", "leave", "inbox", "ack"}:
        parser.add_argument("agent", metavar="AGENT", help="Agent address within the workspace")
        if action == "screen":
            parser.add_argument(
                "--lines",
                type=integer(1, 500),
                default=80,
                help="Number of pane lines to read (1–500; default: 80)",
            )
        elif action == "send-keys":
            parser.add_argument("--text", default="", help="Literal text to type")
            parser.add_argument(
                "--key",
                dest="keys",
                action="append",
                choices=get_args(TerminalKey),
                metavar="KEY",
                help="Named terminal key, such as Enter or C-c (repeatable)",
            )
        elif action == "inbox":
            parser.add_argument(
                "--after-id",
                dest="after",
                type=integer(0, 2**63 - 1),
                default=0,
                metavar="ID",
                help="Read messages after this ID (default: 0)",
            )
            parser.add_argument(
                "--limit",
                type=integer(1, 200),
                default=50,
                help="Maximum messages to return (1–200; default: 50)",
            )
            parser.add_argument(
                "--include-acknowledged",
                action="store_true",
                help="Include messages already acknowledged",
            )
        elif action == "ack":
            parser.add_argument(
                "ids",
                type=integer(1, 2**63 - 1),
                nargs="+",
                metavar="ID",
                help="Message IDs to acknowledge",
            )
    elif action == "guest":
        parser.add_argument("name", metavar="NAME", help="Guest address to register")
        parser.add_argument("--scope", default="", help="Short description of the guest's work")
    elif action == "send":
        parser.add_argument("sender", metavar="SENDER", help="Sender's routing label")
        parser.add_argument("recipient", metavar="RECIPIENT", help="Recipient's agent address")
        parser.add_argument("text", metavar="TEXT", help="Message body")
        parser.add_argument(
            "--idempotency-key",
            dest="idempotency_key",
            metavar="KEY",
            help="Stable retry key to prevent duplicate messages",
        )
    elif action == "tasks":
        parser.add_argument("--stage", choices=STAGES, help="Filter by task stage")
        parser.add_argument("--status", choices=STATUSES, help="Filter by task status")
        parser.add_argument("--assignee", metavar="AGENT", help="Filter by assigned agent")
        parser.add_argument(
            "--limit",
            type=integer(1, 200),
            default=50,
            help="Maximum tasks to return (1–200; default: 50)",
        )
    elif action == "task":
        parser.add_argument("name", metavar="TASK", help="Task name")


def _agent(parser: CommandParser) -> None:
    parser.add_argument(
        "-p",
        "--profile",
        dest="profile",
        metavar="NAME",
        help="Select a configured team agent from tmuxbus.toml",
    )
    parser.add_argument("-a", "--account", help="Account profile; overrides AGENTS.md account")
    parser.add_argument(
        "-g", "--guest", action="store_true", help="Run outside the configured team"
    )
    parser.add_argument(
        "-w",
        "--workspace",
        default=argparse.SUPPRESS,
        help="Guest workspace outside tmux; otherwise the current session",
    )
    parser.add_argument("-n", "--name", help="Override the agent's name")
    parser.add_argument("-r", "--role", help="Override the agent's role")
    parser.add_argument("-s", "--scope", help="Describe the agent's work")
    prompt = parser.add_mutually_exclusive_group()
    prompt.add_argument(
        "-f",
        "--file",
        dest="prompt",
        metavar="FILE",
        type=Path,
        help="Read startup instructions from this file",
    )
    prompt.add_argument("--no-prompt", action="store_true", help="Disable startup instructions")
    parser.add_argument(
        "--dry-run", action="store_true", help="Show launch settings without starting a client"
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        metavar="CLIENT [ARGS ...]",
        help="Client command and arguments, passed through unchanged",
    )


def parser() -> CommandParser:
    root = CommandParser(
        prog="tmuxbus",
        description="Local agent workspaces, messages, and tasks",
    )
    shared_options(root, root=True)
    root.set_defaults(workspace=None, require_workspace=False)
    root.add_argument("--version", action="version", version=f"tmuxbus {__version__}")
    commands = subcommands(root, "resource")
    command(commands, "init", "Write a minimal global config without overwriting an existing file")
    groups = [
        (
            "workspace",
            "Manage workspaces and configured teams",
            [
                ("list", "workspaces", "List configured and running workspaces"),
                ("open", "open", "Create or attach to a workspace"),
                ("start", "start", "Start configured agents"),
                ("agents", "agents", "List configured agents, running panes, and guests"),
            ],
        ),
        (
            "task",
            "List tasks or read task history",
            [
                ("list", "tasks", "List tasks in the selected workspace"),
                ("show", "task", "Read a task, its history, and latest assignment"),
            ],
        ),
        (
            "message",
            "Send, read, and acknowledge durable inbox messages",
            [
                ("send", "send", "Save a message and notify its recipient"),
                ("inbox", "inbox", "Read messages without acknowledging them"),
                ("ack", "ack", "Acknowledge messages in one inbox"),
                ("retry", "retry", "Retry pending pane notifications"),
            ],
        ),
        (
            "guest",
            "Manage non-pane guest presence",
            [
                ("register", "guest", "Register a guest address and presence lease"),
                ("heartbeat", "heartbeat", "Renew a non-pane guest's presence lease"),
                ("leave", "leave", "End a guest's presence and remove an unused address"),
            ],
        ),
        (
            "pane",
            "Inspect agent panes and send guarded terminal input",
            [
                ("screen", "screen", "Read an agent's pane"),
                ("send-keys", "send-keys", "Send guarded input to a registered agent pane"),
            ],
        ),
    ]
    for name, description, operations in groups:
        group = command(commands, name, description)
        workspace(group)
        children = subcommands(group)
        for name_, action, help_ in operations:
            leaf = command(children, name_, help_, action=action)
            _arguments(leaf, action)
    _agent(command(commands, "agent", "Run an agent in this pane using project defaults"))
    profiles = command(commands, "profile", "Manage client account configurations")
    profile_commands = subcommands(profiles, "profile_action")
    for name, help_ in (
        ("list", "List native defaults and registered account profiles"),
        ("create", "Create a private account profile and seed its MCP connection"),
        ("add", "Register an existing account directory without changing its files"),
        ("remove", "Unregister an account profile; its directory and files are kept"),
        ("login", "Run the client's native login for one account"),
    ):
        leaf = command(profile_commands, name, help_, action="profile")
        leaf.add_argument(
            "client",
            choices=CLIENTS,
            nargs="?" if name == "list" else None,
            metavar="CLIENT",
            help=f"Client: {', '.join(CLIENTS)}",
        )
        if name != "list":
            leaf.add_argument("name", metavar="ACCOUNT", help="Client account profile name")
        if name == "add":
            leaf.add_argument(
                "--path",
                type=Path,
                required=True,
                metavar="DIR",
                help="Existing client account directory",
            )
        if name == "create":
            leaf.add_argument(
                "--path",
                type=Path,
                metavar="DIR",
                help="New account directory (default: TMUXBUS_PROFILES_DIR/CLIENT/ACCOUNT)",
            )
    mcp = command(commands, "mcp", "Configure user-level MCP connections")
    setup = command(
        subcommands(mcp, "mcp_action"),
        "setup",
        "Set tmuxbus MCP for native defaults and registered accounts",
        action="mcp",
    )
    setup.add_argument(
        "client",
        choices=CLIENTS,
        nargs="?",
        metavar="CLIENT",
        help=f"Limit setup to a client: {', '.join(CLIENTS)}",
    )
    setup.add_argument("-a", "--account", help="Configure one account (requires CLIENT)")
    setup.add_argument("--url", help="MCP endpoint (default: configured host and port)")
    setup.add_argument(
        "--dry-run", action="store_true", help="Show targets without changing client configurations"
    )
    serve = command(commands, "serve", "Run the shared HTTP MCP server")
    serve.add_argument(
        "--host",
        default=os.environ.get("TMUXBUS_HOST") or DEFAULT_HOST,
        help=f"Bind address (default: TMUXBUS_HOST or {DEFAULT_HOST})",
    )
    serve.add_argument(
        "--port",
        type=integer(1, 65535),
        default=os.environ.get("TMUXBUS_PORT") or DEFAULT_PORT,
        help=f"TCP port (default: TMUXBUS_PORT or {DEFAULT_PORT})",
    )
    running = command(commands, "run-agent", "Internal managed agent launcher", hidden=True)
    running.add_argument("workspace")
    running.add_argument("agent")
    return root
