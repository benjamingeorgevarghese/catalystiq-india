"""The `python3 -m catalystiq.ipo` command line, on temporary databases only."""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.collectors.nse_announcements.runlock import run_lock
from catalystiq.database import create_database
from catalystiq.ipo.__main__ import main

from .conftest import OFFER_URL, Clock, FakeFetcher


@pytest.fixture
def env(tmp_path, real_feeds):
    clock = Clock()
    fetcher = FakeFetcher(real_feeds)
    db = tmp_path / "ipo.db"

    def run(*argv):
        return main(["--db", str(db), "--backup-dir", str(tmp_path / "backups"), *argv],
                    fetcher_factory=lambda: fetcher, now=clock)

    return {"run": run, "db": db, "clock": clock, "fetcher": fetcher, "tmp": tmp_path}


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_migrate_needs_create_then_is_a_noop(env, capsys):
    assert env["run"]("migrate") == 1
    assert "use --create" in capsys.readouterr().err
    assert not env["db"].exists()
    assert env["run"]("migrate", "--dry-run", "--create") == 0
    assert "DRY RUN" in capsys.readouterr().out and not env["db"].exists()
    assert env["run"]("migrate", "--create") == 0
    out = capsys.readouterr().out
    assert "v0 -> v3: watcher, documents, extraction_runs" in out and "check: integrity_check: ok" in out
    assert env["run"]("migrate") == 0
    assert "nothing to do" in capsys.readouterr().out


def test_commands_before_the_database_exists(env, capsys):
    for argv in (["watch"], ["status"], ["events"], ["issues"], ["flags"], ["snapshot", "list", "--issue", "1"]):
        assert env["run"](*argv) == 3, argv
        assert "migrate --create" in capsys.readouterr().err
    assert env["fetcher"].calls == [] and not env["db"].exists()


def test_watch_and_read_back(env, capsys):
    env["run"]("migrate", "--create")
    capsys.readouterr()
    assert env["run"]("watch") == 0
    out = capsys.readouterr().out
    assert "Offer_Documents  ok    seen=17 new=17 ipo_new=11 events_new=11 malformed=1" in out
    assert "Circulars        ok    seen=32 new=32 ipo_new=6 events_new=6 malformed=0" in out

    assert env["run"]("status") == 0
    out = capsys.readouterr().out
    assert "12 companies, 7 issues, 17 events; 5 companies with a draft offer document on file" in out
    assert "none downloaded" in out and "malformed_item 1" in out

    assert env["run"]("events", "--days", "120") == 0
    out = capsys.readouterr().out
    assert "draft offer document filed" in out and "Kasliwal Projects Limited" in out
    assert "NSE listing notice" in out and "Aditya Creative Ornaments Limited" in out
    assert env["run"]("events", "--days", "1") == 0
    assert "Kasliwal" not in capsys.readouterr().out          # dated 30-Sep, outside the window

    assert env["run"]("issues") == 0
    out = capsys.readouterr().out
    assert "InCred Holdings Limited" in out and "INE732W01014" in out and "SME" in out

    assert env["run"]("flags") == 0
    assert "malformed_item" in capsys.readouterr().out


def test_read_only_commands_change_nothing(env, capsys):
    env["run"]("migrate", "--create")
    env["run"]("watch")
    before = _sha(env["db"])
    for argv in (["status"], ["events"], ["issues"], ["flags"], ["snapshot", "list", "--issue", "1"]):
        assert env["run"](*argv) == 0
    assert _sha(env["db"]) == before


def test_a_failed_feed_exits_1(env, capsys):
    env["run"]("migrate", "--create")
    env["fetcher"].responses[OFFER_URL] = FeedFetchError("HTTP 503", http_status=503)
    assert env["run"]("watch") == 1
    out = capsys.readouterr().out
    assert "Offer_Documents  error" in out and "http: HTTP 503" in out and "Circulars        ok" in out


def test_watch_is_skipped_while_another_run_holds_the_lock(env, capsys):
    env["run"]("migrate", "--create")
    before = _sha(env["db"])
    with run_lock(env["db"]):
        assert env["run"]("watch") == 4
    assert "in use by another IPO run" in capsys.readouterr().err
    assert env["fetcher"].calls == [] and _sha(env["db"]) == before


