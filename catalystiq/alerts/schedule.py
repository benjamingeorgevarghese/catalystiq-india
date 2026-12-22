"""Check for alerts automatically with launchd, macOS's built-in scheduler.

Its own job (local.catalystiq.alerts), next to the collector's and the IPO watcher's, so none can affect the others.
It only reads what the collector has stored, so a check needs no internet except to send a Telegram message.
"""
from __future__ import annotations

import plistlib
import subprocess
import time
from pathlib import Path
from typing import Callable

from catalystiq.scheduler.launchd import parse_print

LABEL = "local.catalystiq.alerts"
ROOT = Path(__file__).resolve().parents[2]
EVERY_MIN = 15
EXIT_MEANING = {
    0: "finished normally",
    1: "finished, but an alert could not be delivered (see the log)",
    2: "did not check: data/holdings.csv is missing or has a mistake (see the log)",
    3: "did not check: the main database is missing or needs a migration",
    4: "skipped: another check was running",
}

Runner = Callable[..., subprocess.CompletedProcess]


def agent_file(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_file(home: Path) -> Path:
    return home / "Library" / "Logs" / "CatalystIQ" / "alerts.log"


def build_job(python: str, *, db: Path, alerts_db: Path, holdings: Path, log: Path) -> dict:
    """The launchd job: one check when loaded, then one every 15 minutes while the Mac is awake."""
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "catalystiq.alerts", "--db", str(db), "--alerts-db", str(alerts_db),
                             "--holdings", str(holdings), "run", "--log", str(log)],
        "WorkingDirectory": str(ROOT),
        "StartInterval": EVERY_MIN * 60,
        "RunAtLoad": True,
        "ProcessType": "Background",
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1", "LANG": "en_US.UTF-8"},    # LANG: for the rupee sign
    }


def _launchctl(run: Runner, *args: str) -> subprocess.CompletedProcess:
    return run(["launchctl", *args], capture_output=True, text=True)


def state(run: Runner, uid: int) -> dict[str, str] | None:
    """launchd's view of the job, or None if it isn't loaded."""
    p = _launchctl(run, "print", f"gui/{uid}/{LABEL}")
    return parse_print(p.stdout) if p.returncode == 0 else None


def install(job: dict, *, home: Path, uid: int, run: Runner = subprocess.run,
            sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Write the job file and (re)load it. Returns None on success, else launchd's error."""
    plist = agent_file(home)
    plist.parent.mkdir(parents=True, exist_ok=True)
    log_file(home).parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(job))
    _launchctl(run, "bootout", f"gui/{uid}/{LABEL}")        # reload cleanly if it was already on
    _launchctl(run, "enable", f"gui/{uid}/{LABEL}")         # undo any earlier `launchctl disable`
    error = ""
    for _ in range(5):                                      # launchd can need a moment after a bootout
        p = _launchctl(run, "bootstrap", f"gui/{uid}", str(plist))
        if p.returncode == 0:
            return None
        error = (p.stderr or p.stdout).strip() or f"launchctl exit code {p.returncode}"
        sleep(1)
    plist.unlink(missing_ok=True)                           # not loaded: don't leave a job that starts at next login
    return error


def uninstall(*, home: Path, uid: int, run: Runner = subprocess.run) -> bool:
    """Unload and delete the job. Returns False if it wasn't on. Your list, alerts and log are kept."""
    unloaded = _launchctl(run, "bootout", f"gui/{uid}/{LABEL}").returncode == 0
    existed = agent_file(home).exists()
    agent_file(home).unlink(missing_ok=True)
    return unloaded or existed


def status_text(job_state: dict[str, str] | None, log: Path) -> str:
    if job_state is None:
        return "Automatic alerts: OFF\n  Turn them on:  python3 -m catalystiq.alerts schedule install"
    code = job_state.get("last exit code", "")
    last = EXIT_MEANING.get(int(code), f"exit code {code}") if code.lstrip("-").isdigit() else "none has finished yet"
    return (f"Automatic alerts: ON, a check every {EVERY_MIN} minutes while this Mac is awake\n"
            f"  Last check: {last}\n  Log: {log}")
