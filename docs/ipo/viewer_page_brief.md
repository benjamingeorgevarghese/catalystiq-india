# Build brief: an IPOs page in the CatalystIQ viewer

Status: **approved by the owner on 2026-12-18, including decision D1 (the single guard exception). Build may start. Still: no commits, installs or downloads.**
Intended builder: Sonnet 5.5, medium effort, in a fresh session. Read this whole file before touching anything.

---

## 0. The owner's requirements (verbatim, binding)

1. Read exclusively from the separate IPO database. The viewer must remain read-only.
2. Show the IPO list, latest events, company timelines and extracted facts with their source page and exact supporting quotation.
3. Display arithmetic validation status and feed health.
4. Show upcoming dates and document availability with appropriate empty states.
5. Do not show subscription charts until actual snapshots exist.
6. Do not invent IPO scores, rankings, listing predictions or APPLY/AVOID recommendations. Those belong to future phases.
7. Keep the existing Stocks tab, collector, B2 event layer and database untouched.
8. Add tests confirming that the viewer cannot modify either live database.
9. Reuse existing queries and components wherever possible.

Standing project rules that also bind the builder:
- **No commits, no pushes, no installs.** Do not run `pip install`. Leave every change uncommitted for the owner to review.
- **Never touch the live databases** (`data/catalystiq.db`, `data/ipo.db`) in tests or experiments. Tests build their own databases in `tmp_path`. For a manual look at real data, use a copy made with SQLite's backup API in the scratchpad.
- **Do not start B2 / m0004**, and do not edit `catalystiq/database/`, `catalystiq/collectors/`, `catalystiq/scheduler/`, or any IPO migration.
- **Do not download documents** (`docs fetch`), and do not run `watch`, `migrate` or `docs extract` against `data/ipo.db`.
- If anything in this brief turns out to be wrong about the code, **stop and report** rather than improvising around it.

---

## 1. Decision D1: the isolation guard (owner must approve before the build)

Two existing tests forbid exactly what this page needs:

- `tests/test_isolation_guards.py::test_existing_packages_never_import_the_ipo_package` fails if any file under `catalystiq/` outside `catalystiq/ipo/` imports `catalystiq.ipo`, and that includes the viewer.
- `tests/ipo/test_ipo_isolation.py::test_ipo_imports_only_allowlisted_code` fails if IPO code imports `catalystiq.viewer` (`_allowed()`, around line 43).

**Proposed exception (the only one allowed).** It should be narrow, one-directional and tested:

- A new module, **`catalystiq/ipo/readonly.py`**, is the IPO package's only public face for the viewer. It opens the IPO database read-only and returns plain `dict`s and `list`s. It contains no Streamlit and no UI code, and it never imports `catalystiq.viewer`.
- **Exactly one viewer file**, `catalystiq/viewer/views/ipos.py`, may import **exactly one IPO module**: `catalystiq.ipo.readonly`.
- `test_existing_packages_never_import_the_ipo_package` changes from "no imports" to "no imports except that single file → module pair". A new test proves the exception is exact:
  - any other viewer file importing `catalystiq.ipo.readonly` fails;
  - `views/ipos.py` importing any other IPO module (`catalystiq.ipo.db`, `catalystiq.ipo.docs.extract` and so on) fails.
- The IPO allowlist stays unchanged. IPO code still never imports the viewer.

If the owner rejects D1, the fallback is a separate app (`python3 -m catalystiq.ipo.viewer` on port 8502). It would have its own minimal styling and could not reuse viewer components. Do not build that unless told to.

---

## 2. What exists today (read before writing code)

### Viewer: `catalystiq/viewer/`
- **`app.py`** builds the sidebar from `ui.SECTIONS` and runs one page per file in `views/`. The viewer has **sidebar pages, not tabs**: Today, Filings, Corporate actions and Data status.
- **`ui.py`** holds the shared components:
  - `ui.SECTIONS` (around line 55) and `db_path()`, which reads env var `CATALYSTIQ_DB`;
  - `database()`, a context manager that shows a helpful screen and stops when the database is missing or old;
  - `header()` and `page_header()`;
  - `kpis()`, `card_header()`, `empty()`, `callout()` and `status()`;
  - `chip()`, `html_table()`, `date_block()` and `agenda()`;
  - `esc()` (escape every piece of text that comes from the database) and `safe_url()`;
  - the time helpers `full_when()`, `ago()` and `relative_day()`;
  - `footer()`, and `sidebar()`, which reads the **stock** database for its "Collection" card. Leave that as it is.
