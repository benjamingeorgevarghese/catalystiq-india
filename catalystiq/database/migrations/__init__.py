"""Ordered registry of schema migrations.

Rules:
  * Migrations are forward-only and numbered; a released migration is never
    edited (its checksum is recorded in schema_migrations).
  * Each `up(conn)` runs inside the runner's single transaction, so a failure
    anywhere rolls the whole upgrade back. Do not call executescript/commit.
  * Rollback of a *committed* migration = restore the pre-migration backup the
    runner wrote (verified, read-only, SHA-256 recorded).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import m0001_baseline, m0002_core_v2, m0003_identity


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Callable
    verify: Callable | None
    source_file: Path


MIGRATIONS: list[Migration] = [
    Migration(1, "baseline", m0001_baseline.up, m0001_baseline.verify, Path(m0001_baseline.__file__)),
    Migration(2, "core_v2", m0002_core_v2.up, m0002_core_v2.verify, Path(m0002_core_v2.__file__)),
    Migration(3, "identity", m0003_identity.up, m0003_identity.verify, Path(m0003_identity.__file__)),
]
LATEST_VERSION = MIGRATIONS[-1].version
