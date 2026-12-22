"""Where alerts go: a notification on this Mac and, if you set it up, a message from your own Telegram bot.

The bot's token stays in .env (never in git). It is part of Telegram's web address, so errors here never repeat the
address, and nothing prints it.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Protocol

import requests

from .rules import Alert

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
TOKEN, CHAT_ID = "CATALYSTIQ_TELEGRAM_TOKEN", "CATALYSTIQ_TELEGRAM_CHAT_ID"
TIMEOUT_S = 20
TELEGRAM_LIMIT = 4000                  # Telegram refuses messages over 4096 characters


class DeliveryError(Exception):
    """A channel could not deliver. The message is safe to print."""


class Channel(Protocol):
    name: str

    def send(self, alerts: list[Alert]) -> None: ...


def settings(env_file: Path | None = None, environ: dict[str, str] | None = None) -> dict[str, str]:
    """The two Telegram settings, from the environment or else from .env (NAME=value lines)."""
    found: dict[str, str] = {}
    path = env_file or ENV_FILE
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() in (TOKEN, CHAT_ID):
                found[name.strip()] = value.strip().strip("'\"")
    environ = os.environ if environ is None else environ
    found.update({name: environ[name] for name in (TOKEN, CHAT_ID) if environ.get(name)})
    return {name: value for name, value in found.items() if value}


class MacNotification:
    name = "mac"
    # The texts are passed as arguments, never pasted into the script, so a filing's wording cannot act as code.
    SCRIPT = ("on run argv", 'display notification (item 2 of argv) with title "CatalystIQ" subtitle (item 1 of argv)',
              "end run")

    def __init__(self, run: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        self._run = run

    def send(self, alerts: list[Alert]) -> None:
        if len(alerts) == 1:
            heading, text = alerts[0].title, alerts[0].body
        else:
            heading, text = f"{len(alerts)} new alerts", "\n".join(a.title for a in alerts)
        command = ["osascript", *(part for line in self.SCRIPT for part in ("-e", line)), heading, text]
        try:
            done = self._run(command, capture_output=True, text=True, timeout=TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeliveryError(f"the Mac notification failed ({type(exc).__name__})") from None
        if done.returncode:
            raise DeliveryError(f"the Mac notification failed: {done.stderr.strip()[:200]}")


def messages(alerts: list[Alert], limit: int = TELEGRAM_LIMIT) -> list[str]:
    """The alerts as text, in as few messages as fit."""
    out: list[str] = []
    for a in alerts:
        text = "\n".join(part for part in (a.title, a.body, a.link) if part)[:limit]
        if out and len(out[-1]) + 2 + len(text) <= limit:
            out[-1] += "\n\n" + text
        else:
            out.append(text)
    return out


class Telegram:
    name = "telegram"

    def __init__(self, token: str, chat_id: str = "", post: Callable[..., requests.Response] = requests.post):
        self._token, self._chat_id, self._post = token, chat_id, post

    def _call(self, method: str, payload: dict) -> list | dict:
        try:
            reply = self._post(f"https://api.telegram.org/bot{self._token}/{method}", json=payload, timeout=TIMEOUT_S)
            answer = reply.json()
        except (requests.RequestException, ValueError) as exc:      # the exception's own text holds the address
            raise DeliveryError(f"Telegram could not be reached ({type(exc).__name__})") from None
        if not answer.get("ok"):
            raise DeliveryError(f"Telegram refused: {str(answer.get('description'))[:200]}")
        return answer["result"]

    def send(self, alerts: list[Alert]) -> None:
        for text in messages(alerts):
            self._call("sendMessage", {"chat_id": self._chat_id, "text": text,
                                       "link_preview_options": {"is_disabled": True}})

    def chats(self) -> dict[int, str]:
        """Who has written to the bot lately: {chat id: name}. You need yours once, for .env."""
        found = {}
        for update in self._call("getUpdates", {"allowed_updates": ["message"]}):
            chat = update.get("message", {}).get("chat", {})
            if "id" in chat:
                found[chat["id"]] = chat.get("first_name") or chat.get("title") or "no name"
        return found


def channels(env: dict[str, str], platform: str = sys.platform) -> list[Channel]:
    """Every channel that is ready to use."""
    ready: list[Channel] = [MacNotification()] if platform == "darwin" else []
    if TOKEN in env and CHAT_ID in env:
        ready.append(Telegram(env[TOKEN], env[CHAT_ID]))
    return ready
