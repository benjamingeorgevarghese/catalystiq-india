"""Where documents live: the bytes on disk, and their records in the IPO database.

Files are stored unchanged, named by their SHA-256, in a folder beside the IPO database
(data/ipo_files/ for the real one, which git ignores). A name taken from inside a zip is
never used as a path. Each file is written to a temporary name, synced, made read-only,
then renamed into place, and read back to confirm its hash.

SQL lives in DocsRepository. Inserts that may meet an existing row use
`ON CONFLICT ... DO NOTHING`, as in the watcher's store.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from catalystiq.ipo import config
from catalystiq.ipo.watcher.store import utc_iso

from .pdftext import READER, Reading, reader_version


class StorageError(Exception):
    """A file could not be stored, or a stored file no longer matches its name."""


def files_dir_for(db_path: str | Path) -> Path:
    """The document folder that belongs to an IPO database: always beside it."""
    return Path(db_path).resolve().parent / config.FILES_DIRNAME


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sniff_kind(data: bytes) -> str | None:
    """'pdf' or 'zip' from the bytes themselves (never from a name or a header); else None."""
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    return None


class FileStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def path_for(self, sha256: str, kind: str) -> Path:
        return self.root / f"{sha256}.{kind}"

    def put(self, data: bytes, kind: str) -> str:
        """Store `data` (if not already stored) and return its SHA-256."""
        sha = sha256_of(data)
        path = self.path_for(sha, kind)
        if path.exists():
            if self._sha_of_file(path) != sha:
                raise StorageError(f"{path} exists but no longer matches its name; it was left untouched")
            return sha
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / f".{sha}.{os.getpid()}.tmp"
            with open(tmp, "xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o444)
            os.replace(tmp, path)
        except OSError as exc:
            raise StorageError(f"could not write {path.name}: {exc}") from exc
        if self._sha_of_file(path) != sha:
            raise StorageError(f"{path} did not read back as written")
        return sha

    def read(self, sha256: str, kind: str) -> bytes:
        path = self.path_for(sha256, kind)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise StorageError(f"stored file {path.name} cannot be read: {exc}") from exc
        if sha256_of(data) != sha256:
            raise StorageError(f"stored file {path.name} no longer matches its name")
        return data

    @staticmethod
    def _sha_of_file(path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()


@dataclass(frozen=True)
class Member:
    index: int
    name: str
    size_bytes: int
    outcome: str                 # stored | not_pdf | folder | encrypted
    sha256: str | None = None    # for stored PDFs


class DocsRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    # ------------------------------------------------------------------ the registry (read-only)
    def document(self, document_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT d.*, s.display_name FROM ipo_documents d JOIN ipo_issuers s ON s.id = d.issuer_id
               WHERE d.id = ?""", (document_id,)).fetchone()

    def documents_for_issue(self, issue_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT d.*, s.display_name FROM ipo_documents d JOIN ipo_issuers s ON s.id = d.issuer_id
               WHERE d.issue_id = ? ORDER BY d.id""", (issue_id,)).fetchall()

    def issue_exists(self, issue_id: int) -> bool:
        return self.conn.execute("SELECT 1 FROM ipo_issues WHERE id=?", (issue_id,)).fetchone() is not None

    # ------------------------------------------------------------------ downloads
    def close_abandoned_downloads(self, now: datetime) -> int:
        """Finish download rows left 'running' by a command that died. Call only under the docs lock."""
        cur = self.conn.execute(
            "UPDATE ipo_downloads SET status='error', error_kind='abandoned', "
            "error='the command ended before this download finished', finished_at=? WHERE status='running'",
            (utc_iso(now),))
        return cur.rowcount

    def begin_download(self, document_id: int, url: str, now: datetime) -> int:
        return self.conn.execute(
            "INSERT INTO ipo_downloads (document_id, url, started_at, status) VALUES (?,?,?,'running')",
            (document_id, url, utc_iso(now))).lastrowid

    def finish_download(self, download_id: int, now: datetime, *, file_id: int | None = None,
                        http_status: int | None = None, size: int | None = None, duration_ms: int | None = None,
                        error_kind: str | None = None, error: str | None = None) -> None:
        cur = self.conn.execute(
            """UPDATE ipo_downloads SET finished_at=?, status=?, http_status=?, bytes=?, duration_ms=?, file_id=?,
                 error_kind=?, error=? WHERE id=? AND status='running'""",
            (utc_iso(now), "error" if error_kind else "ok", http_status, size, duration_ms, file_id,
             error_kind, error, download_id))
        if cur.rowcount != 1:
            raise RuntimeError(f"download {download_id} was not running")

    def recent_downloads(self, limit: int = 50) -> list[sqlite3.Row]:
        """Finished downloads, newest first."""
        return self.conn.execute("SELECT * FROM ipo_downloads WHERE status <> 'running' ORDER BY id DESC LIMIT ?",
                                 (limit,)).fetchall()

    def stored_file_for_document(self, document_id: int) -> sqlite3.Row | None:
        """The file from this document's latest successful download, if any."""
        return self.conn.execute(
            """SELECT f.* FROM ipo_downloads d JOIN ipo_files f ON f.id = d.file_id
               WHERE d.document_id = ? AND d.status = 'ok' ORDER BY d.id DESC LIMIT 1""",
            (document_id,)).fetchone()

    # ------------------------------------------------------------------ files and zip members
    def add_file(self, sha256: str, size: int, kind: str, now: datetime) -> int:
        self.conn.execute(
            "INSERT INTO ipo_files (sha256, size_bytes, kind, first_stored_at) VALUES (?,?,?,?) "
            "ON CONFLICT (sha256) DO NOTHING", (sha256, size, kind, utc_iso(now)))
        return self.conn.execute("SELECT id FROM ipo_files WHERE sha256=?", (sha256,)).fetchone()[0]

    def add_zip_member(self, zip_file_id: int, m: Member, file_id: int | None, now: datetime) -> None:
        self.conn.execute(
            """INSERT INTO ipo_zip_members (zip_file_id, member_index, member_name, size_bytes, outcome, file_id,
                 recorded_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT (zip_file_id, member_index) DO NOTHING""",
            (zip_file_id, m.index, m.name, m.size_bytes, m.outcome, file_id, utc_iso(now)))

    def zip_members(self, zip_file_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM ipo_zip_members WHERE zip_file_id=? ORDER BY member_index",
                                 (zip_file_id,)).fetchall()

    def file(self, file_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM ipo_files WHERE id=?", (file_id,)).fetchone()

    # ------------------------------------------------------------------ readings and pages
    def unread_pdfs(self) -> list[sqlite3.Row]:
        """PDF files with no reading by any reader version yet (a file is read once)."""
        return self.conn.execute(
            """SELECT f.* FROM ipo_files f WHERE f.kind = 'pdf'
               AND NOT EXISTS (SELECT 1 FROM ipo_readings r WHERE r.file_id = f.id) ORDER BY f.id""").fetchall()

    def add_reading(self, file_id: int, reading: Reading, now: datetime) -> int:
        reading_id = self.conn.execute(
            """INSERT INTO ipo_readings (file_id, reader, reader_version, read_at, outcome, page_count,
                 pages_with_text, has_page_labels, error) VALUES (?,?,?,?,?,?,?,?,?)""",
            (file_id, READER, reader_version(), utc_iso(now), reading.outcome, reading.page_count,
             reading.pages_with_text, None if reading.page_count is None else int(reading.has_page_labels),
             reading.error)).lastrowid
        self.conn.executemany(
            "INSERT INTO ipo_pages (reading_id, page_index, page_label, text) VALUES (?,?,?,?)",
            [(reading_id, p.index, p.label, p.text) for p in reading.pages])
        return reading_id

    def latest_reading(self, file_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM ipo_readings WHERE file_id=? ORDER BY id DESC LIMIT 1",
                                 (file_id,)).fetchone()

    def page_text(self, reading_id: int, page_index: int) -> str | None:
        row = self.conn.execute("SELECT text FROM ipo_pages WHERE reading_id=? AND page_index=?",
                                (reading_id, page_index)).fetchone()
        return row[0] if row else None
