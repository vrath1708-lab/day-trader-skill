# Overnight 3 progress (times IST, Wed 23 Dec 2026)

- **02:00** Started `overnight-3` from `overnight-2` (677a25d). Baseline: 831 tests OK, smoke test passed.
- **02:35 Task 1 done (about 35 min).**
  - Done: added the NSE 2027 holidays and the Muhurat special-session note. 14 tests that used 2027 as "an unverified year" now use 2028, and 9 tests were added. 837 tests OK, smoke test passed.
  - Found: none.
  - Next: task 2, the morning go/no-go report and `--dry-run`.
- **02:50 Task 2 done (about 30 min).**
  - Done: `morning` now gives a GO / NO-GO verdict, checks the Angel One token's expiry (read locally, never printed), and has `--dry-run`. The dry run replays 15 Dec scan-to-journal offline and passes 9 of 9 stages.
  - Found: your saved Angel One token expired on Fri 18 Dec at 00:00 IST, so these tokens appear to expire at midnight.
- **03:10 Task 3 done (about 20 min).**
  - Found and fixed: after the 15:00 cut-off and after the close, the entry timer still said "Next: set the stop and target" for a standing trigger. It now says ENTRY WINDOW CLOSED.
  - Added: pinned-clock edge tests, and a check that results are the same under 5 different machine timezones.
- **03:30 Task 4 done (about 20 min).** Added the reduced-liquidity day rule (24 Dec qualifies), with tests.
- **03:45 Task 5 done (about 15 min).**
  - Done: the Angel One provider stops before any request when the token's expiry has passed. Wrote docs/LIVE_TEST_CHECKLIST.md.
  - Already in place: the rate-limit, backoff and fallback-logging tests.
- **04:05 Task 6 done (about 20 min).**
  - Done: the opening-range scanner prints TRADEABLE at your budget, and a minimum stop width on every row. `morning` gets a "Research path" section that makes swing the default (`default_path`) and lists the latest swing research.
  - Unchanged: your risk limits.
