"""One collector run per database at a time.

A scheduled run and a manual run writing the same SQLite file at the same moment
can make one of them fail part-way through a feed (SQLite will not upgrade a
stale read to a write). `run_lock(db)` holds an exclusive lock on `<db>.lock`
for the whole run, taken before the database is even opened; the operating
system releases it automatically if the process dies.
"""
from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class CollectorBusy(Exception):
    """Another collector run (or the test suite) already holds this database's lock."""


def lock_path(db: str | Path) -> Path:
    return Path(f"{db}.lock")


@contextmanager
def run_lock(db: str | Path, *, wait_s: float = 0, poll_s: float = 0.2) -> Iterator[None]:
    """Hold the database's run lock; wait up to `wait_s` seconds, then raise CollectorBusy."""
    path = lock_path(db)
    if str(db) == ":memory:" or not path.parent.is_dir():
        yield                                   # nothing shared to protect
        return
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise CollectorBusy(f"{db} is in use by another collector run or the test suite") from None
                time.sleep(poll_s)
        yield
    finally:
        os.close(fd)                            # closing the descriptor releases the lock
