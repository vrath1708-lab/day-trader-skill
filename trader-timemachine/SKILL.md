---
name: trader-timemachine
description: >-
  Time Machine. Replays every possible outcome of a trade before you risk a
  dollar: 10,000 simulated sessions plus every past time the setup fired.
  Takes the plan from trader-exit (entry, stop, target), rebuilds the rest of
  the day 10,000 times from the stock's own 5-minute bars over the last 60
  days, and re-runs the same rule on every past session. Prints the odds of
  target first, stop first, or neither by the close, where the price sits at
  the close, the average R, the history, and one honest verdict, then hands
  off to /trader-budget. Use when the user says "run the time machine",
  "replay this trade", "what are the odds", "simulate this trade", "monte
  carlo", "backtest this setup", "how often does this hit the target", "is
  this a coin flip", or after /trader-exit writes a plan, before
  /trader-budget.
argument-hint: "[path to plan.json, or TICKER]"
---

# trader-timemachine

The Time Machine sits between the plan and the money. trader-exit has set
the entry, the stop and the target. Before anything is sized or sent, this
skill asks one question: if today plays out like the stock's own last 60
days, how often does this plan hit the target first, the stop first, or
neither? It answers with 10,000 replays and with the real record of the same
rule on every past session. It is a simulation built from the stock's own
recent bars, not a prediction. Day trading loses most people money, and a
good-looking replay does not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run                    # trader/plan.json, 10,000 replays, seed 19
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --write            # also save trader/timemachine.json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --until 15:10      # optionally end each replay earlier
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --qty 25            # estimate costs for 25 shares
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --symbol TSLA --date 2026-10-19 \
    --entry 364.18 --stop 358.32 --target 370.04 --entry-time "10:15 AM"
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" chart --from           # ASCII fan chart of the saved run
```

Other flags: `--replays N`, `--seed N` (default 19), `--window N` (default 2
bars), `--offline FILE` (saved Yahoo chart JSON, `.json` or `.json.gz`, or a
validated local OHLCV CSV), `--fallback-csv FILE` (explicitly permit this CSV
if Yahoo fails), and `--now "2026-10-19 10:15"` (market-local time) to pin the
clock. `--until` defaults to the US close or India's configured `flat_by`,
capped by the latest replay cutoff supported by at least 20 complete prior
sessions. No missing candles are synthesized.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/plan.json` | the plan from trader-exit: symbol, date, entry, entry_time / entry_bar, stop, stop_rule, target, target_r, opening range |
| Yahoo chart API | one request: 60 days of 5-minute bars (`range=60d&interval=5m`), free and unofficial, can lag |
| Groww Trade API | India only, when `"data_provider": "groww"`: 60 days of `5minute` candles in two read-only requests, token from `GROWW_ACCESS_TOKEN` |
| `trader/timemachine.json` | with `--write`: `{plan, mc, history}` plus the verdict. `mc` holds the odds, percentiles, the fan-chart bands, 160 sample paths and a 24-bin histogram of the close |

CSV columns are `symbol,timestamp,open,high,low,close,volume`. Use ISO
timestamps on the five-minute grid. Timestamps without an offset are
interpreted in the configured market timezone; timestamps with an offset are
converted to UTC. The requested symbol, timezone, OHLC ranges, prices, volume,
and duplicate timestamps are validated. Provider provenance and fallback
errors are recorded in the output.

## How it works

1. **The pool.** It checks the exchange calendar and every expected five-minute
   slot, then selects the latest cutoff supported by at least 20 complete prior
   sessions. Half days, gaps, duplicate candles and today are left out. The
   data-quality summary reports missing intervals, late-session coverage,
   duplicate timestamps and dropped invalid candles. If fewer than 20 sessions
   cover the exchange close, the cutoff is shortened and disclosed. Delay is
   marked unknown unless Yahoo supplies explicit delay metadata; candle age is
   not proof of delivery latency. Every bar becomes four ratios to the bar
   before it:
   open, high, low and close over the previous close.
2. **One replay.** Start at the entry price. For each bar left in the day,
   pick a past bar from the same time of day (plus or minus 2 bars) at
   random, and scale it to the current price. Bar by bar, it checks the stop
   first, then the target. A bar that touches both counts as the stop.
