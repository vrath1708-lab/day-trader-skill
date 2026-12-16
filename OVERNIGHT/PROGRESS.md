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
