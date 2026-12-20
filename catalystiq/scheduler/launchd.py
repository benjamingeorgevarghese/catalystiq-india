"""Run the NSE collector automatically with launchd, macOS's built-in scheduler.

The job definition is plain data and every `launchctl` call goes through an
injectable runner, so tests check both without touching the real system.
"""
from __future__ import annotations

import os
import plistlib
import re
import signal
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

LABEL = "local.catalystiq.collector"
ROOT = Path(__file__).resolve().parents[2]
EVERY_MIN = 5                     # NSE's feeds advertise <ttl>5</ttl>: polling faster gains nothing
WATCHDOG_S = 10 * 60              # a run normally takes seconds; this only stops a stuck one
LOG_MAX_BYTES = 5 * 1024 * 1024   # then collector.log moves to collector.log.1

EXIT_MEANING = {
    0: "finished normally",
    1: "finished, but a feed failed (see the log)",
    3: "did not start: the database is missing or needs a migration",
    4: "skipped: the database was in use (another run or the test suite)",
    5: "stopped by the 10-minute safety timer",
}

Runner = Callable[..., subprocess.CompletedProcess]


def agent_file(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_file(home: Path) -> Path:
    return home / "Library" / "Logs" / "CatalystIQ" / "collector.log"


def build_job(python: str, *, db: Path, log: Path, every_min: int = EVERY_MIN, root: Path = ROOT) -> dict:
    """The launchd job: one collector run when loaded, then one every `every_min` minutes."""
    if every_min < EVERY_MIN:
        raise ValueError(f"NSE's feeds change at most every {EVERY_MIN} minutes; "
                         f"polling every {every_min} would only add load")
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "catalystiq.scheduler", "run", "--db", str(db), "--log", str(log)],
        "WorkingDirectory": str(root),
        "StartInterval": every_min * 60,
        "RunAtLoad": True,
        "ProcessType": "Background",       # low priority: never slows the Mac down
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def read_job(home: Path) -> dict | None:
    try:
        return plistlib.loads(agent_file(home).read_bytes())
    except (FileNotFoundError, plistlib.InvalidFileException):
        return None


def job_db(job: dict | None) -> Path | None:
    args = (job or {}).get("ProgramArguments", [])
    return Path(args[args.index("--db") + 1]) if "--db" in args[:-1] else None


# --- launchctl ---------------------------------------------------------------

def service(uid: int) -> str:
    return f"gui/{uid}/{LABEL}"


def _launchctl(run: Runner, *args: str) -> subprocess.CompletedProcess:
    return run(["launchctl", *args], capture_output=True, text=True)


def parse_print(text: str) -> dict[str, str]:
    """Top-level `key = value` lines of `launchctl print` (exactly one tab deep)."""
    info: dict[str, str] = {}
    for m in re.finditer(r"^\t(?!\t)([^=\n]+?) = (.*)$", text, re.M):
        info.setdefault(m.group(1).strip(), m.group(2).strip())
    return info


def job_state(run: Runner, uid: int) -> dict[str, str] | None:
    """launchd's view of the job, or None if it isn't loaded."""
    p = _launchctl(run, "print", service(uid))
    return parse_print(p.stdout) if p.returncode == 0 else None


def install(*, python: str, home: Path, uid: int, db: Path, every_min: int = EVERY_MIN,
            run: Runner = subprocess.run, sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Write the job file and (re)load it. Returns None on success, else launchd's error."""
    job = build_job(python, db=db, log=log_file(home), every_min=every_min)
    plist = agent_file(home)
    plist.parent.mkdir(parents=True, exist_ok=True)
    log_file(home).parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(job))
    _launchctl(run, "bootout", service(uid))        # reload cleanly if it was already on
    _launchctl(run, "enable", service(uid))         # undo any earlier `launchctl disable`
    error = ""
    for _ in range(5):                              # launchd can need a moment after a bootout
        p = _launchctl(run, "bootstrap", f"gui/{uid}", str(plist))
        if p.returncode == 0:
            return None
        error = (p.stderr or p.stdout).strip() or f"launchctl exit code {p.returncode}"
        sleep(1)
    plist.unlink(missing_ok=True)                   # not loaded: don't leave a job that starts at next login
    return error


