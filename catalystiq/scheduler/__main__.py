"""Collect from NSE automatically on this Mac.

    python3 -m catalystiq.scheduler install      # collect every 5 minutes, starting now
    python3 -m catalystiq.scheduler status       # is it on, and when did it last collect?
    python3 -m catalystiq.scheduler uninstall    # stop collecting automatically

It uses launchd, macOS's built-in scheduler, with the Python you ran `install`
with, and starts again by itself after a restart. Runs happen only while the
Mac is awake; the first run after waking collects whatever is still in NSE's
feeds. Output: ~/Library/Logs/CatalystIQ/collector.log (every poll is also
recorded in the database's fetch_log, which the viewer's Data status page reads).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from catalystiq import config
from catalystiq.database import SchemaVersionError, connect
from . import launchd


def parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python3 -m catalystiq.scheduler", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True, metavar="{install,status,uninstall}")
    i = sub.add_parser("install", help="collect every 5 minutes, starting now")
    i.add_argument("--every", type=int, default=launchd.EVERY_MIN, metavar="MINUTES",
                   help=f"minutes between runs (at least {launchd.EVERY_MIN}, how often the feeds change)")
    i.add_argument("--db", default=str(config.DB_PATH), help="database to collect into")
    s = sub.add_parser("status", help="is it on, and when did it last collect?")
    s.add_argument("--db", help="database to report on (default: the scheduled one)")
    sub.add_parser("uninstall", help="stop collecting automatically (keeps the data and logs)")
    r = sub.add_parser("run")             # what launchd calls every 5 minutes
    r.add_argument("--db", default=str(config.DB_PATH))
    r.add_argument("--log")
    return p.parse_args(argv)


def main(argv: list[str] | None = None, *, home: Path | None = None, uid: int | None = None,
         run: launchd.Runner = subprocess.run) -> int:
    args = parse(argv)
    if args.command == "run":
        from catalystiq.collectors.nse_announcements.__main__ import main as collect
        return launchd.run_once(collect, Path(args.db), Path(args.log) if args.log else None)

    if sys.platform != "darwin":
        print("Automatic collection uses launchd, which only exists on macOS. Elsewhere, add this line "
              f"with `crontab -e`:\n  */5 * * * * cd {launchd.ROOT} && {sys.executable} "
              "-m catalystiq.collectors.nse_announcements", file=sys.stderr)
        return 1
    home = home or Path.home()
    uid = os.getuid() if uid is None else uid

    if args.command == "install":
        return _install(args, home, uid, run)
    if args.command == "uninstall":
        if launchd.uninstall(home=home, uid=uid, run=run):
            print("Automatic collection is OFF. Your database and logs are kept.")
        else:
            print("Automatic collection was already off.")
        return 0

    job = launchd.read_job(home)
    db = Path(args.db) if args.db else (launchd.job_db(job) or config.DB_PATH)
    now = datetime.now().astimezone()
    print(launchd.status_text(job=job, state=launchd.job_state(run, uid),
                              activity=launchd.last_activity(db, now), log=launchd.log_file(home), now=now))
    return 0


def _install(args: argparse.Namespace, home: Path, uid: int, run: launchd.Runner) -> int:
    if args.every < launchd.EVERY_MIN:
        print(f"--every must be at least {launchd.EVERY_MIN}: NSE's feeds change at most that often.",
              file=sys.stderr)
        return 2
    db = Path(args.db).expanduser().resolve()
    try:
        connect(db).close()                 # the same check the collector makes before every run
    except SchemaVersionError as exc:
        print(f"Not scheduled: {exc}", file=sys.stderr)
        return 3
    error = launchd.install(python=sys.executable, home=home, uid=uid, db=db, every_min=args.every, run=run)
    if error:
        print(f"Not scheduled: launchd refused the job: {error}", file=sys.stderr)
        return 1
    print(f"Automatic collection is ON: every {args.every} minutes while this Mac is awake, starting now.\n"
          f"  Database: {db}\n"
          f"  Log:      {launchd.log_file(home)}\n"
          "  Check:    python3 -m catalystiq.scheduler status\n"
          "  Stop:     python3 -m catalystiq.scheduler uninstall\n"
          'macOS may show a "Background Items Added" notice for python3. That is this job; leave it allowed.')
    return 0


if __name__ == "__main__":
    sys.exit(main())
