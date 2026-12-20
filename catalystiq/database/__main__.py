"""CLI:  python -m catalystiq.database {status|migrate} [--db PATH]

  status                 show schema version and applied migrations
  migrate                upgrade to the latest schema (verified backup first)
  migrate --dry-run      run the upgrade on a throw-away copy and report
  migrate --create       allow creating a brand-new database
"""
import argparse
import sqlite3
import sys
from pathlib import Path

from catalystiq import config
from .migrations import LATEST_VERSION
from .migrator import MigrationError, migrate_database


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["status", "migrate"])
    p.add_argument("--db", default=str(config.DB_PATH))
    p.add_argument("--backup-dir", default=str(Path(config.DB_PATH).parent / "backups"))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--create", action="store_true")
    args = p.parse_args(argv)

    if args.command == "status":
        if not Path(args.db).exists():
            print(f"{args.db}: does not exist"); return 2
        c = sqlite3.connect(Path(args.db).resolve().as_uri() + "?mode=ro", uri=True)
        v = c.execute("PRAGMA user_version").fetchone()[0]
        print(f"{args.db}: schema v{v} (code requires v{LATEST_VERSION})")
        try:
            for row in c.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version"):
                print("  applied:", *row)
        except sqlite3.OperationalError:
            print("  (no schema_migrations table: unmanaged / v0)")
        return 0

    try:
        r = migrate_database(args.db, args.backup_dir, dry_run=args.dry_run, create=args.create)
    except MigrationError as exc:
        print(f"MIGRATION REFUSED/FAILED: {exc}", file=sys.stderr)
        return 1
    if r.noop:
        print(f"already at schema v{r.to_version}; nothing to do"); return 0
    print(f"{'DRY RUN (nothing changed): ' if r.dry_run else ''}v{r.from_version} -> v{r.to_version}: "
          f"{', '.join(r.applied)}")
    if r.backup_path:
        print(f"backup: {r.backup_path}\nbackup sha256: {r.backup_sha256}")
    for label, result in r.checks:
        print(f"  check: {label}: {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
