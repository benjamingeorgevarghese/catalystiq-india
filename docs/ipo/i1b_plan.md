# I1b: automatic IPO feed collection (plan for approval)

- **Status:**
  - The owner approved this plan on 2026-12-16 with "Approve, build only".
  - Built the same day. **Not switched on:** the owner runs
    `python3 -m catalystiq.ipo schedule install` when ready.
  - §9 lists what differs from the plan.
- **Scope, as the owner asked:**
  - scheduling;
  - duplicate-safe runs;
  - retry handling;
  - feed freshness monitoring;
  - failure logs.
- **Not included:** Telegram, AI, document downloads and the scorecard.

## 1. Scheduling

- **A new launchd job, `local.catalystiq.ipo-watcher`.** It is separate from the
  main collector's `local.catalystiq.collector`, which stays exactly as it is.
- **When it runs:**
  - at :00, :15, :30 and :45 every hour;
  - at 23:55 IST, to capture the day's Circulars list before NSE starts the next one.
- **While the Mac sleeps,** nothing runs. On waking, launchd runs the job once:
  missed runs are combined, not repeated.
- **Low priority.** The job runs as a background process, using the Python that
  installed it.
- **Safety timer.** A run still going after 10 minutes is stopped, which also
  releases the lock.
- **Commands:**
  - `python3 -m catalystiq.ipo schedule install`
  - `python3 -m catalystiq.ipo schedule status`
  - `python3 -m catalystiq.ipo schedule uninstall`
- **Optional, your call: a nightly wake.** `sudo pmset repeat wakeorpoweron MTWRFSU
  23:50:00` wakes the Mac before the 23:55 run.
  - You run it, because it needs your password.
  - It also covers the main collector's evening filings.
  - macOS keeps only one repeating wake. Check for an existing one first with
    `pmset -g sched`.

## 2. Duplicate-safe runs

Most of this already exists from I1a.

- **One job copy at a time.** launchd never starts a second copy of the job while one
  is running.
- **One run lock.** The run lock on `data/ipo.db.lock` stops scheduled runs, a manual
  `watch`, `migrate`, `snapshot add` and the test suite from overlapping. A run that
  finds the database busy is skipped (exit 4), and the skip is logged.
- **No duplicate storage.**
  - An item seen again is not stored again.
  - The same document never creates a second event.
  - Every insert is `ON CONFLICT DO NOTHING`.
- **Interrupted runs.** If a run dies part-way, its fetch row stays "running". The
  next run closes it as "abandoned".
- **New fix: the gap check skips blank items.** The overlap check will skip NSE's
  blank item.
  - That item has sat at the top of Offer_Documents since at least 22:50 IST on 15 Dec.
  - It appears in every fetch, so it would hide a real gap.
  - Only well-formed items will count towards the overlap.

## 3. Retry handling

- **Within a run.** The shared fetcher is unchanged. It retries connection errors,
  timeouts, HTTP 429 and HTTP 5xx up to three times, waiting 2, 4 and 8 seconds.
  Other HTTP errors are not retried.
- **Across runs.** The next run comes 15 minutes later.
- **New: a cool-down after refusals.**
  - If NSE refuses a feed (HTTP 403 or 429) on three runs in a row, that feed pauses
    for 1 hour.
  - If the refusals continue, the pause grows to 2, then 4, then at most 6 hours.
  - The first successful fetch ends the cool-down.
  - Network errors on our side, such as no Wi-Fi, never trigger it.
  - The pause is worked out from the fetch log, so no new table is needed. It shows
    in the log and in `health`.

## 4. Feed freshness monitoring: `python3 -m catalystiq.ipo health`

- **For each feed:**
  - time since the last good fetch;
  - how long ago NSE last rebuilt the feed, by its own `lastBuildDate`;
  - failures in a row;
  - stale and failed runs in the last 24 hours.
- **For Circulars:** whether a good fetch happened between 23:30 and 23:59 IST on each
  of the last 7 days. This is the pre-midnight capture.
- **A one-word verdict per feed:**

  | Verdict | Meaning |
  |---|---|
  | healthy | |
  | delayed | NSE hasn't rebuilt the feed for 30+ minutes |
  | failing | the last 3 fetches failed |
  | paused | in a cool-down |
  | not running | no fetch for 45+ minutes |

