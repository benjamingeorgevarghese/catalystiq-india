"""Run the IPO watcher automatically with launchd, macOS's built-in scheduler (phase I1b).

This is the IPO module's own scheduler. It follows the proven design of the main
collector's scheduler (catalystiq/scheduler/launchd.py) but shares no code with it, so
neither job can affect the other:
  * a separate job (local.catalystiq.ipo-watcher) and a separate log (ipo-watcher.log);
  * the job definition is plain data, and every launchctl call goes through an
    injectable runner, so tests check both without touching the real system.

When it runs:
  * at :00, :15, :30 and :45 every hour;
  * at 23:55 IST, to store the day's Circulars list before NSE starts the next one.
Runs happen only while the Mac is awake. launchd combines runs missed during sleep into
one run on waking.
"""
from __future__ import annotations

import os
import plistlib
import re
import signal
import subprocess
import time as _time
from datetime import date, datetime, time
from pathlib import Path
from typing import Callable

from catalystiq.ipo import config

LABEL = "local.catalystiq.ipo-watcher"
ROOT = config.ROOT
RUN_MINUTES = (0, 15, 30, 45)
PRE_MIDNIGHT_IST = time(23, 55)
WATCHDOG_S = 10 * 60              # a run normally takes seconds; this only stops a stuck one
LOG_MAX_BYTES = 5 * 1024 * 1024   # then ipo-watcher.log moves to ipo-watcher.log.1
BOOTSTRAP_RETRY_WAIT_S = 1.0     # launchd can need a moment after a bootout

EXIT_MEANING = {
    0: "finished normally",
    1: "finished, but a feed failed (see the log)",
    3: "did not start: the IPO database is missing or needs a migration",
    4: "skipped: the IPO database was in use (another run or the test suite)",
    5: "stopped by the 10-minute safety timer",
}

Runner = Callable[..., subprocess.CompletedProcess]


def agent_file(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_file(home: Path) -> Path:
    return home / "Library" / "Logs" / "CatalystIQ" / "ipo-watcher.log"


def pre_midnight_local(on: date | None = None) -> tuple[int, int]:
    """23:55 IST as (hour, minute) in this Mac's local time zone; launchd's calendar uses local time."""
    local = datetime.combine(on or date.today(), PRE_MIDNIGHT_IST, tzinfo=config.EXCHANGE_TZ).astimezone()
    return local.hour, local.minute


def calendar(pre_midnight: tuple[int, int]) -> list[dict[str, int]]:
    entries = [{"Minute": m} for m in RUN_MINUTES]
    hour, minute = pre_midnight
    if minute not in RUN_MINUTES:          # otherwise a quarter-hour run already covers it
        entries.append({"Hour": hour, "Minute": minute})
    return entries


def build_job(python: str, *, db: Path, log: Path, root: Path = ROOT,
              pre_midnight: tuple[int, int] | None = None) -> dict:
    """The launchd job: one watcher run when loaded, then on the calendar above."""
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "catalystiq.ipo", "--db", str(db), "schedule", "run", "--log", str(log)],
        "WorkingDirectory": str(root),
        "StartCalendarInterval": calendar(pre_midnight or pre_midnight_local()),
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


def install(*, python: str, home: Path, uid: int, db: Path, run: Runner = subprocess.run,
            sleep: Callable[[float], None] = _time.sleep, pre_midnight: tuple[int, int] | None = None) -> str | None:
    """Write the job file and (re)load it. Returns None on success, else launchd's error."""
    job = build_job(python, db=db, log=log_file(home), pre_midnight=pre_midnight)
    plist = agent_file(home)
    plist.parent.mkdir(parents=True, exist_ok=True)
    log_file(home).parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(job))
    _launchctl(run, "bootout", service(uid))        # reload cleanly if it was already on
    _launchctl(run, "enable", service(uid))         # undo any earlier `launchctl disable`
    error = ""
    for _ in range(5):
        p = _launchctl(run, "bootstrap", f"gui/{uid}", str(plist))
        if p.returncode == 0:
            return None
        error = (p.stderr or p.stdout).strip() or f"launchctl exit code {p.returncode}"
        sleep(BOOTSTRAP_RETRY_WAIT_S)
    plist.unlink(missing_ok=True)                   # not loaded: don't leave a job that starts at next login
    return error


def uninstall(*, home: Path, uid: int, run: Runner = subprocess.run) -> bool:
    """Unload and delete the job. Returns False if it wasn't installed. Data and logs are kept."""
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


def stamp(when: datetime) -> str:
    return f"{when.astimezone(config.EXCHANGE_TZ):%Y-%m-%d %H:%M:%S} IST"


def run_once(watch: Callable[[], int], log: Path | None = None, *, watchdog_s: int = WATCHDOG_S,
             now: Callable[[], datetime] = lambda: datetime.now(config.EXCHANGE_TZ)) -> int:
    """What launchd runs: rotate the log, watch once, stop the run if it hangs.

    `watch` writes one timestamped line per feed. As with the collector's log, a run that
    rotates the log writes its own lines to the `.1` file, because launchd opened the log
    for it before the rotation.
    """
    if log is not None:
        rotate(log)
    previous = signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(watchdog_s)
    try:
        return watch()
    except RunTimedOut:
        print(f"{stamp(now())}  stopped: the run took longer than {watchdog_s // 60} min", flush=True)
        return 5
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# --- status ------------------------------------------------------------------

def status_text(*, job: dict | None, state: dict[str, str] | None, health_summary: str | None, log: Path) -> str:
    lines = []
    if state is None:
        lines.append("Automatic IPO collection: OFF")
        if job is not None:
            lines.append("  The job file exists but launchd hasn't loaded it; run install again.")
        lines.append("  Turn it on:  python3 -m catalystiq.ipo schedule install")
    else:
        lines.append("Automatic IPO collection: ON, at :00, :15, :30 and :45 plus 23:55 IST, "
                     "while this Mac is awake")
        if state.get("state") == "running":
            lines.append("  A run is in progress right now.")
        code, runs = state.get("last exit code", ""), state.get("runs")
        if code.lstrip("-").isdigit():
            done = f" ({runs} run{'' if runs == '1' else 's'} since it was turned on)" if runs else ""
            lines.append(f"  Last run: {EXIT_MEANING.get(int(code), f'exit code {code}')}{done}")
        else:
            lines.append("  No run has finished yet.")
    if health_summary:
        lines.append(health_summary)
    lines.append(f"Log: {log}")
    return "\n".join(lines)