def test_snapshot_add_and_list(env, capsys):
    env["run"]("migrate", "--create")
    env["run"]("watch")
    capsys.readouterr()
    assert env["run"]("snapshot", "add", "--issue", "3", "--as-of", "2026-12-15 17:00", "--source", "NSE IPO page",
                      "--row", "QIB times=75.48 offered=5,77,36,392 bid=4,35,77,45,428", "--row", "TOTAL times=30.1",
                      "--final") == 0
    out = capsys.readouterr().out
    assert "stored snapshot #1" in out and "FINAL" in out and "QIB" in out and "75.48x" in out
    assert "offered 57,736,392" in out

    env["clock"].advance(hours=1)
    assert env["run"]("snapshot", "add", "--issue", "3", "--as-of", "2026-12-15 17:00", "--source", "NSE IPO page",
                      "--row", "TOTAL times=31.1", "--corrects", "1") == 0
    capsys.readouterr()
    assert env["run"]("snapshot", "list", "--issue", "3") == 0
    out = capsys.readouterr().out
    assert "#2" in out and "(corrects #1)" in out and "#1:" not in out
    assert env["run"]("snapshot", "list", "--issue", "3", "--at", "2026-12-15 23:45") == 0
    out = capsys.readouterr().out                              # before the correction was recorded
    assert "#1 FINAL" in out and "#2" not in out
    assert env["run"]("snapshot", "list", "--issue", "3", "--at", "2026-12-15 20:00") == 0
    assert "none" in capsys.readouterr().out                   # before anything was recorded


@pytest.mark.parametrize("argv, message", [
    (["--row", "QIB times=7 offered=10 bid=100"], "does not match"),
    (["--row", "NOPE times=1"], "unknown category"),
    (["--row", "QIB times=1", "--issue", "999"], "no issue #999"),
    (["--row", "QIB times=1", "--as-of", "2026-12-16 09:00"], "in the future"),
])
def test_snapshot_refusals_exit_2_and_store_nothing(env, capsys, argv, message):
    env["run"]("migrate", "--create")
    env["run"]("watch")
    capsys.readouterr()
    base = {"--issue": "3", "--as-of": "2026-12-15 17:00", "--source": "NSE IPO page"}
    extra = dict(zip(argv[::2], argv[1::2]))
    rows = [v for k, v in zip(argv[::2], argv[1::2]) if k == "--row"]
    merged = {**base, **{k: v for k, v in extra.items() if k != "--row"}}
    args = [x for k, v in merged.items() for x in (k, v)] + [x for r in rows for x in ("--row", r)]
    assert env["run"]("snapshot", "add", *args) == 2
    assert message in capsys.readouterr().err
    assert env["run"]("snapshot", "list", "--issue", "3") == 0
    assert "none" in capsys.readouterr().out


def test_the_main_database_is_refused(tmp_path, capsys):
    main_db = tmp_path / "catalystiq.db"
    create_database(main_db).close()
    before = _sha(main_db)
    fetcher = FakeFetcher({})
    for argv in (["watch"], ["status"], ["issues"]):
        assert main(["--db", str(main_db), *argv], fetcher_factory=lambda: fetcher) == 3
        assert "not a CatalystIQ IPO database" in capsys.readouterr().err
    assert main(["--db", str(main_db), "--backup-dir", str(tmp_path / "b"), "migrate", "--create"]) == 1
    assert fetcher.calls == [] and _sha(main_db) == before


def test_the_real_ipo_database_is_locked_during_tests(capsys):
    """The session guard holds data/ipo.db's run lock, so a real watch cannot run inside the suite."""
    def must_not_build():
        raise AssertionError("the fetcher was built: a real run started during the tests")

    assert main(["watch"], fetcher_factory=must_not_build) == 4
    assert "in use by another IPO run" in capsys.readouterr().err


def test_events_window_uses_the_ist_date(env, capsys):
    env["run"]("migrate", "--create")
    env["run"]("watch")
    capsys.readouterr()
    env["clock"].t = env["clock"].t + timedelta(hours=1)        # 00:31 IST on 16-Dec
    assert env["run"]("events", "--days", "0") == 0
    assert capsys.readouterr().out.startswith("No IPO events dated in the last 0 days")
