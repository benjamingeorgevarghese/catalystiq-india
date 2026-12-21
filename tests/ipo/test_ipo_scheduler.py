"""Phase I1b: the IPO watcher's own launchd job.

launchctl is never really called: every call goes to FakeLaunchctl, and a guard fails any
test that would reach the real one. Job files go to a temporary home folder.
"""
from __future__ import annotations

import os
import plistlib
import signal
import subprocess
import sys
import time
from datetime import date
from types import SimpleNamespace

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.collectors.nse_announcements.runlock import run_lock
from catalystiq.ipo import config, scheduler
from catalystiq.ipo.__main__ import main

from .conftest import OFFER_URL, Clock, FakeFetcher

PRE = (23, 55)
SERVICE = "gui/501/local.catalystiq.ipo-watcher"
PRINT_SAMPLE = (f"{SERVICE} = {{\n\tactive count = 0\n\tpath = /tmp/x.plist\n\ttype = LaunchAgent\n"
                "\tstate = not running\n\n\tprogram = /usr/bin/python3\n\targuments = {\n\t\t/usr/bin/python3\n"
                "\t\tstate = nested\n\t}\n\n\truns = 3\n\tlast exit code = 0\n}\n")


@pytest.fixture(autouse=True)
def never_the_real_launchd(monkeypatch, tmp_path):
    """No test may reach the real launchctl or the real ~/Library."""
    real = scheduler._launchctl

    def guarded(run, *args):
        assert run is not subprocess.run, f"a test tried to run the real launchctl {args}"
        return real(run, *args)

    monkeypatch.setattr(scheduler, "_launchctl", guarded)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


