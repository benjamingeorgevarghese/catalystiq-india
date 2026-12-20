"""`python3 -m catalystiq.ipo docs ...`, on temporary databases and folders only."""
from __future__ import annotations

import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.collectors.nse_announcements.runlock import run_lock
from catalystiq.ipo import __main__ as cli
from catalystiq.ipo.__main__ import main
from catalystiq.ipo.docs.store import sha256_of

from .conftest import Clock, FakeFetcher
from .pdfs import make_pdf, make_zip

BASE = "https://nsearchives.nseindia.com/corporate/"
ADV_MEHTA = BASE + "ADV_INE1FZX01016_14DEC2026.pdf"            # document 6, issue 1
ADV_MILESTONE = BASE + "ADV_INE1V5E01021_14DEC2026.pdf"        # document 7, issue 2
PDF = make_pdf(["PRICE BAND: Rs 100 to Rs 110 per equity share", ""])


@pytest.fixture
def env(tmp_path, real_feeds, monkeypatch):
    monkeypatch.setattr(cli, "LOCK_WAIT_S", 0)
    clock, feeds, sleeps = Clock(), FakeFetcher(real_feeds), []
    docs = FakeFetcher({})
    db = tmp_path / "ipo.db"

    def run(*argv):
        return main(["--db", str(db), "--backup-dir", str(tmp_path / "backups"), *argv],
                    fetcher_factory=lambda: feeds, document_fetcher_factory=lambda: docs, now=clock,
                    sleep=sleeps.append)

    return {"run": run, "db": db, "docs": docs, "sleeps": sleeps, "tmp": tmp_path, "clock": clock}


@pytest.fixture
def watched(env, capsys):
    assert env["run"]("migrate", "--create") == 0
    assert env["run"]("watch") == 0
    capsys.readouterr()
    return env


def test_docs_commands_need_the_database(env, capsys):
    assert env["run"]("docs", "list") == 3
    assert env["run"]("docs", "fetch", "--document", "6") == 3
    assert "migrate --create" in capsys.readouterr().err and env["docs"].calls == []


def test_docs_list_shows_every_registered_document_and_nothing_is_downloaded_by_watch(watched, capsys):
    assert watched["run"]("docs", "list") == 0
    out = capsys.readouterr().out
    assert out.count("not downloaded") == 17
    assert "Mehta Hitech Industries Limited" in out and "advertisement" in out and "14-Dec-2026" in out
    assert watched["docs"].calls == [] and not (watched["tmp"] / "ipo_files").exists()
    assert watched["run"]("docs", "list", "--issue", "3") == 0
    assert capsys.readouterr().out.count("not downloaded") == 3


def test_fetching_named_documents_stores_them_beside_the_database_and_reads_their_pages(watched, capsys):
    watched["docs"].responses.update({ADV_MEHTA: PDF, ADV_MILESTONE: PDF})
    assert watched["run"]("docs", "fetch", "--document", "6", "--document", "7") == 0
    out = capsys.readouterr().out
    assert out.count("stored: PDF") == 2 and out.count("Pages read") == 1    # identical bytes: one file, read once
    assert "2 pages (1 without text), no page labels in the PDF" in out
    assert watched["docs"].calls == [ADV_MEHTA, ADV_MILESTONE] and watched["sleeps"] == [5.0]
    assert sorted(p.name for p in (watched["tmp"] / "ipo_files").iterdir()) == [f"{sha256_of(PDF)}.pdf"]
    assert watched["run"]("docs", "list", "--issue", "1") == 0
    assert "PDF 0 KB" not in (listing := capsys.readouterr().out) and "2 pages, 1 without text" in listing


def test_fetching_an_issue_takes_all_of_its_documents(watched, capsys):
    watched["docs"].responses.update({
        BASE + "ADV_INE732W01014_15DEC2026.pdf": PDF,
        "https://nsearchives.nseindia.com/content/circulars/CML77967.pdf": make_pdf(["Listing notice"]),
        "https://nsearchives.nseindia.com/content/circulars/CML77987.zip": make_zip({"notice.pdf": make_pdf(["x"])}),
    })
    code = watched["run"]("docs", "fetch", "--issue", "3")
    out = capsys.readouterr().out
    assert code == 0, out
    assert len(watched["docs"].calls) == 3 and watched["sleeps"] == [5.0, 5.0]
    assert "1 PDF(s) among 1 zip entries" in out


def test_refused_requests_send_nothing(watched, capsys):
    assert watched["run"]("docs", "fetch", "--document", "999") == 2
    assert "no document #999" in capsys.readouterr().err
    assert watched["run"]("docs", "fetch", "--issue", "999") == 2
    assert "no issue #999" in capsys.readouterr().err
    assert watched["docs"].calls == []


def test_a_failed_download_is_reported_and_exits_1(watched, capsys):
    watched["docs"].responses.update({ADV_MEHTA: FeedFetchError("HTTP 403", 403), ADV_MILESTONE: PDF})
    assert watched["run"]("docs", "fetch", "--document", "6", "--document", "7") == 1
    out = capsys.readouterr().out
    assert "FAILED (http): HTTP 403" in out and "not sent" in out and "Stopped: NSE refused" in out
    assert watched["run"]("docs", "fetch", "--document", "7") == 1
    assert "Nothing was sent: NSE refused a download" in capsys.readouterr().out
    assert watched["docs"].calls == [ADV_MEHTA]


