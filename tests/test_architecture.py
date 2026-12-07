"""Protect the layer boundaries used by CLI, tools, and background workers."""

import ast
from pathlib import Path

import pytest

from tests.paths import PROJECT_ROOT

APP = PROJECT_ROOT / "fastmcp-app"
SHARED = {"constants", "contracts", "exceptions", "settings"}
ALLOWED = {
    "models": SHARED | {"models"},
    "utils": SHARED | {"utils", "models"},
    "db": SHARED | {"db"},
    "repositories": SHARED | {"repositories", "db", "models", "utils"},
    "adapters": SHARED | {"adapters", "models", "utils", "config", "locking"},
    "services": SHARED
    | {"services", "repositories", "db", "adapters", "models", "utils", "config", "locking"},
}
FIRST_PARTY = (
    SHARED | set(ALLOWED) | {"cli", "commands", "server", "config", "log", "locking", "tools"}
)


def imports(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


@pytest.mark.parametrize("layer", sorted(ALLOWED))
def test_layers_do_not_import_their_callers(layer: str) -> None:
    offenders = {
        str(path.relative_to(APP)): sorted(reached)
        for path in (APP / layer).rglob("*.py")
        if (reached := (imports(path) & FIRST_PARTY) - ALLOWED[layer])
    }
    assert not offenders, offenders


def test_database_statements_stay_in_repositories_and_db() -> None:
    offenders = []
    for path in APP.rglob("*.py"):
        if path.relative_to(APP).parts[0] in {"repositories", "db"}:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr
                in {
                    "execute",
                    "executemany",
                    "executescript",
                }
            ):
                offenders.append(f"{path.relative_to(APP)}:{node.lineno}")
    assert not offenders, offenders


def test_models_do_not_reach_for_external_systems() -> None:
    io_modules = {"sqlite3", "subprocess", "threading", "socket", "http", "os", "fastmcp"}
    offenders = {
        str(path.relative_to(APP)): sorted(reached)
        for path in (APP / "models").rglob("*.py")
        if (reached := imports(path) & io_modules)
    }
    assert not offenders, offenders
