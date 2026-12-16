# Morning report: overnight work on `overnight-daytrader`

Branch `overnight-daytrader`, 12 commits on top of local `main` (20026a7). Nothing was pushed. `main` and its three
local-only commits (eb42d02, fc79648, 20026a7) are untouched. Full suite: **607 tests, all passing** (539 with 1
failure at the start). India offline smoke test: passing.

## Summary

**What changed.** Every trade can now carry a setup tag (name, stop rule, target, opening-range minutes) from the
plan through budget, broker approval and paper trade to the journal, which compares setups in R after costs. The
Time Machine gives an evidence verdict (INCONCLUSIVE, REJECTED, PROMISING or PROVEN) with random-entry and
buy-and-hold benchmarks and a correction for how many variants you have tried. A cost-floor report shows the stop
width at which Indian costs stop eating the risk.

**What is safer.** A static test now fails if code ever gains a way to send an order. Groww candles dated in the
future or before the open are refused. The scanner's cost filter no longer understates costs for positions bigger
than your account. India tools say plainly when the holiday calendar is missing, and warn now, in December. Zero
volume on Yahoo's 09:15 bar and missing closes are flagged, never filled.

**What is still unproven.** Everything about profitability. The TSLA history: 33 trades, -0.06R, INCONCLUSIVE, and
random entries did as well or better in 98% of runs. Costs are about 0.1% of the trade value at any account size,
so a stop needs to be at least about 1.1% of the price (2% to 3% with realistic slippage) before costs fall under a
tenth of the risk. Typical opening-range stops are much tighter.

**What to do with INR 50,000.** Paper trade only, for 2 to 4 weeks, following `docs/DAILY_ROUTINE.md`. Move no real
money until the journal shows a setup positive after costs with 30+ trades and the Time Machine does not reject it.

## Tasks

| # | Task | Status | Commits | Tests added | Blockers |
|---|---|---|---|---|---|
| 1 | Baseline, handoff file | Done | 43ae501 | 1 | none |
| 2 | 2027 holidays, fail-closed | Partly: guard and warning done, no dates | a3d0c0b | 4 | B1: no official 2027 list offline |
| 3 | Setup tagging and journal comparison | Done | 20398b3 | 13 | none |
| 4 | Shared Yahoo fetching, data flags | Done (scope note: decision 6) | f92a6db, a052dba | 14 | none |
| 5 | Cost model audit, small-account report | Done | 5c6ff05 | 11 | none |
| 6 | Groww hardening, no-order static test | Done | 37c6ae8 | 11 | none |
| 7 | Evidence tooling and verdicts | Done | 328f964 | 9 | none |
| 8 | Real-data replay regressions | Done | dcf605b | 5 | none |
| 9 | Code health, docs, daily routine | Done | 38b2916 | 0 (cleanup) | B2: no type checker installed |

## Bugs found and fixed

1. **Scanner cost filter ignored position caps** (task 5): sized by max loss alone, so the INR 20 brokerage cap made
   costs look smaller (26% shown, 43% real in the test case). It now applies trader-budget's caps.
2. **Groww accepted future-dated and pre-open candles** (task 6): now refused.
3. **The unverified-calendar refusal read "market is closed"** (task 2): now names the year and the file to edit.
4. **Four test files had `unittest.main()` before some classes** (task 9): those classes were skipped when a file was
   run on its own.
5. **Eight `.pyc` files were committed in 20026a7** (task 3): removed on this branch; `__pycache__/` is ignored.
6. **My earlier explanation was wrong**: the "9 of 10 breakouts left out for costs" result came from tight stops,
   not the INR 50 max loss (task 5).

## Decisions made without you

All 11 are in `OVERNIGHT/DECISIONS.md`. The main ones: the handoff file stays put and is git-ignored. No 2027 dates
were added. Only the two identical fetch loops were merged (merging the others would change tested messages).
Default slippage stays at 0 (report only; I recommend 5 to 10 bps). The exchange rate stays at 0.00307% (I could not
verify the newer rate). "Holdout looked at once" is your declaration (`--holdout-once`), not something the tool
can check.

## Review before merging

- **2027 holidays**: add them from the official NSE circular before 1 Jan (blocker B1).
- **Slippage**: decide whether to set `cost_model.rates.slippage_bps` to 5 or 10 in your config.
- **Exchange transaction rate**: check 0.00307% against NSE's current circular.
- **New root files**: `trade_setup.py`, `market_yahoo.py`, `docs/`, `OVERNIGHT/`. The repo layout test allows them.
  You may want to delete `OVERNIGHT/` before merging (it is a work log).
- **The fixture `tests/fixtures/trader-paper/ETERNAL-2026-12-16-5m.csv`** is real Yahoo data, stored like the other
  fixtures.
- **Merging this branch removes the `.pyc` files** that 20026a7 put on `main`.

## Commands (run on the branch, from `day-trader-skill`)

```
git checkout overnight-daytrader
python3 -m unittest discover -s tests          # full suite: 607 tests
python3 scripts/smoke_india.py                 # India offline smoke test
python3 trader-alerts/alerts.py clock          # shows the December calendar warning
python3 scripts/cost_floor.py --capital 50000 --max-loss 500
python3 trader-timemachine/timemachine.py run --symbol tsla --date 2026-10-19 --entry 364.18 --stop 358.32 --target 370.04 --entry-time "10:15 AM" --offline tests/fixtures/trader-timemachine/TSLA-60d5m.json.gz --now "2026-10-19 10:49"
```

The last command prints the new evidence block. To use the skills day to day, follow `docs/DAILY_ROUTINE.md`.
