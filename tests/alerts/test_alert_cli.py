"""The command line, and the launchd job. launchctl is never really called."""
from __future__ import annotations

import plistlib
import subprocess
import sys
from datetime import timedelta

import pytest

from catalystiq.alerts import deliver as D
from catalystiq.alerts import schedule as SCH
from catalystiq.alerts.__main__ import main
from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.collectors.nse_announcements.runlock import run_lock

from .conftest import INFY, LIST, NOW, FakeChannel, notice, notices_feed

PRINT = "gui/501/local.catalystiq.alerts = {\n\tstate = not running\n\truns = 3\n\tlast exit code = 0\n}\n"


@pytest.fixture
def cli(main_db, paths, tmp_path, capsys):
    """Run a command on the temporary files; returns (exit code, output, errors)."""
    main_db.nav("89", NOW - timedelta(days=1))
    main_db.file(INFY, "Infosys Limited has informed the Exchange about a large order |SUBJECT: Orders")

    def call(*argv, **kwargs):
        options = {"channels": [], "env": {}, "now": NOW, "home": tmp_path / "home", "uid": 501, "run": None,
                   "fetch": notices_feed}
        files = ["--db", str(paths[0]), "--alerts-db", str(paths[1]), "--holdings", str(paths[2])]
        code = main([*files, *argv], **{**options, **kwargs})
        out = capsys.readouterr()
        return code, out.out, out.err
    return call


def test_check_says_what_is_watched_and_what_is_not(cli, paths):
    code, out, _ = cli("check", channels=[FakeChannel()])
    assert code == 0 and not paths[1].exists()
    assert "GOLDBEES  ₹89.00 on 21 Dec, 11.0% below your buy price (₹110 down)" in out
    assert "Infosys   filings only; 1 in the last 7 days" in out
    assert "Watched for falls: GOLDBEES." in out and "NOT watched for falls: Infosys." in out
    assert "Alerts go to: this Mac. For your phone:" in out


def test_check_says_whether_the_ipo_feed_can_be_read(cli):
    assert "watched through BSE's feed (not read yet)" in cli("check")[1]
    cli("run")
    assert "watched through BSE's feed (last read 22-Dec-2026 12:00)" in cli("check")[1]

    def refused():
        raise FeedFetchError("HTTP 403", 403)
    cli("run", fetch=refused, now=NOW + timedelta(hours=1))
    assert "NOT watched, BSE's feed could not be read (HTTP 403)" in cli("check")[1]


def test_check_helps_with_a_wrong_name(cli, paths):
    paths[2].write_text(LIST.replace("NIPPON INDIA ETF GOLD BEES", "Nippon Gold BeES"), encoding="utf-8")
    _, out, _ = cli("check")
    assert 'nothing stored yet under "Nippon Gold BeES"' in out and "did you mean: NIPPON INDIA ETF GOLD BEES" in out
    assert "Watched for falls: none." in out and "GOLDBEES. Correct the name in your list." in out


def test_check_points_out_old_values(cli):
    assert "That is old" not in cli("check")[1]
    assert "₹89.00 on 21 Dec" in (out := cli("check", now=NOW + timedelta(days=9))[1]) and "That is old" in out


def test_run_list_and_dry_run(cli, paths):
    assert cli("list")[1] == "No alerts yet.\n"
    code, out, _ = cli("run", "--dry-run")
    assert code == 0 and out.startswith("2 new alerts. Nothing was sent or remembered.")
    assert not paths[1].exists() and not paths[1].with_name("alerts.db.lock").exists()
    mac = FakeChannel()
    assert cli("run", channels=[mac])[:2] == (0, "2026-12-22 12:00 IST  new alerts: 2; sent: mac 2\n"
                                                      "  BSE's feed: 0 notices, 0 about an IPO opening\n")
    code, out, _ = cli("list")
    assert "22-Dec-2026 12:00  sent to: mac" in out and "GOLDBEES is 11.0% below your buy price" in out


def test_ipos_reads_the_feed_now(cli):
    title = "Public issue of SUPREET CHEMICALS LIMITED - Allocation to Anchor Investor"
    code, out, _ = cli("ipos", fetch=lambda: notices_feed(notice(title, NOW), notice("Demat Auction 781", NOW, 6)))
    assert code == 0 and "BSE's feed works: 2 notices today, 1 about an IPO opening next." in out
    assert "IPO opens Wed 23 Dec: SUPREET CHEMICALS LIMITED" in out

    def refused():
        raise FeedFetchError("HTTP 403", 403)
    code, _, err = cli("ipos", fetch=refused)
    assert code == 1 and "BSE's feed could not be read: HTTP 403" in err


