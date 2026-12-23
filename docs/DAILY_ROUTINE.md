# Daily routine (India, NSE)

**No proven edge. Paper trade for 2 to 4 weeks first.** Every setup tested so far comes out INCONCLUSIVE or loses
after costs. This routine is for paper trading and keeping records, not for real money. Education and tooling, not
financial advice.

Times are IST. Run from your own project folder, so everything lands in `trader/`.

## Before the open (08:30 to 09:10)

1. **Morning check.** `python3 scripts/daily.py morning --dry-run`. It ends in **GO** (a supervised paper
   session can start) or **NO-GO** (exit code 1; fix every FAIL first). It checks:
   - **The holiday calendar.** NSE is verified for 2026 and 2027; an unverified year stops everything. The
     29 Oct 2027 Muhurat session is reported as special, not as a normal day. On the session before a closure
     of 3 or more days, such as Thu 24 Dec, it warns **REDUCED-LIQUIDITY DAY**, and trader-budget halves every
     size; `"reduced_liquidity_day": false` turns that off.
   - **Data freshness.** One daily chart from your provider; FAIL `STALE:` if the last session's close is
     missing. It also checks the watchlist's data date.
   - **The research path.** Swing is the default at Rs 50,000 (`"default_path": "swing"`), and it lists the
     latest `trader/swing-watchlist.json`: date, a BENCHMARK BEHIND warning, top scores.
   - **The Angel One token's expiry.** Read locally, never printed. Tokens die at midnight IST, so refresh
     before 09:15. It is a FAIL only when Angel One is the active provider.
   - **Open paper positions.** A day trade should be flat.
   - **The last session's journal.**
   - **The dry run** (`--dry-run`). It replays 15 Dec 2026 scan to journal from cached data, offline, PASS /
     FAIL / SKIP per stage.

   If the calendar is not verified for this year, stop: add the official holiday list
   (`docs/holidays_TEMPLATE.py` walks you through it). For your first live day, follow
   [LIVE_TEST_CHECKLIST.md](LIVE_TEST_CHECKLIST.md).
2. **Swing research (the default path at Rs 50,000).** `python3 trader-swing/swing.py --timeframe daily`
   (or `weekly`, `4h`, `1h`). It ranks charts on trend, RSI and relative strength against the NIFTY 50. It is
   research only: there is no order path. To paper trade one name as a swing:
   - `python3 trader-exit/exit.py plan --symbol SYM --entry PRICE --setup level --time "HH:MM AM" --hold swing
     --stop auto --exit trail:3 --target 3R --max-hold 40 --write`: a stop wide enough that costs stay under
     10 % of the risk (at least 2 x the daily ATR), a trailing stop, up to 40 sessions, the exit date and any
     closure shown.
   - `python3 trader-budget/size.py --write`, then `python3 trader-risk/check.py`.
   - `python3 trader-paper/paper.py open --symbol SYM --qty N --entry PRICE --stop S --target T --from-plan
     trader/plan.json`. From then on `scripts/daily.py evening` updates it after each close: it feeds the
     day's bar, raises the trailing stop (and its alert) and closes it on the exit date.
   - `python3 trader-alerts/alerts.py add --from-plan` watches the stop and target through the exit date.

   A swing trade is a delivery trade in India: STT on both sides, higher stamp duty and a DP charge on the
   sell. At Rs 50,000 and Rs 500 risk, a stop needs about 6% of the price before costs fall under 10% of the
   risk (ETERNAL, 23 Dec 2026), so many swing plans are COST-DOMINATED too. Sizing says so on each plan.
3. **Daily scan.** `python3 trader-scanner/scan.py daily`. If it prints `STALE:`, Yahoo has not delivered
   yesterday's close yet: rerun later rather than trading on old data.
4. **News on the hits.** `python3 trader-news/news.py --all`. Note any results, board meeting or legal item: a
   trade held through one can gap past any stop.

## After the opening range (from about 09:35)

5. **Opening-range scan** (only with `"default_path": "intraday"`, or if a stop wide enough exists).
   `python3 trader-scanner/scan.py orb`. Kept hits are listed under **TRADEABLE at <your budget>**, each with
   its stop width and the minimum stop width (min X%) at which costs stop dominating. Hits whose costs are 10%
   or more of the risk are listed separately as `COST-DOMINATED: skip`. On both test days every breakout was
   cost-dominated.