- **`queries.py`** has `open_readonly()` (the `?mode=ro` pattern), `now_ist()`, `to_ist()`, `ist()` and `IST`.
- **`views/data_status.py`** is the page to copy for structure: a header, then cards (`st.container(key="card-…")`), `ui.callout`, and `pd.DataFrame` tables.
- **`__main__.py`** is the launcher. `--db` sets `CATALYSTIQ_DB`.

### IPO module: `catalystiq/ipo/`
- **`config.IPO_DB_PATH`** is `data/ipo.db`.
- **`db.connect_ipo(path, read_only=True)`** opens the database with `?mode=ro`. It raises `IpoSchemaError` when the file is missing, is not an IPO database, or is not at `IPO_LATEST_VERSION` (currently 3).
- **`report.py`** has:
  - `issues_overview(conn)`, the IPO list;
  - `recent_events(conn, since)`, the events with company and board;
  - `EVENT_LABELS`, the wording for each event type;
  - `feed_summaries(conn)` and `flag_details(conn)`.
- **`health.py`** has `evaluate(conn, now)`, which returns per-feed `FeedHealth` (verdict, last attempt, last good, failures in a row, last 24 h), the pre-midnight checks and the overall level. Verdict words and levels are in `VERDICTS`, `LEVEL` and `OVERALL`.
- **`docs/extract.py`** has `current_facts(conn, issue_id, at)`, the facts known at a time, and `details_by_field(facts)`, which returns `Detail` objects with `.agreed` and `.conflict`.
- **`docs/views.py`** has:
  - `ROWS`, the labels and their order;
  - `DATE_FIELDS`;
  - `value_text()`, which formats values (Indian grouping, crore, "Thu 10-Dec-2026");
  - `source_text()`, which gives "#11 p.12" plus the printed page label when there is one;
  - `agreed_values()` and `arithmetic_checks()`, whose lines start with `ok` or `DIFFERS`;
  - `_why_no_details()`, the reason an IPO has no facts (a scan, not downloaded, unread);
  - `format_upcoming()`, which holds the upcoming-dates logic.
- **`docs/report.py`** has `format_documents()`, the query behind `docs list`, and `stored_text()`, which gives a document's download and reading state.
- **`snapshots.py`** has `effective_snapshots(conn, issue_id, cutoff)`.

These functions return Terminal text. The page needs data. **The rule:** move any logic you need out of a `format_*` function into a data function in the same file. Then make the `format_*` function call the new data function, so the Terminal output stays exactly the same. The existing tests in `tests/ipo/` prove it does, and must still pass unchanged. Do not copy SQL into the viewer.

### Real data today (for designing empty states)
- 9 IPOs and 27 events.
- 27 documents are known, but only 6 are downloaded.
- 72 facts across 5 IPOs, from 5 extraction runs. Every arithmetic check passes.
- 0 subscription snapshots.
- `upcoming` returns nothing: all IPOs with facts have closed.
- 2 quality flags.

---

## 3. What to build

### 3.1 `catalystiq/ipo/readonly.py` (new; IPO side; no Streamlit)
```python
class IpoUnavailable(Exception): ...          # message says what to run
def ipo_db_path() -> Path                     # env CATALYSTIQ_IPO_DB, else config.IPO_DB_PATH
def open_readonly(path=None) -> sqlite3.Connection   # connect_ipo(path, read_only=True); IpoSchemaError -> IpoUnavailable
def overview(conn, now) -> dict               # counts: issues, events, documents known/downloaded, facts, snapshots
def issues(conn) -> list[dict]                # from report.issues_overview + facts count + checks status per issue
def latest_events(conn, today, days=14) -> list[dict]   # from report.recent_events, label via EVENT_LABELS
def timeline(conn, issue_id) -> list[dict]    # every current event of one issue, oldest first
def facts(conn, issue_id, at) -> dict         # rows in views.ROWS order: label, value text, source, quote(s),
                                              # agreed/conflict; plus checks (list of {ok: bool, text}) and
                                              # why_none (list[str]) when there are no facts
def upcoming(conn, now, days=14) -> dict      # {"dates": [...], "disagreeing": [...], "not_shown": int}
def documents(conn, issue_id=None) -> list[dict]   # kind, published date, downloaded?, read state, pages
def feed_health(conn, now) -> dict            # per feed: verdict, level, last attempt/good (IST), failures in a row;
                                              # pre-midnight result; overall level
def snapshots(conn, issue_id, at) -> list[dict]    # effective snapshots; [] today
```
- Every function takes an open connection and **never writes**.
- Return plain types only. No `sqlite3.Row` leaves this module.
- Times are returned already formatted in IST, or as aware datetimes. Use `views.ist_text` and `value_text` so the wording matches the CLI.
- An exact quote string must reach the page **unchanged**. Do not strip or reflow it.

