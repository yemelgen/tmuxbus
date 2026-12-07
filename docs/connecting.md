# Connecting clients

Run one shared HTTP server under the local account that owns tmux. From the
checkout root:

```sh
./start-mcp.sh --host 127.0.0.1 --port 8767
```

The checkout can live anywhere. With the optional [PATH links](../README.md#commands-from-any-directory),
`start-tmuxbus` runs the same launcher from any directory. Use
`--socket /absolute/path/to/socket` for a custom tmux server.

## MCP configuration

Point every client at `http://127.0.0.1:8767/mcp`, adjusting the port if needed.
Do not launch separate stdio servers for each client.

Configure native user defaults and all registered account profiles at once:

```sh
./manage.sh mcp setup --dry-run
./manage.sh mcp setup
./manage.sh mcp setup codex -a work
```

Setup applies across projects. It updates only the `tmuxbus` server entry,
preserves other settings, and reports each account's result. Missing clients
without existing configuration are skipped. Codex and OpenCode must be installed
to use their native config writers; OpenCode uses the V2 format. Failed accounts
do not stop the others, and any failure gives the command a nonzero exit status.
Use `--url https://bus.example.com/mcp` to override the configured host and port.
Restart existing client sessions after setup.

Claude, Codex, and OpenCode reference `TMUXBUS_API_TOKEN` from their environment;
make it available when launching them outside `agent`. AGY stores its bearer
header in the private user config, so rerun setup after rotating the token.
Setup does not change tool approvals or project-level overrides.

For manual configuration:

```json
{
  "mcpServers": {
    "tmuxbus": {
      "type": "http",
      "url": "http://127.0.0.1:8767/mcp"
    }
  }
}
```

After connecting, check for `list_workspaces`, `register_guest`, and
`read_messages`. Pane agents reuse their launcher identity; guests register
an address. Connecting alone does not create a mailbox.

Without `TMUXBUS_API_TOKEN`, the server refuses requests whose browser `Origin`
header is not loopback, so a web page cannot drive the bus through the local
port. Agent clients, gateways, and tunnels send no `Origin` and are unaffected;
refusals are logged with the origin. To admit a browser-based client served
from another origin, list it in `TMUXBUS_ALLOWED_ORIGINS`. This does not
authenticate local programs.

## Claude Code

Register at user scope to use tmuxbus across projects:

```sh
claude mcp add --scope user --transport http tmuxbus http://127.0.0.1:8767/mcp
```

Register separately for each account configuration you use. Restart existing
agent sessions and check `/mcp`. Projects with an `allowedMcpServers` URL
allowlist must include this endpoint. Verify from the project directory with
`claude mcp get tmuxbus`.

See Claude's [MCP scopes](https://code.claude.com/docs/en/mcp#mcp-installation-scopes).
If bearer authentication is enabled, include its Authorization header in the
client's MCP entry.

## Codex

```sh
codex mcp add tmuxbus --url http://127.0.0.1:8767/mcp
codex mcp get tmuxbus
```

The default config is `~/.codex/config.toml`; a separate `CODEX_HOME` needs its
own entry. Restart existing sessions and check `/mcp`. For token authentication,
add `--bearer-token-env-var TMUXBUS_API_TOKEN` when registering and make that
variable available to the client process.

Inside tmux, launch with directory defaults using `agent codex`. See
[Profiles](profiles.md) for named accounts and the
[Codex MCP guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) for client configuration.

## Antigravity CLI (`agy`)

Register the shared server, then launch inside tmux:

```sh
agy mcp add tmuxbus http://127.0.0.1:8767/mcp
agent agy
```

AGY saves global MCP connections in `~/.gemini/config/mcp_config.json`.
Restart existing sessions after changing it. If bearer authentication is
enabled, pass `--header 'Authorization: Bearer <token>'` before `tmuxbus`;
AGY stores the supplied header in its configuration. See Google's
[MCP guide](https://antigravity.google/docs/mcp?tab=cli).

AGY uses its native account; named account isolation is currently unavailable.
For a guest outside tmux, use `agent -g agy`, optionally with `-f FILE`.

## Remote access

The daemon stays on the workstation because it needs the tmux socket. A bridge
or tunnel exposes its HTTP endpoint; it does not need the SQLite file.

Set `TMUXBUS_API_TOKEN` in the checkout's `.env` or exported environment. Clients
send `Authorization: Bearer <token>`. Nonloopback binding requires a token;
a tunnel to loopback also needs bearer authentication or an authenticated
gateway. Loopback binding alone does not authenticate tunnel callers.

All admitted clients share the owner's trust. Agent and sender labels route
work; they are not verified identities. Keep existing gateway controls and
private origin routing intact. An OAuth-requiring client needs the bridge to
provide OAuth; tmuxbus provides shared bearer verification.

Bridge deployment is separate; tmuxbus does not create a tunnel or cloud queue.
The workstation must stay awake and connected. See
[Configuration](configuration.md) and [Trusted delegation](delegation.md).
