---
name: trader-scanner
description: >-
  Chart Scanner. Scans thousands of charts for setups: opening-range
  breakouts, flags and oversold bounces. Builds the selected market's symbol
  list (Nasdaq Trader for US, editable NSE CSV for India), runs a pre-market
  scan of daily closes (20-day closing-high breakout, bull flag, reclaimed
  the 20-day average, oversold, oversold bounce) and an intraday
  opening-range breakout scan on 5-minute bars, then writes
  trader/watchlist.json for trader-news and trader-entry. Free Yahoo data,
  bar by bar. Use when the user says "scan the market", "find me setups",
  "what is breaking out", "opening range breakouts", "scan for bull flags",
  "oversold stocks", "pre-market scan", "build my watchlist", "what should I
  look at today", or at the start of a trading day before /trader-news.
argument-hint: "[universe | daily | orb] [--at HH:MM]"
---

# trader-scanner

The Chart Scanner is the first step of a day trade. It reads thousands of
free charts and lists the ones that match a rule. That is all it does. A scan
is a list of charts that match a rule, not a list of stocks to buy, and a
setup on a chart is not a prediction. Most people who day trade lose money;
the scanner does not change that. It only saves you from flipping through
5,000 charts by hand.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                       # -> trader/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                          # before the open -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols TSLA,NVDA,AMD  # or --watchlist FILE, --limit 200
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                            # after 9:50 AM ET -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 10:15                 # cut the clock at 10:15 AM ET
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --watchlist trader/watchlist.json --json
```

Flags: `--min-price 5` and `--min-volume` (daily 1,000,000, orb 0),
`--or-minutes 15`, `--max-confirm 200` (orb stage 2), `--max-cost-share 0.10`
(India orb cost filter; 0 turns it off),
`--now "2026-10-19 10:15"` (configured market-local time) to pin the clock, `--offline PATH`
to read saved Yahoo files, `--no-write`, `--show N`, `--json`. Exit code 0
when the scan found something, 1 when it found nothing or could not run (the
reason is one plain line). A `--now` later than the real clock is refused (it
would read the bar still in progress as finished). Failed symbols are listed
with their reason (the first few distinct reasons in text, every one under
`failures` in `--json`). When every symbol fails, for example an unconfigured
broker provider, it prints `Could not run:` with the reason, exits 1 and
leaves the existing `trader/watchlist.json` unchanged. `--max-cost-share`,
`--news` and `--sectors` are checked before any request.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/universe.txt` | written by `universe`: one `SYMBOL\|Name` a line, read by `daily` and `orb` |
| `trader/watchlist.json` | written by `daily` and `orb`: `mode`, `as_of`, `universe`, `scanned`, `failed`, `hits[]`. trader-news and trader-entry read `hits[].symbol`. India orb adds `hits[].cost_check`, `cost_filter` and `left_out_for_costs[]` |
| `trader/config.json` | read by `orb`: `no_entries_after` (default 15:30); India also `max_cost_share` (0.10), `max_loss_per_trade_inr`, `cost_model` |

## The universe

`universe` downloads `nasdaqlisted.txt` and `otherlisted.txt` from
nasdaqtrader.com/dynamic/SymDir and keeps a row when, in this order:

1. It is not a test issue, not an ETF, not NextShares.
2. It is a plain ticker: 1 to 5 letters, or 1 to 4 letters plus one class
   letter after a dot (BRK.B). A `$` preferred (ABR$D) is out, and so is a
   `.U`, `.W` or `.R` suffix (units, warrants, rights).
3. Out, whatever else the name says: warrants; SPAC units and rights ("Units,
   each consisting of", "Rights to receive"); notes, ETNs, debentures; a %
   coupon; "Depositary Shares" that are not American or Global (those carry a
   preferred).
4. In: the name calls it common stock, common shares or units, ordinary
   shares, shares of beneficial interest, ADS / ADR / American or Global
   depositary shares, or partnership or trust units.
5. Out: the name still says unit, right, bond, preferred or preference.
6. In: everything else (plain names like "AMETEK, Inc.").

On the Oct 19 2026 files this keeps 5,943. The reel said 5,259: that count
came from an ad hoc filter (names that say common or ordinary, no ADRs). All
5,259 of those are in this list; the 684 extra are mostly ADRs, closed-end
funds and partnership units. The Oct 20 files gave 5,942.

## The daily scan (before the open)

Yahoo's spark endpoint returns closes for 20 symbols a request, so 5,942
symbols take 298 requests. On Oct 20 2026 that took 145 seconds with the
polite pause (0.3 s). Liquidity comes from the spark meta: last price at
least `--min-price` and last session's volume at least `--min-volume`. Run it
before the open or after the close: during the session the volume is the
day's so far, and today's daily bar is left out until 4:00 PM; a run during
the session prints a `DURING THE SESSION` line saying the volume floor used a
partial day (`partial_volume` in the JSON). A symbol whose newest close is
older than the scan's (the provider has no close for the last session, like a
null close) is still scanned on its older close but flagged `BEHIND` in the
text and listed under `behind` in the JSON (and `behind` on the hit); the
missing close is never filled.