3. **10,000 replays** give four odds. Target first. Stop first. Neither,
   which means the trade was still open at `--until` (the configured close or
   flatten time, subject to the selected history cutoff). Green, which means target
   first or above the entry at `--until`.
   R is +1 at a 1R target, -1 at the stop, and otherwise the distance from
   the entry at `--until` divided by the risk. A gap through the stop still
   counts as -1R here. A real fill can be worse.
4. **The history.** The plan's own rule (the same opening range, stop rule
   and target R) runs again on every one of those past sessions. That is
   what really happened, not a simulation.
5. **Validation, not optimization.** The fixed rule is summarized on an
   earlier chronological segment and a later holdout split into sequential
   folds; no parameters are fit or selected from either segment. The report
   also shows prior-session trend
   regimes: the last complete close is compared with the mean of the configured
   number of earlier closes, with the configured neutral band separating
   sideways from up/down trends. Current-session bars are never used.
   A Wilson confidence interval is shown for target share among trades that
   hit either target or stop. Trades still open at the cutoff are excluded
   from that interval but remain in average R. The break-even comparison is
   gross of costs. A wide or overlapping interval is inconclusive, and even
   an interval outside break-even is not proof of a future edge. The interval
   assumes independent decisive outcomes and does not adjust for serial
   dependence.
6. **The verdict** is one line from the numbers. It looks only at the
   replays that hit one side, and asks how often the target came first. A
   bigger target needs to win less often to break even: 1 in (1 + R). That
   is 50 % at 1R, 33 % at 2R, 25 % at 3R. Less than 5 points from break-even:
   "Close to a coin flip" at 1R, "Close to break-even" at any other R. 5 to
   15 points: "Leans toward the target" or "Leans toward the stop". 15 or
   more: "Strongly toward" one of them. So a 2R plan with target first
   24.1 % and stop first 50.5 % is close to break-even (it needs 33 % of
   the 74.6 % that hit a side, and got 32 %), not a loser.
7. **Below the verdict**, when it applies: a line when more than 40 % of the
   replays hit neither (the price at `--until` decides those), and the
   average R when its sign goes against the lean. Those can only point the
   other way because of the replays that hit neither.

8. **Trade metrics.** The history trades, in date order, are summarized per
   trade in R: win rate, expectancy, R won divided by R lost (profit
   factor), maximum drawdown of cumulative R (starting from zero before the
   first trade, with the peak and trough dates), longest winning and losing
   streaks, and Sharpe and Sortino ratios. Sharpe and Sortino are per trade,
   with a zero benchmark return, and are **not annualized**; Sortino uses the
   downside deviation below 0R over all trades. The same figures are given
   for the earlier period, the later holdout and each fold, each from its own
   trades only. With India costs, net P&L total, net profit factor and net
   maximum drawdown in money are added; these use estimated costs, not fills.
   A ratio that would divide by zero (no losing trades, fewer than two
   trades) is reported as unavailable, not as infinity. These are
   descriptive figures from a small fixed-rule sample, not forecasts.
9. **Trade bootstrap.** With at least 10 history trades, the full-history R
   sequence is resampled 2,000 times with a circular block bootstrap: blocks
   of consecutive trades (length = rounded cube root of the trade count, not
   fitted) are stitched together from random starting points until each
   resample has as many trades as the history. The run's `--seed` drives it.
   It reports the 5th, 50th and 95th percentile of total R, the median and
   95th percentile of maximum drawdown, and the share of resamples ending
   below 0R. This shows how much the result could vary from the order and
   mix of these same trades; it cannot add market conditions the sample
   never contained.

**The seed.** The draws come from Python's `random.Random(seed)`, seed 19 by
default. Same plan, same data, same seed: the same numbers, on any machine.
Say the seed with every result so the user can repeat it.

The `timemachine_validation` object in `trader/config.json` controls the
historical trend lookback, neutral band, later holdout fraction, and confidence
level and fold count. Defaults are 20 sessions, 2 percent, 30 percent, three
folds, and 95 percent.

