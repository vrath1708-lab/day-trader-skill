# Overnight progress log

Branch `overnight-daytrader`, cut from local `main` at 20026a7 (main keeps eb42d02, fc79648, 20026a7 untouched).
Times are IST. Newest entries at the bottom.

## 00:51 Task 1 started: baseline
- Branch created. Baseline suite and India smoke running in the background (logs: OVERNIGHT/baseline-*.log).

## 00:58 Task 1 done (about 10 min)
- Baseline: 539 tests, 1 failure (`test_root_matches_the_reel`, caused only by SESSION_HANDOFF.txt). India smoke: passed.
- Fix: `/SESSION_HANDOFF.txt` added to .gitignore; the repo test skips git-ignored root entries and allows OVERNIGHT/.
  New test checks the handoff and `trader/` stay ignored. Suite: 540 tests, all green.
- Next: Task 2 (2027 holidays / fail-closed check).

## Task 2 done (about 30 min)
- Found: all India intraday tools (scan orb/daily, entry, risk, alerts clock, Time Machine) already refuse 2027, but
  the message read "market is closed", which hides the cause. Exit plan does not check the calendar; the risk check
  still blocks the order, so no change there.
- Changed: the refusal names the missing year and the file to edit. New `calendar_expiry_note` warns in the last
  31 days of the verified year (it fires now: 17 Dec 2026). 4 tests added. Blocker B1 logged (no official 2027 data).
- Suite 544 green, smoke passed. Next: Task 3 (setup tagging).

## Task 3 done (about 55 min)
- New root module `trade_setup.py`: one tag shape (`setup`, `setup_params`, `setup_version`) built from a trader-exit
  plan. Budget puts it in the order's `plan` (never sent: the fingerprint and the broker payload exclude `plan`),
  broker approvals record it, paper `open` takes `--from-plan` / `--setup`, the journal reads it from both.
- Journal: new "Setups compared" view (trades, win rate, avg win/loss R, expectancy R, net or gross labelled,
  "under 30 trades = noise").
- Backward compatibility: the TSLA orders fixture is kept unchanged as an old-format record; old paper ledgers and
  old broker logs load unchanged (tests). 13 tests added (11 in test_trade_setup.py, 2 in test_journal.py).
- Also: `__pycache__/` git-ignored; 8 .pyc files committed by mistake in 20026a7 are removed on this branch.
- Suite 557 green, smoke passed. Next: Task 4 (consolidate Yahoo fetching).

## Task 4 done (about 60 min)
- Survey: Yahoo fetch loops live in 5 tools. trader-entry and trader-exit were identical copies; scanner (retry rounds
  across both hosts, JSON error bodies), Time Machine (pause between hosts, own 429/404 messages) and alerts (Stooq
  fallback) each behave differently and their messages are tested.
- 4a: new `market_yahoo.get`; entry and exit delegate to it (same messages, same test hooks). Caching was already
  shared through market_cache.
- 4b: new `market_yahoo.quality_notes` flags null closes and zero-volume bars whose price moved (the NSE 09:15 bar
  separately). Never changes data. The entry timer (which has a volume check) prints them as "Data note:". Real
  INFY fixture: 85 null closes, 09:15 zero volume on all 60 days. Swing already handled zero volume; the Time
  Machine does not use volume.
- 14 tests added. Suite 571 green, smoke passed. Next: Task 5 (cost model audit).

## Task 5 done (about 55 min)
- Audit: the model's structure matches the Indian intraday charges; exchange rate 0.00307% needs checking against
  the current NSE circular (not changed); IPFT not modelled (paise); **default slippage is 0** (understates costs).
  Full table: OVERNIGHT/COST_REALISM.md.
- Finding: below the INR 20 brokerage cap all charges are a percentage of value, so the cost share depends on stop
  width, not account size. INR 50 and INR 500 max loss give the same 1.10% floor; 2.05% with 5 bps slippage, 3.05%
  with 10 bps. This corrects my earlier claim that the small max loss caused the 9-of-10 ORB exclusions.
