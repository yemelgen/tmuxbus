# Connecting clients

Run one HTTP server on the machine that owns the tmux socket. From the
checkout, start it with `./start-mcp.sh`. The default endpoint is
`http://127.0.0.1:8767/mcp`. Use `--socket /path/to/socket` for a custom
tmux server.

## MCP configuration

In a second terminal, preview the changes, then apply them.

```sh
./manage.sh mcp setup --dry-run
./manage.sh mcp setup
```

Setup updates the `tmuxbus` entry in user settings for native defaults and
[registered accounts](profiles.md#storage-and-login). Project settings and
tool approvals stay unchanged. To target one account, run
`./manage.sh mcp setup codex -a work`. Use `--url https://bus.example.com/mcp`
to override the endpoint.

Restart the client and call `list_workspaces`. If it succeeds, follow
[agent registration](mcp-tools.md#identify-your-agent) before using an inbox.

| Setup result | What to check |
| --- | --- |
| `planned` | Preview only. Review the target path. |
| `configured` or `unchanged` | Restart the client if it was already open. |
| `skipped` | A default client is absent with no config, or another account shares the file. |
| `error` | Check the account path and client installation. Other accounts still run. Any error sets a nonzero exit code. |

For a client that accepts an `mcpServers` JSON map, a local connection looks like this.

```json
{
  "mcpServers": {
    "tmuxbus": {"type": "http", "url": "http://127.0.0.1:8767/mcp"}
  }
}
```

## Claude Code

For manual setup, register at user scope for each account. Check any project
`allowedMcpServers` list if the connection is missing.

```sh
claude mcp add --scope user --transport http tmuxbus http://127.0.0.1:8767/mcp
claude mcp get tmuxbus
```

See [Claude MCP scopes](https://code.claude.com/docs/en/mcp#mcp-installation-scopes).

## Codex

Each `CODEX_HOME` has its own `config.toml`. The native default is
`~/.codex/config.toml`. For manual setup with authentication, add
`--bearer-token-env-var TMUXBUS_API_TOKEN` to the first command.

```sh
codex mcp add tmuxbus --url http://127.0.0.1:8767/mcp
codex mcp get tmuxbus
```

See [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

## OpenCode

`./manage.sh mcp setup opencode` uses the V2 format and prefers an existing
`opencode.jsonc`. Both OpenCode and Codex require their CLI for setup.

## Antigravity CLI (`agy`)

AGY supports the native account only. This command adds a local connection
to its [MCP configuration](https://antigravity.google/docs/mcp?tab=cli)
in `~/.gemini/config/mcp_config.json`.

```sh
agy mcp add tmuxbus http://127.0.0.1:8767/mcp
```

## Remote access

Keep the database and tmux socket on the host. Expose only the HTTP endpoint
through an authenticated gateway or tunnel. The host must stay awake.
Clients that require OAuth need a gateway that provides it.

- Set `TMUXBUS_API_TOKEN` in the checkout's private `.env` or export it.
  Restart the server and rerun setup. Clients send `Authorization: Bearer <token>`.
- Claude, Codex and OpenCode reference the variable. Export it when launching
  outside `agent`. AGY stores the literal header in its mode-0600 config.
  Rerun setup after rotating the token.
- Binding beyond loopback requires a token. A tunnel to loopback also needs
  authentication. Without a token, tmuxbus checks browser `Origin` headers
  against loopback and `TMUXBUS_ALLOWED_ORIGINS`. Requests without an
  `Origin` pass this check.

All admitted clients share one owner's access to workspaces, mail and terminal
input. See the [trust model](architecture.md#trust-model).