class FakeLaunchctl:
    def __init__(self, *, loaded: str | None = None, bootstrap_fails: int = 0):
        self.calls: list[list[str]] = []
        self.loaded, self.bootstrap_fails = loaded, bootstrap_fails

    def __call__(self, cmd, **kwargs):
        assert cmd[0] == "launchctl" and kwargs == {"capture_output": True, "text": True}
        self.calls.append(cmd[1:])
        verb = cmd[1]
        if verb == "bootstrap":
            if self.bootstrap_fails:
                self.bootstrap_fails -= 1
                return subprocess.CompletedProcess(cmd, 5, "", "Bootstrap failed: 5: Input/output error")
            self.loaded = PRINT_SAMPLE
        elif verb == "bootout":
            was_loaded, self.loaded = self.loaded is not None, None
            return subprocess.CompletedProcess(cmd, 0 if was_loaded else 3, "", "")
        elif verb == "print":
            if self.loaded is None:
                return subprocess.CompletedProcess(cmd, 113, "", "Could not find service")
            return subprocess.CompletedProcess(cmd, 0, self.loaded, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


# --- the job definition ----------------------------------------------------------

def test_the_job_definition(tmp_path):
    db, log = tmp_path / "ipo.db", tmp_path / "ipo-watcher.log"
    job = scheduler.build_job("/usr/bin/python3", db=db, log=log, pre_midnight=PRE)
    assert job["Label"] == "local.catalystiq.ipo-watcher"
    assert job["ProgramArguments"] == ["/usr/bin/python3", "-m", "catalystiq.ipo", "--db", str(db),
                                       "schedule", "run", "--log", str(log)]
    assert job["WorkingDirectory"] == str(config.ROOT)
    assert job["StartCalendarInterval"] == [{"Minute": 0}, {"Minute": 15}, {"Minute": 30}, {"Minute": 45},
                                            {"Hour": 23, "Minute": 55}]
    assert job["RunAtLoad"] is True and job["ProcessType"] == "Background"
    assert job["StandardOutPath"] == job["StandardErrorPath"] == str(log)
    assert plistlib.loads(plistlib.dumps(job)) == job
    assert scheduler.job_db(job) == db and scheduler.job_db(None) is None


def test_a_pre_midnight_time_on_a_quarter_hour_adds_no_entry():
    assert scheduler.calendar((18, 30)) == [{"Minute": m} for m in (0, 15, 30, 45)]


@pytest.fixture
def local_zone():
    saved = os.environ.get("TZ")

    def use(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    yield use
    if saved is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = saved
    time.tzset()


def test_the_pre_midnight_run_follows_the_macs_time_zone(local_zone):
    on = date(2026, 12, 16)
    local_zone("Asia/Kolkata")
    assert scheduler.pre_midnight_local(on) == (23, 55)
    local_zone("UTC")
    assert scheduler.pre_midnight_local(on) == (18, 25)
    local_zone("America/New_York")
    assert scheduler.pre_midnight_local(on) == (13, 25)


# --- install, uninstall, status ----------------------------------------------------

def test_install_and_uninstall(tmp_path):
    home, fake = tmp_path / "home", FakeLaunchctl()
    plist = home / "Library" / "LaunchAgents" / "local.catalystiq.ipo-watcher.plist"
    assert scheduler.install(python="/usr/bin/python3", home=home, uid=501, db=tmp_path / "ipo.db",
                             run=fake, pre_midnight=PRE) is None
    assert plist.exists() and scheduler.read_job(home)["Label"] == scheduler.LABEL
    assert scheduler.log_file(home).parent.is_dir()
    assert fake.calls == [["bootout", SERVICE], ["enable", SERVICE], ["bootstrap", "gui/501", str(plist)]]
    assert scheduler.job_state(fake, 501)["runs"] == "3"
    assert scheduler.uninstall(home=home, uid=501, run=fake) is True
    assert not plist.exists() and scheduler.job_state(fake, 501) is None
    assert scheduler.uninstall(home=home, uid=501, run=fake) is False


def test_install_retries_launchd_then_gives_up_cleanly(tmp_path):
    home = tmp_path / "home"
    fake = FakeLaunchctl(bootstrap_fails=2)
    assert scheduler.install(python="p", home=home, uid=501, db=tmp_path / "ipo.db", run=fake,
                             sleep=lambda s: None, pre_midnight=PRE) is None
    assert [c[0] for c in fake.calls].count("bootstrap") == 3

    fake = FakeLaunchctl(bootstrap_fails=99)
    error = scheduler.install(python="p", home=home, uid=501, db=tmp_path / "ipo.db", run=fake,
                              sleep=lambda s: None, pre_midnight=PRE)
    assert "Bootstrap failed" in error
    assert [c[0] for c in fake.calls].count("bootstrap") == 5
    assert not scheduler.agent_file(home).exists()        # no half-installed job left behind


def test_parse_print_reads_only_top_level_lines():
    info = scheduler.parse_print(PRINT_SAMPLE)
    assert info["state"] == "not running" and info["runs"] == "3" and info["last exit code"] == "0"


def test_status_text(tmp_path):
    log = tmp_path / "ipo-watcher.log"
    off = scheduler.status_text(job=None, state=None, health_summary="Feed health: warning", log=log)
    assert off.startswith("Automatic IPO collection: OFF") and "schedule install" in off
    half = scheduler.status_text(job={"Label": scheduler.LABEL}, state=None, health_summary=None, log=log)
    assert "hasn't loaded it" in half
    on = scheduler.status_text(job={}, state={"state": "running", "runs": "1", "last exit code": "4"},
                               health_summary="Feed health: healthy", log=log)
    assert "ON, at :00, :15, :30 and :45 plus 23:55 IST" in on and "in progress" in on
    assert "Last run: skipped: the IPO database was in use (another run or the test suite) (1 run since" in on
    fresh = scheduler.status_text(job={}, state={"last exit code": "(never exited)"}, health_summary=None, log=log)
    assert "No run has finished yet." in fresh


# --- one scheduled run ---------------------------------------------------------------

def test_rotate(tmp_path):
    log = tmp_path / "ipo-watcher.log"
    assert scheduler.rotate(log) is False                 # no log yet
    log.write_bytes(b"x" * 10)
    assert scheduler.rotate(log, max_bytes=10) is False and log.exists()
    log.write_bytes(b"x" * 11)
    assert scheduler.rotate(log, max_bytes=10) is True
    assert not log.exists() and (tmp_path / "ipo-watcher.log.1").read_bytes() == b"x" * 11


def test_run_once_rotates_then_runs(tmp_path):
    log = tmp_path / "ipo-watcher.log"
    log.write_bytes(b"x" * (scheduler.LOG_MAX_BYTES + 1))
    assert scheduler.run_once(lambda: 1, log) == 1
    assert (tmp_path / "ipo-watcher.log.1").exists() and not log.exists()


def test_the_safety_timer_stops_a_stuck_run(capsys):
    def stuck() -> int:
        while True:
            time.sleep(0.01)

    before = signal.getsignal(signal.SIGALRM)
    assert scheduler.run_once(stuck, None, watchdog_s=1, now=Clock()) == 5
    assert "IST  stopped: the run took longer than" in capsys.readouterr().out
    assert signal.getsignal(signal.SIGALRM) is before and signal.alarm(0) == 0


@pytest.fixture
def cli(tmp_path, real_feeds):
    ns = SimpleNamespace(clock=Clock(), fetcher=FakeFetcher(real_feeds), db=tmp_path / "ipo.db",
                         home=tmp_path / "home", launchctl=FakeLaunchctl(), log=tmp_path / "ipo-watcher.log")

    def run(*argv):
        return main(["--db", str(ns.db), "--backup-dir", str(tmp_path / "backups"), *argv],
                    fetcher_factory=lambda: ns.fetcher, now=ns.clock, home=ns.home, uid=501, run=ns.launchctl)

    ns.run = run
    return ns


def test_a_scheduled_run_writes_one_timestamped_line_per_feed(cli, capsys):
    assert cli.run("migrate", "--create") == 0
    capsys.readouterr()
    assert cli.run("schedule", "run", "--log", str(cli.log)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:5] for line in lines] == [
        ["2026-12-15", "23:31:00", "IST", "Offer_Documents", "ok"],
        ["2026-12-15", "23:31:00", "IST", "Circulars", "ok"]]
    cli.fetcher.responses[OFFER_URL] = FeedFetchError("connection failed: timed out")
    cli.clock.advance(minutes=15)
    assert cli.run("schedule", "run") == 1
    assert "network: connection failed: timed out" in capsys.readouterr().out


def test_a_scheduled_run_skips_when_busy_and_refuses_a_missing_database(cli, capsys):
    assert cli.run("schedule", "run") == 3
    assert "IST  did not start: IPO database not ready" in capsys.readouterr().out
    cli.run("migrate", "--create")
    capsys.readouterr()
    with run_lock(cli.db):
        assert cli.run("schedule", "run") == 4
    assert "IST  skipped: the IPO database is in use" in capsys.readouterr().out
    assert cli.fetcher.calls == []                      # a skipped run sends nothing


def test_a_scheduled_run_shows_a_paused_feed(cli, capsys):
    cli.run("migrate", "--create")
    cli.fetcher.responses[OFFER_URL] = FeedFetchError("HTTP 403 Forbidden", http_status=403)
    for _ in range(3):
        cli.run("schedule", "run")
        cli.clock.advance(minutes=15)
    capsys.readouterr()
    assert cli.run("schedule", "run") == 0
    out = capsys.readouterr().out
    assert "Offer_Documents  paused: NSE refused it 3 times in a row" in out
    assert cli.fetcher.calls.count(OFFER_URL) == 3


def test_schedule_install_status_uninstall(cli, capsys, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")        # launchctl is faked, so this runs on any system
    assert cli.run("schedule", "install") == 3            # no IPO database yet: not scheduled
    assert "Not scheduled" in capsys.readouterr().err
    assert not scheduler.agent_file(cli.home).exists() and cli.launchctl.calls == []

    cli.run("migrate", "--create")
    assert cli.run("schedule", "install") == 0
    assert "Automatic IPO collection is ON" in capsys.readouterr().out
    assert scheduler.job_db(scheduler.read_job(cli.home)) == cli.db.resolve()

    assert cli.run("schedule", "status") == 0
    out = capsys.readouterr().out
    assert "Automatic IPO collection: ON" in out and "Last run: finished normally (3 runs since" in out
    assert "Feed health: warning (Offer_Documents not running, Circulars not running)" in out

    assert cli.run("schedule", "uninstall") == 0
    assert "Automatic IPO collection is OFF" in capsys.readouterr().out
    assert cli.run("schedule", "status") == 0
    assert "Automatic IPO collection: OFF" in capsys.readouterr().out
    assert cli.run("schedule", "uninstall") == 0
    assert "already off" in capsys.readouterr().out


def test_install_refused_when_launchd_refuses(cli, capsys, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(scheduler, "BOOTSTRAP_RETRY_WAIT_S", 0)
    cli.run("migrate", "--create")
    cli.launchctl.bootstrap_fails = 99
    assert cli.run("schedule", "install") == 1
    assert "launchd refused the job" in capsys.readouterr().err
    assert not scheduler.agent_file(cli.home).exists()


def test_schedule_needs_macos(cli, capsys, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert cli.run("schedule", "install") == 1
    assert "only exists on macOS" in capsys.readouterr().err
    assert cli.launchctl.calls == []


# --- isolation from the collector's job ----------------------------------------------

def test_the_ipo_job_is_separate_from_the_collector_job(tmp_path):
    from catalystiq.scheduler import launchd as collector

    home = tmp_path / "home"
    assert scheduler.LABEL != collector.LABEL
    assert scheduler.agent_file(home) != collector.agent_file(home)
    assert scheduler.log_file(home) != collector.log_file(home)
    fake = FakeLaunchctl()
    scheduler.install(python="p", home=home, uid=501, db=tmp_path / "ipo.db", run=fake, pre_midnight=PRE)
    scheduler.job_state(fake, 501)
    scheduler.uninstall(home=home, uid=501, run=fake)
    assert fake.calls and not any(collector.LABEL in " ".join(call) for call in fake.calls)
    arguments = " ".join(scheduler.build_job("p", db=tmp_path / "ipo.db", log=tmp_path / "l", pre_midnight=PRE)
                         ["ProgramArguments"])
    assert "catalystiq.scheduler" not in arguments and "catalystiq.collectors" not in arguments