- Bug fixed: the scanner cost filter ignored the position caps trader-budget applies (regression test added).
- New report script `scripts/cost_floor.py` (report only). 11 tests added. Suite 582 green.
- Next: Task 6 (Groww hardening, no-order static test).

## Task 6 done (about 35 min)
- Groww provider already had 20 mocked tests (endpoint, GET, headers, token never echoed, 401/403/429, range
  splitting, timestamp labels). No live credentials used.
- Found and fixed: a Groww candle dated after the request time was accepted (look-ahead risk), and an intraday candle
  before the 09:15 open passed unchecked. Both are now refused with a plain error. 2 tests.
- New `tests/test_no_order_path.py` (9 tests): every network host in the code must be on a reviewed read-only list,
  Groww only `/v1/historical/candles`, no order-looking URL, no request with a body or a non-GET method, no broker
  SDK import, no order-placing call, the connector tool named only as text in the three order-path files, and a
  self-check that the patterns fire.
- Suite 593 green. Next: Task 7 (evidence tooling).

## Task 7 done (about 60 min)
- Time Machine: new evidence block over the real past trades of the rule: trade count, expectancy in R (net of
  costs when a cost model is set), seeded bootstrap range at 90% split across `--variants-tried N` (Bonferroni),
  a multiple-testing note, and two gross-R benchmarks on the same sessions and risk (200 seeded random-entry runs,
  buy-and-hold from the end of the opening range).
- Verdicts: INCONCLUSIVE / REJECTED / PROMISING (needs paper evidence) / PROVEN. PROVEN needs 100+ trades, the whole
  range above 0R after costs, both benchmarks beaten and `--holdout-once` (declared by the user; the tool says it
  cannot verify it). The older one-line Monte Carlo verdict is unchanged.
- Real TSLA reel: 33 trades, -0.062R, range -0.32R to +0.21R: INCONCLUSIVE. 98% of random-entry runs did as well or
  better, and buy-and-hold beat it. No parameters were changed to move this.
- 9 tests added. Suite 602 green, smoke passed. Next: Task 8 (real-data replay regressions).

## Task 8 done (about 25 min)
- Checked the earlier real-data bugs: all three already have regression tests from their fix commits:
  wrong INFY listing in exit (`test_exit.py`, asks for `INFY.NS` and refuses a TCS chart), NSE feed blocking
  (`test_news.py::test_nse_host_gets_the_plain_user_agent`, plus timeout and dropped-connection tests), and
  market-research press releases tagged as earnings (`test_news.py::LiveIndiaFindings`).
- Added `tests/test_replay_eternal.py` with the real 16 Dec ETERNAL 5-minute bars as a fixture
  (`tests/fixtures/trader-paper/ETERNAL-2026-12-16-5m.csv`): the plan stops out on the 09:50-09:55 bar for
  -26.55 gross, 3.92 costs, -30.47 net; a wide stop closes at the 15:15 flat-by bar (406.85); costs are 14.8% of the
  risk; the 10:15 entry gets the LATE warning. 5 tests. Fully offline.
- Suite 607 green. Next: Task 9 (code health, docs, daily routine).

## Task 9 done (about 35 min)
- Lint (standard-library AST check; no linter installed and none was installed): removed 2 unused imports, moved the
  `unittest.main()` block to the end of 4 test files (classes after it were skipped when a file was run directly),
  removed one dead helper (`_shift` in trader-risk, unused since the Indian sessions change). `compileall` clean.
  No type checker available; skipped (logged).
- Docs: new `docs/DAILY_ROUTINE.md` (pre-market, scan, ticket, paper log, journal, with "no proven edge; paper trade
  2 to 4 weeks first"), README section linking it and the new evidence tools, SKILL.md updates in earlier tasks.
- Suite 607 green, smoke passed. Next: morning report.

## Wrap-up
- Morning report written (OVERNIGHT/MORNING_REPORT.md). Final full suite and smoke run before the last commit.
