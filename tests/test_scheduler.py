"""Automatic collection (launchd). Nothing here touches the real launchd or data/catalystiq.db."""
from __future__ import annotations

import plistlib
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from catalystiq import config
from catalystiq.collectors.nse_announcements import __main__ as collector_cli
from catalystiq.collectors.nse_announcements.models import FeedResult
from catalystiq.collectors.nse_announcements.runlock import CollectorBusy, lock_path, run_lock
from catalystiq.database import AnnouncementRepository, connect, create_database
from catalystiq.scheduler import launchd
from catalystiq.scheduler.__main__ import main as scheduler

# Trimmed real `launchctl print gui/501/local.catalystiq.collector` output (tabs matter).
PRINT_OUTPUT = (
    "gui/501/local.catalystiq.collector = {\n"
    "\tactive count = 0\n"
    "\tpath = /Users/me/Library/LaunchAgents/local.catalystiq.collector.plist\n"
    "\ttype = LaunchAgent\n"
    "\tstate = not running\n"
    "\n"
    "\tprogram = /opt/anaconda3/bin/python3\n"
    "\targuments = {\n"
    "\t\t/opt/anaconda3/bin/python3\n"
    "\t\t-m\n"
    "\t}\n"
    "\n"
    "\tdefault environment = {\n"
    "\t\tstate = nested-and-ignored\n"
    "\t}\n"
    "\n"
    "\truns = 3\n"
    "\tlast exit code = 0\n"
    "\trun interval = 300 seconds\n"
    "}\n"
)