def uninstall(*, home: Path, uid: int, run: Runner = subprocess.run) -> bool:
    """Unload and delete the job. Returns False if it wasn't installed."""
    unloaded = _launchctl(run, "bootout", service(uid)).returncode == 0
    plist = agent_file(home)
    existed = plist.exists()
    plist.unlink(missing_ok=True)
    return unloaded or existed


# --- one scheduled run -------------------------------------------------------

class RunTimedOut(BaseException):
    """Raised by the safety timer; a BaseException so no `except Exception` can swallow it."""


def _on_alarm(signum, frame):
    raise RunTimedOut


def rotate(log: Path, max_bytes: int = LOG_MAX_BYTES) -> bool:
    """Move a log larger than `max_bytes` to `<name>.1`, replacing the previous one."""
    try:
        if log.stat().st_size <= max_bytes:
            return False
    except FileNotFoundError:
        return False
    os.replace(log, log.with_name(log.name + ".1"))
    return True


def run_once(collect: Callable[[list[str]], int], db: Path, log: Path | None = None, *,
             watchdog_s: int = WATCHDOG_S,
             now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> int:
    """What launchd runs: rotate the log, run the collector once, stop it if it hangs."""
    if log is not None:
        rotate(log)
    print(f"--- {now():%Y-%m-%d %H:%M:%S %Z} · collector run ---", flush=True)
    previous = signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(watchdog_s)
    try:
        return collect(["--db", str(db)])
    except RunTimedOut:
        print(f"stopped: the run took longer than {watchdog_s // 60} min", flush=True)
        return 5
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# --- status ------------------------------------------------------------------

def ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds()) // 60
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min ago" if minutes else f"{hours} h ago"
    return f"{hours // 24} days ago"


def last_activity(db: Path, now: datetime) -> dict | None:
    """What fetch_log says about recent collection (opened read-only)."""
    if not db.exists():
        return None
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        last = conn.execute("SELECT MAX(fetched_at) FROM fetch_log").fetchone()[0]
        if last is None:
            return None
        feeds = conn.execute("SELECT feed_name, status FROM fetch_log WHERE id IN "
                             "(SELECT MAX(id) FROM fetch_log GROUP BY feed_name) ORDER BY feed_name").fetchall()
        since = (now - timedelta(hours=24)).astimezone(timezone.utc).isoformat()
        new = conn.execute("SELECT COALESCE(SUM(items_new), 0) FROM fetch_log WHERE fetched_at >= ?",
                           (since,)).fetchone()[0]
    finally:
        conn.close()
    return {"last": datetime.fromisoformat(last), "feeds": feeds, "new_24h": new}


def status_text(*, job: dict | None, state: dict[str, str] | None, activity: dict | None,
                log: Path, now: datetime) -> str:
    lines = []
    if state is None:
        lines.append("Automatic collection: OFF")
        if job is not None:
            lines.append("  The job file exists but launchd hasn't loaded it; run install again.")
        lines.append("  Turn it on:  python3 -m catalystiq.scheduler install")
    else:
        interval = (job or {}).get("StartInterval")
        if interval is None and (m := re.match(r"(\d+)", state.get("run interval", ""))):
            interval = int(m.group(1))
        every = f"every {interval // 60} minutes" if interval else "on a schedule"
        lines.append(f"Automatic collection: ON, {every} while this Mac is awake")
        if state.get("state") == "running":
            lines.append("  A run is in progress right now.")
        code, runs = state.get("last exit code", ""), state.get("runs")
        if code.lstrip("-").isdigit():
            done = f" ({runs} run{'' if runs == '1' else 's'} since it was turned on)" if runs else ""
            lines.append(f"  Last run: {EXIT_MEANING.get(int(code), f'exit code {code}')}{done}")
        else:
            lines.append("  No run has finished yet.")
    if activity:
        last = activity["last"]
        lines.append(f"Last collected: {ago(now - last)} ({last.astimezone(now.tzinfo):%d %b %H:%M %Z})")
        lines.append("  Feeds: " + ", ".join(f"{name} {status}" for name, status in activity["feeds"]))
        if any(status == "stale" for _, status in activity["feeds"]):
            lines.append("  (stale = NSE hasn't rebuilt that feed for 30+ minutes; what it lists is still stored)")
        lines.append(f"  New items stored in the last 24 hours: {activity['new_24h']}")
    else:
        lines.append("Last collected: never")
    lines.append(f"Log: {log}")
    return "\n".join(lines)
