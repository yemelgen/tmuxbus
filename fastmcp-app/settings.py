"""Application defaults; environment values are resolved after loading .env."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8767

XDG_CONFIG_FALLBACK = ".config"
XDG_STATE_FALLBACK = ".local/state"
XDG_DATA_FALLBACK = ".local/share"
CONFIG_PATH = "tmuxbus/config.toml"
STATE_DIRECTORY = "tmuxbus"
PROFILES_DIRECTORY = "tmuxbus/profiles"

DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOG_UNIT = "tmuxbus"
DEFAULT_ENVIRONMENT = "local"
