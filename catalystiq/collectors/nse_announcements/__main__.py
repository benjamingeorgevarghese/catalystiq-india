"""CLI:  python -m catalystiq.collectors.nse_announcements [options]

  --discover        list the feeds NSE advertises and exit
  --feeds A B       feed names to collect (default: config.DEFAULT_FEEDS)
  --db PATH         SQLite file (default: data/catalystiq.db)

One-shot by design: schedule it (cron/launchd) every ~5 minutes, which
matches the feed's advertised ttl. It never places orders or ranks stocks.
"""
import argparse
import logging
import sys

from catalystiq import config
from catalystiq.database import AnnouncementRepository, connect
from . import AnnouncementCollector, FeedFetcher
from .feeds import discover_feeds
from .http_client import FeedFetchError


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

    conn = connect(args.db)
    collector = AnnouncementCollector(fetcher, AnnouncementRepository(conn))
    failed = 0
    for r in collector.collect(args.feeds):
        print(f"{r.feed_name:24s} {r.status:6s} seen={r.items_seen} new={r.items_new} "
              f"rejected={r.items_rejected} {r.error or ''}")
        failed += r.status == "error"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