- **Exit codes:** 0 healthy, 1 warning, 2 failing. A later alert step can use these
  without changes.
- **Summary elsewhere:** `schedule status` shows the launchd job's state plus a short
  version of `health`.

## 5. Failure logs

- **Log file:** `~/Library/Logs/CatalystIQ/ipo-watcher.log`, separate from the
  collector's log.
  - One line per feed per run: time, status, counts, and any error.
  - At 5 MB it moves to `.log.1`, the same as the collector's log.
- **Database:** every attempt is also in the fetch log, with its error kind and
  message. This exists already.
- **New command:** `python3 -m catalystiq.ipo failures [--days 7]` lists errors,
  stale runs and cool-downs, grouped by feed and kind.

## 6. What does not change

- The main collector: its schedule, database, viewer and code.
- B2 / m0004.
- **Sources:** no new feeds or sources, and no downloads.
- **Schema:** no database schema change. Everything above uses the tables `i0001`
  created.
- **Imports:** the IPO scheduler is its own code and imports nothing from
  `catalystiq.scheduler`. The import allowlist stays as it is.
- **Git:** no commits.

## 7. Tests

The tests never touch the real launchd. `launchctl` goes through a stand-in, as in the
main scheduler's tests. They cover:
- the job definition: label, run times, priority and log path;
- install, uninstall and status;
- the safety timer and log rotation;
- the cool-down:
  - refusals versus network errors;
  - pauses that double;
  - reset after a success;
- `health` verdicts and the pre-midnight check, from made-up fetch logs;
- the gap check skipping blank items;
- isolation: a label and log separate from the collector's, and no import of the main
  scheduler.

The full suite must stay green.

## 8. Switching on (needs your OK)

1. Run `python3 -m catalystiq.ipo schedule install` after the build and tests pass.
2. Wait for the first scheduled runs.
3. Show you `schedule status` and `health`.

To stop at any time: `python3 -m catalystiq.ipo schedule uninstall`. This keeps the
data and the logs.

## 9. As built (2026-12-16)

**New files:**
- `catalystiq/ipo/scheduler.py`: the job definition, install/uninstall/status, the
  safety timer and log rotation.
- `catalystiq/ipo/health.py`: `health`, `failures`, and the summary line in
  `schedule status`.
- `catalystiq/ipo/watcher/cooldown.py`: the pause rule, computed from the fetch log.

**Changed IPO files:**
- `watcher/run.py`: skips a paused feed; gap check on well-formed items only.
- `watcher/store.py`: `recent_fetches`, `well_formed_item_ids_in_fetch`.
- `__main__.py`: the new commands.

**Differences from the plan above:**
- **A sixth verdict, `retrying`.** The latest fetch failed, but fewer than 3 in a row
  have; the next run tries again. Exit 1.
- **`paused` exits 2, not 1.** A paused feed collects nothing for hours. Three refusals
  in a row are also three failures in a row.
- **Other HTTP errors.** HTTP errors other than 403 and 429, such as 404 or 500, neither
  count towards a pause nor reset the count. Only a successful fetch resets it.
- **Log format.** Every log line starts with the IST time: one per feed per run, plus a
  line for a skipped, not-ready or timed-out run.
- **Rotation.** As with the collector's log, the run that rotates the log writes its own
  lines to `ipo-watcher.log.1`.
- **The 23:55 run in other time zones.** It is computed in the Mac's own time zone when
  installing. If the Mac's time zone changes, run `schedule install` again.

**Tests:**
- New: `test_ipo_cooldown.py` (14), `test_ipo_health.py` (14) and
  `test_ipo_scheduler.py` (17).
- Two overlap expectations in `test_ipo_watcher.py` changed from 17 to 16, because the
  blank item is no longer counted.
- Full suite: 607 passed. The real `data/ipo.db` was byte-identical before and after.
- No test can reach the real launchctl or `~/Library`.
- macOS's `plutil -lint` accepts the job file the installer writes.

**Not done:**
- Not switched on.
- No live scheduled run yet.
- The `pmset` wake (§1) is the owner's choice.