### 3.2 `catalystiq/viewer/views/ipos.py` (new; the page)
- Imports only `streamlit`, `pandas`, `catalystiq.viewer.ui`, `catalystiq.viewer.queries` and `catalystiq.ipo.readonly`.
- Opens the database through a small context manager in the page itself, mirroring `ui.database()`:
  - on `IpoUnavailable`, show the heading **"IPOs"**, a `ui.callout("warn", …)` with the reason, and the command to fix it in `st.code`, then `st.stop()`;
  - the heading must be "IPOs" in every state; the tests rely on it;
  - always close the connection.
- Layout, top to bottom:
  1. **Header.** `ui.header("IPOs", "Facts read from NSE's official IPO feeds and offer documents, each with its page and quote. No ratings or recommendations.")`
  2. **KPI tiles** (`ui.kpis`): IPOs tracked, events, documents downloaded "of" known, checked facts.
  3. **Feed health card.** One row per feed (Offer documents, Circulars) with `ui.status` level, verdict word, last good fetch ("x min ago" via `ui.ago`), and failures in a row. Also show the pre-midnight capture result. One line explains **stale**: "NSE has not rebuilt this feed since the last check. Normal outside working hours."
  4. **Upcoming dates card.** Use `ui.agenda` or `date_block` if it fits, else a table. Empty state: *"No IPO dates in the next 14 days from checked document details. Dates appear here once an IPO's documents are downloaded and read."* Also list IPOs whose documents disagree, and the "not shown: N" count.
  5. **IPO list.** A table: company, board, first and last event date, latest event, documents (downloaded/known), facts, checks (`✓ all pass` / `⚠ differs` / `—`). A `st.selectbox` (label "IPO") picks one IPO for the detail below. The default is the most recent IPO with facts.
  6. **Selected IPO: facts.** One row per `ROWS` label with value, source ("#11 p.12") and the **exact quote** (in an expander or a quote cell). A conflict shows every value with its source and the label *"Sources disagree: not used"*. With no facts, show the `why_none` reasons as an empty state.
  7. **Selected IPO: arithmetic checks.** Each check is a line with `ui.status("good"|"critical", …)`, using the same wording as the CLI ("ok" or "DIFFERS").
  8. **Selected IPO: timeline.** Events oldest first, using `EVENT_LABELS` wording. Show the NSE document link only through `ui.safe_url`.
  9. **Selected IPO: documents.** Kind, date, whether downloaded, read state. Empty state: *"No documents registered for this IPO yet."* Do **not** add a download button. For a document that isn't downloaded, the page says it needs the owner's approval to download.
  10. **Subscription.** Render this section **only if** the selected IPO has at least one snapshot, as a plain table, with no charts. With zero snapshots, show nothing at all.
  11. **Latest events, all IPOs.** The last 14 days, newest first.
  12. `ui.footer()`.
- Wrap every piece of database text in `ui.esc()` before `st.html`. Text passed to `st.dataframe` / `st.code` needs no escaping.
- **Forbidden words in anything the page renders:** apply, avoid, score, rank, rating (except "No ratings or recommendations" in the header), predict, recommend, buy, sell, subscribe-advice. Never compute or display a grey-market premium, expected listing gain or any number that isn't stored.

### 3.3 Small edits to existing files (the only ones allowed)
| File | Change |
|---|---|
| `catalystiq/viewer/ui.py` | Add one new `SECTIONS` group, `"IPO": [("ipos.py", "IPOs", ":material/rocket_launch:", "Upcoming IPOs and checked facts")]`, placed after "Research". The description must be ≤ 30 characters (tested), so shorten it if needed, e.g. "IPO facts, dates and sources". Change nothing else in `ui.py`. |
| `catalystiq/viewer/__main__.py` | Optional: an `--ipo-db PATH` flag that sets `CATALYSTIQ_IPO_DB`, mirroring `--db`. Update the docstring. |
| `catalystiq/ipo/report.py`, `catalystiq/ipo/docs/views.py`, `catalystiq/ipo/docs/report.py` | Only the "data function + format function calls it" refactor from §2. The CLI output must stay byte-identical. |
| `tests/test_isolation_guards.py` | The D1 exception, exactly as worded in §1. |
| `tests/test_viewer.py` | Add `("views/ipos.py", "IPOs")` to `PAGES`. Make sure every test that renders pages sets `CATALYSTIQ_IPO_DB` to a **missing path under `tmp_path`**, so no test ever opens the real `data/ipo.db`. The IPO page then shows its "IPOs" unavailable screen and passes. This file must still **not** import `catalystiq.ipo`. |

