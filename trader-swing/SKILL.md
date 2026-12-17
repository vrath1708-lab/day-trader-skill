---
name: trader-swing
description: >-
  Swing Research. Ranks US or NSE/BSE charts against a configured market
  benchmark using weekly, daily, 4-hour or complete hourly bars, transparent technical and
  relative-strength rules, and optional fresh fundamentals supplied in a
  sourced CSV. Reports data gaps and unavailable inputs instead of filling
  them. It is research only: it has no order, broker, sizing, or execution
  path. Use when the user asks for swing setups, multi-timeframe stock
  research, relative strength, or a ranked chart watchlist.
argument-hint: "[--timeframe daily|weekly|4h|1h] [--symbols TICKER,...] [--fundamentals FILE]"
---

# trader-swing

This tool creates a research ranking, not a buy list or a prediction. A score
is a weighted match to configurable rules. It is not a probability, expected
return, financial advice, or a recommendation. The user decides what to
research next.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/swing.py" --json
python3 "${CLAUDE_SKILL_DIR}/swing.py" --symbols INFY,RELIANCE --timeframe daily
python3 "${CLAUDE_SKILL_DIR}/swing.py" --timeframe 1h --limit 20
python3 "${CLAUDE_SKILL_DIR}/swing.py" --timeframe weekly --symbols INFY,TCS
python3 "${CLAUDE_SKILL_DIR}/swing.py" --timeframe 4h --limit 20
python3 "${CLAUDE_SKILL_DIR}/swing.py" --fundamentals trader/fundamentals.csv
python3 "${CLAUDE_SKILL_DIR}/swing.py" --offline trader/saved-chart-folder --no-write --json
python3 "${CLAUDE_SKILL_DIR}/swing.py" --sector-rotation --json
```

For offline replay, the folder or bundle must contain a Yahoo chart for every
selected stock and the configured benchmark.

The shared `trader/config.json` selects `"market": "US"` or `"market": "IN"`.
The default benchmarks are SPY for US, `^NSEI` for NSE and `^BSESN` for BSE.
Set `swing.benchmark` to another Yahoo symbol when appropriate. Bare NSE/BSE
equity symbols are accepted; the configured Yahoo suffix is added automatically.

## Data and validation

- Daily mode requests up to `swing.history_period` (default `2y`) of 1-day
  Yahoo chart data. Hourly mode requests `swing.intraday_period` (default
  `60d`) at Yahoo's `60m` interval. Weekly mode requests
  `swing.weekly_period` (default `5y`) of 1-day data and scores completed ISO
  weeks. 4-hour mode requests `swing.four_hour_period` (default `6mo`) of
  `60m` data. Every bar-count setting (`min_history_bars`,
  `relative_strength_bars`, indicator periods) counts bars of the selected
  timeframe, so the default 200-bar minimum means 200 weeks in weekly mode.
- The default NSE universe is the configured editable NIFTY 50 CSV. Set
  `universe_file`, pass `--symbols`, or cap work with `--limit`. An empty
  `--symbols ""` is refused rather than read as "the whole universe".
- For US, use `--symbols` or first create `trader/universe.txt` with
  `python3 trader-scanner/scan.py universe`.
- Yahoo data is public, unofficial and can be delayed, incomplete or corrected.
  No API key is used. Network retries, host fallback and caching use the
  existing scanner's shared Yahoo helpers.
- India only: with `"data_provider": "groww"` in the config and a token in the
  `GROWW_ACCESS_TOKEN` environment variable, charts come from Groww's
  read-only historical-candles endpoint instead (`1day` for daily/weekly,
  `1hour` for hourly/4-hour), and the output `source` reads
  `Groww Trade API`. Groww failures are reported per symbol; there is no
  automatic Yahoo fallback. Only `^NSEI` and `^BSESN` map to Groww index
  symbols, so other sector indices show as unavailable. See the README's
  Groww section for the token, timestamp assumptions and limits.
- OHLCV arrays must align, prices and volume must be valid, and duplicate
  daily bars or timestamps are rejected. Bars after `--as-of` are removed.
  An `--as-of` later than the real clock is refused: it would read the bar
  still in progress as a finished one.
- In hourly and 4-hour mode, a candle with a price range but zero volume is
  treated as missing volume, because price cannot move without trades (Yahoo
  reports 0 for most NSE 09:15 hourly candles). A 4-hour block containing one
  has no volume, and when the relative-volume window has a gap the volume
  component is left out and the remaining weights are rescaled. Each
  candidate reports `bars_without_volume`. Flat zero-volume candles keep 0.
- Daily bars for the current market date are omitted until the configured
  close. Hourly candles outside regular market hours, off the 60-minute grid
  (including Yahoo's live tick, like 13:38:31, during the session), or
  extending beyond the session close are excluded and never used as a candle; the short final Indian
  15:15 candle is not treated as a full hour.
- 4-hour bars are session-anchored: four hourly candles from the open, with
  a shorter last block (NSE 13:15-15:30, NYSE 13:30-16:00). Only in 4-hour
  mode, the short closing hourly candle (NSE 15:15) is used, and only after
  the session has closed. A past session missing any expected hourly candle
  is skipped and listed in `skipped_incomplete_sessions`; for today's
  session, only finished blocks up to the first gap are kept.
- India 4-hour history must fall in verified calendar years (2026 only); a
  weekday in an unverified year stops the symbol with an error rather than
  guessing the session. Keep `four_hour_period` within the verified years.
- The current ISO week is omitted from weekly trend until the week has closed.
  Weekly bars are aggregated from available hourly or daily candles; missing
  candles are never synthesized.
- The minimum history, number of symbols, timeframe windows, weights,
  fundamental age limit and thresholds live in `swing` within the market
  profile. If the stock or benchmark lacks required aligned history, the
  symbol is reported as failed, not scored using made-up values.

## Ranking rules

The default technical output uses EMA 20/50/200, Wilder RSI 14, MACD 12/26/9,
ATR percent 14, 20-bar average volume and relative volume. Periods can be
overridden in `swing.indicator_periods`. Relative strength is the stock's
percentage return minus the benchmark's return over the same aligned
`swing.relative_strength_bars` observations.

The composite score is 0-100 and has five named components:

- **Trend:** equal-weight checks for close above EMA 20, EMA 20 above EMA 50,
  and EMA 50 above EMA 200.
- **Momentum:** mean of `100 - abs(RSI - momentum_rsi_target) *
  momentum_rsi_penalty_per_point` (clamped at zero) and 100/0 according to
  MACD above/below its signal.
- **Relative strength:** `50 + relative_strength_pct *
  relative_strength_score_per_pct`, clamped to 0-100.
- **Volume:** relative volume divided by `relative_volume_score_cap`, scaled
  to 100 and clamped. These scoring parameters are in the shared config.
- **Fundamentals:** threshold checks on user-provided ROE, revenue growth,
  debt/equity and P/E values.

Only available components contribute; the result includes the normalized
weights actually used. This avoids treating missing fundamentals as a zero
or silently claiming that they were checked. The thresholds are configurable
examples, not validated investment criteria.
The composite uses the same shared scoring helper as scanner and Time
Machine results; it remains a research ranking, not a probability,
recommendation or trade permission.

## Optional sector rotation

Pass `--sector-rotation` with `market: "IN"` to compare configured NSE sector
indices with NIFTY 50. The default index symbols and observation windows
(5, 21 and 63 completed daily observations) are in `sector_rotation` within
the shared config. All index and benchmark returns use the same common dates.
The output includes relative strength, trend, change in weekly momentum, and
leading/lagging sectors when at least two indices have enough common history.
An index with missing or insufficient bars is explicitly marked unavailable;
the tool never fills a series.

Industry breadth is calculated only for the symbols in the selected current
universe whose CSV has `Symbol` and `Industry` columns. It reports observed
coverage, daily advances/declines, and the share above the configured fast
EMA. This is not official sector-index membership or historical breadth:
current NIFTY constituents can introduce survivorship bias. For offline use,
the fixture folder must include the configured sector charts and `^NSEI`;
missing charts are reported, not fetched from the network.

## Optional fundamentals file

No fundamentals or corporate events are fetched by this skill. To include
fundamental checks, supply a locally maintained CSV with columns:

```csv
symbol,as_of,source,roe_pct,revenue_growth_yoy_pct,debt_equity,pe_ratio
INFY,2026-10-01,company annual report,18.5,10.2,0.12,24.0
```

`symbol`, ISO `as_of` date, and a human-readable `source` are required.
Numeric fields are optional; blank cells are not scored. Future-dated rows
are rejected, duplicate symbols are rejected, and rows older than the
configured maximum age are labeled stale and excluded from scoring. The
example row is illustrative only; replace it with values you have verified.

## Output and safety

Results are written to `trader/swing-watchlist.json` unless `--no-write` is
used. Each candidate includes the bar date, timeframe, benchmark-relative
return, indicator readings, weekly trend, score breakdown, effective weights
and fundamentals status/source. Failed symbols and their reasons are listed,
in the text output (`Failed:`) and under `failures` in the JSON. A symbol
whose last bar is older than the newest among the ranked symbols (its
provider has no later bar) is still ranked on its own bars but flagged
`BEHIND` in the text and with `lag` in the JSON; the missing bar is never
filled.

There is deliberately no broker integration, order ticket, position sizing,
or trade execution in this skill. Never describe a ranked chart as a buy,
sell, or guaranteed setup. The US paper-only order workflow and the India
manual ticket flow remain separate.

## Known limitations

- Daily scans print a STALE line when the newest daily close is older than the
  last completed session, and record it under `stale`. Nothing is filled in.

- Yahoo chart history limits and availability can change; two years is an
  observed request window, not a promise of a fixed number of bars.
- BSE `.BO` history is uneven across symbols; names below the configured
  history minimum are reported as failures, not scored.
- Hourly completeness means each included candle is a full in-session hour;
  this scanner does not reconstruct missing intervals or validate exchange
  trade-by-trade coverage.
- Weekly levels are derived from supplied chart bars and use ISO weeks.
  Past weeks are not checked against an exchange calendar, so a week with a
  missing daily candle is built from the candles that are present.
- Groww candle timezone, start/end labelling and delay are not documented by
  Groww; offset-free times are read as IST candle starts and close-labelled
  intraday candles are refused.
- Sector indices use unofficial Yahoo chart symbols. Industry breadth reflects
  only the configured current universe and its available daily data.
- User-supplied fundamentals are not audited, normalized across accounting
  standards, or independently verified.
- No automatic earnings calendar, corporate-action, sector-strength, or
  filing source is used. Treat unavailable event data as unknown.

## Data provider (Yahoo, Groww, Angel One)

`data_provider` in `trader/config.json` picks the candle source: `yahoo`
(default), or for India `groww` or `angelone` (read-only historical candles;
Angel One needs `ANGELONE_API_KEY` and `ANGELONE_JWT_TOKEN` in the
environment). `--provider NAME` overrides it for one run; an unknown name stops
with an error. `data_fallback` (off by default) refetches a symbol's whole series from the next provider when the first fails. Each fallback prints a
`FALLBACK:` line and a run that used more than one provider says `MIXED
PROVIDERS`; a series is never spliced from two providers. See the README's
"Switching providers and fallback".
