"""Pinned SQLite vector-extension loading."""

import importlib
import sqlite3

from exceptions import BusError

SQLITE_VEC_VERSION = "0.1.9"


def load_vectors(db: sqlite3.Connection) -> None:
    """Load only the pinned package and immediately disable extension loading."""
    try:
        module = importlib.import_module("sqlite_vec")
        if module.__version__ != SQLITE_VEC_VERSION:
            raise BusError("Install the pinned sqlite-vec version from the memory extra")
        db.enable_load_extension(True)
        try:
            module.load(db)
        finally:
            db.enable_load_extension(False)
    except (ImportError, AttributeError, sqlite3.Error) as error:
        raise BusError("sqlite-vec is unavailable; install the memory extra") from error
