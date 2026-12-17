# Overnight 2: morning report (17 Dec 2026)

Branch `overnight-2`, made from `overnight-daytrader`. Ten commits, nothing
pushed. `main` (20026a7) and `overnight-daytrader` (4f35f07) are untouched.
Full suite: **729 tests OK** (607 at the start). India offline smoke test:
**passed**.

## Summary

**What changed.** For India you can now switch the candle source with one
setting (`data_provider: yahoo | groww | angelone`) or `--provider` for one
run. The new Angel One provider is read-only, takes its credentials from two
environment variables, and never logs in, so it never handles your PIN or
TOTP. Any fallback to another provider is off by default, and when it's on,
every use is shown. Costs now assume 7 bps slippage a side, and sizing and the
scanner mark tight-stop setups `COST-DOMINATED: skip`. `scripts/daily.py
morning` and `evening` give the day a checked start and end. The journal now
reports results by time of day, losing and winning streaks, and a confidence
label. Eight failure drills found three real bugs, all now fixed.

**Still unproven.** Every setup. Nothing tonight changes that: the tools only
measure more honestly. With 7 bps slippage, a stop needs to be at least about
2.45% of the price before costs fall under a tenth of the risk. Opening-range
stops are usually 0.5% to 1%, so most opening-range breakouts now come out
cost-dominated. The Angel One provider is untested against live data. It's
built from the official SDK source and SmartAPI's published limits, but the
timestamp format, rate limit and error codes aren't documented anywhere I
could read.

**With Rs 50,000: paper trade only.** Run `morning`, the scans and `evening`
each day for 2 to 4 weeks. Then read the journal's "Setups compared". Under 30
trades is noise. Even 100+ trades needs a positive result after costs and a
pass against random entries before real money is worth considering.

## Tasks

| # | Task | Status | Commits | Tests added | Blockers |
|---|------|--------|---------|-------------|----------|
| 1 | Hygiene and merge prep | Done | 7fca27e, 3719449 | 1 (expired test fix) | none |
| 2 | Holiday data | Partly done: validator and template; no 2027 dates | 3719449 | 10 | B1 |
| 3 | Conservative cost defaults | Done | 8997fc6 | 8 | none |
| 4 | Angel One provider and provider switch | Done (mocked only) | 0fb085e, 88c0225 | 55 | live test is yours |
| 5 | COST-DOMINATED marking | Done | d2fcf34 | 7 | none |
| 6 | morning / evening commands | Done | 7f1a18f | 16 | none |
| 7 | Journal analytics | Done | 85405fb | 10 | none |
| 8 | Failure-mode drills | Done | 77eadd2 | 16 | none |
| 9 | Docs and final pass | Done | final commit | none | none |

## Bugs found and fixed (each has a regression test)

1. **A test expired today.** `test_entry`'s 429 test used the real date, and
   19 Oct 2026 is now past Yahoo's 60-day window for 5-minute bars. The test
   now pins the clock.
2. **Angel One's second HTTP 429** gave a generic error instead of saying the
   provider was rate limiting (found while building the provider).
3. **`trader/entry.json` always said `"source": "yahoo"`**, even when Groww
   supplied the bars. It now names the provider actually used.
4. **A duplicated candle counted twice** in entry and the scanner, shifting the
   opening range and bar counts. An exact repeat is now dropped. A conflicting
   repeat (same time, different prices) or an out-of-order bar stops the tool.
5. **Entry built an opening range from missing bars.** A halt or data gap
   inside the range could hide the real range high. Entry now sets no level and
   says why.
6. **A frozen price was never flagged.** Three or more bars in a row with open
   = high = low = close (a halt or a circuit lock) now get a data note. It
   raised no false alarm on 60 days of real INFY data.
7. **The morning check misread the watchlist date.** The daily scan writes
   `as_of` as "2026-12-15 close", not an ISO timestamp. Found on a live run
   before commit.

## Decisions made without you

The full list, with reasons, is in DECISIONS.md. The ones to look at first:

- **No Angel One login code** (decision 7). You get the JWT from your own
  SmartAPI login; the tool never sees your PIN or TOTP.
- **Placeholder client headers** (11). The SDK sends local IP, public IP and
  MAC headers; the provider sends 127.0.0.1 and 00:00:00:00:00:00 instead of
  this machine's details. Angel One may reject that; the checklist below covers
  it.