6. **Pick one chart yourself.** The tools never pick for you.
7. **Entry, exit plan, replay.**
   - `python3 trader-entry/entry.py check SYMBOL` until it says triggered (or expired). `FEED STALE` means bars
     stopped arriving: nothing it says is current. `ENTRY WINDOW CLOSED` (after `no_entries_after`, 15:00 by
     default, or after the close) means no trade today.
   - `python3 trader-exit/exit.py plan --write`. Read any LATE warning: a late entry can leave the stop inside noise, or the price back below the breakout level (the breakout has not held; sizing refuses it).
   - `python3 trader-timemachine/timemachine.py run`. Read the evidence verdict and the after-costs line. Pass
     `--variants-tried N` honestly if you have tried other stops, targets or symbols.
8. **Size and check.**
   - `python3 trader-budget/size.py` sizes it to your max loss. A `COST-DOMINATED: skip` line means costs are
     10% or more of the risk at this stop: skip it, or widen the stop and take fewer shares.
   - `python3 trader-risk/check.py` must PASS. A BLOCK is final for that order.
9. **Ticket.** `python3 trader-broker/ticket.py show`. For India this only prints a manual ticket; nothing is sent.

## While the trade is open

10. **Paper log.** `python3 trader-paper/paper.py open --symbol SYMBOL --qty N --entry E --stop S --target T
   --from-plan trader/plan.json` (the `--from-plan` part records the setup for the journal). Feed bars with
   `paper.py bar ...` or replay a saved file with `paper.py bars --file bars.csv --flat-by 15:15`.
11. **Alerts.** `python3 trader-alerts/alerts.py add --from-plan` rings on the stop, the target and the flat-by
    time; run `alerts.py check` every few minutes. Alerts only display. A `STALE QUOTE` line means the feed is
    20+ minutes old, so "Nothing hit" is not reassurance.

## After the close

12. **Evening wrap-up.** `python3 scripts/daily.py evening` (after 15:30). It lists today's paper trades, FAILs
    on any paper position still open (close it yourself with `paper.py close` at the price you would have got),
    and writes a dated journal snapshot to `trader/journal/` (never overwriting one). Run later that night, before
    the next open, or on a weekend or holiday, it wraps up the last session that closed and says which one.
13. **Journal.** `python3 trader-journal/journal.py --days 7`. Look at "Setups compared" and "By time of day":
    every group carries a confidence label (under 30 trades = noise, 30 to 99 weak, 100+ usable), and even a
    usable positive number needs checking against random entries (the Time Machine's benchmarks).

## Weekly

- `python3 scripts/cost_floor.py --capital 50000 --max-loss 500` shows the narrowest stop at which costs stop
  dominating: about 2.45% of the price at the default 7 bps slippage a side (1.1% with perfect fills,
  3% at 10 bps).
- After 2 to 4 weeks of paper trades, review the journal. If no setup is positive after costs with 30+ trades,
  the honest answer is that there is no edge yet. Do not move money in.

## Data provider

Yahoo (free, unofficial, can lag) is the default. For India you can switch to a broker's read-only candles:

- In `trader/config.json`: `"data_provider": "yahoo"`, `"groww"` or `"angelone"`. For one run only, add
  `--provider angelone` to `scan.py`, `swing.py`, `entry.py`, `exit.py`, `timemachine.py` or `daily.py`
  (before or after the subcommand). An unknown name, or an India-only provider in a US run, stops with an
  error; it never falls back silently.
- Angel One needs two environment variables you set yourself: `ANGELONE_API_KEY` (your SmartAPI app's key)
  and `ANGELONE_JWT_TOKEN` (from your own SmartAPI login; the tool never logs in and never sees your PIN or
  TOTP). Missing ones give "Angel One provider not configured", not a crash.
- `"data_fallback": ["yahoo"]` (off by default) lets entry, exit, swing and the Time Machine use Yahoo when the
  broker fails for a symbol. Every fallback prints a `FALLBACK:` line, and a run that used more than one
  provider says `MIXED PROVIDERS`. The scanner never falls back: a failed symbol is listed as failed with its
  reason, and if every symbol fails the scan says `Could not run:` and keeps the old watchlist.
- `python3 scripts/compare_providers.py --live --a yahoo --b angelone --symbols INFY --interval 5m --days 5`
  compares two providers bar by bar (missing bars, price and volume differences, timestamp offsets).