def test_docs_commands_wait_for_each_other_but_not_for_the_watcher(watched, capsys):
    watched["docs"].responses.update({ADV_MEHTA: PDF})
    with run_lock(f"{watched['db']}.docs"):
        assert watched["run"]("docs", "fetch", "--document", "6") == 4
        assert watched["run"]("migrate") == 4                       # migrate takes both locks
        assert watched["run"]("watch") == 0                         # the watcher is never held up
    with run_lock(watched["db"]):
        assert watched["run"]("docs", "fetch", "--document", "6") == 0
    assert watched["docs"].calls == [ADV_MEHTA]
    assert watched["run"]("docs", "fetch", "--document", "6") == 0          # already stored: no request
    assert "already stored" in capsys.readouterr().out and watched["docs"].calls == [ADV_MEHTA]


def test_the_real_database_s_document_lock_is_held_during_tests(capsys, monkeypatch):
    monkeypatch.setattr(cli, "LOCK_WAIT_S", 0)

    def must_not_build():
        raise AssertionError("the document fetcher was built: a real download started during the tests")

    assert main(["docs", "fetch", "--document", "6"], document_fetcher_factory=must_not_build) == 4
    assert "in use by another IPO run" in capsys.readouterr().err


def test_the_scheduled_watcher_does_not_load_the_document_code():
    """`schedule run` imports catalystiq.ipo.__main__; a missing or broken PDF library must never stop the feeds."""
    root = Path(__file__).resolve().parents[2]
    probe = ("import sys, catalystiq.ipo.__main__; "
             "print(sorted(m for m in sys.modules if m == 'pypdf' or m.startswith('catalystiq.ipo.docs')))")
    out = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# ---------------------------------------------------------------- step B: details from the stored pages
# A test PDF in the wording of the Milestone Gears notice (its PDF prints the rupee sign as a backtick).
NOTICE = make_pdf(["OFFER PRICE: `222 PER EQUITY SHARE OF FACE VALUE OF `2 EACH",
                   "BID/OFFER OPENED ON TUESDAY, DECEMBER 8, 2026\nBID/OFFER CLOSED ON THURSDAY, DECEMBER 10, 2026"])


def test_fetching_reads_the_details_and_details_shows_each_with_its_page(watched, capsys):
    watched["docs"].responses.update({ADV_MILESTONE: NOTICE})
    assert watched["run"]("details", "--issue", "2") == 0
    assert "#7: not downloaded" in capsys.readouterr().out
    fetched_at = watched["clock"]()
    assert watched["run"]("docs", "fetch", "--document", "7") == 0
    out = capsys.readouterr().out
    assert "Details read by rules v1" in out and "#7 Milestone Gears Limited (advertisement, issue #2): 4 details" in out
    assert watched["run"]("details", "--issue", "2") == 0
    out = capsys.readouterr().out
    for line in ("Offer price (final)    ₹222", "Face value             ₹2", "Bids open              Tue 08-Dec-2026",
                 "Bids close             Thu 10-Dec-2026", "#7 p.2", "“BID/OFFER CLOSED ON THURSDAY, DECEMBER 10, 2026”"):
        assert line in out, line
    at = fetched_at.astimezone(cli.config.EXCHANGE_TZ).replace(second=0, microsecond=0) - timedelta(minutes=1)
    assert watched["run"]("details", "--issue", "2", "--at", at.strftime("%Y-%m-%d %H:%M")) == 0
    assert "No details were known at that time." in capsys.readouterr().out


def test_docs_extract_reads_only_what_the_current_rules_have_not_read(watched, capsys):
    watched["docs"].responses.update({ADV_MILESTONE: NOTICE})
    assert watched["run"]("docs", "fetch", "--document", "7") == 0
    capsys.readouterr()
    assert watched["run"]("docs", "extract") == 0
    assert "nothing new to read" in capsys.readouterr().out
    assert watched["run"]("docs", "extract", "--issue", "2") == 0
    assert watched["run"]("docs", "extract", "--issue", "999") == 2
    assert "no issue #999" in capsys.readouterr().err
    assert watched["run"]("docs", "extract", "--document", "999") == 2
    assert "no document #999" in capsys.readouterr().err
    with run_lock(f"{watched['db']}.docs"):
        assert watched["run"]("docs", "extract") == 4


def test_details_and_upcoming_refuse_bad_input(watched, capsys):
    assert watched["run"]("details", "--issue", "999") == 2
    assert "no issue #999" in capsys.readouterr().err
    assert watched["run"]("details", "--issue", "2", "--at", "yesterday") == 2
    assert "is not a time" in capsys.readouterr().err
    assert watched["run"]("upcoming", "--days", "-1") == 2
    assert watched["run"]("upcoming") == 0
    assert "from checked document details only" in capsys.readouterr().out