- **Timestamps without a timezone offset are refused** (10), because the
  format isn't documented.
- **Hourly candles are requested 30 days at a time** (9), because the hourly
  limit couldn't be read anywhere.
- **The scanner never falls back** to another provider (13), so a scan is
  never a mix of sources.
- **Default slippage is now 7 bps** (4). Tight stops now fit fewer shares: one
  test's 9 shares became 8. ETERNAL's 16 Dec stop-out costs Rs 9.11 instead of
  Rs 3.92.
- **COST-DOMINATED is a label, not a block** (14). Sizes and limits are
  unchanged, and a test checks that.
- **A missing opening-range bar means no breakout level** (16).

## Review before merging

- `market_angelone.py`, against your SmartAPI account (checklist below).
- Whether the 7 bps default and the Rs 306.99 per crore exchange charge match
  your broker. Override them in `trader/config.json` under `cost_model.rates`
  if not.
- The fallback design: `data_fallback` stays empty unless you set it.
- `OVERNIGHT/` and `OVERNIGHT2/`: delete them before merging if you don't want
  the work logs kept (steps in MERGE_PLAN.md).

## Commands (from the project folder)

```
git checkout overnight-2
python3 -m unittest discover -s tests          # full suite (729)
python3 scripts/smoke_india.py                  # India offline smoke test

python3 scripts/daily.py morning                # before the open
python3 trader-scanner/scan.py daily
python3 trader-scanner/scan.py orb              # after about 09:35
python3 scripts/daily.py evening                # after 15:30

# provider switch, one run
python3 trader-scanner/scan.py orb --provider angelone
python3 trader-swing/swing.py --symbols INFY,TCS --provider yahoo
# provider switch, permanent: in trader/config.json
#   "data_provider": "angelone",  "data_fallback": []   (or ["yahoo"])

# merge (after review)
git checkout main
git merge --ff-only overnight-2
python3 -m unittest discover -s tests
python3 scripts/smoke_india.py
```

## First live test of Angel One (your credentials)

Do this in your own terminal. Never paste the key or token into the chat.

1. Log in to SmartAPI your usual way and copy the `jwtToken`. Set two
   environment variables:
   `$env:ANGELONE_API_KEY = "..."` and `$env:ANGELONE_JWT_TOKEN = "..."`.
2. `python3 scripts/daily.py morning --provider angelone`.
   - **Expect:** "data provider angelone ... healthy" with INFY closes through
     the last session.
   - **If it says not configured:** a variable isn't set in this terminal.
   - **HTTP 401/403:** check the JWT is fresh and matches the API key.
   - **Any other HTTP error:** the client headers may need real values
     (decision 11). Note the message.
3. `python3 scripts/compare_providers.py --live --a yahoo --b angelone --symbols INFY,RELIANCE,TCS --interval 5m --days 5`.
   Look for:
   - **Timestamp offset:** any `TIMESTAMP OFFSET` line, meaning one source
     labels bars by their end time.
   - **Missing bars:** bars only one side has (Yahoo is known to drop some
     15:15 closes).
   - **Volume:** differences on the 09:15 bar. Yahoo reports 0 there; Angel One
     should not.
   - **Prices:** close differences above 0.1%. A few paise is normal; a
     consistent gap is not.
4. `python3 trader-entry/entry.py check INFY --provider angelone --interval 1m`
   during market hours. Compare the last bar against Angel One's own chart.
5. If a candle is refused for having no timezone offset, send me the
   exception text (it shows the raw timestamp, never your credentials). The
   parser will need a documented format.
6. Leave `data_fallback` empty until a week of comparisons looks clean.

## Blockers

- **B1:** no official 2027 NSE/BSE holiday list was available offline. India
  intraday tools refuse 2027 dates until you add it. `docs/holidays_TEMPLATE.py`
  has the steps, and `tests/test_calendar_data.py` checks the result.

Sources read for Angel One (17 Dec 2026): the official Python SDK at
github.com/angel-one/smartapi-python; SmartAPI's documentation at
smartapi.angelbroking.com/docs (intervals, date format, per-request limits,
via search results, because the pages need JavaScript); SmartAPI forum posts
by staff on smartapi.angelone.in (scrip master URL and fields).
