# Environment configuration

Copy [env.template](../env.template) to `.env` in the tmuxbus checkout.
Keep `.env` private. All three launchers use that file, even through symlinks
or when called from another project.

## Precedence and paths

CLI flags override exported variables, which override `.env`, then defaults.

| Path source | Relative to |
| --- | --- |
| Environment variable or `.env` | tmuxbus checkout |
| CLI argument | Current directory |
| Workspace `directory` | Directory containing `tmuxbus.toml` |
| Agent `directory` | Workspace root |
| Agent `prompt` | Agent directory |

Paths accept `~`. `TMUXBUS_CONFIG` sets personal defaults. An explicit
`--config FILE` also disables [project discovery](workspaces.md#registration).
The server, `init` and managed child launches skip discovery.

The shell chooses Python before loading `.env`. Export `TMUXBUS_PYTHON`
to override `.venv/bin/python`. The fallback is `python3` on `PATH`.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `TMUXBUS_HOST` | `127.0.0.1` | HTTP bind address |
| `TMUXBUS_PORT` | `8767` | HTTP port for `/mcp` |
| `TMUXBUS_CONFIG` | `~/.config/tmuxbus/config.toml` | Personal defaults |
| `TMUXBUS_STATE_DIR` | `~/.local/state/tmuxbus` | Database and locks |
| `TMUXBUS_PROFILES_DIR` | `~/.local/share/tmuxbus/profiles` | Additional client accounts |
| `TMUXBUS_SOCKET` | tmux default | Custom tmux socket |
| `TMUXBUS_API_TOKEN` | Unset | Require a bearer token for [MCP access](connecting.md#remote-access) |
| `TMUXBUS_ALLOWED_ORIGINS` | Unset | Additional browser origins when tokenless, comma-separated |
| `TMUXBUS_EMBEDDING_MODEL` | Unset | Local GGUF file for [semantic search](memory.md#enable-local-semantic-search) |
| `TMUXBUS_LLAMA_SERVER` | `llama-server` | Executable name or path |
| `LOG_LEVEL` | `INFO` | Console and file log level |
| `LOG_DIR` | Unset | Enable rotating JSON logs |
| `LOG_UNIT` | `tmuxbus` | Service name in logs |
| `ENVIRONMENT` | `local` | Environment name in logs |

The template sets explicit config, state and profile paths. Remove those
entries to use `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_DATA_HOME` respectively.

## Database location

`TMUXBUS_STATE_DIR` contains `bus.sqlite3`, SQLite sidecar files and `locks/`.
The CLI and server must use the same state directory to see the same inboxes,
projects, accounts, tasks and memories.

## When changes take effect

- The CLI reads settings on each invocation.
- Restart the server after changing `.env` or global defaults. If the endpoint
  changes, update [client connections](connecting.md#mcp-configuration).
- Registered project files are read on each operation. Restart affected agents
  to apply new launch settings.

## Logging

Noninteractive CLI commands print JSON to stdout. Logs go to stderr.
`[-]` means debug, `[.]` info, `[*]` warning, `[?]` error and `[!]` critical.

Set `LOG_DIR` to write `tmuxbus.jsonl` with UTC timestamps, host, service,
environment, module, level, message, metadata and exceptions. Logs rotate
at 10 MiB with five backups.
