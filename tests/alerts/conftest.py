"""Builders for the alert tests. Real NSE wording, invented holdings; no network, no notifications, no real files."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
import requests

from catalystiq.alerts.deliver import DeliveryError
from catalystiq.collectors.nse_announcements.parser import parse_feed
from catalystiq.database import AnnouncementRepository, connect, create_database
from catalystiq.viewer import queries as Q

GOLD = "NIPPON INDIA ETF GOLD BEES"
INFY = "Infosys Limited"
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=Q.IST)
LIST = f"label,nse_name,kind,quantity,buy_price\nGOLDBEES,{GOLD},fund,10,100\nInfosys,{INFY},share,,\n"
OWN_FILES = [Path(__file__).resolve().parents[2] / "data" / name for name in ("holdings.csv", "alerts.db")]


@pytest.fixture(scope="session", autouse=True)
def your_own_files_are_never_touched_by_tests():
    def state():
        return [hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in OWN_FILES]
    before = state()
    yield
    assert state() == before, "a test changed data/holdings.csv or data/alerts.db"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the network")
    monkeypatch.setattr(requests.sessions.Session, "request", refuse)


class MainDb:
    """A main database in tmp_path, filled through the real parser and repository."""

    def __init__(self, path: Path):
        self.path = path
        create_database(path).close()

    def file(self, company: str, text: str, *, at: datetime = NOW, feed: str = "Online_announcements",
             link: str = "https://nsearchives.nseindia.com/corporate/x.pdf") -> None:
        item = (f"<item><title>{escape(company)}</title><link>{escape(link)}</link>"
                f"<description>{escape(text)}</description><pubDate>{at:%d-%b-%Y %H:%M:%S}</pubDate></item>")
        repo = AnnouncementRepository(connect(self.path))
        for a in parse_feed(f'<rss version="2.0"><channel>{item}</channel></rss>', feed).items:
            repo.record_sighting(a, fetch_id=None, seen_at=at)
        repo.conn.commit()
        repo.conn.close()

    def nav(self, value: str, day: datetime, *, fund: str = GOLD, at: datetime | None = None) -> None:
        """A NAV notice as NSE words it, filed the morning after `day`."""
        self.file(fund, "GOLDBEES   : Nippon Life India Asset Management Limited has informed the Exchange that the "
                        f"Net Asset Value (per unit) of R*Shares Gold BeES as on {day:%B} {day.day}, {day.year} is "
                        f"Rs. {value}. |SUBJECT: Declaration of NAV", at=at or day + timedelta(days=1), link="")


@pytest.fixture
def main_db(tmp_path):
    return MainDb(tmp_path / "main.db")


@pytest.fixture
def paths(tmp_path, main_db):
    """(main database, alerts database, holdings list) for a run."""
    holdings = tmp_path / "holdings.csv"
    holdings.write_text(LIST, encoding="utf-8")
    return main_db.path, tmp_path / "alerts.db", holdings


def notice(title: str, at: datetime, number: int = 49) -> str:
    """One item of BSE's Notices feed, laid out as BSE does."""
    pdf = f"https://www.bseindia.com/downloads/UploadDocs/Notices/{at:%Y%m%d}-{number}/{at:%Y%m%d}-{number}.pdf"
    return (f"<item><title>{escape(title)}</title><link>{pdf}</link><author>BSEIndia</author>"
            f"<pubDate>{format_datetime(at.astimezone(timezone.utc), usegmt=True)}</pubDate><guid>{pdf}</guid></item>")


def notices_feed(*items: str) -> bytes:
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>BSE Notices</title>'
            f"<link>http://www.bseindia.com</link>{''.join(items)}</channel></rss>").encode()


class FakeChannel:
    def __init__(self, name: str = "mac", down: bool = False):
        self.name, self.down, self.got = name, down, []

    def send(self, alerts):
        if self.down:
            raise DeliveryError(f"{self.name} is down")
        self.got += [a.title for a in alerts]
