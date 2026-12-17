# Overnight 2 progress log

Times are IST, 17 Dec 2026. Branch `overnight-2`, made from
`overnight-daytrader` (4f35f07). Nothing is pushed; `main` and
`overnight-daytrader` are not touched.

## 05:50 Task 1: hygiene and merge prep (about 15 min)
- Done: `.gitignore` ignores `*.pyc` as well as `__pycache__/`.
- Done: merge rehearsed on a throwaway branch from `main`; it applied cleanly
  and matched `overnight-daytrader` exactly. See MERGE_PLAN.md.
- Found: the only files the branch deletes against `main` are the 8 stray
  `.pyc` files from 20026a7.
- Next: holiday data.

## 06:10 Task 2: holiday data (about 20 min)
- Found: no official 2027 NSE/BSE list in the repo or anywhere offline.
  Fail-closed behaviour kept: 2027 is still refused.
- Done: `validate_calendar()` in market_calendar_data.py (ISO dates, right
  year, no weekend trading holidays, names, sources and verified_on per year).
  Source-level test for date order and duplicate keys (a Python dict would
  silently keep only the last duplicate).
- Done: `docs/holidays_TEMPLATE.py` with step-by-step TODOs; a test checks it
  stays empty and is never imported.
- Bug found (baseline): `test_entry` `test_still_busy_is_one_plain_error`
  expired today. It used the real date, and 19 Oct is now past Yahoo's
  60-day 5-minute window. Pinned the clock; added a regression test for the
  real "too far back" message.
- Suite: 618 OK.
- Next: conservative cost defaults.

## 06:40 Task 3: conservative cost defaults (about 30 min)
- Done: default slippage 7 bps a side (was 0). Default exchange charge
  Rs 306.99 per crore (0.0030699 %, was 0.00307 %). Both are still config
  overrides under `cost_model.rates`.
- Done: `market_costs.check_rates()` warns (never corrects) when slippage is
  under 5 bps or the exchange rate is more than 5 % off the reference; sizing
  prints these as "Cost model:" notes.
- Done: hand-computed tests: 500/505 x 100 is 53.47 with no slippage and
  123.82 with 7 bps; 1 crore pays exactly 306.99 exchange charge; a
  Rs 50,000-account trade (10 x 2,000 to 1,980) is 48.98.
- Effect: ETERNAL's 16 Dec stop-out costs 9.11, not 3.92 (34% of the risk,
  not 15%). The cost floor at 7 bps is a 2.45% stop.
- Tests updated (each value re-derived by hand): replay, budget (8 shares
  fit, not 9), scanner cost filter, cost tests. Suite: 628 OK.
- Next: Angel One provider.

## 08:05 Task 4: Angel One provider and provider switch (about 85 min)
- Docs: SmartAPI's docs pages render only with JavaScript, so a reading agent
  got the endpoint, headers, body fields and order routes from the official
  SDK source on GitHub, and a web search found SmartAPI's documented
  intervals, date format, candle shape and per-request day limits, plus
  staff forum posts for the scrip master URL and fields. Not documented
  anywhere readable: timestamp format, rate limit, error codes.
- Done: `market_angelone.py` (read-only candles, credentials from env only,
  no login, rate limiter, 429 retry, past-window cache, scrip master cache,
  unknown and ambiguous symbol errors, strict timestamp checks, quality and
  missing-bar notes). Provider switch with `--provider`, `data_fallback` (off
  by default, logged, labelled, mixed providers flagged). No-order test
  extended to SmartAPI. `scripts/compare_providers.py` (file and live modes).
- Bug found and fixed: a second HTTP 429 from Angel One gave a generic
  message instead of "rate limiting" (regression test added).
- Tests added: 45 Angel One and switch tests, 8 comparison tests, 2 static
  guard tests. Suite: 675 OK.
- Next: COST-DOMINATED marking.

## 08:30 Task 5: wider-stop awareness (about 25 min)
- Done: `market_costs.cost_floor_pct()` and `cost_dominated()`. Sizing adds a
  "COST-DOMINATED: skip" line with stop width, cost floor and cost share;
  the scanner prints one line per left-out breakout and marks it in the
  watchlist JSON (`cost_dominated`, `stop_pct`, `floor_stop_pct`).
- A label only: a test checks the share count and max loss are identical
  with the label on or off. Risk limits untouched.
- Tests added: 5 cost, 2 sizing, scanner assertions. Suite: 688 OK.
- Next: morning and evening commands.

## 09:05 Task 6: morning and evening commands (about 30 min)
- Done: `scripts/daily.py morning` (calendar status and end-of-calendar
  warning; one daily chart from the active provider with a STALE check
  against the session that should have closed; watchlist data date; open
  paper positions; last session's journal with a confidence label) and
  `evening` (refuses before the close; today's paper trades; FAIL for a
  position still open, which it never closes for you; today and 4-week
  journal; dated snapshot in trader/journal/ that never overwrites).
- Tried on the scratch workspace with live Yahoo: worked; it found that
  the daily scan's as_of is "2026-12-15 close", not ISO (fixed before
  commit, test added).
- Tests added: 16. Suite: 704 OK.
- Next: journal analytics.

## 09:45 Task 7: journal analytics (about 40 min)
- Done: by time of day (first hour, midday, last 90 minutes) with average R
  and max drawdown in R; max drawdown in R and a confidence label on every
  group; streak report (longest win and loss runs, the run the period ends
  on); overall confidence (under 30 noise, 30 to 99 weak, 100+ usable).
- Done: `data_provider` recorded per trade, carried entry.json -> plan ->
  order plan -> broker approval / paper position -> journal; "By data
  provider" group; old records read as "not recorded".
- Bug found and fixed: trader/entry.json always said `"source": "yahoo"`,
  even when Groww supplied the bars. It now names the provider used.
- Tests added: 9 journal, 1 trade-setup. Suite: 713 OK.
- Next: failure-mode drills.

## 10:25 Task 8: failure-mode drills (about 40 min)
- Drills in tests/test_failure_drills.py (16 tests): stale feed, missing
  close, duplicated candle, holiday and unverified year, halted stock,
  circuit lock, gap through the stop, provider outage mid-session.
- Bugs found and fixed:
  1. A duplicated candle was counted twice by entry and the scanner (a
     repeated opening-range bar shifted the range and bar counts). An exact
     repeat is now dropped; a conflicting repeat or out-of-order bar stops
     the tool (market_yahoo.dedupe_result).
  2. Entry built the opening range from whatever bars it had: a missing
     range bar (halt or data gap) could hide the real range high. It now
     sets no level and says so; a gap later in the session is a data note.
  3. A frozen price (open = high = low = close for 3+ bars, a halt or
     circuit lock) was never flagged. quality_notes now flags it; no false
     alarm on the 60-day real INFY fixture.
- Already safe (drilled, no change): the watch loop stops after 5 failed
  reads in a row; the paper tool fills a gap through the stop at the open;
  sizing's gap_risk_atr_multiple pays for a gap in shares; no silent
  switch from a broker feed to Yahoo.
- Suite: 729 OK. India smoke test passed.
- Next: docs and final pass.

## 10:50 Task 9: docs and final pass (about 25 min)
- Done: docs/DAILY_ROUTINE.md (morning/evening, COST-DOMINATED, provider
  switching), README Angel One and provider-switch sections, a "Data
  provider" section in the scanner, swing, entry, exit and Time Machine
  SKILL.md files (above Safety, which those tests require to stay last).
- Final: 729 tests OK, India smoke test passed. Merge still deletes only
  the 8 stray .pyc files against main. main and overnight-daytrader
  untouched. Morning report written.
