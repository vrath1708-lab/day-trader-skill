---
name: trader-paper
description: >-
  Isolated local paper-trading simulator. Creates a virtual long position,
  tracks stop-loss and target levels, processes user-supplied OHLC bars,
  estimates configured transaction costs, and reports a separate virtual
  portfolio with open and closed trades. It has no broker or data-provider
  connection and never submits orders. Use when the user asks to simulate a
  trade, paper trade a setup, track a virtual position, or review paper
  performance.
argument-hint: "init | open | bar | close | report | history | reset"
---

# trader-paper

This tool maintains a virtual account separately from the broker workflow.
Its only persistent file is the git-ignored `trader/paper/state.json`; it does
not read or write `trader/portfolio.json` or broker logs, and it does not use or emit
broker credentials. It imports no broker module, makes no network requests,
and cannot submit an order. Every output is labelled as a local paper
simulation.

Run commands from the project root:

```bash
python3 trader-paper/paper.py init --capital 100000
python3 trader-paper/paper.py open --symbol INFY --qty 10 --entry 1500 --stop 1470 --target 1560
python3 trader-paper/paper.py open --symbol INFY --qty 10 --entry 1500 --stop 1470 --target 1560 \
    --from-plan trader/plan.json     # also records the setup tag for /trader-journal
python3 trader-paper/paper.py bar --symbol INFY --open 1502 --high 1510 --low 1498 --close 1508
python3 trader-paper/paper.py bars --symbol INFY --file bars.csv --flat-by 15:15
python3 trader-paper/paper.py close --symbol INFY --price 1512
python3 trader-paper/paper.py report
python3 trader-paper/paper.py history
```

`bars` replays a CSV you supply (header `time,open,high,low,close`; `time` is
when each bar closed, market-local, e.g. `2026-12-16T09:40`) bar by bar until
the stop or target fills. Bars at or before the entry are skipped. With
`--flat-by HH:MM`, a position still open on the first bar that closes at or
after that time is closed at that bar's close. Flat-by compares date and time:
if the file has no bar at or after the flat-by time on the position's day and
the next bar is on a later date, `bars` stops with an error before that bar
and the position stays open (it is never closed at a guessed price, and never
carried overnight silently); record the exit with `close`. The file is the only data: no
network request is made.

The shared `trader/config.json` selects US or India and therefore the
currency, exchange label and cost model. India cost estimates use the
configured brokerage, STT, exchange charges, GST, SEBI fees, stamp duty and
slippage. US defaults to zero modeled transaction costs. These are estimates,
not broker statements or execution guarantees.

## What the simulator assumes

- `init` requires an explicit positive starting capital. It will not replace
  an existing paper account.
- `open` records a simulated fill at the user-supplied `--entry` price. It
  accepts whole-share long entries with a stop below entry and target above
  entry. The entry is not fetched from a provider or sent to a broker.
- The simulator rejects an entry that, including modeled entry charges,
  exceeds available virtual cash. It does not use margin, shorts, fractional
  shares, or pyramiding.
- `bar` accepts one user-supplied OHLC candle. It validates price ordering,
  updates unrealized P&L when neither level trades, or records an exit when a
  stop/target is reached. It does not fetch or fabricate candles.
- If stop and target are both touched in one candle, the stop is assumed to
  execute first. A gap through a stop fills at the bar open, which is worse
  than the stop. A favorable target gap is filled at the target, not at the
  better open. This is intentionally conservative.
- Bars for a position must be strictly later than its entry and the last
  processed bar. User-supplied data must be on the selected market's local
  clock.
- `close` simulates a manual exit at the supplied price. Entry and exit costs
  are both included in realized net P&L. Open-position net unrealized P&L
  estimates the exit costs at the latest mark.
- The daily report shows realized P&L for trades closed on that date and
  current unrealized P&L for all still-open positions. Total equity is cash
  plus marked open positions.

To start over, supply the exact confirmation phrase and a new capital amount:

```bash
python3 trader-paper/paper.py reset --capital 100000 --confirm RESET-PAPER-ACCOUNT
```

Reset overwrites only `trader/paper/state.json`. It does not recursively
delete files and refuses symbolic links or paths redirected outside the
project. The operation discards the old virtual account and its paper
history; it cannot change the broker portfolio or broker state.

Use `--now "YYYY-MM-DD HH:MM"` for reproducible entries, bars, exits and
reports. `--json` prints machine-readable results. A paper fill is never a
real fill, and a paper result is not a forecast or investment recommendation.
No live order may ever be sent by this skill.

## Swing positions

`paper.py open --from-plan trader/plan.json` with a swing plan (or `--hold
swing`) records `"horizon": "swing"` on the position, and its entry, marks and
exit are costed as delivery (see trader-budget). Positions without a horizon
keep intraday costs. A swing plan's `exit_by` and trailing rule are kept on the
position. `scripts/daily.py evening` feeds it every session it has not seen
(the rest of the entry day from 5-minute bars after the entry, then one daily
bar a session), raises a trailing stop, and closes it at the close on its exit
date; a session with no complete bar stops the update until a rerun. By hand:
`paper.py bar` for one bar, `paper.py raise-stop --symbol S --stop P` to raise
a stop (it refuses to lower one, or to put it at or above the last price). A
bar that opens through the stop fills at the open, so the loss can exceed the
plan.

## Limitations

- Fills, bar history and manual exits are user-supplied assumptions. The
  simulator does not verify exchange executions, partial fills, liquidity,
  queue position, or provider delay.
- Intrabar price order is unknown at OHLC resolution; the stop-first rule is
  conservative but cannot reproduce every real execution.
- Paper account records are local JSON and should be backed up before reset.
- No automatic broker synchronization or import/export is provided. This
  isolation is intentional.

For general risk gates and approved manual broker tickets, use
`/trader-risk` and `/trader-broker`; they are separate from this paper ledger.