The setups are computed from daily closes only (spark has no highs or lows),
so they are close cousins of the reel's `refs/scan.py`, which used highs and
lows:

| setup | the rule on closes |
| --- | --- |
| `breakout_20d` | the last close is above every close of the 20 sessions before it |
| `bull_flag` | up more than 10 % over the 10 sessions before the last 5, then the last 5 closes inside a 5 % range |
| `reclaim_ma20` | the close before was under its 20-day average, the last close is above it |
| `oversold` | RSI 14 (Wilder) under 30 |
| `oversold_bounce` | RSI 14 was under 30 yesterday and today closed up |

A closing-high breakout fires more often than an intraday-high one (KO on
Oct 16 broke its 20-day closing high, not its 20-day intraday high). Hits are
listed most traded first (price times volume).

Each hit also includes a shared 0-100 research score and its component
breakdown. Daily scores use trend alignment, setup structure and RSI; the
opening-range scan scores breakout confirmation, extension and bar-data
quality. The score is a configurable heuristic, not a probability, forecast,
or trade authorization, and it does not reorder the liquidity-first
watchlist. Missing components are omitted and the remaining weights are
renormalized.

### Optional context: industry breadth and news/event risk

Two more score components can be added from files other skills write; the
scanner makes no extra network requests for them. Without the flags, scores
are exactly the base components.

- `--sectors FILE`: the JSON from `swing.py --sector-rotation` (for example
  `trader/swing-watchlist.json`). A hit's industry comes from the universe
  CSV's `Industry` column (`--universe` or `universe_file`); the
  `industry_breadth` component is the share of that industry's observed
  members closing above their fast EMA. It is left out if the file's last
  observation is more than `trade_scoring.context.sector_max_age_days` (5) old,
  if fewer than `min_industry_observed` (3) members were observed, or if the
  stock has no industry. This is industry breadth within the selected
  universe, not sector-index relative strength: the sector indices have no
  verified mapping to the CSV's industry names.
- `--news FILE`: the output of `news.py --json --all` (`--all` so already-seen
  items still count). The `event_risk` component is the lowest score in
  `trade_scoring.context.event_risk_scores` among the news tags and exchange
  announcement categories for that stock within `event_window_hours` (48)
  before the scan time; news with no scored label counts as 100. Defaults:
  halt 0, risk 0, legal 30, earnings 50, results 50, board_meeting 60,
  merger_acquisition 60, fundraising 60. These are heuristics; tune them in
  config. A stock the news run did not cover, a run older than
  `news_max_age_hours` (24) or without `--all` leaves the component out.

Both default to a weight of 0.15 in `daily_weights` and `orb_weights`. A file
dated after the scan time is refused (no look-ahead). Each hit records the
inputs it used under `context`, and the output records the files under
`context`. The risk gate stays independent of these scores.

## The opening-range breakout scan (during the session)

The opening range is the first `--or-minutes` (15) of the session: the 9:30,
9:35 and 9:40 five-minute bars. A hit is the first completed 5-minute bar
to CLOSE above the range high, at that bar's close time.

1. Stage 1, every symbol: spark closes of today's 5-minute bars, 20 a
   request. A chart goes on only if a completed bar after the range closed at
   or above the highest close of the range. That is a necessary condition
   (the range high is at least every range close), so no breakout is lost.
   Spark only selects charts here: spark skips some 5-minute bars that the v8
   chart has, so a chart with a gap in its spark bars is not dropped but
   rechecked on its v8 chart in stage 2 (at most `--max-confirm` of them, most
   traded first). It is left out for a missing bar only when the v8 chart has
   the gap too, and the scan names it.
2. Stage 2, each candidate: the v8 chart with real highs and lows, one
   request each. Range high = the highest high of the range bars, range low =
   the lowest low. On a strong morning most charts are candidates, so stage 2
   checks at most `--max-confirm` (200) of them, the most traded first (price
   times volume so far), and prints PARTIAL with the count it skipped.
   `--max-confirm 0` checks them all.

