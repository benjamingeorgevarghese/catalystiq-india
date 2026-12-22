"""Sending: safe with any wording, and the bot's token never shows up anywhere."""
from __future__ import annotations

import subprocess
import sys
import traceback

import pytest
import requests

from catalystiq.alerts import deliver as D
from catalystiq.alerts.rules import Alert

TOKEN = "123456:SECRET-token"
ONE = Alert("k", "GOLDBEES is 11.0% below your buy price", "Worth ₹89.00 a unit", "https://nsearchives.nseindia.com/x")
HOSTILE = Alert("h", 'X" & (do shell script "rm -rf ~") & "', "end run")


class FakeOsascript:
    def __init__(self, code=0, error=""):
        self.calls, self.code, self.error = [], code, error

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        return subprocess.CompletedProcess(command, self.code, "", self.error)


class FakeTelegram:
    def __init__(self, answer=None, error=None):
        self.calls, self.answer, self.error = [], answer or {"ok": True, "result": {}}, error

    def __call__(self, url, json, timeout):
        self.calls.append((url, json))
        if self.error:
            raise self.error
        reply = requests.Response()
        reply.status_code, reply._content = 200, __import__("json").dumps(self.answer).encode()
        return reply


# ---------------------------------------------------------------- Mac
def test_a_filings_wording_never_becomes_part_of_the_script():
    osascript = FakeOsascript()
    D.MacNotification(osascript).send([HOSTILE])
    [command] = osascript.calls
    script, arguments = command[:7], command[7:]
    assert script == ["osascript", "-e", "on run argv", "-e", D.MacNotification.SCRIPT[1], "-e", "end run"]
    assert arguments == [HOSTILE.title, HOSTILE.body]


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_macos_accepts_the_script_and_keeps_the_rupee_sign(tmp_path):
    """Compiles the real script and passes real arguments, without showing a notification."""
    lines = [part for line in D.MacNotification.SCRIPT for part in ("-e", line)]
    assert subprocess.run(["osacompile", "-o", str(tmp_path / "x.scpt"), *lines]).returncode == 0
    echo = subprocess.run(["osascript", "-e", "on run argv", "-e", "return item 1 of argv", "-e", "end run", "₹89"],
                          capture_output=True, text=True)
    assert echo.stdout.strip() == "₹89"


def test_several_alerts_make_one_notification():
    osascript = FakeOsascript()
    D.MacNotification(osascript).send([ONE, HOSTILE])
    assert osascript.calls[0][7:] == ["2 new alerts", f"{ONE.title}\n{HOSTILE.title}"]


def test_a_failed_notification_is_an_error():
    with pytest.raises(D.DeliveryError, match="not allowed"):
        D.MacNotification(FakeOsascript(1, "not allowed")).send([ONE])

    def missing(*args, **kwargs):
        raise FileNotFoundError("osascript")
    with pytest.raises(D.DeliveryError, match="FileNotFoundError"):
        D.MacNotification(missing).send([ONE])


# ---------------------------------------------------------------- Telegram
def test_telegram_gets_plain_text_with_the_link():
    post = FakeTelegram()
    D.Telegram(TOKEN, "42", post).send([ONE])
    [(url, payload)] = post.calls
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert payload["chat_id"] == "42" and payload["text"] == f"{ONE.title}\n{ONE.body}\n{ONE.link}"
    assert "parse_mode" not in payload                                          # so no wording can act as formatting


@pytest.mark.parametrize("post, says", [
    (FakeTelegram(error=requests.ConnectionError(f"no route to api.telegram.org/bot{TOKEN}/x")), "ConnectionError"),
    (FakeTelegram(answer={"ok": False, "description": "Unauthorized"}), "Unauthorized")])
def test_errors_never_show_the_token(post, says):
    with pytest.raises(D.DeliveryError, match=says) as error:
        D.Telegram(TOKEN, "42", post).send([ONE])
    assert TOKEN not in "".join(traceback.format_exception(error.value))          # what a log would show


def test_long_lists_are_split_between_alerts():
    alerts = [Alert(str(i), f"title {i}", "x" * 90) for i in range(10)]
    parts = D.messages(alerts, limit=250)
    assert len(parts) == 5 and all(len(p) <= 250 for p in parts)
    assert "\n\n".join(parts) == "\n\n".join(f"{a.title}\n{a.body}" for a in alerts)      # nothing lost
    assert D.messages([Alert("k", "t", "x" * 900)], limit=250) == [("t\n" + "x" * 900)[:250]]


def test_finds_who_wrote_to_the_bot():
    post = FakeTelegram({"ok": True, "result": [{"message": {"chat": {"id": 42, "first_name": "Asha"}}}, {"poll": {}},
                                                {"message": {"chat": {"id": 42, "first_name": "Asha"}}}]})
    assert D.Telegram(TOKEN, post=post).chats() == {42: "Asha"}


# ---------------------------------------------------------------- which channels
def test_settings_come_from_env_and_the_environment_wins(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"# notes\nOTHER=1\n{D.TOKEN} = '{TOKEN}'\n{D.CHAT_ID}=\n", encoding="utf-8")
    assert D.settings(env, {}) == {D.TOKEN: TOKEN}                              # an empty value is not a setting
    assert D.settings(env, {D.TOKEN: "other", D.CHAT_ID: "42"}) == {D.TOKEN: "other", D.CHAT_ID: "42"}
    assert D.settings(tmp_path / "none", {}) == {}


@pytest.mark.parametrize("env, platform, names", [
    ({}, "darwin", ["mac"]), ({}, "linux", []), ({D.TOKEN: "t"}, "darwin", ["mac"]),
    ({D.TOKEN: "t", D.CHAT_ID: "42"}, "darwin", ["mac", "telegram"])])
def test_only_ready_channels_are_used(env, platform, names):
    assert [c.name for c in D.channels(env, platform)] == names