The chronological holdout also reports realized outcomes in fixed score
bands for opening-range entries. Scores use only information available at
entry and bands are descriptive; they are not fitted, optimized, or
probabilities of future success. Bands with fewer than 20 holdout trades are
marked insufficient rather than interpreted as validation.

**5-minute bars only.** Yahoo keeps 60 days of 5-min bars but only about 7
days of 1-min bars, too few sessions for a fair pool. It refuses, in one
plain line, when there are fewer than 20 full sessions, when the entry bar is
not in the data (wrong date, not closed yet, a future day), or when the plan
does not make sense (a stop above a buy's entry, an entry off the 5-minute
grid). A live in-progress bar is never used.

For `market: "IN"`, each replay also reports gross, estimated round-trip
costs, and net P&L in INR. Use `--qty` or a positive whole-number `qty` in
the plan; if omitted, the report explicitly uses one share. Brokerage, STT,
NSE transaction charges, GST, SEBI fees, stamp duty, and configured slippage
are included. These estimates are not a quote: verify brokerage with your
broker and configure realistic slippage in `trader/config.json`.

## Evidence verdict

After the history, the tool prints an evidence block for the real past trades of the same rule:

- trade count and expectancy in R, net of estimated costs when a cost model is configured;
- a seeded bootstrap range for that expectancy, at 90% confidence divided across the variants you
  have tried (`--variants-tried N`, Bonferroni), with a note on why trying many variants makes a lucky
  result likely;
- two gross-R benchmarks on the same sessions with the same risk: random entries after the opening
  range (200 seeded runs) and buy-and-hold from the end of the opening range to the `--until` close.

The verdict is one of:

