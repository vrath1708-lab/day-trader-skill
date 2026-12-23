# The Day Trader skill for Indian markets

14 Claude skills for trading Indian markets (NSE first, BSE where supported): scan charts, track news,
time entries and exits, plan swing trades with Indian costs, paper trade and keep a journal.

Free, MIT, no signup or market-data API key. The tools are plain Python that read public data: Yahoo
Finance charts (`.NS` symbols), NSE and BSE announcements, and optionally Groww or Angel One candles
with your own read-only token. US markets stay supported.

One scans the NIFTY universe for setups and labels every one whose stop is too tight for Indian costs.
Another ranks swing charts against the NIFTY 50. One watches a setup bar by bar and tells you the
moment to get in, and another sets your stop, target and exit date before you do. Sizing, the risk
check, the paper trader and the journal all count STT, stamp duty, GST, exchange charges, DP charges
and slippage, so every number is after costs.

**Nothing in this pack can place an order.** For India it writes a manual ticket that you enter with
your broker yourself; paper trading is the default. **No setup has shown an edge yet: paper trade for
2 to 4 weeks first.**

> **Credit.** This is an Indian-market adaptation of Jake Schincariol's
> [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (MIT), the Trader skill v2.
> His original covers US markets; this version adds NSE/BSE sessions and holidays, Indian costs,
> Groww and Angel One data, swing mode, a paper trader and a journal.

## Install

Paste this into Claude:

```
https://github.com/vrath1708-lab/day-trader-skill

install skill
```

Or as a plugin, in Claude Code:

```
/plugin marketplace add vrath1708-lab/day-trader-skill
/plugin install day-trader-skill@day-trader-skill
```

Claude Code namespaces plugin skills, so installed as a plugin they show up as
`/day-trader-skill:trader-scanner` and so on. Copy the folders instead if you want
plain `/trader-scanner`:

```bash
git clone https://github.com/vrath1708-lab/day-trader-skill.git
cp -r day-trader-skill/trader-* day-trader-skill/*.py ~/.claude/skills/
```

The `*.py` files are the shared modules every tool imports from the folder
above its own, so copy them too. To keep the installed skills in step with a
clone instead, link the folders: `ln -s "$PWD"/day-trader-skill/trader-*
~/.claude/skills/` on macOS or Linux, or a directory junction per folder on
Windows (`New-Item -ItemType Junction -Path $HOME\.claude\skills\trader-scanner
-Target <clone>\trader-scanner`).

On Windows, `python3` may be the Microsoft Store placeholder rather than
Python. If `python3 --version` asks you to install from the Store, turn off
the python and python3 entries under Settings > Apps > Advanced app settings >
App execution aliases.

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. No Claude Code at all? Paste any single `SKILL.md` at the
top of a chat and it runs as a mode. You lose the Python tools, but the method
works.

The tools need Python 3.8 or newer. Nothing to pip install. The SEC tools
(news filings, the analyst) ask you to identify yourself: put your name and
email in `trader/config.json` (`"sec_user_agent": "Your Name you@example.com"`)
or in the `SEC_USER_AGENT` environment variable.

## Market selection and Indian setup

The shared `trader/config.json` controls the market for the skills. **For India, start by copying
`trader-budget/config.india.example.json` to `trader/config.json`**: NSE, a Rs 50,000 budget, Rs 500 max
loss per trade, Rs 1,500 daily loss limit, entries 09:30 to 15:00, flat by 15:15, manual tickets, paper,
and swing research as the default path. Change the money limits to your own. (`config.example.json` is the
US file: dollar limits, New York time and the US broker flow. Copying it and only setting
`"market": "IN"` leaves a 5,000 budget and a 50 max loss, far too small for Indian costs.)
The `"market": "IN"` profile uses Asia/Kolkata, NSE hours
09:15-15:30, INR, Yahoo's `.NS` suffix and a flatten alert 15 minutes before
the configured close. NSE is the default exchange; set `"exchange": "BSE"` to
select BSE's calendar, `.BO` suffix and `^BSESN` swing benchmark.

Switching an existing US config to India: a time you set is kept when it is
valid in the India session (for example `"no_entries_before": "09:45"`, a
later first entry than the India default 09:30). The US defaults that are not
valid for India are replaced with the India default, and each replacement
prints one `NOTE:` line on stderr (once per run) naming the key, the ignored
value and the value used: `no_entries_after` 15:30 (at the India close, so
15:00 is used), `flat_by` 15:55 (after the close, so 15:15 is used) and
`broker` `alpaca` (India uses `ticket_only`). Set your own India values to
silence the note.

The bundled NSE and BSE trading and settlement calendars are verified for
2026, and the NSE trading calendar for 2027 too. Settlement-only holidays do not close the regular trading session.
Muhurat sessions are reported separately and are never treated as normal
weekday sessions. When an Indian exchange calendar is missing for a year, the
clock and session checks fail closed instead of assuming weekdays are trading
days. NSE 2027 trading holidays are included from NSE circular
NSE/CMTR/78111 (22 Dec 2026), checked against the official PDF; the 29 Oct 2027 Muhurat
session has no published timings yet and is reported as a special session, not
a normal day. BSE 2027 and the 2027 settlement holidays are not included yet,
so a BSE profile still refuses 2027. Source links and verification dates are in
[`market_calendar_data.py`](./market_calendar_data.py).

The default India universe is the editable
[`trader-scanner/nse_nifty50.csv`](trader-scanner/nse_nifty50.csv). To use the
NIFTY 200 file or your own list, set `universe_file` to its path in the shared
config. Use bare NSE symbols such as `INFY` in trader files; data tools append
`.NS` when requesting Yahoo data. Set an INR budget and review the
configurable India cost model and slippage before using estimates.

Market-data and news reads use public endpoints without API keys, unless the
optional Groww provider below is enabled for India. The Time
Machine checks complete five-minute intervals against the configured exchange
calendar, reports missing and late-session coverage, and shortens its replay
cutoff if fewer than 20 prior sessions support a later close. It never fills
missing candles. Yahoo's delay status is shown as unknown when the response
does not provide explicit delay metadata; the age of a candle is not evidence
of real-time delivery. For a manually maintained source, the Time Machine can
read `--offline FILE.csv` or, when explicitly enabled, try `--fallback-csv
FILE.csv` after Yahoo fails. CSV columns are
`symbol,timestamp,open,high,low,close,volume`; timestamps must be ISO and on
the five-minute grid. Naive timestamps use the configured market timezone;
offset timestamps are converted to UTC. The symbol, prices, OHLC ranges,
volume and duplicate timestamps are validated. The CSV's provenance is
included in the Time Machine result.

### Optional Groww data (India)

For India, the scanner, entry timer, exit, swing and the Time Machine can read
candles from Groww's Trade API
instead of Yahoo. Set `"data_provider": "groww"` in `trader/config.json`
(default `"yahoo"`; `"groww"` is accepted only with `"market": "IN"`) and put
a Groww access token in the `GROWW_ACCESS_TOKEN` environment variable:

```powershell
$env:GROWW_ACCESS_TOKEN = "<token from Groww's Trade API page>"   # this terminal only
```

```bash
export GROWW_ACCESS_TOKEN="<token from Groww's Trade API page>"
```

Groww's docs list an active Trading API subscription as a prerequisite. In a
live check (December 2026), a valid token on an account without it could read
`/v1/user/detail` but got HTTP 403 "Access forbidden" from the candles
endpoint; the provider reports that as a subscription problem, not a token
problem. Keep the token out of `trader/config.json`, chat and git. Groww access tokens
expire daily at 6:00 AM, so a new one is needed each trading day; a rejected
token is reported with that reminder and the token itself is never printed.
Only the read-only `GET /v1/historical/candles` endpoint is called (headers
`Authorization: Bearer`, `X-API-VERSION: 1.0`, segment `CASH`); no Groww order,
portfolio or account endpoint is used, and India stays ticket-only.

- Swing requests Groww `1day` candles for daily and weekly mode and `1hour`
  candles for hourly and 4-hour mode. The Time Machine requests 60 days of
  `5minute` candles. The scanner requests `1day` candles (daily scan) or
  `5minute` candles (ORB) one symbol at a time, since Groww documents no
  batch endpoint, and stops after the first HTTP 401/403 rather than repeating
  it for every symbol; ORB needs no second confirmation fetch because Groww
  candles carry real highs and lows. Without Yahoo's market-volume field, the
  daily volume floor uses the latest daily candle's volume. The entry timer and
  exit request `1minute` or `5minute` candles back to the plan's session; exit
  uses the fetch time to drop a still-forming bar. Long ranges are split at Groww's documented per-request
  maximum (30 days for 5-minute, 180 days for hourly and daily), with a short
  pause between requests and one wait-and-retry on HTTP 429.
- Groww's documentation does not state the candle timezone, whether a candle
  is labelled by its start or its end, or whether an in-progress candle is
  returned. Timestamps without an offset are read as exchange-local (IST)
  candle starts. An intraday candle labelled at or after the session close is
  refused rather than guessed at, and the usual completeness, calendar and
  look-ahead checks still apply. Verify the first live results against your
  broker's chart.
- Groww symbols are built as `NSE-INFY` or `BSE-RELIANCE` from the configured
  exchange. Only the NIFTY 50 (`^NSEI` -> `NSE-NIFTY`) and SENSEX (`^BSESN` ->
  `BSE-SENSEX`) benchmarks are mapped; other sector indices are reported as
  unavailable in `--sector-rotation`.
- There is no automatic fall back to Yahoo when Groww fails unless you turn on
  `data_fallback` (below); the Time Machine still honours an explicit
  `--fallback-csv`. `--offline` runs never call Groww. Alerts and news still
  read Yahoo for prices.

### Optional Angel One SmartAPI data (India)

`"data_provider": "angelone"` (India only) reads read-only candles from Angel
One SmartAPI's historical endpoint. Set two environment variables yourself:
`ANGELONE_API_KEY` (your SmartAPI app's API key) and `ANGELONE_JWT_TOKEN` (the
JWT from your own SmartAPI login). The tool has no login code, so it never
handles your PIN or TOTP; the values are never printed, and a missing one
gives "Angel One provider not configured" with nothing fetched.

- What is verified: the candle route, headers and body fields from the
  official Python SDK; intervals, the `yyyy-MM-dd hh:mm` date format, the
  `[timestamp, open, high, low, close, volume]` candle shape and the per-request
  limits (1-minute 30 days, 5-minute 100, daily 2000) from SmartAPI's docs;
  15-minute 200 days as you supplied it. Hourly candles are requested 30 days
  at a time because their limit could not be read.
- Seen live on 17-18 Dec 2026 (not documented anywhere readable): timestamps
  carry an explicit IST offset (`2026-12-16T09:15:00+05:30`); candles are
  labelled by their start (the first 5-minute candle is 09:15) and the one
  still forming is returned; the 09:15 candle has real volume; rate limiting
  comes back as HTTP 403 "Access denied because of exceeding access rate" in
  bursts, and refused requests seem to extend the block; an expired session
  token comes back as HTTP 200 with "Invalid Token" (tokens expire every day:
  log in again). A timestamp without an explicit offset stops the fetch,
  requests are paced at 1 a second (`angelone_requests_per_second`), and one
  rate-limit answer (HTTP 429, or that 403) gets one wait-and-retry.
- Symbols map through Angel One's public scrip master, cached in
  `trader/cache/` and refreshed weekly: only an NSE `-EQ` listing is used, and an
  unknown or ambiguous symbol is an error. Indices and BSE are not mapped.
- Past request windows are cached; today's never is. Future-dated and
  pre-open candles are refused. Candles labelled at or after the 15:30 close
  (after-close trading, such as a 15:35 candle seen on 14 Dec 2026) are left
  out of the series and counted in a data note. A zero-volume 09:15 bar,
  missing bars and frozen prices are flagged, never filled.
- The no-order test allows exactly one POST in the codebase (this candle
  endpoint) and fails on any SmartAPI order, GTT, position, e-DIS, margin,
  login or logout route or SDK method name.

### Switching providers and fallback

- `--provider yahoo|groww|angelone` on scan, swing, entry, exit, the Time
  Machine and `scripts/daily.py` overrides `data_provider` for one run, placed
  before or after the subcommand (`scan.py --provider angelone daily` and
  `scan.py daily --provider angelone` are the same). An unknown name stops
  with an error, and so does `groww` or `angelone` in a US run; neither ever
  falls back to Yahoo silently.
- `"data_fallback": ["yahoo"]` (off by default) lets entry, exit, swing and
  the Time Machine refetch a symbol's whole series from the next provider when
  the first fails. Each fallback prints `FALLBACK: ...`, results are labelled
  with the provider that supplied them, and a run that used more than one says
  `MIXED PROVIDERS`. A series is never spliced from two providers. The scanner
  does not fall back: a failed symbol is listed as failed with its reason, and
  when every symbol fails (an unconfigured provider, say) it prints `Could not
  run:` with the reason, exits 1 and leaves `trader/watchlist.json` unchanged.
- `scripts/compare_providers.py` compares two providers (or two saved chart
  files) bar by bar: missing bars, OHLC and volume differences beyond a
  tolerance, and a consistent timestamp offset.

The Time Machine also compares the fixed historical rule across earlier and
later chronological periods (the later holdout is divided into sequential
folds), reports outcomes by a prior-session trend
classification (last close versus the mean of earlier closes), and gives a
Wilson interval for target share among trades that hit either target or stop.
These checks do not fit or optimize strategy parameters; confidence intervals
are descriptive, gross of costs, and are not proof of future performance; the
intervals assume independent decisive outcomes and do not adjust for serial
dependence. History trades also get per-trade metrics in R (win rate,
expectancy, profit factor, maximum drawdown, streaks, and non-annualized
Sharpe/Sortino) for the full sample, the holdout and each fold, plus net
money figures when India costs apply. With at least 10 trades, a seeded
circular block bootstrap of the trade sequence (2,000 resamples) reports a
5th-95th percentile range of total R, the median and 95th percentile maximum
drawdown, and the share of resamples ending below 0R. Their lookback, trend-neutral band, holdout fraction, fold count,
and confidence level are configurable under `timemachine_validation` in the
shared config.

Scanner, swing, and Time Machine also share an explainable 0-100 research
scorer. Scores are heuristic rankings, not probabilities or trade
authorizations; Time Machine score-band results use only its chronological
holdout and require at least 20 trades per band. Optional risk controls
include weekly logged stop-risk, portfolio drawdown and exposure, sector
concentration, user-supplied historical correlation, and ATR/gap allowance.
They are configurable and disabled unless enabled, except gross exposure's
100% default cap. Correlation requires a user-maintained daily-close CSV;
drawdown requires a maintained `portfolio.peak_equity`; ATR controls require
a positive `atr` in the plan. No external service is used to fill these
inputs. Named risk profiles are user-defined configuration overlays; no
prebuilt profile is represented as suitable for an account.

Swing defaults are in the shared market profile and can be overridden with
the `swing` object in `trader/config.json`. US uses SPY, NSE uses `^NSEI`, and
BSE uses `^BSESN` as the default relative-strength benchmark. The swing
scanner reads up to two years of daily, five years of daily (for weekly
bars), six months of hourly (for 4-hour bars) or 60 days of hourly Yahoo
history, compares only timestamp-aligned bars, and excludes incomplete hourly
candles and the open ISO week. 4-hour bars are session-anchored blocks of four
hourly candles; a session missing any hourly candle is skipped and reported. Yahoo availability varies; insufficient
history or a missing benchmark is reported rather than backfilled.
BSE ticker history is uneven across Yahoo symbols, so some BSE listings may
not meet the configured minimum even when the broad index benchmark is available.

For optional NSE sector rotation, run `/trader-swing` with
`python3 trader-swing/swing.py --sector-rotation --json`. The configured NIFTY
sector indexes are compared with NIFTY 50 over shared completed daily dates;
1w/1m/3m use 5/21/63 observations. The same report includes advances,
declines and above-EMA breadth grouped by `Industry` for the selected current
universe. It is not official historical constituent breadth and can have
survivorship bias. The Yahoo index identifiers were checked for chart
responses, but remain unofficial public data and may be corrected or delayed.
Missing or short histories are reported, not filled.

Fundamentals are never fetched or inferred. To include them, provide a CSV
through `--fundamentals` or `swing.fundamentals_file` with required columns
`symbol,as_of,source` and optional numeric columns `roe_pct`,
`revenue_growth_yoy_pct`, `debt_equity`, and `pe_ratio`. The `as_of` date must
be ISO format; stale rows are excluded using the configurable age limit.
Scores and thresholds are examples for transparent research, not validated
investment criteria. Missing fundamentals are explicitly omitted from the
score and the remaining component weights are normalized.

For India, the broker step is deliberately a manual MIS ticket: it has no Zerodha or
Upstox API connection and cannot transmit an order. Risk must pass the exact
proposal and the user must explicitly approve ticket generation; the user
then decides whether to enter it manually. The US Alpaca connector is
separate and uses its own credentials.

For a deterministic, network-free India workflow check, run
`python3 scripts/smoke_india.py`. It exercises scanner -> news -> entry -> exit
-> Time Machine -> budget -> risk -> ticket-only broker using the captured INFY
fixtures. It does not submit an order.

The `/trader-swing` skill ranks historical charts against a market benchmark.
It is separate from the day-trading chain and cannot create orders.

The `/trader-paper` simulator is also separate from the broker workflow. It
stores a virtual account only in the git-ignored `trader/paper/state.json`,
processes user-supplied OHLC bars, applies the configured market costs and reports
realized/unrealized results. It makes no network or broker requests. Its
manual entry fill and conservative stop-first candle handling are assumptions,
not actual executions.

The `/trader-journal` skill reviews trades that are already closed. It reads
only `trader/paper/state.json` and the fills logged in
`trader/state/broker.json`, reports win rate, costs, R, expectancy, drawdown
and streaks with breakdowns, and marks anything a record lacks (a stop, broker
costs, a setup) as unavailable. It writes nothing and cannot place an order.

## The fourteen

| command | job | what it does |
| --- | --- | --- |
| `/trader-scanner` | Chart Scanner | Scans thousands of charts for setups: opening-range breakouts, flags, oversold bounces. |
| `/trader-news` | News Monitor | Tracks breaking news on every stock you watch and flags what moves it. |
| `/trader-entry` | Entry Timer | Watches a setup bar by bar and tells you the moment to get in. |
| `/trader-exit` | Exit Planner | Sets your stop and your target before you enter, so you know when to get out. |
| `/trader-timemachine` | Time Machine | Replays every possible outcome of a trade before you risk money: 10,000 simulated sessions plus every past time the setup fired. |
| `/trader-risk` | Risk Manager | Checks every trade against your limits and stops anything over them. |
| `/trader-budget` | Budget Manager | Sizes every position to your budget and your max loss per trade. |
| `/trader-broker` | Order Executor | US connector flow behind approval; India generates a manual ticket only. |
| `/trader-alerts` | Price Alerts | Rings when a price, a stop or the opening bell hits. |
| `/trader-analyst` | Earnings Analyst | Reads earnings reports and sums up what changed. |
| `/trader-pelosi` | Pelosi Tracker | Reads Congress's stock-trade disclosures the minute they are filed. |
| `/trader-swing` | Swing Research | Ranks weekly, daily, 4-hour or hourly charts against the configured benchmark; optional fundamentals are user-supplied and sourced. |
| `/trader-paper` | Paper Trader | Simulates long entries, stop/target exits, costs, virtual cash and daily performance in an isolated local ledger. |
| `/trader-journal` | Trade Journal | Reviews completed paper and logged broker trades: win rate, costs, R, expectancy, drawdown, streaks and breakdowns. Read-only. |

## How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts: stop, target, flat by the close                                       (while it is open)
news / analyst / pelosi                                                        (on a schedule)
swing -> trader/swing-watchlist.json                                           (separate research output; no order path)
```

### An Indian session: Wednesday 23 December 2026, real data

A Rs 50,000 paper account, Rs 500 max loss per trade, Yahoo data.

1. **`scripts/daily.py morning`** at 12:26 IST: GO for a supervised paper session. NSE open 09:15 to
   15:30, Yahoo healthy (INFY closes through 22 Dec, today's bar forming), Angel One token valid,
   no open paper positions.
2. **`/trader-scanner orb`** at 12:27: 50 of 50 NIFTY 50 charts usable; 25 closed above their
   09:15 to 09:30 opening range, and **all 25 were COST-DOMINATED**: stops of 0.27 % to 1.43 % of the
   price, under the 2.45 % a 5-minute stop needs before costs fall below 10 % of the risk. No
   intraday trade that day.
3. **`/trader-swing --timeframe daily`**: 50 charts ranked against the NIFTY 50. ETERNAL scored 84.8
   (relative strength +14.67 %, RSI 59.4, weekly trend up). The tool also said the NIFTY 50's
   22 Dec close was not in yet, so relative strength ran through 21 Dec; nothing was filled.
4. **`/trader-exit --hold swing --stop atr:2`**: entry 406.45 at 12:30, stop 387.10 (2 x the
   daily ATR of 9.67), target 445.15 (2R). Hold up to 10 sessions: exit at the close on Wed 6 Jan
   2027. Gap risk: 9 overnight holds, including the 25 to 27 Dec Christmas closure.
5. **`/trader-budget`**: 23 shares (Rs 9,348.35). Costed as delivery (STT on both sides, stamp
   duty, a DP charge): Rs 54.90 for the round trip, so the net loss at the stop is Rs 499.95. Its
   label: **COST-DOMINATED**, a 4.76 % stop under the 5.90 % floor for a delivery trade this size.
6. **`/trader-risk`**: PASS on every limit. **`/trader-broker`** would write a manual ticket; nothing
   is sent.
7. **`/trader-paper open --from-plan`** records the swing position with delivery costs. Had ETERNAL
   opened at 380 on Mon 28 Dec, under the stop, the simulator fills at the open: a net loss of
   Rs 662.92, not the planned Rs 499.95. That is the gap risk step 4 warned about.
8. **`/trader-alerts add --from-plan`** watches the stop and target through 6 Jan, with an exit
   reminder that day.

The honest result: on that day nothing cleared the cost check. That is the tool doing its job.

### The US example: Tesla, Monday 19 October 2026, real data

This is the original reel, kept because the US mode and its tests still reproduce it.

1. **`/trader-scanner`** at 10:15 AM ET: of the 231 charts in the reel's
   scan, 42 had closed above their 15-minute opening range. TSLA is one: range 354.47 to 362.18,
   the 10:10 candle closed at 364.18, 0.55 % over the top.
2. **`/trader-news`**: the morning's TSLA headlines, in New York time
   ("Tesla-SpaceX Merger Mania Strikes Wall Street Ahead of Earnings", 8:04,
   tagged earnings and deal). Tesla reports this week: a day trade is out
   before the close, so it is not exposed to the report.
3. **`/trader-entry`** watched TSLA bar by bar. At 10:12 it said waiting (the
   10:10 bar was still forming). At 10:15 it said triggered: the first
   5-minute close above the range, 364.18.
4. **`/trader-exit`** set the plan before the entry: stop at the range's
   midpoint, 358.32, so 5.86 a share at risk; target one times that risk,
   370.04; flat by 3:55 PM either way.
5. **`/trader-timemachine`** replayed the rest of the day 10,000 times, each
   5-minute candle drawn from TSLA's own candles at that time of day over the
   previous 59 sessions (seed 19, so anyone can repeat it): target first
   29.4 %, stop first 25.5 %, still open at the close 45.1 %. It also re-ran
   the same rule on those 59 real sessions: it fired 33 times, 13 hit the
   target, 15 the stop, 5 neither. Its verdict: close to a coin flip. That is
   the point of looking before you risk a dollar.
6. **`/trader-budget`** with a $5,000 account and a $50 max loss per trade:
   50 / 5.86 = 8 shares ($2,913.44). If the stop fills at 358.32, the loss is
   $46.88. It writes one bracket order: buy 8 TSLA, stop-loss 358.32,
   take-profit 370.04.
7. **`/trader-risk`** checks it against your limits: the max loss, the daily
   loss limit, trades per day, reward to risk, the entry window, position
   size and cash. PASS or BLOCK, with the reason.
8. **`/trader-broker`** shows you the ticket in plain words. You type yes for
   that exact order. Claude calls your brokerage connector (Alpaca's MCP
   server, paper account by default), and Claude's own "Allow once / Deny"
   card asks you one more time.
9. **`/trader-alerts`** rings on the stop, the target and at 3:55 PM to
   flatten whatever is still open.

### Daily routine and evidence

The step-by-step day for India is in [docs/DAILY_ROUTINE.md](docs/DAILY_ROUTINE.md). The short version: **no edge
has been shown; paper trade for 2 to 4 weeks first.** Tools that help you judge that honestly:

- the Time Machine's **evidence verdict** (INCONCLUSIVE, REJECTED, PROMISING or PROVEN) with net-of-cost
  expectancy, a bootstrap range adjusted for `--variants-tried`, and random-entry and buy-and-hold benchmarks;
- **setup tags** on paper trades (`paper.py open --from-plan`) and broker approvals, and the journal's
  "Setups compared" view;
- `scripts/cost_floor.py`, a report of the stop width at which costs stop dominating the risk.

## The tools

All standard-library Python. The data tools read public endpoints and are
polite about it.

```bash
python3 trader-scanner/scan.py universe                                # ~5,900 US stocks, Nasdaq Trader
python3 trader-scanner/scan.py daily                                   # pre-market setups, whole universe
python3 trader-scanner/scan.py orb --at 10:15                          # opening-range breakouts so far
python3 trader-scanner/scan.py orb --max-cost-share 0.10              # India: leave out hits whose costs >= 10% of the or-mid risk (0 = off)
python3 trader-news/news.py --tickers TSLA --hours 12                  # headlines, 8-Ks, today's move
python3 trader-entry/entry.py check TSLA --setup orb                   # waiting / triggered / expired
python3 trader-entry/entry.py watch TSLA --every 30                    # bar by bar until it triggers
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write     # -> trader/plan.json
python3 trader-timemachine/timemachine.py run --write                  # 10,000 replays + the history
python3 trader-budget/size.py --write                                  # -> trader/orders.json
python3 trader-risk/check.py                                           # PASS / BLOCK per order
python3 trader-broker/ticket.py show                                   # the tickets, READY or not
python3 trader-alerts/alerts.py add --from-plan                        # stop, target, flat by close
python3 trader-alerts/alerts.py check                                  # rings what hit, once
python3 trader-analyst/facts.py TSLA                                   # quarters, growth, EPS
python3 trader-pelosi/ptr.py index --member pelosi                     # her PTRs this year
python3 trader-swing/swing.py --json                                   # non-executing swing research
python3 trader-swing/swing.py --timeframe 1h --symbols INFY,RELIANCE
python3 trader-swing/swing.py --sector-rotation --json                 # NSE sector and industry breadth
python3 trader-paper/paper.py report                                   # isolated local paper P&L
python3 trader-journal/journal.py --days 7                             # read-only review of closed trades
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline on fixtures cut from real US and NSE data: TSLA's
5-minute bars, an INFY.NS 60-day 5-minute chart, an NSE announcement, the
House Clerk's 2026 index, real PTR text and real XBRL facts. The US fixtures
reproduce the numbers in the example above.

## Architecture and safety boundaries

```mermaid
flowchart LR
    PublicData["Public data endpoints"] --> Cache["market_data.py / market_cache.py"]
    Cache --> Intraday["Scanner, news, entry, exit"]
    Cache --> Swing["Swing research"]
    Cache --> Replay["Time Machine"]
    Intraday --> Plan["trader/ plan and orders"]
    Plan --> Budget["Budget sizing"]
    Budget --> Risk["Independent risk gate"]
    Risk --> Broker["Broker ticket workflow"]
    Broker --> US["US connector: paper only, user approval"]
    Broker --> IN["India: manual MIS ticket only"]
    Paper["trader-paper: supplied prices and bars"] --> Ledger["git-ignored trader/paper/state.json"]
```

The paper simulator is intentionally outside the broker workflow. The risk
gate checks proposed broker orders but does not use a signal score as
authorization. Public data are unofficial and provider delay is unknown
unless explicitly returned. The project computes indicators and scores with
deterministic Python; language-model interpretation is not a market-data
source.

## Shared indicator engine

`market_indicators.py` provides standard-library, bar-aligned SMA/EMA, Wilder
RSI/ATR/ADX, MACD, Stochastic RSI, ROC, Bollinger Bands and historical
volatility, plus session and anchored VWAP. Volume tools include volume
averages, relative volume, spikes and OBV. Structure helpers expose
right-bar-confirmed swing levels, support/resistance, close-confirmed BOS and
CHoCH, one-time wick-and-reclaim liquidity sweeps, three-bar fair-value gaps,
pivot-candle supply/demand zones, and completed previous day/week/month levels.
These are explicit rule-based calculations, not trade recommendations.

Missing values suppress affected calculations; indicator warmup and pivot
confirmation are aligned to the point when the result becomes knowable.
Historical-volatility annualization and candle-based structure definitions
are conventions, not universal standards. Delivery percentage is calculated
only when both exchange delivery volume and traded volume are supplied; this
project does not source that field automatically. No signal is inferred when
that data is unavailable.

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It does not know your situation and it cannot see the future.
Most people who day trade lose money. You can lose money. Decide for
yourself, and talk to a licensed professional if you need advice.

**No live order may be sent.** The US connector workflow is paper-account
only; the risk check and broker ticket block US orders when `"paper": false`.
The connector account must also be visibly confirmed as paper before any
connector call. If that cannot be confirmed, stop at the dry-run ticket.
Ticket generation for India never contacts a broker. For US paper orders,
`/trader-risk` must pass the exact order, you must type yes for it in chat,
and Claude must show "Allow once / Deny"; set the brokerage tool to "Needs
approval", never "Always allow".

**Paper only.** `"paper": true` is the default and mandatory for US order
checks; `"paper": false` blocks connector tickets. Alpaca's MCP setup must
use paper keys and the paper account. Never configure this workflow to use a
live account. Keys live in environment variables, never in the chat.

**The Time Machine is a simulation, not a prediction.** It is built from the
stock's own last 60 days of 5-minute bars. The future can do things those 60
days never did: an earnings report, a halt, a headline. Treat its odds as a
reality check, never as a promise.

**A stop is a plan, not a guarantee.** In a fast market or across a gap, a
stop order can fill well past its price. The max loss shown is the loss at
the stop price.

**The data is free and unofficial.** Yahoo Finance's chart endpoint is not an
official API: it can lag, change or rate-limit you. The scanner and the entry
timer read 1-minute or 5-minute bars, not every tick. Check anything that
matters against your broker before you act on it.

**Day-trading rules.** FINRA removed the $25,000 pattern-day-trader minimum
on June 4, 2026 (Regulatory Notice 26-10), and brokers may phase the change
in until October 20, 2027, so yours may still apply the old rule. If it does,
set `"pdt_guard": true` and `/trader-risk` counts your day trades.

**Congress's trades are public, not inside information.** Members must disclose
trades over $1,000 within 45 days (the STOCK Act). The Pelosi skill reads those
public filings the minute they post.

**Taxes.** Day-trading gains are short-term gains, and frequent trading makes
wash sales likely. Nothing here is tax advice.

## Known limitations

- Yahoo Finance data and RSS feeds are unofficial, may lag, rate-limit, or
  have no items for a particular symbol. Time Machine data delay is unknown
  unless the provider explicitly supplies delay metadata; its replay cutoff
  is based on the latest complete five-minute history supported by at least
  20 sessions and can end before the exchange close. A local CSV is user
  supplied and is not certified for accuracy or timeliness. No second
  independently verified historical market-data provider is bundled.
- The optional Groww provider follows Groww's published API documentation but
  has not been checked against live Groww responses in this repository's
  tests. Groww does not document candle timezone, start/end labelling or
  delay; its access token must be renewed daily. Only NIFTY 50 and SENSEX are
  mapped as Groww index symbols.
- Indian exchange holidays are bundled for 2026 only. For unsupported years,
  session checks fail closed; add future dates from official NSE/BSE notices.
  In the last 31 days of a verified year, the scanner, entry timer, risk check
  and market clock print a WARNING line when next year is still missing.
- The bundled US exchange holiday calendar is verified through 2028; later
  years report that the holiday list is unknown. Verify future dates against
  the exchange calendar.
- NSE and BSE announcements are matched by company names in the configured
  CSV; unmatched names may not be attributed. BSE's market-wide feed can
  include debt and other non-equity notices, and its RSS descriptions may not
  contain the full linked filing.
- BSE `pubDate` values omit a timezone offset; the news monitor preserves the
  original value and interprets it in the configured market timezone.
- Exchange-announcement categories are keyword inferences, not exchange-issued
  classifications.
- The analyst and Pelosi skills are US-only (SEC and Congress filings).
- The India broker adapter is ticket-only; it does not connect to a broker
  or submit protective orders. The user must manually review any order.
- US scripts block orders when `paper` is not exactly true, but they cannot
  independently verify an external connector's selected account. If paper
  mode is not visibly confirmed, stop at the ticket.
- The isolated paper simulator is long-only and uses user-supplied prices and
  OHLC bars; it does not model partial fills, liquidity, queue position or
  actual broker execution. Its OHLC stop-first rule is conservative, not a
  fill guarantee.
- The swing workflow supports weekly, daily, 4-hour and 1-hour charts.
  Weekly bars are built from daily candles without an exchange-calendar check
  for past weeks; 4-hour bars depend on India's verified calendar years (2026
  only), so its default history is six months. Fundamentals are optional sourced CSV fields; market
  cap, ROCE, profit growth, margins, promoter holding and pledge are not
  automatically sourced or scored.
