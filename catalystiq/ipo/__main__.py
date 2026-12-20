"""CLI:  python3 -m catalystiq.ipo [--db PATH] <command>

  migrate [--create] [--dry-run]  create or upgrade data/ipo.db (a verified backup comes first)
  watch                           read NSE's two official IPO RSS feeds once and update the timeline
  status                          feed health and timeline counts
  events [--days N]               IPO events dated in the last N days (default 14), newest first
  issues                          every IPO issue, with the number that `snapshot` commands use
  flags [--limit N]               the latest data-quality flags
  snapshot add --issue N --as-of "YYYY-MM-DD HH:MM" --source TEXT --row "QIB times=12.5" [--row ...]
               [--final] [--corrects SNAPSHOT] [--notes TEXT]
                                  record subscription figures you read on NSE's IPO page (IST time
                                  as the page shows it). Records are never edited: --corrects adds
                                  a correction that replaces an earlier snapshot from now on.
  snapshot list --issue N [--at "YYYY-MM-DD HH:MM"]
                                  snapshots as they were known at that IST time (default: now)
  health                          a one-word verdict per feed, plus the pre-midnight Circulars
                                  check. Exit 0 healthy, 1 warning, 2 failing.
  failures [--days N]             failed and stale fetches and pauses in the last N days (default 7)
  schedule install|status|uninstall
                                  automatic collection with launchd: at :00, :15, :30 and :45
                                  plus 23:55 IST while this Mac is awake. (`schedule run` is
                                  what launchd calls.)
  docs list [--issue N]           registered documents and what is stored for each
  docs fetch --document ID [--document ID ...] | --issue N
                                  download those documents now (only when you ask), store each
                                  file unchanged in data/ipo_files/, read every PDF's pages, and
                                  read the issue details from them with fixed rules
  docs extract [--document ID ... | --issue N]
                                  read issue details from stored pages that the current rules
                                  have not read yet (after a rules update, for example)
  details --issue N [--at "YYYY-MM-DD HH:MM"]
                                  an issue's details (price band, dates, lot, sizes, board), each
                                  with its document, page and quote, as known at that IST time
  upcoming [--days N]             IPOs whose checked dates fall in the next N days (default 14)

Exit codes: 0 ok, 1 a feed or download failed or a migration was refused, 2 input refused
(nothing stored), 3 IPO database not ready, 4 skipped because another IPO run holds the lock.
`health` uses its own codes, as above.

Automatically it reads only NSE's official RSS feeds (the channel NSE offers for automatic
updates). Documents those feeds link to are downloaded only by `docs fetch`, one at a time.
It never touches the main CatalystIQ database, and never ranks, recommends or applies for
an IPO.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from catalystiq.collectors.nse_announcements.http_client import FeedFetcher
from catalystiq.collectors.nse_announcements.runlock import CollectorBusy, run_lock
from catalystiq.database.migrator import MigrationError
from catalystiq.ipo import config, health, report, scheduler
from catalystiq.ipo.db import IpoSchemaError, connect_ipo, migrate_ipo_database
from catalystiq.ipo.snapshots import SnapshotError, add_snapshot, parse_as_of_ist, parse_row
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

LOCK_WAIT_S = 30          # migrate and snapshot add wait this long for a running watch to finish


def docs_lock_name(db) -> str:
    """Document commands hold their own lock (<db>.docs.lock), so a long download never makes a
    scheduled watch skip. `migrate` takes both locks."""
    return f"{db}.docs"


def document_fetcher() -> FeedFetcher:
    """The shared fetcher (same User-Agent, retries and timeouts), with the document size limit."""
    return FeedFetcher(max_compressed=config.MAX_DOCUMENT_BYTES, max_decompressed=config.MAX_DOCUMENT_BYTES)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m catalystiq.ipo", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=str(config.IPO_DB_PATH))
    p.add_argument("--backup-dir", default=str(config.IPO_BACKUP_DIR))
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("migrate")
    m.add_argument("--create", action="store_true")
    m.add_argument("--dry-run", action="store_true")
    sub.add_parser("watch")
    sub.add_parser("status")
    e = sub.add_parser("events")
    e.add_argument("--days", type=int, default=14)
    sub.add_parser("issues")
    f = sub.add_parser("flags")
    f.add_argument("--limit", type=int, default=20)
    s = sub.add_parser("snapshot")
    ssub = s.add_subparsers(dest="snapshot_command", required=True)
    a = ssub.add_parser("add")
    a.add_argument("--issue", type=int, required=True)
    a.add_argument("--as-of", required=True, help='IST time NSE states for the figures, "YYYY-MM-DD HH:MM"')
    a.add_argument("--source", required=True, help="where the figures were read, e.g. 'NSE IPO page'")
    a.add_argument("--row", action="append", required=True, help='e.g. "QIB times=75.48 offered=577,36,392"')
    a.add_argument("--final", action="store_true", help="the figures after the issue closed")
    a.add_argument("--corrects", type=int, help="the snapshot number this one corrects")
    a.add_argument("--notes")
    lst = ssub.add_parser("list")
    lst.add_argument("--issue", type=int, required=True)
    lst.add_argument("--at", help='IST time, "YYYY-MM-DD HH:MM" (default: now)')
    sub.add_parser("health")
    fl = sub.add_parser("failures")
    fl.add_argument("--days", type=int, default=7)
    sc = sub.add_parser("schedule")
    scsub = sc.add_subparsers(dest="schedule_command", required=True)
    scsub.add_parser("install")
    scsub.add_parser("status")
    scsub.add_parser("uninstall")
    run = scsub.add_parser("run")         # what launchd calls
    run.add_argument("--log")
    d = sub.add_parser("docs")
    dsub = d.add_subparsers(dest="docs_command", required=True)
    dl = dsub.add_parser("list")
    dl.add_argument("--issue", type=int)
    df = dsub.add_parser("fetch")
    which = df.add_mutually_exclusive_group(required=True)
    which.add_argument("--document", type=int, action="append", help="a document # from `docs list` (repeatable)")
    which.add_argument("--issue", type=int, help="every registered document of this issue")
    dx = dsub.add_parser("extract")
    which = dx.add_mutually_exclusive_group()
    which.add_argument("--document", type=int, action="append", help="a document # from `docs list` (repeatable)")
    which.add_argument("--issue", type=int, help="every document of this issue")
    det = sub.add_parser("details")
    det.add_argument("--issue", type=int, required=True)
    det.add_argument("--at", help='IST time, "YYYY-MM-DD HH:MM" (default: now)')
    up = sub.add_parser("upcoming")
    up.add_argument("--days", type=int, default=14)
    return p


def main(argv=None, *, fetcher_factory: Callable[[], FeedFetcher] = FeedFetcher,
         now: Callable[[], datetime] | None = None, home: Path | None = None, uid: int | None = None,
         run: scheduler.Runner = subprocess.run, document_fetcher_factory: Callable[[], FeedFetcher] = document_fetcher,
         sleep: Callable[[float], None] = time.sleep) -> int:
    args = _parser().parse_args(argv)
    now = now or (lambda: datetime.now(timezone.utc))
    if args.command == "schedule":
        if args.schedule_command == "run":
            return _scheduled_run(args, fetcher_factory, now)
        return _schedule(args, now, home or Path.home(), os.getuid() if uid is None else uid, run)
    try:
        if args.command == "migrate":
            return _migrate(args, now)
        if args.command == "watch":
            return _watch(args, fetcher_factory, now)
        if args.command == "snapshot" and args.snapshot_command == "add":
            return _snapshot_add(args, now)
        if args.command == "docs" and args.docs_command == "fetch":
            return _docs_fetch(args, document_fetcher_factory, now, sleep)
        if args.command == "docs" and args.docs_command == "extract":
            return _docs_extract(args, now)
        return _read_only(args, now)
    except IpoSchemaError as exc:
        print(f"IPO database not ready: {exc}", file=sys.stderr)
        return 3
    except CollectorBusy:
        print(f"skipped: {args.db} is in use by another IPO run (or the test suite)", file=sys.stderr)
        return 4


def _migrate(args, now) -> int:
    with run_lock(args.db, wait_s=LOCK_WAIT_S), run_lock(docs_lock_name(args.db), wait_s=LOCK_WAIT_S):
        try:
            r = migrate_ipo_database(args.db, args.backup_dir, dry_run=args.dry_run, create=args.create, now=now())
        except MigrationError as exc:
            print(f"MIGRATION REFUSED/FAILED: {exc}", file=sys.stderr)
            return 1
    if r.noop:
        print(f"IPO database already at schema v{r.to_version}; nothing to do")
        return 0
    print(f"{'DRY RUN (nothing changed): ' if r.dry_run else ''}IPO database v{r.from_version} -> "
          f"v{r.to_version}: {', '.join(r.applied)}")
    if r.backup_path:
        print(f"backup: {r.backup_path}\nbackup sha256: {r.backup_sha256}")
    for label, result in r.checks:
        print(f"  check: {label}: {result}")
    return 0


def _watch(args, fetcher_factory, now) -> int:
    with run_lock(args.db):              # taken before opening, so a skipped run touches nothing
        conn = connect_ipo(args.db)
        try:
            results = IpoWatcher(fetcher_factory(), IpoRepository(conn), now=now).run()
        finally:
            conn.close()                 # close (and checkpoint) while still holding the lock
    for r in results:
        print(_feed_line(r))
    return 1 if any(r.status == "error" for r in results) else 0


def _feed_line(r) -> str:
    if r.status == "paused":
        return f"{r.feed:16s} paused: {r.error}"
    line = (f"{r.feed:16s} {r.status:5s} seen={r.items_seen} new={r.items_new} ipo_new={r.ipo_items_new} "
            f"events_new={r.events_new} malformed={r.items_malformed}")
    if r.gap_suspected:
        line += " POSSIBLE-GAP"
    if r.error:
        line += f" {r.error_kind}: {r.error}"
    return line


def _scheduled_run(args, fetcher_factory, now) -> int:
    """One launchd run. Every line it writes to the log starts with the IST time."""
    def say(text: str) -> None:
        print(f"{scheduler.stamp(now())}  {text}", flush=True)

    def watch() -> int:
        try:
            with run_lock(args.db):
                conn = connect_ipo(args.db)
                try:
                    results = IpoWatcher(fetcher_factory(), IpoRepository(conn), now=now).run()
                finally:
                    conn.close()
        except CollectorBusy:
            say("skipped: the IPO database is in use (another IPO run or the test suite)")
            return 4
        except IpoSchemaError as exc:
            say(f"did not start: IPO database not ready: {exc}")
            return 3
        for r in results:
            say(_feed_line(r))
        return 1 if any(r.status == "error" for r in results) else 0

    return scheduler.run_once(watch, Path(args.log) if args.log else None, now=now)


def _schedule(args, now, home: Path, uid: int, run) -> int:
    if sys.platform != "darwin":
        print("Automatic IPO collection uses launchd, which only exists on macOS.", file=sys.stderr)
        return 1
    if args.schedule_command == "uninstall":
        if scheduler.uninstall(home=home, uid=uid, run=run):
            print("Automatic IPO collection is OFF. The IPO database and logs are kept.")
        else:
            print("Automatic IPO collection was already off.")
        return 0
    db = Path(args.db).expanduser().resolve()
    if args.schedule_command == "install":
        try:
            connect_ipo(db, read_only=True).close()     # the same check every scheduled run makes
        except IpoSchemaError as exc:
            print(f"Not scheduled: {exc}", file=sys.stderr)
            return 3
        error = scheduler.install(python=sys.executable, home=home, uid=uid, db=db, run=run)
        if error:
            print(f"Not scheduled: launchd refused the job: {error}", file=sys.stderr)
            return 1
        print("Automatic IPO collection is ON: at :00, :15, :30 and :45 plus 23:55 IST while this Mac\n"
              "is awake. The first run starts now.\n"
              f"  Database: {db}\n"
              f"  Log:      {scheduler.log_file(home)}\n"
              "  Check:    python3 -m catalystiq.ipo schedule status   (and: health)\n"
              "  Stop:     python3 -m catalystiq.ipo schedule uninstall\n"
              'macOS may show a "Background Items Added" notice for python3. That is this job; leave it allowed.')
        return 0
    try:                                                  # status
        conn = connect_ipo(db, read_only=True)
        try:
            summary = health.summary_line(conn, now())
        finally:
            conn.close()
    except IpoSchemaError as exc:
        summary = f"IPO database not ready: {exc}"
    print(scheduler.status_text(job=scheduler.read_job(home), state=scheduler.job_state(run, uid),
                                health_summary=summary, log=scheduler.log_file(home)))
    return 0


def _snapshot_add(args, now) -> int:
    try:
        rows = [parse_row(spec) for spec in args.row]
    except SnapshotError as exc:
        print(f"refused (nothing stored): {exc}", file=sys.stderr)
        return 2
    with run_lock(args.db, wait_s=LOCK_WAIT_S):
        conn = connect_ipo(args.db)
        try:
            try:
                snapshot_id = add_snapshot(conn, issue_id=args.issue, as_of_ist=args.as_of, rows=rows,
                                           source_ref=args.source, captured_at=now(), is_final=args.final,
                                           supersedes=args.corrects, notes=args.notes)
            except SnapshotError as exc:
                print(f"refused (nothing stored): {exc}", file=sys.stderr)
                return 2
            print(f"stored snapshot #{snapshot_id}")
            print(report.format_snapshots(conn, args.issue, now()))
        finally:
            conn.close()
    return 0


def _docs_fetch(args, document_fetcher_factory, now, sleep) -> int:
    # Imported here, not at the top, so the scheduled watcher never depends on the PDF library.
    from catalystiq.ipo.docs import report as docs_report
    from catalystiq.ipo.docs.extract import extract
    from catalystiq.ipo.docs.fetch import BatchRefused, DocumentDownloader, read_unread_pdfs
    from catalystiq.ipo.docs.store import DocsRepository, FileStore, files_dir_for
    from catalystiq.ipo.docs.views import format_runs

    with run_lock(docs_lock_name(args.db), wait_s=LOCK_WAIT_S):
        conn = connect_ipo(args.db)
        try:
            repo = DocsRepository(conn)
            files = FileStore(files_dir_for(args.db))
            if args.issue is not None:
                if not repo.issue_exists(args.issue):
                    print(f"refused (nothing sent): there is no issue #{args.issue}", file=sys.stderr)
                    return 2
                ids = [d["id"] for d in repo.documents_for_issue(args.issue)]
                if not ids:
                    print(f"Issue #{args.issue} has no registered documents.")
                    return 0
            else:
                ids = args.document
            try:
                batch = DocumentDownloader(document_fetcher_factory(), repo, files, now=now, sleep=sleep).run(ids)
            except BatchRefused as exc:
                print(f"refused (nothing sent): {exc}", file=sys.stderr)
                return 2
            reads = read_unread_pdfs(repo, files, now=now, progress=lambda text: print(text, flush=True))
            print(docs_report.format_batch(batch, reads))
            print(format_runs(conn, extract(conn, now())))
        finally:
            conn.close()
    ok = all(r.status in ("stored", "already_stored") for r in batch.results)
    return 0 if ok and all(x.outcome != "missing" for x in reads) else 1


def _docs_extract(args, now) -> int:
    from catalystiq.ipo.docs.extract import extract
    from catalystiq.ipo.docs.store import DocsRepository
    from catalystiq.ipo.docs.views import format_runs

    with run_lock(docs_lock_name(args.db), wait_s=LOCK_WAIT_S):
        conn = connect_ipo(args.db)
        try:
            repo = DocsRepository(conn)
            ids = args.document
            if args.issue is not None:
                if not repo.issue_exists(args.issue):
                    print(f"refused: there is no issue #{args.issue}", file=sys.stderr)
                    return 2
                ids = [d["id"] for d in repo.documents_for_issue(args.issue)]
            unknown = [i for i in ids or [] if repo.document(i) is None]
            if unknown:
                print(f"refused: there is no document #{unknown[0]}", file=sys.stderr)
                return 2
            print(format_runs(conn, extract(conn, now(), ids)))
        finally:
            conn.close()
    return 0


def _read_only(args, now) -> int:
    conn = connect_ipo(args.db, read_only=True)
    try:
        if args.command == "health":
            text, level = health.health_report(conn, now())
            print(text)
            return level
        if args.command == "failures":
            print(health.failures_report(conn, now(), args.days))
            return 0
        if args.command == "status":
            print(report.format_status(conn, args.db))
        elif args.command == "events":
            print(report.format_events(conn, args.days, now().astimezone(config.EXCHANGE_TZ).date()))
        elif args.command == "issues":
            print(report.format_issues(conn))
        elif args.command == "docs":
            from catalystiq.ipo.docs.report import format_documents
            print(format_documents(conn, args.issue))
        elif args.command == "details":
            from catalystiq.ipo.docs.views import format_details
            try:
                at = parse_as_of_ist(args.at) if args.at else now()
            except SnapshotError as exc:
                print(f"refused: {exc}", file=sys.stderr)
                return 2
            text = format_details(conn, args.issue, at, asked_at=args.at is not None)
            if text is None:
                print(f"refused: there is no issue #{args.issue} (see `issues`)", file=sys.stderr)
                return 2
            print(text)
        elif args.command == "upcoming":
            from catalystiq.ipo.docs.views import format_upcoming
            if args.days < 0:
                print("refused: --days must be 0 or more", file=sys.stderr)
                return 2
            print(format_upcoming(conn, now(), args.days))
        elif args.command == "flags":
            lines = report.flag_details(conn, args.limit)
            print("\n".join(["Latest data-quality flags (newest first)"] + lines) if lines else "No quality flags.")
        elif args.command == "snapshot":
            try:
                cutoff = parse_as_of_ist(args.at) if args.at else now()
            except SnapshotError as exc:
                print(f"refused: {exc}", file=sys.stderr)
                return 2
            print(report.format_snapshots(conn, args.issue, cutoff))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
