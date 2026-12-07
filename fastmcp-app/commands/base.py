"""Shared CLI options, command help, and argument validation."""

import argparse
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any


class HelpFormatter(argparse.HelpFormatter):
    def _format_action(self, action: argparse.Action) -> str:
        if isinstance(action, argparse._SubParsersAction):
            return "".join(
                self._format_action(child)
                for child in action._get_subactions()
                if child.help != argparse.SUPPRESS
            )
        return super()._format_action(action)


class CommandParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("formatter_class", HelpFormatter)
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def parse_args(self, args: Sequence[str] | None = None, namespace: Any = None) -> Any:
        result = super().parse_args(args, namespace)
        parser: argparse.ArgumentParser = self
        while subparsers := next(
            (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None
        ):
            if (chosen := getattr(result, subparsers.dest)) is None:
                parser.print_help()
                parser.exit()
            parser = subparsers.choices[chosen]
        if getattr(result, "require_workspace", False) and not result.workspace:
            self.error("the following arguments are required: -w/--workspace")
        return result


def shared_options(parser: argparse.ArgumentParser, *, root: bool = False) -> None:
    default = None if root else argparse.SUPPRESS
    parser.add_argument(
        "--config",
        type=Path,
        default=default,
        metavar="FILE",
        help="Use a workspace or global configuration file",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=default,
        metavar="DIR",
        help="Use this directory for SQLite state and locks",
    )
    parser.add_argument(
        "--socket",
        default=default,
        metavar="PATH",
        help="Use an explicit tmux socket path (tmux -S)",
    )


def subcommands(
    parser: argparse.ArgumentParser, dest: str = "operation"
) -> "argparse._SubParsersAction[argparse.ArgumentParser]":
    return parser.add_subparsers(dest=dest, title="commands", metavar="COMMAND")


def command(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
    name: str,
    description: str,
    *,
    action: str | None = None,
    hidden: bool = False,
) -> CommandParser:
    parser = commands.add_parser(
        name, help=argparse.SUPPRESS if hidden else description, description=description
    )
    assert isinstance(parser, CommandParser)
    shared_options(parser)
    parser.set_defaults(action=action or name)
    return parser


def workspace(parser: argparse.ArgumentParser, *, required: bool = False) -> None:
    parser.add_argument(
        "-w",
        "--workspace",
        default=argparse.SUPPRESS,
        metavar="WORKSPACE",
        help="Select a workspace"
        if required
        else "Select a workspace (default: project discovery, then local)",
    )
    parser.set_defaults(require_workspace=required)


def integer(minimum: int, maximum: int) -> Callable[[str], int]:
    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from error
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(f"must be {minimum}–{maximum}")
        return number

    return parse