| verdict | when |
|---|---|
| INCONCLUSIVE | under 30 trades, or the range spans 0R |
| REJECTED | 30+ trades and even the top of the range is below 0R |
| PROMISING (needs paper evidence) | 30+ trades and the whole range is above 0R, but PROVEN's conditions are not all met |
| PROVEN | 100+ trades, the whole range above 0R after costs, both benchmarks beaten, and `--holdout-once` (you declare this is the only look at this variant's holdout; the tool cannot verify that) |

With 60 days of 5-minute data a single symbol rarely reaches 30 triggers and cannot reach 100, so
INCONCLUSIVE is the expected answer. That is a truthful result, not a fault. Never tune the stop,
target or time to move the verdict: every such try is another variant.

## Steps

1. Make sure `trader/plan.json` is today's plan from `/trader-exit`. If there
   is none, run that first, or pass the plan as flags.
2. Run `timemachine.py run --write`. It uses India's configured `flat_by`
   (capped by the available history cutoff) or the US session close.
3. If the output starts with a `LATE:` or `STALE:` line (the plan's late check
   failed, or its entry is more than 30 minutes old; also in the JSON as
   `stale`), say that first: the odds are for the plan's entry, not for one
   taken now.
4. Tell the user, in this order: the four odds, the median and the 5 to 95
   range of the price at the close, the average R, the history line, then the
   verdict line and any line under it exactly as printed. Say the seed.
5. If the verdict is a coin flip or close to break-even, say so plainly. Do
   not dress it up. If the history and the replays disagree, say that too.
6. Say once that this is built from the last 60 days and is not a prediction.
   Earnings, news and halts can do things those 60 days never did. Check
   `/trader-news` for the stock before going on.
7. If the user still wants the trade, hand off to `/trader-budget` to size it.

## Example: the reel

TSLA, Monday 2026-10-19. The 15-minute opening range is 354.47 to 362.18.
The 10:10 bar closes above it: entry 364.18 at 10:15 AM (bar 8), stop 358.32
(the range midpoint, rounded down), target 370.04 (1R, risk 5.86 a share).

```
10,000 replays of the rest of the session, 10:15 AM to 4:00 PM (69 five-minute bars), seed 19.
  target first   29.4 %
  stop first     25.5 %
  neither        45.1 %   still open at 4:00 PM
  green          51.7 %   target first, or above the entry at 4:00 PM
  Price at 4:00 PM: median 364.36, 90 % of replays between 355.54 and 373.54.
  Average R: +0.034
History: the same rule on each of those 59 real sessions fired 33 times:
13 target, 15 stop, 5 neither. Average R -0.062.
Close to a coin flip: target first 29.4 % vs stop first 25.5 %.
45.1 % of the replays hit neither by 4:00 PM; the price at 4:00 PM decides those.
```

At 1R the target has to come first in half of the replays that hit one
side. It did in 53.6 %. The replays came out close to a coin flip, and the
real history was slightly worse than even. That is the honest answer for this setup, and it is what
the user should hear before `/trader-budget` sizes 8 shares.

## Rules

- **Costs come before the lean (India).** With a cost model, the replays and the
  history also report average R after estimated round-trip costs. When the
  verdict leans toward the target but the replays' net R is zero or below, the
  verdict says "before costs only". When costs are 10 % of the risk or more, a
  note says so: a tight stop makes fixed and turnover-based costs weigh more.

- Every number comes from the run. Never round a coin flip up into an edge.
- The verdict line and the lines under it are printed by the tool. Repeat
  them, do not rewrite them. Never judge a 2R or 3R plan by target first vs
  stop first alone: the verdict already weighs the target's R.
- Simulated odds are not predictions and not promises. Say it once, plainly.
- Free Yahoo data is unofficial and can lag. Bars are 5-minute bars, checked
  bar by bar, never tick by tick and never real time.
- Always say the seed, so any run can be repeated.
- One plan per run. A changed entry, stop, target or date is a new run.

## What it never does

It never places an order, never sizes a position, never changes the plan,
and never calls a result a sure thing. It never prints a P&L or a profit.
It never uses a bar that has not closed yet, and never mixes today's bars
into the pool.

## Market switch and India setup

The shared `trader/config.json` selects `"market": "US"` (default) or
`"market": "IN"`. For India, use bare NSE symbols in the plan and configure
an INR budget/cost model; Yahoo requests add `.NS`. The India replay horizon
uses the configured flatten time and selected complete-history cutoff. See
[README](../README.md#market-selection-and-indian-setup) for setup steps.

## Known limitations

- The replay is a statistical scenario, not a forecast; it cannot model
  halts, news gaps or future conditions absent from its historical bars.
- The replay cutoff depends on observed complete history and may end before
  the exchange close. Yahoo delay status is unknown when its response omits
  explicit delay metadata. Costs and slippage are estimates that must be
  checked and configured.
- Groww data (optional, India) does not document its candle timezone,
  start/end labelling or delay; offset-free times are read as IST candle
  starts, close-labelled candles are refused, and the token expires daily at
  6:00 AM. There is no automatic Yahoo fallback.
- A local CSV provider is only a user-supplied source or explicitly enabled
  fallback. It does not fill missing bars or certify exchange timeliness.
- NSE holidays are bundled for 2026 and 2027 (NSE/CMTR/78111); BSE for 2026 only.
  For other years the session checks refuse to run rather than assume a trading day; add
  later years from the official NSE/BSE holiday circulars.
- Trade metrics describe the past fixed-rule sample only. Sharpe/Sortino
  are not annualized or adjusted for serial dependence. The trade bootstrap
  only reshuffles trades already in the sample, uses an unfitted block
  length, and needs at least 10 trades. There is no ruin probability, since
  that depends on account size and position sizing this tool does not know.

## Data provider (Yahoo, Groww, Angel One)

`data_provider` in `trader/config.json` picks the candle source: `yahoo`
(default), or for India `groww` or `angelone` (read-only historical candles;
Angel One needs `ANGELONE_API_KEY` and `ANGELONE_JWT_TOKEN` in the
environment). `--provider NAME` overrides it for one run; an unknown name stops
with an error. `data_fallback` (off by default) adds the next provider to the chain tried for the 60 days of 5-minute bars. Each fallback prints a
`FALLBACK:` line and a run that used more than one provider says `MIXED
PROVIDERS`; a series is never spliced from two providers. See the README's
"Switching providers and fallback".

## Swing plans

A plan from `exit.py plan --hold swing` is refused with a plain message: the
Time Machine replays one session's 5-minute bars, and its odds would not
describe a multi-day hold.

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
