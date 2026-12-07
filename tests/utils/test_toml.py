import tomllib
from datetime import UTC, datetime

from contracts import JsonObject
from utils.toml import inline


def test_inline_toml_roundtrips_nested_native_options() -> None:
    values: JsonObject = {
        "text": 'quotes " and \\ and \n',
        "boolean": False,
        "integer": 3,
        "fraction": 0.5,
        "items": ["read_messages"],
        "headers": {"X-Gateway": "preserve"},
        "date": datetime(2026, 1, 1, tzinfo=UTC),
    }
    result = tomllib.loads("options = " + inline(values))
    assert result["options"] == values
