# Overnight 3 progress (Wed 23 Dec 2026, in order of completion)

Work started at about 07:27 IST. (Correction, 23 Dec: this line first said 01:57 IST. That reading came from Git Bash's `date`, which doesn't know Asia/Kolkata and showed UTC instead. The trading tools use Python and were not affected.)

- Started `overnight-3` from `overnight-2` (677a25d). Baseline: 831 tests OK, smoke test passed.
- **Task 1 done.**
  - Done: added the NSE 2027 holidays and the Muhurat special-session note. 14 tests that used 2027 as "an unverified year" now use 2028, and 9 tests were added. 837 tests OK, smoke test passed.
  - Found: none.
  - Next: task 2, the morning go/no-go report and `--dry-run`.
- **Task 2 done.**
  - Done: `morning` now gives a GO / NO-GO verdict, checks the Angel One token's expiry (read locally, never printed), and has `--dry-run`. The dry run replays 15 Dec scan-to-journal offline and passes 9 of 9 stages.
  - Found: your saved Angel One token expired on Fri 18 Dec at 00:00 IST, so these tokens appear to expire at midnight.
- **Task 3 done.**
  - Found and fixed: after the 15:00 cut-off and after the close, the entry timer still said "Next: set the stop and target" for a standing trigger. It now says ENTRY WINDOW CLOSED.
  - Added: pinned-clock edge tests, and a check that results are the same under 5 different machine timezones.
- **Task 4 done.** Added the reduced-liquidity day rule (24 Dec qualifies), with tests.
- **Task 5 done.**
  - Done: the Angel One provider stops before any request when the token's expiry has passed. Wrote docs/LIVE_TEST_CHECKLIST.md.
  - Already in place: the rate-limit, backoff and fallback-logging tests.
- **Task 6 done.**
  - Done: the opening-range scanner prints TRADEABLE at your budget, and a minimum stop width on every row. `morning` gets a "Research path" section that makes swing the default (`default_path`) and lists the latest swing research.
  - Unchanged: your risk limits.
- **Task 7 done.**
  - Found and fixed: if the feed dropped mid-session, the entry timer read the last bar it had as current, with no warning. It now prints FEED STALE when 2 or more bars are missing; 1 bar of lag is normal.
  - Found and fixed: alerts said "Nothing hit" on a 40-minute-old quote. They now print STALE QUOTE when a quote is over 20 minutes old during the session. The quote is still used and never replaced.
  - Drills added: feed dropout, stale quote, and timeouts on both Angel One and Yahoo (each a plain provider error, never a hang).
  - Soak test added: replays the whole 09:10 to 15:35 session minute by minute (386 checks). No crash, memory grows under 2 MB, it finishes in a couple of seconds, and the flat-by alert rings exactly once.
- **Task 8 done.** The branches form one straight line, so the merge is a fast-forward. I rehearsed it on a scratch branch (since deleted); the suite and the smoke test passed on the result. .gitignore is fine. The credential scan found only test placeholders and the example placeholder. Wrote OVERNIGHT3/MERGE_PLAN.md.
- **Task 9 done.** Updated DAILY_ROUTINE.md and 4 SKILL.md files, and wrote MORNING_REPORT.md. 874 tests OK, smoke test passed, and a live Yahoo `morning` run ended in GO.
