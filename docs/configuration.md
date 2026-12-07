# Environment configuration

Copy the tracked `env.template` to your local `.env` in the project directory:

```sh
/bin/cp -n env.template .env
```

Both `manage.sh` and `start-mcp.sh` load that same file through the Python CLI.
Root `settings.py` declares versioned default parameters; `config.py`
handles environment loading, path resolution, and workspace parsing. Settings
do not read environment values at import time, preserving the precedence below.
The file is found from the project location, including when using a symlink or
launching from another working directory. A `.env` in your current directory is
not loaded. `.env` is ignored by Git; `env.template` contains no credentials.

| Variable | Default when unset | Purpose |
| --- | --- | --- |
| `TMUXBUS_HOST` | `127.0.0.1` | HTTP bind address |
| `TMUXBUS_PORT` | `8767` | HTTP port; MCP is served at `/mcp` |
| `TMUXBUS_CONFIG` | `~/.config/tmuxbus/config.toml` | Global personal defaults |
| `TMUXBUS_STATE_DIR` | `~/.local/state/tmuxbus` | SQLite database and local locks |
| `TMUXBUS_PROFILES_DIR` | `~/.local/share/tmuxbus/profiles` | Additional client account directories |
| `TMUXBUS_SOCKET` | Default tmux socket | Custom tmux server socket path |
| `TMUXBUS_API_TOKEN` | Empty | Require this bearer token for MCP requests |
| `TMUXBUS_ALLOWED_ORIGINS` | Empty | Extra browser origins admitted without a token, comma-separated |
| `TMUXBUS_EMBEDDING_MODEL` | Empty | Local Qwen3-Embedding-0.6B GGUF; empty keeps keyword-only memory |
| `TMUXBUS_LLAMA_SERVER` | `llama-server` on PATH | Local llama.cpp executable |
| `LOG_LEVEL` | `INFO` | Application, FastMCP, and Uvicorn log level |
| `LOG_DIR` | Empty | Optional directory for rotating `tmuxbus.jsonl` logs |
| `LOG_UNIT` | `tmuxbus` | Structured log service name |
| `ENVIRONMENT` | `local` | Structured log environment |

When `TMUXBUS_CONFIG` and `TMUXBUS_STATE_DIR` are unset, the respective
`XDG_CONFIG_HOME` and `XDG_STATE_HOME` locations are also supported. The template
sets the conventional home-directory paths explicitly; remove those entries if
you want XDG settings to choose the locations.

## Database location

The database is always named `bus.sqlite3` inside `TMUXBUS_STATE_DIR`. For example:

```dotenv
TMUXBUS_STATE_DIR=~/.local/state/tmuxbus-demo
```

This stores messages in `~/.local/state/tmuxbus-demo/bus.sqlite3`. SQLite creates
sidecar files there when needed, and tmuxbus keeps interprocess locks in the
`locks/` subdirectory. These paths are created when an operation needs state.
Project registry paths, task records, history and research assignments use the
same SQLite database as inbox messages.

## Precedence and paths

1. Explicit CLI flags (`--config`, `--state-dir`, `--socket`, `--host`, `--port`).
2. Variables already exported in the process environment.
3. Values loaded from the project's `.env`.
4. Built-in defaults and XDG locations.

Project discovery is separate: workspace commands look for `tmuxbus.toml` from
the current directory upward. `TMUXBUS_CONFIG` selects global defaults; it does
not disable discovery. An explicit `--config` selects exactly that file and
disables directory-based discovery. `serve`, `init`, and managed child launchers
do not infer a project from the daemon's working directory.

Environment path values accept `~`. Relative environment paths resolve against
the project directory, so `TMUXBUS_STATE_DIR=runtime` always uses the checkout's
`runtime/` directory. Explicit relative CLI paths resolve against the directory
you invoked the command from. Agent and workspace paths inside TOML follow the
separate rules in [workspaces](workspaces.md).

The shell launcher chooses Python before the application loads `.env`. To
override the interpreter, export `TMUXBUS_PYTHON` in your shell; the default is
the project's `.venv/bin/python`, then `python3` on PATH.

Restart the MCP server after editing `.env` or global defaults. Registered
project files are read for each operation, so their edits do not need a daemon
restart; already running agents continue until you restart them deliberately.
Local CLI invocations load settings each time. Changing the HTTP port also requires
updating the URL in connected clients.

## Logging

The server and agent wrappers share a console format on stderr:

```text
[.] 26/11/2026 14:30:00+0100 uvicorn.error: Application startup complete.
```

Symbols are `[-]` debug, `[.]` info, `[*]` warning, `[?]` error, and `[!]` critical.
FastMCP and Uvicorn use the same handlers; the FastMCP startup banner is disabled.
CLI result JSON stays on stdout, and interactive agent output stays in its pane.

Set `LOG_DIR` to enable structured JSON lines with timestamps, service, module,
level, message, environment, hostname, metadata, and exceptions. Files rotate
at 10 MiB with five backups. Relative paths resolve from the tmuxbus checkout,
just like the other environment paths.