Everything else, including the four stock pages, `queries.py`, `charts.py`, `app.py`, the collector, the scheduler, `catalystiq/database/` and the migrations, stays **byte-identical**. Check with `git diff --stat` at the end.

---

## 4. Tests to add (in `tests/ipo/test_ipo_viewer_page.py` unless noted)

Build fixture IPO databases with the existing helpers (`create_ipo_database`, plus the `_stored` / `_run` helpers and fixtures in `tests/ipo/test_ipo_details.py` and `tests/ipo/conftest.py`). Move a helper into `conftest.py` if it needs sharing. Build the main fixture database the way `tests/test_viewer.py`'s `db` fixture does.

1. **Read-only connection.** `readonly.open_readonly()` refuses writes: `INSERT`, `UPDATE`, `DELETE` and `CREATE TABLE` each raise `sqlite3.OperationalError` ("readonly").
2. **No live-database writes.** Render the IPO page and every stock page with `AppTest` (copy `open_page` from `tests/test_viewer.py`), pointing `CATALYSTIQ_DB` and `CATALYSTIQ_IPO_DB` at fixture files. Afterwards, both files' sha256 and `database_fingerprint` are unchanged, and no `-wal` / `-journal` file has appeared.
3. **Page states.** Each case renders without exception and with heading "IPOs":
   - a full fixture: facts, a quote, `✓` checks, feed health;
   - an IPO database with no facts: the `why_none` reasons are shown;
   - a missing file: unavailable screen showing the migrate command;
   - a wrong-version file: unavailable screen;
   - a stock database (wrong application_id) given as the IPO database: refused.
4. **Quotes are verbatim.** The rendered page contains each fact's stored quote exactly (after `esc`).
5. **Conflict shown, not used.** Two verified values for one field show both sources and "Sources disagree: not used", and the conflicting value is absent from the upcoming dates.
6. **DIFFERS shown.** A fixture whose fresh + OFS ≠ total renders a critical status line.
7. **Subscription hidden.** No snapshots means no "Subscription" text. With one snapshot, the table renders and there is no chart element (`at.vega_lite_chart`, `at.altair_chart` / arrow charts are empty).
8. **No advice words.** The whole rendered text of the full fixture contains none of the forbidden words in §3.2 (case-insensitive, whole words; allow the header's "No ratings or recommendations").
9. **CLI unchanged.** The existing `tests/ipo/` output tests pass untouched. Add one test that `format_upcoming` / `format_details` output is identical before and after the refactor on the same fixture, by comparing against stored expected strings.
10. **Isolation (in `tests/test_isolation_guards.py`).** The exact-exception test from §1, including the negative cases, using `tmp_path` fake files the way `test_import_scanner_resolves_relative_and_absolute_imports` does.
11. **Escaping.** An issuer name containing `<script>` renders escaped (mirror `test_nse_text_is_escaped_everywhere`).

---

## 5. How to work

1. **Develop in a scratch copy, not the live tree.** The launchd IPO watcher runs from the project folder every 15 minutes (:00, :15, :30, :45 and 23:55 IST), and a half-edited `catalystiq/ipo/` could break a run.
   - Copy the repo to the session scratchpad with `rsync -a --exclude data --exclude .git`.
   - Build and test there.
   - Port back with `rsync`, at least 2 minutes clear of a scheduled run. Do a dry run first and confirm it lists only the expected files.
2. **Test.** Run `python3 -m pytest -q -p no:cacheprovider` in the scratch copy, then again in the repo after porting.
   - Baseline: **794 passed**.
   - In the scratch copy only, `test_launcher_runs_from_project_root_with_chosen_database` fails, because there is no `.streamlit/` there. That failure is expected.
3. **Look at it.** Make backup-API copies of both live databases in the scratchpad. Start the viewer on them with `python3 -m catalystiq.viewer --db <copy> --ipo-db <copy> --port 8502 --no-browser`, or set `CATALYSTIQ_IPO_DB` if you skipped the flag. Check the IPOs page at full width and at about 400 px wide, then stop the server.
4. **Check the scope.** `git status --porcelain` and `git diff --stat` show only the files listed in §3.3, plus the new files and tests. Nothing is committed.

## 6. Done means
- The IPOs page appears in the sidebar under "IPO". All twelve parts of §3.2 render on the real-data copy, and the empty states read as written.
- Every new test passes, the full suite passes, and the count is 794 plus the new tests.
- Both live databases' sha256 values match their values from before the work started. Record them at the start.
- No commit, no install, no download, no migration.
- The builder's final report lists:
  - the files changed;
  - the test counts;
  - the before/after sha256 of both live databases;
  - two screenshots (wide and narrow);
  - anything in this brief that turned out wrong.
