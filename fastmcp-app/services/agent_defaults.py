import shlex
import uuid
from dataclasses import replace
from pathlib import Path

from config import Config
from exceptions import BusError
from models.agents import Agent, AgentSelection
from utils.validation import agent_address, clean_text, valid_name


def read_header(directory: Path) -> tuple[dict[str, str], Path | None]:
    for root in (directory, *directory.parents):
        path = root / "AGENTS.md"
        if not path.is_file():
            continue
        lines = path.read_text().splitlines()
        if not lines or lines[0].strip() != "---":
            continue
        header = {}
        for line in lines[1:]:
            if line.strip() == "---":
                break
            key, separator, value = line.partition(":")
            if separator and key in {"name", "role", "scope", "command", "account"}:
                header[key] = value.strip()
        else:
            raise BusError(f"Close the AGENTS.md header with --- in {path}")
        if header.get("name"):
            return header, path
    return {}, None


def directory_agent(
    directory: Path,
    name: str | None = None,
    role: str | None = None,
    scope: str | None = None,
    prompt: Path | None = None,
    command: list[str] | None = None,
    account: str | None = None,
) -> Agent:
    header, header_file = read_header(directory)
    selected_name = name or header.get("name")
    if not selected_name:
        if name is not None or role is not None or scope is not None:
            selected_name = directory.name
        else:
            raise BusError(
                "No agent name found in a nearby AGENTS.md header. "
                "Add this at the top of AGENTS.md:\n"
                f"---\nname: {directory.name}\nrole: maintainer\n"
                "scope: What this agent owns\ncommand: claude\n---\n"
                "Or run: tmuxbus agent -n NAME [-r ROLE] [-s SCOPE] [-- COMMAND ...]. "
                "For a configured team member use: tmuxbus agent --profile NAME"
            )
    selected_role = role or (header.get("role") if name is None else None) or "coder"
    address = agent_address(selected_name, selected_role)
    selected_scope = (
        scope if scope is not None else header.get("scope", f"Works in {directory.name}")
    )
    clean_text(selected_scope, "Scope")
    if len(selected_scope) > 1000:
        raise BusError("Scope must be at most 1000 characters")
    selected_command = tuple(command or shlex.split(header.get("command") or "claude"))
    if not selected_command or any(not part or "\0" in part for part in selected_command):
        raise BusError("Agent command must be a nonempty command with no NUL characters")
    selected_prompt = prompt.expanduser().resolve() if prompt else None
    if selected_prompt is None:
        candidates = [directory / "PROMPT.md"]
        if header_file:
            candidates.append(header_file.parent / "PROMPT.md")
        selected_prompt = next((path for path in candidates if path.is_file()), None)
    if selected_prompt:
        clean_text(str(selected_prompt), "Prompt path")
    selected_account = account if account is not None else header.get("account")
    if selected_account is not None:
        valid_name(selected_account)
    return Agent(
        address,
        selected_command,
        directory,
        selected_prompt,
        selected_scope,
        account=selected_account,
        role=selected_role,
    )


def resolve_agent(
    configuration: Config,
    workspace: str,
    directory: Path,
    profile: str | None = None,
    name: str | None = None,
    role: str | None = None,
    scope: str | None = None,
    prompt: Path | None = None,
    command: list[str] | None = None,
    account: str | None = None,
    guest: bool = False,
    no_prompt: bool = False,
) -> AgentSelection:
    """Resolve identity and launch settings before reserving a pane or starting a client."""
    workspace_profile = configuration.workspaces.get(workspace)
    configured_agents = workspace_profile.agents if workspace_profile else ()
    configured_guests = workspace_profile.guests if workspace_profile else ()
    reserved = {item.name for item in configured_agents} | {item.name for item in configured_guests}
    explicit_profile = profile is not None
    header: dict[str, str] = {}
    header_file = None
    if not explicit_profile:
        header, header_file = read_header(directory)
        if not guest and not header and name is None and role is None and scope is None:
            matching = [
                item
                for item in configured_agents
                if directory.resolve().is_relative_to(item.directory)
            ]
            if matching:
                depth = max(len(item.directory.parts) for item in matching)
                matching = [item for item in matching if len(item.directory.parts) == depth]
                if len(matching) != 1:
                    choices = ", ".join(item.name for item in matching)
                    raise BusError(
                        f"Several workspace agents match this directory: {choices}. "
                        "Use --profile NAME"
                    )
                profile = matching[0].name
    if profile:
        if guest:
            raise BusError("A guest cannot claim a configured team profile")
        if explicit_profile and (
            any(value is not None for value in (name, role, scope, prompt)) or command
        ):
            raise BusError("Use --profile NAME on its own; edit its settings in tmuxbus.toml")
        agent = next((item for item in configured_agents if item.name == profile), None)
        if agent is None:
            raise BusError(f"No agent profile {workspace}/{profile}")
        if not explicit_profile:
            agent = replace(
                agent,
                command=tuple(command) if command else agent.command,
                prompt=prompt.expanduser().resolve() if prompt else agent.prompt,
            )
        if account is not None:
            agent = replace(agent, account=account)
        elif agent.account is None:
            selected_header = header or read_header(directory)[0]
            if selected_header.get("account"):
                agent = replace(agent, account=valid_name(selected_header["account"]))
    else:
        if guest:
            name = name or f"guest-{uuid.uuid4().hex[:8]}"
            role = role or "researcher"
        agent = directory_agent(directory, name, role, scope, prompt, command, account)
        member = next((item for item in configured_agents if item.name == agent.name), None)
        if member:
            if (
                guest
                or name is not None
                or role is not None
                or header_file is None
                or header_file.parent.resolve() != member.directory
                or (member.role and member.role != agent.role)
                or member.context_mode != "persistent"
            ):
                raise BusError(
                    f"{agent.name} is a configured team name; use --profile {agent.name}"
                )
            # Directory launches keep their command. Accounts belong to a specific client.
            if (
                account is None
                and member.account
                and Path(agent.command[0]).name == Path(member.command[0]).name
            ):
                agent = replace(agent, account=member.account)
            # Leave suffix allocation to the workspace lock if the shared address is busy.
            reserved.remove(member.name)
    if no_prompt or (guest and prompt is None):
        agent = replace(agent, prompt=None)
    if not agent.directory.is_dir():
        raise BusError(f"Agent directory does not exist: {agent.directory}")
    if agent.prompt and not agent.prompt.is_file():
        raise BusError(f"Prompt file does not exist: {agent.prompt}")
    return AgentSelection(agent, bool(profile), frozenset(reserved))