Timing, live on Tue Oct 20 2026 (a strong morning): 100 liquid names at
10:01 AM took 35 seconds (5 spark requests, 70 v8 charts, 51 of 91 usable
charts broke out). The whole universe at 10:03 AM took about 4 minutes (298
spark requests, then 200 v8 charts): 2,448 usable charts, 1,782 candidates,
the 200 most traded checked, 119 of those broke out. For a fast answer, scan
the daily watchlist or a list of names you trade (`--watchlist`, `--symbols`).

A chart is usable only when every 5-minute bar from 9:30 to the cutoff is
there; a missing bar means a halt or a thin stock. Null closes are dropped,
a bar off the 5-minute grid (the live tick, like 10:58:07) is dropped, and a
bar counts only once it is complete (start + 5 minutes). Before 9:50 AM, on a
weekend or holiday, after the close, or after `no_entries_after` (an expired
setup) it prints one plain line and writes nothing. The 1:00 PM early closes
are in the calendar.

### India: the cost filter

On a tight range, India's round-trip charges (brokerage, STT, exchange, GST,
SEBI, stamp) can eat a big share of the risk: ETERNAL broke out at 413.30
with the or-mid stop at 410.35, and estimated costs were about 15% of the
2.95 risk. So for `"market": "IN"` with a cost model, every orb hit gets a
check that ASSUMES trader-exit's default stop, the opening-range midpoint
rounded down to the paisa:

- entry = the breakout bar's close (the hit price), stop = or-mid,
  risk = entry - stop
- qty = the most whole shares whose loss at the stop plus estimated costs
  fits `max_loss_per_trade_inr` (as trader-budget sizes it), at least 1;
  with no max loss configured it uses 1 share and says so
- cost_share = `market_costs.round_trip(entry, stop, qty, model, "buy")["total"]`
  / (risk x qty), written on the hit as
  `cost_check: {stop, risk_per_share, qty, est_costs, cost_share}`

A hit with cost_share at or above `max_cost_share` (default 0.10, top-level in
`trader/config.json`; `--max-cost-share X` overrides it) is not dropped
silently: it moves out of the hits to its own line and to
`left_out_for_costs` in the watchlist, and the counts say so:

```
2 of 2 charts closed above their opening-range high by 09:40; 1 is left out for costs (below), 1 kept:
     09:35  WIDE   INR 111.00  range 95.00 to 110.00  +0.91% over  score 100.0  costs 3.1% of risk
Left out for costs (estimated costs >= 10% of the risk at the opening-range-midpoint stop):
  COST-DOMINATED: skip  ETERNAL      stop 0.71% of price < 2.45% cost floor; costs 34.4% of the risk
```

Each left-out name is listed once: a COST-DOMINATED one on its own line, any
other after the colon with its cost share.

`--max-cost-share 0` (or `"max_cost_share": 0`) turns the filter off. A
hit whose risk at the or-mid stop is not above 0 is kept unchecked with a
note; with no usable cost model nothing is checked and it says so. If you
will use a wider stop (or-low, ATR), the real share is lower: rerun with
`--max-cost-share 0` and size it in /trader-budget. The exit code is 0 only
when at least one hit is kept. The US scan is unchanged.

### India: COST-DOMINATED opening-range breakouts

For `market: IN`, each breakout is sized at the opening-range-midpoint stop
to your max loss per trade (and position cap) with the cost model's
round-trip estimate. One whose costs are `max_cost_share` (0.10) or more of
the risk moves to `left_out_for_costs` and prints as
`COST-DOMINATED: skip  SYMBOL  stop 0.71% of price < 2.45% cost floor`, with
its cost share. `--max-cost-share 0` turns this off. Nothing about your risk
limits changes.

## Data and limits

- Yahoo's chart and spark endpoints are free, unofficial and can lag. Bars are
  5-minute bars, bar by bar, never tick by tick. query2 first, query1 on a 429
  or 5xx, one retry after a 5-second wait on a 429.
- Partial results are said as partial: "Fetched 4,980 of 5,259 charts (279
  failed or had no data)". Never round a partial scan up to "the whole market".
- NYSE holidays and early closes for 2026-2028 (nyse.com, read 2026-12-15).

## Steps

1. Once a week or so: `scan.py universe`.
2. Before the open: `scan.py daily`. Tell the user the counts (fetched,
   liquid, scanned, hits) and the top few by setup.
3. After 9:50 AM ET (10:15 is the classic): `scan.py orb`. Tell the user how
   many usable charts broke their range and when, and that a later hit is
   closer to the price now.
4. The user picks one chart. Hand it on: `/trader-news TICKER` (what is moving
   it), then `/trader-entry TICKER` (the entry bar by bar). Never pick for them.

## Example: the reel

Monday Oct 19 2026, scan at 10:15 AM over the reel's 234-ticker wall
(`tests/fixtures/trader-scanner/wall5m-2026-10-19.json.gz`, real Yahoo charts):

