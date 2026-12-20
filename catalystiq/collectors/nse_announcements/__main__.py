"""CLI:  python -m catalystiq.collectors.nse_announcements [options]

  --discover        list the feeds NSE advertises and exit
  --feeds A B       feed names to collect (default: config.DEFAULT_FEEDS)
  --db PATH         SQLite file (default: data/catalystiq.db)

One-shot by design. To run it automatically every 5 minutes (the feed's
advertised ttl) on macOS:  python3 -m catalystiq.scheduler install

Exit codes: 0 ok, 1 a feed failed, 2 discovery failed, 3 database not ready,
4 skipped because the database is in use by another run (or the test suite).
It never places orders or ranks stocks.
"""
import argparse
import logging
import sys

from catalystiq import config
from catalystiq.database import AnnouncementRepository, SchemaVersionError, connect
from . import AnnouncementCollector, FeedFetcher
from .feeds import discover_feeds
from .http_client import FeedFetchError
from .runlock import CollectorBusy, run_lock


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--discover", action="store_true")
    p.add_argument("--feeds", nargs="+", default=config.DEFAULT_FEEDS)
    p.add_argument("--db", default=str(config.DB_PATH))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    fetcher = FeedFetcher()
    if args.discover:
        try:
            for name, url in discover_feeds(fetcher).items():
                print(f"{name:32s} {url}")
        except FeedFetchError as exc:
            print(f"discovery failed: {exc}", file=sys.stderr)
            return 2
        return 0

    try:
        with run_lock(args.db):              # taken before opening, so a skipped run touches nothing
            try:
                conn = connect(args.db)      # refuses a missing/out-of-date database; never migrates
            except SchemaVersionError as exc:
                print(f"database not ready: {exc}", file=sys.stderr)
                return 3
            try:
                collector = AnnouncementCollector(fetcher, AnnouncementRepository(conn))
                failed = 0
                for r in collector.collect(args.feeds):
                    print(f"{r.feed_name:24s} {r.status:6s} seen={r.items_seen} new={r.items_new} "
                          f"rejected={r.items_rejected} {r.error or ''}")
                    failed += r.status == "error"
                return 1 if failed else 0
            finally:
                conn.close()                 # close (and checkpoint) while still holding the lock
    except CollectorBusy as exc:
        print(f"skipped: {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
