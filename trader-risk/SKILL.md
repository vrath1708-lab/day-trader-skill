---
name: trader-risk
description: >-
  Risk Manager. Checks every trade against your limits and stops anything
  over them, before it can reach the broker. For a day trade: a stop is
  required, the loss at the stop must fit your max loss per trade (measured
  from the higher of the plan's entry and a fresh price), reward:risk must
  meet your minimum, the day's total risk must fit your daily loss limit, no
  more than your trades per day, and no new entries outside your entry
  window or when the market is closed. It also keeps the basics: blocked
  tickers, order size, position cap, cash buffer, margin, short sales,
  options and crypto, malformed or bad bracket orders, duplicates and a daily
  order limit. Getting out is never blocked by a day limit. Prints PASS or
  BLOCK with the reason and records the verdicts so trader-broker only shows
  an order that passed. Use when the user says "check my order", "is this
  safe", "risk check", "does this break my rules", "can I take this trade",
  "how much have I risked today", or before /trader-broker, always.
argument-hint: "[path to orders.json]"
---

# trader-risk

The Risk Manager is the gate between a proposal and the broker. Every order
written by trader-budget or trader-broker's flatten passes through it. A
BLOCK is final for that order: it does not go to the user for a yes, and it
does not go to the broker. Most people who day trade lose money. These limits
keep each loss and each day's losses small. They do not make a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                           # trader/ files; writes trader/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write                # look without recording
python3 "${CLAUDE_SKILL_DIR}/check.py" --now "2026-10-19 10:15"  # pin the clock (configured market time)
```

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget, or trader-broker's flatten) |
| `trader/config.json` | the limits (trader-budget ships `config.example.json`); money limits use the market currency |
| `trader/portfolio.json` | cash and holdings; if missing, a fresh account funded with the budget |
| `trader/prices.json` | a fresh price raises the entry it measures risk from; also values holdings |
| `trader/state/broker.json` | what was placed today: duplicates, trades per day, daily loss, day trades |
| `trader/state/risk.json` | the verdicts it writes, with a fingerprint of each exact order |

## Entries and exits

An **entry** opens or adds to a position: a buy, or a sell that would go
short. An **exit** only reduces what you already hold. Getting out must
always be possible, so an exit is checked for format, asset and short sales
only. Every other rule (day limits, entry window, loss, reward:risk, blocked
list, size, duplicates) turns into a warning for an exit, never a BLOCK.
An exit checked while the market is closed passes with a warning that nothing
fills until the market opens again.

## The checks

Orders are checked in file order, as if each passed order had filled, so a
batch that is fine order by order but breaks a limit together is caught.

## User-defined risk profiles

The shared config can define `risk_profiles` as named objects of supported
risk and sizing settings, then select one with `risk_profile`. A selected
profile overlays the ordinary top-level values; fields omitted by that
profile keep their top-level settings. The budget sizer and risk checker both
use the same selected values. No ready-made profile claims to be suitable for
you: define and review every limit yourself. An unknown profile or an
unsupported profile field is an explicit configuration error.

| check | blocks when |
| --- | --- |
| format | no symbol, side not buy or sell, both or neither of qty and notional, a qty, notional, price, stop, take-profit, limit or plan entry / stop / target / max loss that is not a finite positive number (NaN, infinity, true / false, words and zero are refused), a notional order that is not market + day (Alpaca's rule), a limit order with no limit price; a bracket that is not whole shares, not `day` or `gtc`, or misses its stop-loss or take-profit |
| asset | an option symbol while `allow_options` is false; crypto, an invalid US ticker, or an India ticker absent from the configured NSE universe |
| short | a sell of more than you hold (`allow_short` false) |
| blocked | (entries) the ticker is on the `blocked` list |
| size | (entries) under `min_order_usd` or over `max_order_usd`; India can override these with `min_order_inr` / `max_order_inr` |
| position | (entries) the stock would be over `max_position_pct` of the account |
| open positions | (entries opening a new symbol) already at `max_open_positions` |
| cash | (entries) the buy would leave less than the cash buffer, or need margin |
| stop | (entries) no stop while `require_stop` is true (a bracket `stop_loss_stop_price`, or the order's plan stop); a stop on the wrong side of the entry |
| loss | (entries) qty x (entry minus stop) over `max_loss_per_trade_usd`; India can override with `max_loss_per_trade_inr` |
| reward:risk | (entries) (target minus entry) / (entry minus stop) under `min_reward_risk` |
| daily loss | (entries) the max losses at the stops of today's entries, plus this one, over `max_daily_loss_usd`; India can override with `max_daily_loss_inr` |
| weekly risk | (entries, when enabled) logged max loss at entry stops for this ISO week, plus this one, over `max_weekly_loss_usd`; India can override with `max_weekly_loss_inr` |
| drawdown | (entries, when enabled) account equity drawdown from `portfolio.peak_equity` reaches `max_drawdown_pct`; missing/invalid peak equity blocks entries |
| portfolio exposure | (entries) gross position value after this buy or short sale exceeds `max_portfolio_exposure_pct` of account equity |
| sector exposure | (entries, when enabled) sector exposure exceeds `max_sector_exposure_pct`; missing sector labels block checking rather than assuming diversification |
| correlation | (entries, when enabled) correlation with an existing position is at or above `max_correlation`; requires sufficient shared daily closes |
| ATR/gap risk | (entries, when enabled) `plan.atr` is missing/invalid or per-share stop risk plus configured gap allowance exceeds a loss limit |
| stale | (entries) the order's plan date (`plan.date`, else the date in the orders file's `source`) is not today in the market timezone; for an exit it is a warning |
| trades | (entries) `max_trades_per_day` entries already placed today |
| window | (entries) before `no_entries_before` or after `no_entries_after`, or the market is closed |
| pdt | (US entries only, with `pdt_guard` true) 3 day trades already in the last 5 business days; ignored for `market=IN` |
| duplicate | (entries) the same symbol and side twice in one batch, or already placed today |
| daily limit | (entries) `max_orders_per_day` orders already placed today |
| safety | US orders are blocked unless `paper` is exactly `true`; live order transmission is not allowed |

How the numbers work:

- **The entry it measures from**: the limit price for a limit order. For a
  market order, the HIGHER of the plan's entry and a fresh price from
  `trader/prices.json` (under 15 minutes old). A plan written at 10:15 cannot
  understate the risk at 10:55 after the price ran up. An older price is not
  used, and it says so.
- **Daily loss** counts the full max loss of every entry placed today, win or
  lose, as trader-broker logged it. Three full-size trades use up a $150 day.
  With `market=IN` the tool is ticket-only and you place tickets by hand, so
  an approved ticket counts as placed for trades per day, daily loss,
  duplicates and weekly risk (unless a later `denied` or `failed` result for
  that ticket says otherwise).
- **The fingerprint** covers the order's broker fields and the plan fields
  that change its risk (entry, stop, target, max loss, qty, symbol, date). Any
  edit after a PASS needs a new check before trader-broker shows it as ready.
- **Optional portfolio controls** are in `trader/config.json` (defaults are
  disabled, except gross exposure is capped at 100%). Weekly risk totals
  recorded entry stop-risk, not realized P&L. Drawdown requires the user to
  keep `peak_equity` current in `trader/portfolio.json`; the checker does not
  infer a high-water mark. Sector exposure uses the India universe's
  `Industry` field or explicit `sector`/`industry` metadata on US holdings
  and orders. When enabled, unknown sector data blocks new entries.
- **Correlation** is never fetched automatically. Set
  `correlation_history_file` to a user-maintained CSV with
  `symbol,date,close` columns and one positive close per symbol/date. The
  checker uses aligned close-to-close returns through the check date, needs
  at least 20 returns, and refuses the entry if correlation cannot be
  calculated. It is a historical diagnostic, not a forecast.
- **ATR and gap allowance** use a positive `atr` field in the proposed plan;
  no ATR source is fetched or assumed. `atr_stop_multiple` adds ATR-based
  stop risk to the stop distance, and `gap_risk_atr_multiple` adds a
  configurable adverse-gap allowance. Both default to zero. If enabled,
  missing ATR blocks the entry. Budget sizing applies the same configured
  per-share allowance so the proposed quantity matches the risk check.
- **Capital limits**: buys cannot spend beyond available cash, must preserve
  `cash_buffer_pct`, and are capped by `max_position_pct` and
  `max_open_positions`. India uses bare NSE symbols from the configured
  universe CSV, whole-share quantities, and does not accept notional orders.
- **INR overrides**: in India set `*_inr` values for min/max order, max loss
  per trade and max daily loss. Without an override, legacy `*_usd` numeric
  values are interpreted as INR.
- **The window** uses New York time for US and the configured timezone for
  India, never the computer's clock zone. Weekends and known market holidays
  are closed. On a 1:00 p.m. US early close the window ends 3 hours earlier
  too. Set both `no_entries_*` to null to switch the window off.
- **pdt_guard** (off by default) counts a day trade as a symbol bought and
  sold on the same day in the log, plus any entry placed today (it is meant
  to be flat by the close), and only applies when `market=US`. It is ignored
  for India. FINRA removed the $25,000 pattern-day-trader
  minimum (Regulatory Notice 26-10, effective June 4, 2026; firms may phase
  in until October 20, 2027), so some brokers still apply the old rule: turn
  `pdt_guard` on if yours does.

Warnings do not block, but say them to the user: a number sent as a number
instead of a string, a stop that lives only in the plan and
not at the broker, a price too old to use, an early close today.

## Steps

1. If the price may have moved since the plan, refresh it first
   (trader-alerts: `alerts.py quote TSLA --write`).
2. Run `check.py`. Exit code 0 means every order passed, 1 means at least one
   was blocked.
3. Tell the user the result in plain words, order by order: the max loss at
   the stop, reward:risk, and how much of today's limits it uses. For a
   BLOCK, give the reason and the fix (fewer shares, a closer stop from
   trader-exit, wait for the window, or skip the trade). Never change a
   limit yourself.
4. If the order changes in any way, run the check again. trader-broker matches
   each order to its verdict by fingerprint, so an edited order is not ready
   until it passes again, and a verdict from yesterday does not count today.

## Example: the reel

The TSLA bracket from trader-budget at 10:15 AM on Monday 2026-10-19, on a
fresh $5,000 paper account with the example config:

```
PASS  #1 buy TSLA 8 shares, entry
          entry 364.18 (the plan's entry), stop 358.32, target 370.04: risk 5.86 a share
          max loss $46.88 (limit $50), reward:risk 1.00 (min 1)
          today before this: 0 of 3 trades, $0 of $150 daily loss

1 passed, 0 blocked at 2026-10-19 10:15 New York. Cash after the passed orders: $2,086.56 (paper account).
```

One more share and it is blocked:

```
BLOCK #1 buy TSLA 9 shares, entry
          entry 364.18 (the plan's entry), stop 358.32, target 370.04: risk 5.86 a share
          max loss $52.74 (limit $50), reward:risk 1.00 (min 1)
          today before this: 0 of 3 trades, $0 of $150 daily loss
        - loss: 9 shares x 5.86 risk a share = $52.74 at the stop, over your $50 max loss per trade
```

The same 8 shares checked at 10:55 with the real 10:52 quote (366.48) in
`trader/prices.json` are blocked twice: 8 x 8.16 = $65.28 at the stop, and
reward:risk 0.44. At 9:40 they are blocked by the window (no new entries
before 9:45). The 3:55 PM sell that closes the position passes, even though
it is after the 3:30 entry cutoff: it is an exit.

## Rules

- **India: max loss includes estimated costs.** The per-trade max loss is checked
  as the loss at the stop plus the configured cost model's estimated round-trip
  costs, the same figure trader-budget sizes to. The daily and weekly totals
  still add the logged gross losses at the stops.

- A PASS only means the order is allowed to be shown to the user. It is not a yes.
- Every number comes from the config, the order, the portfolio, the prices or the broker log.
- Free Yahoo prices are unofficial and can lag; the broker's price is the one that fills, and a
  stop can fill worse than its price in a fast market.

## What it never does

It never places an order, never edits an order to make it pass, never
loosens a limit, never blocks a sell that only gets the user out, and never
treats a PASS as the user's yes.

## Market switch and India setup

The shared `trader/config.json` selects `"market": "US"` (default) or
`"market": "IN"`. India checks use bare NSE symbols from `universe_file`,
INR risk overrides, whole shares and the configured NSE session. PDT checks
apply only in the US. See
[README](../README.md#market-selection-and-indian-setup) for setup steps.

## Known limitations

- NSE holidays are bundled for 2026 and 2027 (NSE/CMTR/78111); BSE for 2026 only.
  For other years the session checks refuse to run rather than assume a trading day; add
  later years from the official NSE/BSE holiday circulars.
- Legacy `_usd` limit values are interpreted as INR in India when an `_inr`
  override is absent; update the config to avoid ambiguity.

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