class FakeLaunchctl:
    """Stands in for subprocess.run(["launchctl", ...]) and records every call."""

    def __init__(self, **results):
        self.calls: list[list[str]] = []
        self.results = results              # subcommand -> (returncode, stdout, stderr)

    def __call__(self, cmd, **kwargs):
        assert cmd[0] == "launchctl"
        self.calls.append(cmd[1:])
        rc, out, err = self.results.get(cmd[1], (0, "", ""))
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def subcommands(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "catalystiq.db"
    create_database(path).close()
    return path


@pytest.fixture
def macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


def _log_fetches(db: Path, when: datetime, statuses: dict[str, str]) -> None:
    conn = connect(db)
    repo = AnnouncementRepository(conn)
    for name, status in statuses.items():
        fetch_id = repo.begin_fetch(name, f"https://nsearchives.nseindia.com/content/RSS/{name}", when)
        repo.finish_fetch(fetch_id, FeedResult(feed_name=name, url="u", status=status, items_seen=5, items_new=2))
    repo.commit()
    conn.close()


# --- the job definition ------------------------------------------------------

def test_job_runs_the_collector_every_5_minutes_from_this_repo(tmp_path):
    job = launchd.build_job("/opt/py/bin/python3", db=tmp_path / "x.db", log=tmp_path / "c.log")
    assert job["ProgramArguments"] == ["/opt/py/bin/python3", "-m", "catalystiq.scheduler", "run",
                                       "--db", str(tmp_path / "x.db"), "--log", str(tmp_path / "c.log")]
    assert job["StartInterval"] == 300 and job["RunAtLoad"] is True
    assert Path(job["WorkingDirectory"], "catalystiq", "scheduler").is_dir()
    assert job["StandardOutPath"] == job["StandardErrorPath"] == str(tmp_path / "c.log")
    assert plistlib.loads(plistlib.dumps(job)) == job


def test_job_never_polls_faster_than_the_feeds_change(tmp_path):
    with pytest.raises(ValueError):
        launchd.build_job("py", db=tmp_path / "x.db", log=tmp_path / "c.log", every_min=1)
    assert launchd.build_job("py", db=tmp_path / "x.db", log=tmp_path / "c.log", every_min=15)["StartInterval"] == 900


def test_reads_launchds_view_of_the_job():
    info = launchd.parse_print(PRINT_OUTPUT)
    assert info["state"] == "not running"          # the nested `state` line is ignored
    assert info["runs"] == "3" and info["last exit code"] == "0"
    assert info["run interval"] == "300 seconds"


# --- install / uninstall / status ---------------------------------------------

def test_install_and_uninstall_from_the_command_line(tmp_path, db, macos, capsys):
    fake = FakeLaunchctl()
    assert scheduler(["install", "--db", str(db)], home=tmp_path, uid=501, run=fake) == 0
    plist = tmp_path / "Library" / "LaunchAgents" / "local.catalystiq.collector.plist"
    job = plistlib.loads(plist.read_bytes())
    assert job["ProgramArguments"][0] == sys.executable
    assert job["ProgramArguments"][-4:] == ["--db", str(db.resolve()), "--log", str(launchd.log_file(tmp_path))]
    assert ["bootstrap", "gui/501", str(plist)] in fake.calls
    assert fake.subcommands().index("bootout") < fake.subcommands().index("bootstrap")
    assert "Automatic collection is ON" in capsys.readouterr().out

    assert scheduler(["uninstall"], home=tmp_path, uid=501, run=fake) == 0
    assert not plist.exists()
    assert fake.calls[-1] == ["bootout", "gui/501/local.catalystiq.collector"]
    assert "Automatic collection is OFF" in capsys.readouterr().out


def test_install_refuses_a_database_that_is_not_ready(tmp_path, macos, capsys):
    fake = FakeLaunchctl()
    assert scheduler(["install", "--db", str(tmp_path / "missing.db")], home=tmp_path, uid=501, run=fake) == 3
    assert fake.calls == [] and not (tmp_path / "Library").exists()
    assert "Not scheduled" in capsys.readouterr().err


def test_install_refuses_to_poll_faster_than_every_5_minutes(tmp_path, db, macos):
    fake = FakeLaunchctl()
    assert scheduler(["install", "--db", str(db), "--every", "2"], home=tmp_path, uid=501, run=fake) == 2
    assert fake.calls == []


def test_a_job_launchd_refuses_is_reported_and_not_left_behind(tmp_path, db):
    fake = FakeLaunchctl(bootstrap=(5, "", "Bootstrap failed: 5: Input/output error"))
    error = launchd.install(python="py", home=tmp_path, uid=501, db=db, run=fake, sleep=lambda s: None)
    assert "Input/output error" in error
    assert fake.subcommands().count("bootstrap") == 5
    assert not launchd.agent_file(tmp_path).exists()


def test_status_when_on_shows_the_last_run_and_what_was_collected(tmp_path, db, macos, capsys):
    _log_fetches(db, datetime.now(timezone.utc) - timedelta(minutes=3),
                 {"Online_announcements": "ok", "Corporate_action": "stale"})
    fake = FakeLaunchctl(print=(0, PRINT_OUTPUT, ""))
    scheduler(["install", "--db", str(db)], home=tmp_path, uid=501, run=fake)
    capsys.readouterr()
    assert scheduler(["status"], home=tmp_path, uid=501, run=fake) == 0
    out = capsys.readouterr().out
    assert "Automatic collection: ON, every 5 minutes while this Mac is awake" in out
    assert "Last run: finished normally (3 runs since it was turned on)" in out
    assert "Last collected: 3 min ago" in out
    assert "Corporate_action stale, Online_announcements ok" in out
    assert "stale = NSE hasn't rebuilt that feed" in out
    assert "New items stored in the last 24 hours: 4" in out


def test_status_when_off(tmp_path, db, macos, capsys):
    fake = FakeLaunchctl(print=(113, "", 'Could not find service "local.catalystiq.collector"'))
    assert scheduler(["status", "--db", str(db)], home=tmp_path, uid=501, run=fake) == 0
    out = capsys.readouterr().out
    assert "Automatic collection: OFF" in out and "python3 -m catalystiq.scheduler install" in out
    assert "Last collected: never" in out


@pytest.mark.parametrize("minutes, text", [(0, "just now"), (4, "4 min ago"), (60, "1 h ago"),
                                           (135, "2 h 15 min ago"), (60 * 72, "3 days ago")])
def test_ago(minutes, text):
    assert launchd.ago(timedelta(minutes=minutes, seconds=20)) == text


# --- one scheduled run ----------------------------------------------------------

def test_a_run_hands_the_database_to_the_collector_and_returns_its_exit_code(tmp_path, capsys):
    seen = []

    def collect(argv):
        seen.append(argv)
        return 1

    assert launchd.run_once(collect, tmp_path / "x.db") == 1
    assert seen == [["--db", str(tmp_path / "x.db")]]
    assert "collector run" in capsys.readouterr().out


def test_safety_timer_stops_a_stuck_run(tmp_path, capsys):
    def stuck(argv):
        signal.raise_signal(signal.SIGALRM)        # what the 10-minute timer does
        raise AssertionError("not reached")

    assert launchd.run_once(stuck, tmp_path / "x.db") == 5
    assert signal.alarm(0) == 0                    # the timer is cleared afterwards
    assert "stopped: the run took longer than 10 min" in capsys.readouterr().out


def test_log_moves_aside_once_it_gets_large(tmp_path):
    log = tmp_path / "collector.log"
    log.write_text("x" * 2000)
    assert launchd.rotate(log, max_bytes=5000) is False and log.exists()
    assert launchd.rotate(log, max_bytes=1000) is True
    assert not log.exists() and (tmp_path / "collector.log.1").read_text() == "x" * 2000
    assert launchd.rotate(tmp_path / "missing.log") is False


# --- one run per database ---------------------------------------------------------

def test_one_collector_run_per_database(tmp_path):
    db = tmp_path / "x.db"
    with run_lock(db):
        with pytest.raises(CollectorBusy):
            with run_lock(db, wait_s=0.3, poll_s=0.1):
                pass
    with run_lock(db):                             # released afterwards
        pass
    assert lock_path(config.DB_PATH).parent == config.DB_PATH.parent    # data/, which git ignores


def test_collector_skips_without_touching_a_database_in_use(db, capsys):
    before = db.read_bytes()
    with run_lock(db):
        assert collector_cli.main(["--db", str(db), "--feeds", "Online_announcements"]) == 4
    assert "skipped" in capsys.readouterr().err
    assert db.read_bytes() == before
