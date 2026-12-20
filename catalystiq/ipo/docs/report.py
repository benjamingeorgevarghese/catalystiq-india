"""Read-only views of stored IPO documents for the command line. No writes here."""
from __future__ import annotations

import sqlite3
from datetime import date

from catalystiq.ipo import config
from catalystiq.ipo.watcher.store import from_utc_iso

from .fetch import BatchResult, ReadResult

DOC_LABELS = {
    "draft_offer_document": "draft offer document",
    "red_herring_prospectus": "red herring prospectus",
    "prospectus": "prospectus",
    "advertisement": "advertisement",
    "other_ipo_document": "other IPO document",
    "listing_circular": "NSE listing notice",
    "trade_for_trade_circular": "NSE trade-for-trade notice",
}


def ist_short(text: str) -> str:
    return from_utc_iso(text).astimezone(config.EXCHANGE_TZ).strftime("%d-%b %H:%M IST")


def size_text(n: int | None) -> str:
    if n is None:
        return "?"
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{n / 1024:.0f} KB"


def reading_text(r: sqlite3.Row | None) -> str:
    if r is None:
        return "not read yet"
    if r["outcome"] == "text":
        without = r["page_count"] - r["pages_with_text"]
        extra = f", {without} without text" if without else ""
        return f"{r['page_count']} pages{extra}"
    if r["outcome"] == "no_text":
        return f"{r['page_count']} pages, NO TEXT (probably a scan; not read further)"
    return f"{r['outcome'].upper()}: {r['error']}"


def _latest_reading(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM ipo_readings WHERE file_id=? ORDER BY id DESC LIMIT 1", (file_id,)).fetchone()


def stored_info(conn: sqlite3.Connection, document_id: int) -> dict:
    """What is stored for a document: {downloaded, text, read, pages}. `text` is the Terminal wording."""
    d = conn.execute("SELECT * FROM ipo_downloads WHERE document_id=? ORDER BY id DESC LIMIT 1",
                     (document_id,)).fetchone()
    if d is None:
        return {"downloaded": False, "text": "not downloaded", "read": "not downloaded", "pages": None}
    if d["status"] == "running":
        return {"downloaded": False, "text": f"download started {ist_short(d['started_at'])} and did not finish",
                "read": "not downloaded", "pages": None}
    if d["status"] == "error":
        code = f" {d['http_status']}" if d["error_kind"] == "http" and d["http_status"] else ""
        return {"downloaded": False, "text": f"download failed ({d['error_kind']}{code}) {ist_short(d['started_at'])}",
                "read": "not downloaded", "pages": None}
    f = conn.execute("SELECT * FROM ipo_files WHERE id=?", (d["file_id"],)).fetchone()
    if f["kind"] == "pdf":
        r = _latest_reading(conn, f["id"])
        read = ("not read yet" if r is None else "read" if r["outcome"] == "text" else
                "no text layer (probably a scan)" if r["outcome"] == "no_text" else "could not be read")
        return {"downloaded": True, "text": f"PDF {size_text(f['size_bytes'])}, {reading_text(r)}", "read": read,
                "pages": r["page_count"] if r is not None else None}
    members = conn.execute("SELECT * FROM ipo_zip_members WHERE zip_file_id=?", (f["id"],)).fetchall()
    pdfs = [m for m in members if m["outcome"] == "stored"]
    pages = 0
    for m in pdfs:
        r = _latest_reading(conn, m["file_id"])
        pages += (r["page_count"] or 0) if r is not None else 0
    return {"downloaded": True,
            "text": f"zip {size_text(f['size_bytes'])}: {len(pdfs)} PDF(s) of {len(members)} entries, {pages} pages",
            "read": "read" if pages else "not read yet", "pages": pages}


def stored_text(conn: sqlite3.Connection, document_id: int) -> str:
    return stored_info(conn, document_id)["text"]


def document_rows(conn: sqlite3.Connection, issue_id: int | None = None) -> list[sqlite3.Row]:
    """Registered documents with their company and the date they were filed, in listing order."""
    where, params = ("WHERE d.issue_id = ?", (issue_id,)) if issue_id is not None else ("", ())
    return conn.execute(
        f"""SELECT d.id, d.issue_id, d.doc_type, d.url, s.display_name,
                   (SELECT MIN(event_date) FROM ipo_events e WHERE e.link = d.url) AS filed
            FROM ipo_documents d JOIN ipo_issuers s ON s.id = d.issuer_id {where}
            ORDER BY d.issue_id IS NULL, d.issue_id, d.id""", params).fetchall()


def format_documents(conn: sqlite3.Connection, issue_id: int | None = None) -> str:
    rows = document_rows(conn, issue_id)
    if not rows:
        return f"No documents registered for issue #{issue_id}." if issue_id is not None else "No documents registered."
    lines = ["IPO documents (use the # with `docs fetch --document`; nothing is downloaded unless you ask)",
             f"  {'#':>4s} {'issue':>5s}  {'company':34s} {'type':26s} {'filed':11s}  stored"]
    for r in rows:
        filed = date.fromisoformat(r["filed"]).strftime("%d-%b-%Y") if r["filed"] else ""
        issue = str(r["issue_id"]) if r["issue_id"] else "-"
        lines.append(f"  {r['id']:>4d} {issue:>5s}  {r['display_name'][:34]:34s} "
                     f"{DOC_LABELS.get(r['doc_type'], r['doc_type'])[:26]:26s} {filed:11s}  "
                     f"{stored_text(conn, r['id'])}")
    return "\n".join(lines)


def format_batch(batch: BatchResult, reads: list[ReadResult]) -> str:
    lines = []
    if batch.not_started:
        lines.append(f"Nothing was sent: {batch.not_started}.")
    for r in batch.results:
        name = r.url.rsplit("/", 1)[-1]
        head = f"  #{r.document_id} {r.company[:40]} ({DOC_LABELS.get(r.doc_type, r.doc_type)}) {name}"
        if r.status == "stored":
            tail = f"stored: {r.kind.upper()} {r.size:,} bytes, sha256 {r.sha256[:12]}…"
            if r.members:
                pdfs = sum(m.outcome == "stored" for m in r.members)
                tail += f"; {pdfs} PDF(s) among {len(r.members)} zip entries"
        elif r.status == "already_stored":
            tail = f"already stored ({r.kind.upper()} {r.size:,} bytes); not downloaded again"
        elif r.status == "not_sent":
            tail = "not sent"
        else:
            tail = f"FAILED ({r.error_kind}): {r.error}"
        lines.append(f"{head}\n      {tail}")
    if batch.stopped:
        lines.append(f"Stopped: {batch.stopped}.")
    if reads:
        lines.append("Pages read")
        for x in reads:
            if x.outcome == "text":
                without = x.page_count - x.pages_with_text
                labels = "the PDF's own page labels" if x.has_page_labels else "no page labels in the PDF"
                lines.append(f"  {x.sha256[:12]}…  {x.page_count} pages ({without} without text), {labels}")
            elif x.outcome == "no_text":
                lines.append(f"  {x.sha256[:12]}…  {x.page_count} pages, NO TEXT: probably a scan; not guessed at")
            else:
                lines.append(f"  {x.sha256[:12]}…  {x.outcome.upper()}: {x.error}")
    return "\n".join(lines)
