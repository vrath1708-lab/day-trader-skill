# Daily routine (India, NSE)

**No proven edge. Paper trade for 2 to 4 weeks first.** Every setup tested so far comes out INCONCLUSIVE or loses
after costs. This routine is for paper trading and keeping records, not for real money. Education and tooling, not
financial advice.

Times are IST. Run from your own project folder, so everything lands in `trader/`.

## Before the open (08:30 to 09:10)

1. **Market clock.** `python3 trader-alerts/alerts.py clock`. If it says the calendar is not verified, stop: the
   holiday list for this year has not been added yet (`market_calendar_data.py`).
2. **Daily scan.** `python3 trader-scanner/scan.py daily`. If it prints `STALE:`, Yahoo has not delivered
   yesterday's close yet: rerun later rather than trading on old data.
3. **News on the hits.** `python3 trader-news/news.py --all`. Note any results, board meeting or legal item: a
   trade held through one can gap past any stop.

## After the opening range (from about 09:35)

4. **Opening-range scan.** `python3 trader-scanner/scan.py orb`. Hits whose costs are 10% or more of the risk are
   listed separately under "Left out for costs". Read the cost share on the kept ones.
5. **Pick one chart yourself.** The tools never pick for you.
6. **Entry, exit plan, replay.**
   - `python3 trader-entry/entry.py check SYMBOL` until it says triggered (or expired).
   - `python3 trader-exit/exit.py plan --write`. Read any LATE warning: a late entry leaves the stop inside noise.
   - `python3 trader-timemachine/timemachine.py run`. Read the evidence verdict and the after-costs line. Pass
     `--variants-tried N` honestly if you have tried other stops, targets or symbols.
7. **Size and check.**
   - `python3 trader-budget/size.py` sizes it to your max loss. Note the "Costs are N% of the risk" line.
   - `python3 trader-risk/check.py` must PASS. A BLOCK is final for that order.
8. **Ticket.** `python3 trader-broker/ticket.py show`. For India this only prints a manual ticket; nothing is sent.

## While the trade is open

9. **Paper log.** `python3 trader-paper/paper.py open --symbol SYMBOL --qty N --entry E --stop S --target T
   --from-plan trader/plan.json` (the `--from-plan` part records the setup for the journal). Feed bars with
   `paper.py bar ...` or replay a saved file with `paper.py bars --file bars.csv --flat-by 15:15`.
10. **Alerts.** `python3 trader-alerts/alerts.py add --from-plan` rings on the stop, the target and the flat-by time.

## After the close

11. **Journal.** `python3 trader-journal/journal.py --days 7`. Look at "Setups compared": every row says "under 30
    trades = noise" until it has 30 trades, and even then a positive number needs checking against random entries
    (the Time Machine's benchmarks).

## Weekly

- `python3 scripts/cost_floor.py --capital 50000 --max-loss 500` shows the narrowest stop at which costs stop
  dominating: about 2.45% of the price at the default 7 bps slippage a side (1.1% with perfect fills,
  3% at 10 bps).
- After 2 to 4 weeks of paper trades, review the journal. If no setup is positive after costs with 30+ trades,
  the honest answer is that there is no edge yet. Do not move money in.
