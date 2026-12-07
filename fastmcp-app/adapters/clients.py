"""Native client launch and account definitions."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Client:
    login: tuple[str, ...]
    selectors: tuple[str, ...] = ()
    credentials: tuple[str, ...] = ()
    account_variable: str | None = None
    prompt_flags: tuple[str, ...] = ()
    launch_flags: tuple[str, ...] = ()
    supports_named_accounts: bool = True


CLIENTS = {
    "claude": Client(
        login=("claude", "auth", "login"),
        selectors=("CLAUDE_CONFIG_DIR",),
        credentials=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
        account_variable="CLAUDE_CONFIG_DIR",
    ),
    "codex": Client(
        login=("codex", "login"),
        selectors=("CODEX_HOME",),
        credentials=("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"),
        account_variable="CODEX_HOME",
        launch_flags=("--no-daemon",),
    ),
    "opencode": Client(
        login=("opencode", "auth", "login"),
        selectors=("OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "OPENCODE_DB"),
        credentials=("ANTHROPIC_API_KEY", "OPENAI_API_KEY"),
        prompt_flags=("--prompt",),
    ),
    # The terminal CLI shares the OS keyring and has no verified account-directory selector.
    "agy": Client(
        login=("agy", "acp", "--login"),
        prompt_flags=("--prompt-interactive",),
        supports_named_accounts=False,
    ),
}
