"""Keep an embedding claim leased while inference runs outside SQLite."""

import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from models.memory import IndexJob
from repositories import memory_jobs as jobs_repository
from repositories.memory_jobs import MemoryJobs

logger = logging.getLogger(__name__)


@contextmanager
def keep_claim(jobs: MemoryJobs, job: IndexJob) -> Iterator[threading.Event]:
    """Keep slow inference leased without holding a database connection open."""
    stopped, lost = threading.Event(), threading.Event()

    def heartbeat() -> None:
        while not stopped.wait(jobs_repository.LEASE_SECONDS / 3):
            try:
                if jobs.renew(job):
                    continue
            except sqlite3.Error:
                logger.warning("Embedding claim renewal failed; its result will be discarded")
            lost.set()
            return

    worker = threading.Thread(target=heartbeat, name="memory-lease", daemon=True)
    worker.start()
    try:
        yield lost
    finally:
        stopped.set()
        worker.join(timeout=5)
