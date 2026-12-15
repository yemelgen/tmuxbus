import json
import os
import sys

from commands.parser import parser
from config import default_config_path, discover_workspace, load_config, load_environment
from exceptions import BusError


def main(argv: list[str] | None = None) -> int:
    try:
        load_environment()
        args = parser().parse_args(argv)
        result: object
        if args.action == "init":
            path = (args.config or default_config_path()).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x") as handle:
                handle.write('[workspaces.local]\ndirectory = "~"\n')
            print(json.dumps({"path": str(path.resolve()), "created": True}, indent=2))
            return 0
        config = load_config(args.config, args.state_dir, args.socket)
        if args.action in {"mcp", "profile"}:
            from repositories.bus import Store
            from services.profiles import Profiles

            profiles = Profiles(Store(config.state_dir / "bus.sqlite3"))
            if args.action == "mcp":
                from services.mcp import setup

                result = setup(profiles, args.client, args.account, args.url, dry_run=args.dry_run)
                print(json.dumps(result, indent=2))
                return 1 if result["errors"] else 0
            if args.profile_action == "login":
                return profiles.login(args.client, args.name)
            if args.profile_action == "list":
                result = profiles.list(args.client)
            elif args.profile_action == "create":
                result = profiles.create(args.client, args.name, args.path)
            elif args.profile_action == "add":
                result = profiles.add(args.client, args.name, args.path)
            elif args.profile_action == "remove":
                result = profiles.remove(args.client, args.name)
            else:
                raise BusError(f"Unsupported profile command: {args.profile_action}")
            print(json.dumps(result, indent=2))
            return 0
        if args.action == "run-agent":
            from log import configure_logging
            from services.agents import run_agent

            configure_logging()
            return run_agent(config, args.workspace, args.agent)
        from services.bus import Bus

        bus = Bus(config)
        inferred_workspace = config.default_workspace
        if args.action not in {"serve", "run-agent"}:
            manifest = (
                config.path
                if config.default_workspace
                else (discover_workspace() if args.config is None else None)
            )
            if manifest:
                inferred_workspace = bus.register_workspace(manifest)["workspace"]
        if args.action in {"open", "start", "agents", "tasks", "task"}:
            args.workspace = args.workspace or inferred_workspace or "local"
        if args.action == "agent":
            from log import configure_logging
            from services.agents import run_current_agent

            configure_logging()
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            result = run_current_agent(
                bus,
                args.profile,
                args.name,
                args.role,
                args.scope,
                args.prompt,
                command,
                args.dry_run,
                account=args.account,
                guest=args.guest,
                workspace=(args.workspace or inferred_workspace)
                if not os.environ.get("TMUX_PANE")
                else args.workspace,
                no_prompt=args.no_prompt,
            )
            if isinstance(result, int):
                return result
            print(json.dumps(result, indent=2))
            return 0
        if args.action == "serve":
            from log import configure_logging
            from server import create_server, http_middleware

            level = configure_logging()
            token = os.environ.get("TMUXBUS_API_TOKEN")
            if args.host not in {"127.0.0.1", "::1", "localhost"} and not token:
                raise BusError("Set TMUXBUS_API_TOKEN before binding outside loopback")
            if not 1 <= args.port <= 65535:
                raise BusError("Port must be 1–65535")
            create_server(bus, token).run(
                transport="http",
                host=args.host,
                port=args.port,
                path="/mcp",
                show_banner=False,
                uvicorn_config={"log_config": None, "log_level": level.lower()},
                middleware=http_middleware(token, os.environ.get("TMUXBUS_ALLOWED_ORIGINS", "")),
            )
            return 0
        if args.action == "workspaces":
            result = bus.list_workspaces()
        elif args.action == "open":
            result = bus.open_workspace(args.workspace, args.directory)
            if not args.detach:
                bus.tmux.attach(args.workspace)
                return 0
        elif args.action == "start":
            result = bus.start_agents(args.workspace, args.agents or None, args.dry_run)
        elif args.action == "agents":
            result = bus.list_agents(args.workspace)
        elif args.action == "screen":
            result = bus.read_agent_screen(args.workspace, args.agent, args.lines)
        elif args.action == "send-keys":
            result = bus.send_keys(args.workspace, args.agent, args.text, args.keys)
        elif args.action == "guest":
            result = bus.register_guest(args.workspace, args.name, args.scope)
        elif args.action == "heartbeat":
            result = bus.heartbeat_guest(args.workspace, args.agent)
        elif args.action == "leave":
            result = bus.leave_guest(args.workspace, args.agent)
        elif args.action == "send":
            result = bus.send_message(
                args.workspace,
                args.sender,
                args.recipient,
                args.text,
                args.idempotency_key,
            )
        elif args.action == "inbox":
            result = bus.read_messages(
                args.workspace,
                args.agent,
                args.limit,
                args.after,
                args.include_acknowledged,
            )
        elif args.action == "ack":
            result = bus.acknowledge_messages(args.workspace, args.agent, args.ids)
        elif args.action == "tasks":
            result = bus.list_tasks(
                args.workspace, args.stage, args.status, args.assignee, args.limit
            )
        elif args.action == "task":
            result = bus.get_task(args.workspace, args.name)
        elif args.action == "retry":
            result = bus.retry_notifications(args.workspace)
        else:
            raise BusError(f"Unsupported command: {args.action}")
        print(json.dumps(result, indent=2))
        return 0
    except (BusError, OSError, ValueError) as error:
        print(f"tmuxbus: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