- The Time Machine reports per-trade metrics (profit factor, maximum
  drawdown, non-annualized Sharpe/Sortino) and a block bootstrap of its
  fixed-rule trade sequence, but not a ruin probability; the bootstrap only
  reshuffles trades in the sample and its block length is not fitted. Its 10,000
  bar-path simulations and historical sample are research diagnostics, not
  future success probabilities.
- Intraday and ORB scores can blend industry breadth (from a swing
  `--sector-rotation` file) and news/event risk (from `news.py --json --all`)
  when those files are passed with `--sectors` and `--news`. Industry breadth
  is measured within the selected universe, not as sector-index relative
  strength, and event-risk label scores are user-tunable heuristics.
  Risk/reward is not part of the scanner score; the risk gate remains
  independent.
- Risk profiles are user-defined overlays with no built-in presets. Verify
  every configured limit and account-currency value before use.

## Files

```
trader-scanner/     SKILL.md, scan.py
trader-news/        SKILL.md, news.py
trader-entry/       SKILL.md, entry.py
trader-exit/        SKILL.md, exit.py
trader-timemachine/ SKILL.md, timemachine.py
trader-risk/        SKILL.md, check.py
trader-budget/      SKILL.md, size.py, config.india.example.json, config.example.json (US), targets.example.json
trader-broker/      SKILL.md, ticket.py, claude_desktop_config.example.json
trader-alerts/      SKILL.md, alerts.py, alerts.example.json
trader-analyst/     SKILL.md, facts.py, metrics.example.json
trader-pelosi/      SKILL.md, ptr.py
trader-paper/       SKILL.md, paper.py (isolated simulator; state is local and ignored)
trader-journal/     SKILL.md, journal.py (read-only review of completed trades)
trade_scoring.py    shared transparent research scoring
market_context.py   optional scanner context (industry breadth, news/event risk)
market_calendar_data.py official-source calendar fixtures and provenance
market_indicators.py shared causal indicators, volume tools and market structure
trader-swing/       SKILL.md, swing.py (non-executing multi-timeframe research)
tests/              unittest suite + offline fixtures
```

MIT. Indian-market adaptation by [vrath1708-lab](https://github.com/vrath1708-lab), from the original
[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) by
[Jake Schincariol](https://opusjake.ai).