def test_a_run_with_nowhere_to_send_says_so(cli):
    assert "new alerts: 2; sent: nowhere to send yet" in cli("run")[1]


def test_exit_codes(cli, paths, tmp_path):
    code, out, _ = cli("run", channels=[FakeChannel(down=True)])
    assert code == 1 and "mac is down. It will be tried again on the next check." in out
    with run_lock(paths[1]):
        assert cli("run")[0] == 4
    paths[2].write_text("nonsense\n", encoding="utf-8")
    code, _, err = cli("run")
    assert code == 2 and "Holdings list:" in err
    assert main(["--db", str(tmp_path / "gone.db"), "--alerts-db", str(paths[1]), "--holdings", str(paths[2]), "check"],
                channels=[], env={}, now=NOW) == 3


def test_test_command_reports_each_channel(cli):
    code, out, _ = cli("test", channels=[FakeChannel(), FakeChannel("telegram", down=True)])
    assert code == 1 and "mac: sent\ntelegram: telegram is down" in out and "Script Editor" in out


def test_telegram_steps(cli, monkeypatch):
    assert "@BotFather" in cli("telegram")[1]
    monkeypatch.setattr(D.Telegram, "chats", lambda self: {})
    assert "send your bot any message" in cli("telegram", env={D.TOKEN: "secret"})[1]
    monkeypatch.setattr(D.Telegram, "chats", lambda self: {42: "Asha"})
    out = cli("telegram", env={D.TOKEN: "secret"})[1]
    assert f"{D.CHAT_ID}=42     (Asha)" in out and "secret" not in out
    assert "is set up" in cli("telegram", env={D.TOKEN: "secret", D.CHAT_ID: "42"})[1]


# ---------------------------------------------------------------- launchd
class FakeLaunchctl:
    def __init__(self, refuses: int = 0):
        self.calls, self.loaded, self.refuses = [], False, refuses

    def __call__(self, command, **kwargs):
        assert command[0] == "launchctl"
        verb = command[1]
        self.calls.append(verb)
        if verb == "bootstrap" and self.refuses:
            self.refuses -= 1
            return subprocess.CompletedProcess(command, 5, "", "Input/output error")
        if verb == "bootstrap":
            self.loaded = True
        if verb == "bootout":
            was, self.loaded = self.loaded, False
            return subprocess.CompletedProcess(command, 0 if was else 3, "", "")
        if verb == "print":
            return subprocess.CompletedProcess(command, 0 if self.loaded else 113, PRINT if self.loaded else "", "")
        return subprocess.CompletedProcess(command, 0, "", "")


def test_schedule_on_and_off(cli, paths, tmp_path):
    launchctl, plist = FakeLaunchctl(), SCH.agent_file(tmp_path / "home")
    mac = {"run": launchctl, "platform": "darwin"}
    assert "OFF" in cli("schedule", "status", **mac)[1]
    code, out, _ = cli("schedule", "install", **mac)
    assert code == 0 and "ON: a check every 15 minutes" in out
    assert launchctl.calls[-3:] == ["bootout", "enable", "bootstrap"]
    job = plistlib.loads(plist.read_bytes())
    assert job["Label"] == "local.catalystiq.alerts" and job["StartInterval"] == 900 and job["RunAtLoad"]
    assert job["ProgramArguments"] == [sys.executable, "-m", "catalystiq.alerts", "--db", str(paths[0]), "--alerts-db",
                                       str(paths[1]), "--holdings", str(paths[2]), "run", "--log",
                                       str(SCH.log_file(tmp_path / "home"))]
    assert "Last check: finished normally" in cli("schedule", "status", **mac)[1]
    assert "are OFF" in cli("schedule", "uninstall", **mac)[1] and not plist.exists()
    assert "already off" in cli("schedule", "uninstall", **mac)[1]


def test_schedule_refuses_what_could_not_work(cli, paths, tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    launchctl = FakeLaunchctl(refuses=99)
    code, _, err = cli("schedule", "install", run=launchctl, platform="darwin")
    assert code == 1 and "Input/output error" in err and not SCH.agent_file(tmp_path / "home").exists()
    assert cli("schedule", "install", platform="linux")[0] == 1
    paths[2].unlink()
    launchctl = FakeLaunchctl()
    assert cli("schedule", "install", run=launchctl, platform="darwin")[0] == 2 and launchctl.calls == []


def test_the_scheduled_run_writes_to_its_log_and_rotates_it(cli, tmp_path):
    log = tmp_path / "alerts.log"
    log.write_bytes(b"x" * (5 * 1024 * 1024 + 1))
    assert cli("run", "--log", str(log), channels=[FakeChannel()])[0] == 0
    assert not log.exists() and (tmp_path / "alerts.log.1").exists()
