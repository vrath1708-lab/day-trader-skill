# First live session: checklist

This is for one supervised **paper** session. The tool never sends an order:
for India it prints a manual ticket, and paper trades stay in
`trader/paper/state.json`. No setup has a proven edge, so treat today as a test
of the tools, not of a strategy.

Run every command from the folder that holds your `trader/` folder. The
commands below call `python3 PATH/scripts/...`; replace `PATH` with the
skill folder (for example `"E:/trader skill/day-trader-skill"`).

## Before 09:15 IST

1. **Refresh the Angel One token** (skip this if you only use Yahoo):
   - Angel One session tokens stop working at midnight IST, so yesterday's
     token is dead.
   - Open your own PowerShell window and run your login script (for example
     `powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\angelone-login.ps1"`).
     Answer its questions there, never in a chat.
   - Close the terminal or editor you run the tools from and open it again,
     so it sees the new `ANGELONE_JWT_TOKEN`.
2. **Morning check:**
   `python3 PATH/scripts/daily.py morning --dry-run`
   - It must end in **GO**. **NO-GO** means fix every FAIL first.
   - `Angel One token: ok ... not expired` means the token was refreshed. If
     it says EXPIRED, go back to step 1.
   - On a day before a long closure (for example 24 Dec), it warns
     **REDUCED-LIQUIDITY DAY** and trader-budget halves every size.
   - The dry run must show 9 of 9 stages passing.
3. **With Angel One as the provider:**
   `python3 PATH/scripts/daily.py morning --provider angelone`. The "data
   provider" line must say healthy. If it says a rate limit, wait 5 minutes
   before trying again; every refused request extends the block.
4. **Pre-market scan:** `python3 PATH/trader-scanner/scan.py daily`. Note any
   `STALE:` line; it means the last close is missing and the scan is a day
   behind.
5. **News:** `python3 PATH/trader-news/news.py`. Read anything tagged
   earnings, halt, legal, regulatory or risk.

## 09:15 to 09:30: hands off

- The opening range is still forming. Watch it, but don't trade it.
- `python3 PATH/trader-alerts/alerts.py clock` should say the session is open.

## After 09:30: one paper trade, end to end

1. **Opening-range scan:** `python3 PATH/trader-scanner/scan.py orb`.
   - Rows marked `COST-DOMINATED: skip` have stops so tight that costs eat
     the risk; skip them.
   - Prefer a row under `TRADEABLE at INR 50,000`. If there is none, that is
     today's answer: no trade.
2. **Pick one symbol yourself.** The tool never picks for you.
3. **Entry:** `python3 PATH/trader-entry/entry.py check SYMBOL --write`. Act
   only on TRIGGERED with "This is the moment to get in". LATE, "back below
   the range high" or ENTRY WINDOW CLOSED mean no trade.
4. **Exit plan:** `python3 PATH/trader-exit/exit.py plan --write`. Read the stop, the target and any LATE warning.
5. **Optional Time Machine:** `python3 PATH/trader-timemachine/timemachine.py run --write`. INCONCLUSIVE is
   the honest default.
6. **Size:** `python3 PATH/trader-budget/size.py --write`. Check the binding limit, the net loss at the
   stop, and any COST-DOMINATED or REDUCED-LIQUIDITY line.
7. **Risk:** `python3 PATH/trader-risk/check.py`. Every row must PASS.
8. **Ticket:** `python3 PATH/trader-broker/ticket.py show --index 1`. India is ticket only: nothing is
   sent.
9. **Paper:** record the fill you would have got.
   - Open the trade: `python3 PATH/trader-paper/paper.py open --symbol SYMBOL --qty N --entry E --stop S --target T --from-plan trader/plan.json`. Take E, S and T from the plan; `--from-plan` adds the setup name.
   - Through the day, feed it bars with `paper.py bar ...` or `paper.py bars --file ...`.
   - Close it by your flat-by time, 15:15 by default: `paper.py close --symbol SYMBOL --price P`.
10. **Alerts** (optional): `python3 PATH/trader-alerts/alerts.py add --from-plan`, then
   `alerts.py check` every few minutes. Alerts only display; they never act.

## Compare Angel One with Yahoo (once, any time after 10:00)

```
python3 PATH/scripts/compare_providers.py --live --a yahoo --b angelone --symbols INFY --interval 5m --days 1
```

One symbol per run, and wait 2 minutes or more between Angel One requests. On
23 Dec 2026 a second request about a minute after the first was refused with
"exceeding access rate" (HTTP 403); one 2 minutes later worked. Repeating a
refused request seems to extend the block. Use Yahoo for scans and Angel One for
spot checks until the real limit is known.

Look for:

- **Missing bars** on either side. A Yahoo 09:15 bar with zero volume is a
  known Yahoo gap.
- **OHLC differences over 0.1%.** A few cents is normal; whole rupees isn't.
- **A timestamp offset.** Both should label a bar by its start time.
- **Volume differences.** Yahoo's are often lower.

What the first live comparison showed (INFY, 18-23 Dec 2026, 256 common 5-minute
bars): every bar matched within tolerance except the 09:15 one. There Yahoo
reported zero volume and an open equal to its high (1,103.10 against Angel One's
1,098.20 open and 1,109.00 high on 18 Dec). Angel One's 09:15 candle looks like
the real one, so the opening-range high can differ by up to a rupee or two
between providers (1,124.00 on Yahoo against 1,124.70 on Angel One on 23 Dec).

Write down what you see. The tool makes no claim about which provider is
right.

## After 15:30: evening wrap-up

1. `python3 PATH/scripts/daily.py evening`. It records the day's paper
   trades and writes a dated journal snapshot.
2. `python3 PATH/trader-journal/journal.py --days 1`. Look at net P&L after
   costs, R per trade and the "under 30 trades = noise" label.
3. Note anything that surprised you (a wrong price, a missing bar, a confusing
   message) for the next fix list.

## Stop rules for today

- Paper only. Use no real capital until the journal has 2 to 4 weeks of
  paper trades.
- Stop after `max_trades_per_day` trades, or once the day's loss reaches
  `max_daily_loss`. trader-risk enforces both.
- If a tool prints FAIL or STALE, or a price looks wrong, stop and note it. Don't
  work around it.
