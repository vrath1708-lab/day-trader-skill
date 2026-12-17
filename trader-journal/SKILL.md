---
name: trader-journal
description: >-
  Trade Journal. Reviews your completed trades from the records the other
  tools already wrote: trader-paper's closed trades and trader-broker's logged
  fills. For a period (the last 7 days by default) it reports trades, wins and
  losses, win rate, gross P&L, costs, net P&L, costs as a share of losses and
  of risk, average R before and after costs where a stop is on the record,
  expectancy, largest win and loss, max drawdown in money and in R, and the
  longest losing streak, broken down by setup, symbol, exit reason and entry
  hour, then plain descriptive findings. Read-only: no network, no writes, no
  orders. Use when the user says "review my trades", "trade journal", "how did
  I do this week", "what did costs eat", "my win rate", "my average R",
  "drawdown", "post-trade review", or at the end of a trading day or week.
argument-hint: "[--days N | --from YYYY-MM-DD --to YYYY-MM-DD] [--source paper|broker|all] [--json]"
---

# trader-journal

The Trade Journal looks back at trades that are already finished. It reads
two files the pack already keeps, works out the numbers with plain Python and
describes what happened. It does not fetch prices, does not estimate missing
values, does not write anything and cannot place an order.

`${CLAUDE_SKILL_DIR}` below is this skill's folder. Run from the project root
(the folder that holds `trader/`):

```bash
python3 "${CLAUDE_SKILL_DIR}/journal.py"                              # last 7 market-local days
python3 "${CLAUDE_SKILL_DIR}/journal.py" --days 30 --source paper
python3 "${CLAUDE_SKILL_DIR}/journal.py" --from 2026-10-01 --to 2026-10-31
python3 "${CLAUDE_SKILL_DIR}/journal.py" --source broker --json
```

Dates are market-local close dates from the shared `trader/config.json` (New
York for US, India time for NSE/BSE). `--days N` covers today and the N-1 days
before it. `--today YYYY-MM-DD` pins the date for a reproducible review.
Money is shown in the configured currency (`$` or `INR` with Indian digit
grouping).

## What it reads

| source | file | what a trade carries |
| --- | --- | --- |
| `paper` | `trader/paper/state.json` (trader-paper) | each entry in `closed_trades`: `trade_id`, `symbol`, `quantity`, `entry_price`, `exit_price`, `stop`, `target`, `opened_at`, `closed_at`, `exit_reason`, `gross_pnl`, `total_costs`, `net_pnl` |
| `broker` | `trader/state/broker.json` (trader-broker) | `filled` records (`symbol`, `side`, `qty`, `price`, `at`, `date`); a buy and a later sell of the same symbol are matched first in, first out. One buy closed by several sells is one trade (quantity and P&L summed, exit price quantity-weighted, closed at the last sell); its legs are listed under the trade. The stop and logged max loss come from that day's `placed` (else `approved`) buy decision |

`--source all` (the default) reads both. A paper ledger for another market or
currency than the config is skipped with a note.

What is not on a record stays unavailable, never guessed:

- **Broker costs.** The broker log stores no commissions or fees, so broker
  trades show gross P&L only. When any trade in the period lacks costs, every
  total, win/loss count, drawdown and streak is on gross P&L and the report
  says so.
- **R.** Initial risk is (entry minus stop) x quantity. A trade without a
  usable stop (a broker buy with no logged stop, or a stop not below the
  entry) has no R, and the report counts how many.
- **Exit reason.** trader-paper records it (stop, target, flat_by, manual;
  gap and same-bar stop fills group under stop or target). The broker log
  does not, so broker trades show "not recorded".
- **Setup.** Paper trades opened with `--from-plan` (or `--setup`) and broker
  approvals carry a setup tag: the name, its parameters (bar interval,
  opening-range minutes, stop rule, target R) and a tag version, shown as for
  example `orb 5m OR15 stop=or_mid 2R v1`. Older records without a tag load
  unchanged and show "not recorded"; nothing is guessed.
- **Setups compared.** One row per setup: trades, win rate, average win and
  loss in R, and expectancy in R, after costs when every trade of the setup
  has costs on the record (paper), else gross and labelled so. Every row says
  "under 30 trades = noise" until it has 30 trades, and even then a positive
  number still needs a check against random entries.
- Open positions, sells with no logged buy, and buys with no logged sell are
  left out and counted in the notes.

## Metrics

- **Win / loss**: P&L above / below zero on the report's basis (net, or gross
  when costs are missing). Breakeven trades are neither.
- **Costs as a share**: total costs over gross losses (sum of losing trades'
  gross P&L), over net losses, and over the initial risk of trades with both a
  stop and costs.
- **Average R** before costs = gross P&L / initial risk; after costs = net P&L
  / initial risk; over trades with a known risk.
- **Expectancy**: total P&L / number of trades (and average R when every trade
  has one).
- **Max drawdown**: the largest fall of the cumulative P&L curve (in close
  order, starting at zero) from its running peak; in R only when every trade
  has an R.
- **Longest losing streak**: the most losing trades in a row, in close order.
- **Breakdowns** by setup, symbol, exit reason and entry hour (the clock hour
  of the entry, market-local).

## Rules

1. Findings are descriptive only: what happened, in numbers ("Costs were 38%
   of net losses", "the stop on 7 of 10 trades"). Never a prediction, never a
   buy or sell suggestion, never "this works" or "this is an edge".
2. Under 20 trades the findings carry a small-sample caveat. Repeat it when
   you summarise.
3. Quote the notes: a skipped file, unmatched fills, or gross-only totals
   change what the numbers mean.
4. Never fill a gap yourself. If R or costs are unavailable, say so.

## Safety

Education and record keeping only, not financial advice. This tool is
read-only: it opens two local JSON files and prints a report. It makes no
network request, imports no broker module, writes no file, and never places,
changes or cancels an order. Past results, paper or real, are not a forecast.

## Limitations

- Paper results are simulations: their fills are user-supplied assumptions
  (see trader-paper).
- Broker round trips are rebuilt from the fills you logged with
  `ticket.py fill` or `ticket.py result --filled-qty --filled-price`. A fill
  that was never logged is invisible here, and the actual broker statement
  is the record that counts.
- The broker stop is the planned stop from the approval, not proof that a stop
  order was resting or where it filled.

## Time of day, streaks, confidence and data provider

- **By time of day**: the session in three parts by entry time: the first
  hour, midday, and the last 90 minutes (09:15 to 10:15, 10:15 to 14:00 and
  14:00 to 15:30 for NSE), with average R and max drawdown in R. R is after
  costs when every trade in the group has costs recorded (paper trades).
- **Streaks**: the longest winning and losing runs and the run the period
  ends on; a breakeven trade ends a run.
- **Confidence** on the period and on every group: under 30 trades is
  noise, 30 to 99 is weak, 100+ is usable (and still needs a check against
  random entry in the Time Machine).
- **By data provider**: which provider's data each trade's plan was built
  on (`data_provider`, carried from trader-entry through trader-exit,
  trader-budget, trader-broker approvals and trader-paper `--from-plan`).
  Older records show "not recorded".
