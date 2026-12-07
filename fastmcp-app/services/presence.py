import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from constants import GUEST_HEARTBEAT_SECONDS
from exceptions import BusError

logger = logging.getLogger(__name__)


@contextmanager
def guest_presence(heartbeat: Callable[[], object], leave: Callable[[], object]) -> Iterator[None]:
    """Refresh a launched guest's lease until its child exits."""
    stopped = threading.Event()

    def refresh() -> None:
        while not stopped.wait(GUEST_HEARTBEAT_SECONDS):
            try:
                heartbeat()
            except (BusError, OSError, sqlite3.Error):
                logger.exception("Guest heartbeat failed; presence will expire without a refresh")

    worker = threading.Thread(target=refresh, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join()
        try:
            leave()
        except (BusError, OSError, sqlite3.Error):
            logger.exception("Guest departure could not be recorded; its lease will expire")
