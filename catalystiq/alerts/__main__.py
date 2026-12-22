"""Alerts for what you own, and for IPOs about to open.

    python3 -m catalystiq.alerts check               # your holdings today, and what is and isn't watched
    python3 -m catalystiq.alerts ipos                # read BSE's feed now: which IPOs open next?
    python3 -m catalystiq.alerts run --dry-run       # what an alert run would send now; sends nothing
    python3 -m catalystiq.alerts run                 # check now and send what is new
    python3 -m catalystiq.alerts list                # the latest alerts
    python3 -m catalystiq.alerts telegram            # how to get alerts on your phone
    python3 -m catalystiq.alerts test                # send a test alert
    python3 -m catalystiq.alerts schedule install    # check every 15 minutes (also: status, uninstall)

Your list is data/holdings.csv. The main database is only read.

Exit codes: 0 ok, 1 an alert could not be delivered, 2 the holdings list is missing or has a mistake,
3 the main database is missing or needs a migration, 4 another check is running.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from catalystiq import config
from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.collectors.nse_announcements.runlock import CollectorBusy, run_lock
from catalystiq.scheduler.launchd import rotate
from catalystiq.viewer import queries as Q

from . import deliver as D
from . import holdings as H
from . import ipos as I
from . import rules as R
from . import run as RUN
from . import schedule as SCH
from . import sources as S
from . import store as ST

TELEGRAM_STEPS = f"""To get alerts on your phone:
  1. In Telegram, open @BotFather, send /newbot and follow its steps. It gives you a token.
  2. In the project folder, put the token in a file named .env, on one line:
       {D.TOKEN}=your-token
  3. Send your new bot any message, then run this command again."""


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python3 -m catalystiq.alerts", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=str(config.DB_PATH), help="main database, read only")
    p.add_argument("--alerts-db", default=str(ST.DEFAULT_PATH), help="the alerts' own memory")
    p.add_argument("--holdings", default=str(H.DEFAULT_PATH), help="your list")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="your holdings today, and what is and isn't watched")
    sub.add_parser("ipos", help="read BSE's feed now: which IPOs open next?")
    r = sub.add_parser("run", help="check now and send what is new")
    r.add_argument("--dry-run", action="store_true", help="show it, send nothing, remember nothing")
    r.add_argument("--log", help=argparse.SUPPRESS)          # given by the schedule
    sub.add_parser("list", help="the latest alerts")
    sub.add_parser("telegram", help="how to get alerts on your phone")
    sub.add_parser("test", help="send a test alert")
    sched = sub.add_parser("schedule", help="check automatically")
    sched.add_argument("action", choices=("install", "status", "uninstall"))
    return p.parse_args(argv)


def alert_text(a: R.Alert) -> str:
    return "\n".join(["  " + a.title, "      " + a.body] + (["      " + a.link] if a.link else []))


def fund_line(h: H.Holding, values: list[S.UnitValue]) -> str:
    last = values[-1]
    fall = R.percent_below(last.value, h.buy_price)
    where = f"{abs(fall):.1f}% {'below' if fall > 0 else 'above'} your buy price" if fall else "at your buy price"
    change = R.rupees((h.buy_price - last.value) * h.quantity)
    return f"{R.rupees(last.value, 2)} on {R.day(last.day)}, {where} ({change} {'down' if fall > 0 else 'up'})"


def check_text(main, holdings: list[H.Holding], now: datetime) -> str:
    """Each holding, then plainly what is watched for falls and what is not."""
    names, lines = S.names_in_use(main), []
    watched, lost, shares = [], [], [h.label for h in holdings if h.kind == "share"]
    width = max(len(h.label) for h in holdings) + 2
    for h in holdings:
        own = names.get(h.key, [])
        values = S.fund_values(main, own) if h.kind == "fund" else []
        if values:
            text = fund_line(h, values)
            if R.gone_quiet(h, values, now.astimezone(Q.IST).date()):
                text += ". That is old: is CatalystIQ still collecting?"
        elif own and h.kind == "share":
            n = len(S.filings_since(main, own, now - timedelta(days=RUN.FILING_DAYS)))
            text = f"filings only; {n} in the last {RUN.FILING_DAYS} days"
        else:
            text = f'nothing stored yet under "{h.nse_name}"'
            text += "".join(f"\n{'':{width + 2}}did you mean: {n}" for n in S.similar_names(names, h.nse_name))
        if h.kind == "fund":
            (watched if values else lost).append(h.label)
        lines.append(f"  {h.label:<{width}}{text}")
    lines += ["", f"Watched for falls: {', '.join(watched) or 'none'}."]
    if lost:
        lines.append(f"NOT watched for falls: {', '.join(lost)}. Correct the name in your list.")
    if shares:
        lines.append(f"NOT watched for falls: {', '.join(shares)}. CatalystIQ has no share prices, "
                     "so set price alerts for these in your broker's app.")
    return "\n".join(lines)


def ipo_line(alerts_db: Path) -> str:
    state = I.FeedState()
    if alerts_db.exists():
        store = ST.connect(alerts_db)
        state = ST.ipo_feed(store)
        store.close()
    if state.failures:
        return f"IPOs about to open: NOT watched, BSE's feed could not be read ({state.problem})."
    read = f"last read {Q.ist(state.ok_at.isoformat())[:17]}" if state.ok_at else "not read yet"
    return f"IPOs about to open: watched through BSE's feed ({read}). To test it: python3 -m catalystiq.alerts ipos"


def telegram_text(env: dict[str, str]) -> str:
    if D.TOKEN not in env:
        return TELEGRAM_STEPS
    if D.CHAT_ID in env:
        return "Telegram is set up. Send a test:  python3 -m catalystiq.alerts test"
    found = D.Telegram(env[D.TOKEN]).chats()
    if not found:
        return "The token works. Now send your bot any message in Telegram, then run this command again."
    return ("The token works. Add your line to .env, then send a test (python3 -m catalystiq.alerts test):\n"
            + "\n".join(f"  {D.CHAT_ID}={chat}     ({name})" for chat, name in found.items()))


def send_test(channels: list[D.Channel]) -> int:
    alert, failed = R.Alert("test", "Test alert", "If you can read this and see a rupee sign (₹), alerts work here."), 0
    for channel in channels:
        try:
            channel.send([alert])
            print(f"{channel.name}: sent")
        except D.DeliveryError as exc:
            failed = 1
            print(f"{channel.name}: {exc}")
    if any(c.name == "mac" for c in channels):
        print("Nothing on screen? System Settings > Notifications > Script Editor > Allow notifications.")
    return failed


def ipos_command(fetch) -> int:
    """Also the way to test that BSE lets this tool read its feed."""
    try:
        notices, openings = I.read(fetch())
    except (FeedFetchError, I.FeedError) as exc:
        print(f"BSE's feed could not be read: {exc}", file=sys.stderr)
        return 1
    print(f"BSE's feed works: {notices} notices today, {len(openings)} about an IPO opening next.")
    for o in openings:
        print(alert_text(I.opening_alert(o)))
    return 0


def dry_run(args: argparse.Namespace, now: datetime) -> int:
    alerts = RUN.preview(args.db, args.alerts_db, args.holdings, now)
    count = f"{len(alerts)} new alert{'' if len(alerts) == 1 else 's'}"
    print("\n".join([f"{count}. Nothing was sent or remembered.", *map(alert_text, alerts)]))
    return 0


def run_command(args: argparse.Namespace, channels: list[D.Channel], now: datetime, fetch) -> int:
    if args.log:
        rotate(Path(args.log))
    outcome = RUN.run(args.db, args.alerts_db, args.holdings, channels, now, fetch)
    sent = ", ".join(f"{name} {n}" for name, n in outcome.sent.items())
    sent = sent or ("nothing to send" if channels else "nowhere to send yet")
    print(f"{now.astimezone(Q.IST):%Y-%m-%d %H:%M} IST  new alerts: {outcome.found}; sent: {sent}", flush=True)
    if outcome.note:
        print(f"  {outcome.note}", flush=True)
    for problem in outcome.problems:
        print(f"  {problem}. It will be tried again on the next check.", flush=True)
    return 1 if outcome.problems else 0


def schedule_command(args: argparse.Namespace, home: Path, uid: int, run) -> int:
    if args.action == "status":
        print(SCH.status_text(SCH.state(run, uid), SCH.log_file(home)))
        return 0
    if args.action == "uninstall":
        print("Automatic alerts are OFF. Your list and past alerts are kept."
              if SCH.uninstall(home=home, uid=uid, run=run) else "Automatic alerts were already off.")
        return 0
    H.load(args.holdings)                                    # refuse now, rather than fail every 15 minutes
    Q.open_readonly(args.db).close()
    job = SCH.build_job(sys.executable, db=Path(args.db).resolve(), alerts_db=Path(args.alerts_db).resolve(),
                        holdings=Path(args.holdings).resolve(), log=SCH.log_file(home))
    error = SCH.install(job, home=home, uid=uid, run=run)
    if error:
        print(f"Not scheduled: launchd refused the job: {error}", file=sys.stderr)
        return 1
    print(f"Automatic alerts are ON: a check every {SCH.EVERY_MIN} minutes while this Mac is awake, starting now.\n"
          "  Stop them:  python3 -m catalystiq.alerts schedule uninstall")
    return 0


def main(argv: list[str] | None = None, *, channels: list[D.Channel] | None = None, now: datetime | None = None,
         home: Path | None = None, uid: int | None = None, run=subprocess.run, platform: str = sys.platform,
         env: dict[str, str] | None = None, fetch=RUN.fetch_ipo_feed) -> int:
    args, now = parse(argv), now or Q.now_ist()
    try:
        env = D.settings() if env is None else env
        channels = D.channels(env, platform) if channels is None else channels
        if args.command == "telegram":
            print(telegram_text(env))
            return 0
        if args.command == "ipos":
            return ipos_command(fetch)
        if args.command == "test":
            return send_test(channels)
        if args.command == "schedule":
            if platform != "darwin":
                print("Automatic alerts use launchd, which only exists on macOS.", file=sys.stderr)
                return 1
            return schedule_command(args, home or Path.home(), os.getuid() if uid is None else uid, run)
        if args.command == "list":
            rows = ST.latest(ST.connect(args.alerts_db)) if Path(args.alerts_db).exists() else []
            for r in rows:
                print(f"{Q.ist(r['created_at'])[:17]}  sent to: {r['sent_to'] or 'nobody yet'}\n"
                      + alert_text(R.Alert(r["key"], r["title"], r["body"], r["link"])))
            if not rows:
                print("No alerts yet.")
            return 0
        if args.command == "check":
            main_conn = Q.open_readonly(args.db)
            try:
                print(check_text(main_conn, H.load(args.holdings), now))
            finally:
                main_conn.close()
            print(ipo_line(Path(args.alerts_db)))
            print("Alerts go to: " + (", ".join({"mac": "this Mac", "telegram": "Telegram"}.get(c.name, c.name)
                                                for c in channels) or "nowhere yet") + "."
                  + ("" if D.CHAT_ID in env else " For your phone: python3 -m catalystiq.alerts telegram"))
            return 0
        if args.dry_run:
            return dry_run(args, now)
        with run_lock(args.alerts_db):
            return run_command(args, channels, now, fetch)
    except H.HoldingsError as exc:
        print(f"Holdings list: {exc}", file=sys.stderr)
        return 2
    except Q.ViewerError as exc:
        print(f"Main database: {exc}", file=sys.stderr)
        return 3
    except CollectorBusy:
        print("Another alerts check is running.", file=sys.stderr)
        return 4
    except (D.DeliveryError, ST.StoreError) as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