```
python3 scan.py orb --offline wall5m-2026-10-19.json.gz --now "2026-10-19 10:15" --min-price 0
Fetched 233 of 234 charts (1 failed or had no data); 231 usable; 95 candidates, 95 confirmed with real highs and lows.
Failed:
  SQ: no data for SQ: No data found, symbol may be delisted
Left out for missing 5-minute bars (gaps are never filled): PARA, WBD.
42 of 231 charts closed above their opening-range high by 10:15 AM:
   9:50 AM  AMC         $2.97  range 2.90 to 2.96  +0.50% over
  ...
  10:15 AM  TSLA      $364.18  range 354.47 to 362.18  +0.55% over
```

The reel's wall had no price floor (AMC at $2.97 is one of the 42), hence
`--min-price 0`; with the default $5 floor it is 41. TSLA's range is the 9:30
to 9:40 bars, high 362.18, low 354.47; the 10:10 bar closed at 364.18, 0.55 %
over the high, at 10:15 AM. The user picks TSLA and Claude hands it to
`/trader-news TSLA`, then `/trader-entry TSLA`. In the reel the universe was
5,259 US stocks; this tool's rule gives 5,943 on the same files.

The pre-market scan that morning (closes through Fri Oct 16, the reel's daily
charts) tags BLK, CI, XOM and HD a 20-day breakout, CCL a bull flag, F, JPM
and GE a reclaim of the 20-day average, and BAC, MS, RIVN and PLUG oversold,
as the reel did. On closes it also tags KO (breakout), RCL (flag) and PNC (an
oversold bounce).

## Rules

- A STALE line appears when the newest daily close is older than the last
  completed session (by the bundled calendar): the data provider has not yet
  delivered that close. Say so and rerun before acting on the hits.

- Say what was scanned: how many symbols, how many charts came back, how many
  were usable, and the time of the data.
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- Never print a P&L, a return or a profit figure.
- A hit is stale once the price has moved on. Re-run before acting on it.

## What it never does

It never places, sizes or checks an order, never says which stock to buy,
never calls data real time, and never promises that a setup works.

## Market switch and India setup

The shared `trader/config.json` selects `"market": "US"` (default) or
`"market": "IN"`. For India, set `"market": "IN"` and choose
`trader-scanner/nse_nifty50.csv` or `nse_nifty200.csv` with `universe_file`.
The scan sends `.NS` symbols to Yahoo and writes bare NSE symbols for the
other skills (`--symbols TCS.NS` is written as `TCS`). See [README](../README.md#market-selection-and-indian-setup)
for the complete setup.

With `"data_provider": "groww"` (India only), daily and ORB scans fetch one chart per symbol from Groww's read-only
candles endpoint instead of Yahoo; see the README's Groww section for the token
and limits.

## Known limitations

- Yahoo data can be delayed, missing or rate-limited; a partial scan is not a
  complete-market scan.
- NSE holidays are bundled for 2026 and 2027 (NSE/CMTR/78111); BSE for 2026 only.
  For other years the session checks refuse to run rather than assume a trading day; add
  later years from the official NSE/BSE holiday circulars.
- The India universe is a CSV snapshot that you must keep current; BSE is not
  included.

## Data provider (Yahoo, Groww, Angel One)

`data_provider` in `trader/config.json` picks the candle source: `yahoo`
(default), or for India `groww` or `angelone` (read-only historical candles;
Angel One needs `ANGELONE_API_KEY` and `ANGELONE_JWT_TOKEN` in the
environment). `--provider NAME` overrides it for one run, before or after the
subcommand; an unknown name, or an India-only provider in a US run, stops
with an error. The fetch line names the provider in use. `data_fallback` (off by default) does not apply to scans: a symbol the broker fails on is listed as failed with its reason, so a scan never mixes providers. Each fallback prints a
`FALLBACK:` line and a run that used more than one provider says `MIXED
PROVIDERS`; a series is never spliced from two providers. See the README's
"Switching providers and fallback".

## Tradeable versus cost-dominated (India)

The opening-range output lists kept hits under `TRADEABLE at <budget>`. Each
row shows its stop width and the minimum stop width, `(min X%)`, at which
estimated costs fall under `max_cost_share` (10%) of the risk. Hits at or over
it are listed under `Left out for costs`, as `COST-DOMINATED: skip` with the
same numbers. Each check in the watchlist JSON carries `stop_pct` and
`min_stop_pct`. On the tested days every 5-minute breakout was cost-dominated
at Rs 50,000, which is why `morning` points to swing research by default.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper only for US orders (`"paper": true`); live orders are blocked and must
  never be sent.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
