#!/usr/bin/env python3
"""Pre-trade risk check for trader-risk. Standard library only, no network.

Reads the proposed orders (trader/orders.json) and checks every one against
your rules (trader/config.json), your account (trader/portfolio.json),
prices (trader/prices.json) and what was placed today (trader/state/broker.json).
Each order gets PASS or BLOCK with the reasons. Orders are checked in file
order as if each PASS had filled, so buys that are fine one by one but break
a limit together are caught.

    python3 check.py                                 # the trader/ files, writes trader/state/risk.json
    python3 check.py --now "2026-10-19 10:15"        # pin the clock (New York time)
    python3 check.py --orders trader/orders.json --json
    python3 check.py --no-write                      # check without recording the verdicts

Entries and exits. An ENTRY opens or adds to a position (a buy, or a sell
that would go short). An EXIT only reduces what you hold. Getting out must
always be possible: an exit is checked for format, asset and short sales
only; every other rule turns into a warning for it.

What blocks an order (every order):

  format        missing symbol or side, both or neither of qty / notional, a
                number field (qty, prices, plan entry / stop / target) that is
                not a finite positive number (NaN, inf, true, words),
                notional on anything but a market day order (Alpaca's rule),
                a limit order without a limit price, unknown type; a bracket
                that is not whole shares, not day / gtc, or misses a leg
  asset         options (OCC symbols) unless "allow_options": true; crypto
                and anything that is not a stock or ETF
  short         selling more than you hold, unless "allow_short": true

What blocks an entry (on top):

  blocked       a ticker on your "blocked" list
  size          under min_order_usd, over max_order_usd
  position      the stock would be over max_position_pct of the account
  cash          the buy would dip into your cash buffer, or need margin
  duplicate     the same symbol and side twice in this batch, or already
                placed today (trader/state/broker.json)
  daily limit   max_orders_per_day orders placed today
  stop          no stop while "require_stop": true (a bracket stop_loss_stop_price
                or the order's plan stop); a stop on the wrong side of the entry
  loss          qty x (entry - stop) over max_loss_per_trade_usd. The entry is
                the limit price for a limit order, else the HIGHER of the plan's
                entry and a fresh price (under 15 minutes old), so a stale plan
                cannot understate the risk
  reward:risk   (target - entry) / (entry - stop) under min_reward_risk
  daily loss    the max losses at the stops of today's entries plus this one
                over max_daily_loss_usd (win or lose, each counts in full)
  stale         the order's plan date (plan.date, else the date in the orders
                file's source) is not today in the market timezone
  trades        max_trades_per_day entries already placed today (India: an
                approved ticket counts as placed; the user places it by hand)
  window        before no_entries_before or after no_entries_after (New York
                time), or the market is closed (weekend, NYSE holiday, outside
                9:30 to the close; on a 1:00 p.m. early close the window ends
                3 hours earlier too)
  pdt           only with "pdt_guard": true: 3 day trades already in the last
                5 business days (a 4th would trip the old pattern-day-trader rule)

Exit code 0 when every order passes, 1 when any order is blocked.
The verdicts go to trader/state/risk.json with a fingerprint of each order,
so trader-broker only shows an order as ready if THIS exact order passed today.
"""

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import re
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config
import market_costs

DEFAULTS = {
    "budget": None, "cash_buffer_pct": 10, "max_position_pct": 75, "max_order_usd": 4000,
    "min_order_usd": 5, "max_loss_per_trade_usd": 50, "max_daily_loss_usd": 150, "max_trades_per_day": 3,
    "max_weekly_loss_usd": 0, "max_drawdown_pct": 0, "max_portfolio_exposure_pct": 100,
    "max_sector_exposure_pct": 0, "max_correlation": 0, "correlation_history_file": "",
    "correlation_lookback_sessions": 60, "atr_stop_multiple": 0, "gap_risk_atr_multiple": 0,
    "max_orders_per_day": 10, "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:45", "no_entries_after": "15:30", "flat_by": "15:55",
    "max_open_positions": 0,
    "paper": True, "blocked": [], "allow_options": False, "allow_margin": False, "allow_short": False,
    "pdt_guard": False,
}
ALPACA_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                 "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                 "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                 "stop_loss_limit_price", "advanced_instructions")
PRICE_FIELDS = ("qty", "notional", "limit_price", "stop_price", "take_profit_limit_price",
                "stop_loss_stop_price", "stop_loss_limit_price")
NUMBER_FIELDS = PRICE_FIELDS + ("trail_price", "trail_percent")
PLAN_NUMBER_FIELDS = ("entry", "stop", "target", "max_loss", "risk_per_share")
# Plan fields that change the risk: part of the fingerprint, so editing any of
# them after a PASS needs a new risk check. Same tuple in trader-broker/ticket.py.
PLAN_FINGERPRINT_FIELDS = ("entry", "stop", "target", "max_loss", "qty", "symbol", "date")
TYPES = {"market", "limit", "stop", "stop_limit", "trailing_stop"}
TIFS = {"day", "gtc", "opg", "cls", "ioc", "fok"}
OCC = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")
TICKER = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
CENT = 0.005
FRESH_MINUTES = 15
REF_WORDS = {"plan": "the plan's entry", "price": "the latest price", "limit": "the limit price",
             "stop price": "the stop price", "stale price": "an old price"}

NYSE_HOLIDAYS = market_config.US_HOLIDAYS
NYSE_EARLY_CLOSE = market_config.US_EARLY_CLOSES
CALENDAR_YEARS = market_config.PROFILES["US"]["calendar_years"]
OPEN = datetime.time(9, 30)
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)


class RiskError(Exception):
    pass


# ---------------------------------------------------------------- time (New York, no tz files)

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    return market_config.utc_offset_hours(utc)


def to_eastern(utc):
    return market_config.to_local(utc)


def eastern_to_utc(local):
    return market_config.to_utc(local)


def parse_now(text):
    """ISO time -> naive UTC. Unqualified values use the configured market timezone."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip()
    label = market_config.current()["timezone_label"]
    if t.upper().endswith(" " + label):
        t = t[:-(len(label) + 1)].strip()
    t = t.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise RiskError("--now wants a market-local time like \"2026-10-19 10:15\" or ...Z (UTC)")
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_utc(text):
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def trading_day(d):
    return market_config.trading_day(d)


def hhmm(value, key):
    """"09:45" -> time(9, 45); None or "" -> None (that bound is off)."""
    if value in (None, "", False):
        return None
    m = HHMM.match(str(value).strip())
    if not m:
        raise RiskError("%s must be a market-local time like \"09:45\", got %r" % (key, value))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def window_check(now_et, c):
    """Reasons an entry cannot be placed now (market-local time)."""
    before = hhmm(c.get("no_entries_before"), "no_entries_before")
    after = hhmm(c.get("no_entries_after"), "no_entries_after")
    if before is None and after is None:
        return [], []
    warns = []
    d, t = now_et.date(), now_et.time().replace(second=0, microsecond=0)
    note = market_config.calendar_note(d)
    if note:
        warns.append(note)
    expiry = market_config.calendar_expiry_note(d)
    if expiry:
        warns.append(expiry)
    ok, why = trading_day(d)
    cfg = market_config.current()
    stamp = now_et.strftime("%a %Y-%m-%d %H:%M")
    local_name = cfg["timezone_name"]
    if not ok:
        return ["window: the market is closed today (%s, %s %s)" % (why, stamp, local_name)], warns
    bounds = market_config.session(d)
    opening, close = bounds
    if t < opening or now_et.time() >= close:
        return ["window: the market is closed (%s %s; the session is %s to %s)"
                % (stamp, local_name, opening.strftime("%H:%M"), close.strftime("%H:%M"))], warns
    early = market_config.early_close(d)
    if early and after is not None:
        normal_close = market_config.parse_time(cfg["close_time"])
        delta = (datetime.datetime.combine(d, normal_close)
                 - datetime.datetime.combine(d, close))
        after = (datetime.datetime.combine(d, after) - delta).time()
        warns.append("early close today (%s): no new entries after %s"
                     % (early, after.strftime("%H:%M")))
    if before is not None and t < before:
        return ["window: no new entries before %s %s (it is %s)" % (before.strftime("%H:%M"), local_name,
                                                                     t.strftime("%H:%M"))], warns
    if after is not None and t > after:
        return ["window: no new entries after %s %s (it is %s)" % (after.strftime("%H:%M"), local_name,
                                                                    t.strftime("%H:%M"))], warns
    return [], warns


def business_days(today, n=5):
    """The last n NYSE trading days up to and including today, newest first."""
    out, d = [], today
    for _ in range(40):
        if trading_day(d)[0]:
            out.append(d.isoformat())
            if len(out) == n:
                break
        d -= datetime.timedelta(days=1)
    return out


# ---------------------------------------------------------------- files and helpers

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise RiskError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise RiskError("%s is not valid JSON: %s" % (path, e))


def _cost_model(plan=None):
    """India's configured cost model, or None when costs are not modelled (US). A swing plan
    (held overnight) is costed as delivery: STT on both sides, higher stamp duty, a DP charge."""
    profile = market_config.current()
    model = profile.get("cost_model") if profile["market"] == "IN" else None
    if not model or model.get("name") == "none":
        return None
    if isinstance(plan, dict) and plan.get("horizon") == "swing":
        return market_costs.delivery_model(model)
    return model


def fingerprint(order):
    """Same function in trader-broker/ticket.py: the exact order that was checked,
    with the plan fields that change its risk (entry, stop, target, max loss, date)."""
    core = {k: order[k] for k in ALPACA_FIELDS if k in order and order[k] is not None}
    plan = order.get("plan") if isinstance(order.get("plan"), dict) else {}
    plan_core = {k: plan[k] for k in PLAN_FINGERPRINT_FIELDS if plan.get(k) is not None}
    if plan_core:
        core["plan"] = plan_core
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _pos(x):
    """A finite positive number, or None (rejects bools, NaN, inf, words, zero and below)."""
    if x is None or isinstance(x, bool):
        return None
    v = _f(x)
    if v is None or not math.isfinite(v) or v <= 0:
        return None
    return v


def _bad_number(x):
    """True when a present value is not a finite positive number."""
    return x is not None and _pos(x) is None


DATE_IN_SOURCE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\)\s*$")


def plan_date_of(doc):
    """The plan date trader-budget recorded in an orders file's source,
    "trader/plan.json (TSLA orb 2026-10-19)", or None."""
    if not isinstance(doc, dict):
        return None
    m = DATE_IN_SOURCE.search(str(doc.get("source") or ""))
    return m.group(1) if m else None


def market_closed(now_et):
    """A reason when the market is closed right now (market-local time), else None."""
    d = now_et.date()
    ok, why = trading_day(d)
    name = market_config.current()["timezone_name"]
    stamp = now_et.strftime("%a %Y-%m-%d %H:%M")
    if not ok:
        return "the market is closed today (%s, %s %s)" % (why, stamp, name)
    opening, close = market_config.session(d)
    if now_et.time() < opening or now_et.time() >= close:
        return ("the market is closed (%s %s; the session is %s to %s)"
                % (stamp, name, opening.strftime("%H:%M"), close.strftime("%H:%M")))
    return None


def configured_amount(cfg, key):
    """Use an INR-specific override in India, keeping legacy USD keys compatible."""
    if market_config.current()["market"] == "IN" and key.endswith("_usd"):
        inr_key = key[:-4] + "_inr"
        if cfg.get(inr_key) is not None:
            return cfg[inr_key]
    return cfg.get(key)


def nse_symbols(profile):
    """Read the configured NSE universe used by the scanner."""
    path = market_config.bundled_path(profile.get("universe_file"))
    if not path:
        raise RiskError("market=IN needs a configured universe_file for NSE symbol validation")
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or "Symbol" not in reader.fieldnames:
                raise RiskError("%s must contain a Symbol column for NSE risk checks" % path)
            return {(row.get("Symbol") or "").strip().upper() for row in reader if row.get("Symbol")}
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RiskError("cannot read the NSE universe file %s: %s" % (path, exc))


def nse_industries(profile):
    """Industry labels from the same editable universe used to validate NSE symbols."""
    path = market_config.bundled_path(profile.get("universe_file"))
    if not path:
        return {}
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            return {(row.get("Symbol") or "").strip().upper():
                    (row.get("Industry") or "").strip()
                    for row in reader if row.get("Symbol") and row.get("Industry")}
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RiskError("cannot read NSE universe industries at %s: %s" % (path, exc))


def load_price_history(path):
    """Read user-supplied daily closes (symbol,date,close) for correlation checks."""
    if not path:
        return {}
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if not {"symbol", "date", "close"}.issubset(set(reader.fieldnames or [])):
                raise RiskError("correlation history CSV needs symbol,date,close columns")
            history = {}
            for row_number, row in enumerate(reader, 2):
                symbol = str(row.get("symbol") or "").strip().upper()
                try:
                    day = datetime.date.fromisoformat(str(row.get("date") or "").strip()).isoformat()
                    close = float(row.get("close"))
                except (TypeError, ValueError):
                    raise RiskError("correlation history row %d has an invalid date or close" % row_number)
                if not symbol or not math.isfinite(close) or close <= 0:
                    raise RiskError("correlation history row %d needs a symbol and positive close" % row_number)
                prices = history.setdefault(symbol, {})
                if day in prices:
                    raise RiskError("correlation history has duplicate %s data for %s" % (symbol, day))
                prices[day] = close
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RiskError("cannot read correlation history at %s: %s" % (path, exc))
    return history


def return_correlation(history, left, right, lookback=60, as_of=None):
    """Pearson correlation of close-to-close returns on shared supplied dates."""
    if not history or left not in history or right not in history:
        return None
    dates = sorted(set(history[left]) & set(history[right]))
    if as_of:
        dates = [day for day in dates if day <= str(as_of)]
    dates = dates[-(lookback + 1):]
    if len(dates) < 21:
        return None
    left_returns = [history[left][b] / history[left][a] - 1
                    for a, b in zip(dates, dates[1:])]
    right_returns = [history[right][b] / history[right][a] - 1
                     for a, b in zip(dates, dates[1:])]
    mean_left = sum(left_returns) / len(left_returns)
    mean_right = sum(right_returns) / len(right_returns)
    covariance = sum((a - mean_left) * (b - mean_right)
                     for a, b in zip(left_returns, right_returns))
    variance_left = sum((value - mean_left) ** 2 for value in left_returns)
    variance_right = sum((value - mean_right) ** 2 for value in right_returns)
    if variance_left <= 0 or variance_right <= 0:
        return None
    return covariance / math.sqrt(variance_left * variance_right)


def weekly_entries(state, today):
    """Placed or filled entries in the current market-local ISO week."""
    day = datetime.date.fromisoformat(today)
    start = day - datetime.timedelta(days=day.weekday())
    recs = [rec for rec in (state or {}).get("orders", [])
            if rec.get("status") in ("placed", "filled")] + _approved_tickets(state)
    return [rec for rec in recs
            if rec_is_entry(rec) and start.isoformat() <= rec_day(rec) <= today]


def money(x):
    return market_config.format_money(x, trim_zeros=True)


def _cent(x):
    """A price to the cent, half up (366.475 -> 366.48)."""
    return int(float(x) * 100 + 0.5 + 1e-9) / 100.0


def _p(x):
    return "%.2f" % float(x)


def account(cfg, portfolio, prices):
    """Starting account: cash and position values. No portfolio = a fresh
    account funded with the budget."""
    warnings = []
    if portfolio is None:
        budget = _f(cfg.get("budget"))
        if not budget:
            raise RiskError("no trader/portfolio.json and no budget in the config: "
                            "nothing to check the orders against")
        return {"cash": budget, "shares": {}, "values": {}}, warnings
    cash = _f(portfolio.get("cash"))
    if cash is None:
        raise RiskError("portfolio.json needs a \"cash\" number")
    shares, values = {}, {}
    for p in portfolio.get("positions", []):
        t = str(p.get("ticker") or p.get("symbol") or "").upper()
        if not t:
            continue
        n = _f(p.get("shares", p.get("qty")))
        if n is None:
            n = sum(_f(l.get("shares")) or 0 for l in p.get("lots", []))
        shares[t] = shares.get(t, 0) + n
        if prices.get(t):
            values[t] = shares[t] * prices[t]
        else:
            basis = sum(_f(l.get("cost")) or 0 for l in p.get("lots", []))
            values[t] = -abs(basis) if shares[t] < 0 else basis
            warnings.append("no price for %s: valued at its cost basis %s" % (t, money(basis)))
    return {"cash": cash, "shares": shares, "values": values}, warnings


def rec_day(rec):
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


def rec_is_entry(rec):
    """trader-broker logs the kind trader-risk gave; older records: a buy is an entry."""
    k = rec.get("kind")
    if k:
        return k == "entry"
    return str(rec.get("side", "")).lower() == "buy"


def _approved_tickets(state):
    """India: approved tickets with no later decision for the same fingerprint
    the same day. The tool is ticket-only and the user places them by hand, so an
    approved ticket is assumed placed (a later "placed" record replaces it)."""
    if market_config.current()["market"] != "IN":
        return []
    recs = (state or {}).get("orders", [])
    out = []
    for i, rec in enumerate(recs):
        if rec.get("status") != "approved":
            continue
        fp, day = rec.get("fingerprint"), rec_day(rec)
        later = any(r.get("fingerprint") == fp and rec_day(r) == day
                    and r.get("status") in ("placed", "denied", "failed", "declined")
                    for r in recs[i + 1:]) if fp else False
        if not later:
            out.append(rec)
    return out


def placed_today(state, today):
    """Orders recorded as placed today by trader-broker (India: approved tickets too)."""
    out = []
    for rec in (state or {}).get("orders", []):
        if rec.get("status") == "placed" and rec_day(rec) == today:
            out.append(rec)
    out.extend(rec for rec in _approved_tickets(state) if rec_day(rec) == today)
    return out


def day_trades(state, today):
    """Day trades in the last 5 business days: a (day, symbol) with both a buy
    and a sell placed or filled that day. An entry placed today counts too: it
    is meant to be flat by the close. Returns (count, sorted list of "day SYM")."""
    days = set(business_days(datetime.date.fromisoformat(today)))
    sides = {}
    for rec in (state or {}).get("orders", []):
        if rec.get("status") not in ("placed", "filled"):
            continue
        d = rec_day(rec)
        if d not in days:
            continue
        key = (d, str(rec.get("symbol", "")).upper())
        sides.setdefault(key, set()).add(str(rec.get("side", "")).lower())
        if d == today and rec.get("status") == "placed" and rec_is_entry(rec):
            sides[key].add("pending")
    hits = sorted("%s %s" % k for k, s in sides.items()
                  if ("buy" in s and "sell" in s) or (k[0] == today and "pending" in s))
    return len(hits), hits


# ---------------------------------------------------------------- the check

def check(orders, cfg, portfolio=None, prices=None, state=None, today=None, now=None, price_times=None,
          price_history=None, plan_date=None):
    """Pure function. Returns {"results": [...], "pass": n, "block": n, "warnings": [...]}.

    now          naive UTC (default: the real clock); its New York date is "today"
    price_times  {SYM: naive UTC time of that price}; None = every price counts as fresh
    plan_date    the orders file's plan date (plan_date_of); an order's own plan.date wins"""
    try:
        profile = market_config.configure(cfg or {})
    except market_config.MarketConfigError as e:
        raise RiskError(str(e))
    c = dict(DEFAULTS)
    c.update(profile)
    if c.get("max_open_positions") is None:
        open_cap = 0
    else:
        raw_open_cap = c["max_open_positions"]
        open_cap_value = _f(raw_open_cap)
        if (isinstance(raw_open_cap, bool) or open_cap_value is None
                or not math.isfinite(open_cap_value) or not open_cap_value.is_integer()
                or open_cap_value < 0):
            raise RiskError("max_open_positions must be a non-negative whole number (0 means unlimited)")
        open_cap = int(open_cap_value)
    for key in ("max_weekly_loss_usd", "max_drawdown_pct", "max_sector_exposure_pct",
                "max_correlation", "atr_stop_multiple", "gap_risk_atr_multiple"):
        value = _f(c.get(key))
        if value is None or not math.isfinite(value) or value < 0:
            raise RiskError("%s must be a non-negative finite number" % key)
        c[key] = value
    if _f(c["max_drawdown_pct"]) > 100 or _f(c["max_sector_exposure_pct"]) > 100:
        raise RiskError("max_drawdown_pct and max_sector_exposure_pct must be between 0 and 100")
    exposure_cap = _f(c.get("max_portfolio_exposure_pct"))
    if exposure_cap is None or not math.isfinite(exposure_cap) or not 0 <= exposure_cap <= 100:
        raise RiskError("max_portfolio_exposure_pct must be between 0 and 100")
    c["max_portfolio_exposure_pct"] = exposure_cap
    correlation_cap = _f(c.get("max_correlation"))
    if correlation_cap > 1:
        raise RiskError("max_correlation must be 0 (disabled) or between 0 and 1")
    c["max_correlation"] = correlation_cap
    raw_lookback = c.get("correlation_lookback_sessions")
    if (isinstance(raw_lookback, bool) or not isinstance(raw_lookback, int)
            or raw_lookback < 20):
        raise RiskError("correlation_lookback_sessions must be an integer of at least 20")
    history_path = c.get("correlation_history_file")
    if not isinstance(history_path, str):
        raise RiskError("correlation_history_file must be a string")
    for key in ("max_weekly_loss_usd",):
        value = _f(configured_amount(c, key))
        if value is None or not math.isfinite(value) or value < 0:
            raise RiskError("%s must be a non-negative finite number" % key)
    allowed_nse_symbols = nse_symbols(profile) if profile["market"] == "IN" else None
    industry_by_symbol = (nse_industries(profile)
                          if profile["market"] == "IN" and c["max_sector_exposure_pct"] > 0 else {})
    prices = {str(k).upper(): float(v) for k, v in (prices or {}).items() if _pos(v)}
    now_utc = now or parse_now(None)
    now_et = to_eastern(now_utc)
    today = today or now_et.date().isoformat()
    acct, top_warn = account(c, portfolio, prices)
    account_equity = acct["cash"] + sum(acct["values"].values())
    drawdown_pct = None
    drawdown_unavailable = False
    if c["max_drawdown_pct"] > 0:
        peak_equity = _f((portfolio or {}).get("peak_equity"))
        if peak_equity is None or not math.isfinite(peak_equity) or peak_equity <= 0:
            drawdown_unavailable = True
        else:
            drawdown_pct = max(0.0, (peak_equity - account_equity) / peak_equity * 100.0)
    sector_values = {}
    unknown_sector_value = 0.0
    if c["max_sector_exposure_pct"] > 0 and isinstance(portfolio, dict):
        symbol_sectors = {}
        for position in portfolio.get("positions", []):
            ticker = str(position.get("ticker") or position.get("symbol") or "").upper()
            sector = str(position.get("sector") or position.get("industry") or
                         industry_by_symbol.get(ticker) or "").strip().lower()
            if ticker in symbol_sectors and symbol_sectors[ticker] != sector:
                symbol_sectors[ticker] = ""
            else:
                symbol_sectors[ticker] = sector
        for ticker, sector in symbol_sectors.items():
            value = acct["values"].get(ticker, 0.0)
            if value:
                if sector:
                    sector_values[sector] = sector_values.get(sector, 0.0) + abs(value)
                else:
                    unknown_sector_value += abs(value)
    blocked = {str(b).upper() for b in c.get("blocked") or []}
    done_today = placed_today(state, today)
    count_today = len(done_today)
    entries_today = [r for r in done_today if rec_is_entry(r)]
    loss_today = 0.0
    for r in entries_today:
        ml = _f(r.get("max_loss"))
        if ml is None:
            top_warn.append("an entry placed today (%s %s) has no max loss in the log; not counted in "
                            "the daily loss" % (r.get("side"), r.get("symbol")))
        else:
            loss_today += ml
    week_loss = 0.0
    week_unknown = False
    for record in weekly_entries(state, today):
        maximum_loss = _f(record.get("max_loss"))
        if maximum_loss is None:
            week_unknown = True
            top_warn.append("an entry in the current week (%s %s) has no max loss in the log; "
                            "weekly risk cannot be fully measured"
                            % (record.get("side"), record.get("symbol")))
        else:
            week_loss += maximum_loss
    weekly_limit = _f(configured_amount(c, "max_weekly_loss_usd")) or 0
    placed_keys = {(str(r.get("symbol", "")).upper(), r.get("side")) for r in done_today}
    win_reasons, win_warns = window_check(now_et, c)
    closed_now = market_closed(now_et)
    pdt_enabled = bool(c.get("pdt_guard")) and profile["market"] == "US"
    pdt_n, pdt_list = day_trades(state, today) if pdt_enabled else (0, [])
    seen = set()
    results = []
    batch_entries, batch_loss = 0, 0.0
    paper_only = c.get("paper", True) is not True
    if paper_only and profile["market"] == "US":
        top_warn.append("Live order transmission is disabled; set paper to true before checking US orders.")
    if c.get("pdt_guard") and profile["market"] == "IN":
        top_warn.append("pdt_guard is ignored for market=IN; the US pattern day trader rule does not apply")
    top_warn.extend(win_warns)

    def fresh(sym):
        if sym not in prices:
            return None
        if price_times is None:
            return prices[sym]
        t = price_times.get(sym)
        if t is None:
            return None
        age = (now_utc - t).total_seconds()
        return prices[sym] if -60 <= age <= FRESH_MINUTES * 60 else None

    for i, o in enumerate(orders, 1):
        reasons, warns, info = [], [], []
        later = []                       # entry-only reasons, turned into warnings for an exit
        sym = str(o.get("symbol", "")).strip().upper()
        side = str(o.get("side", "")).strip().lower()
        typ = str(o.get("type", "market")).strip().lower()
        tif = str(o.get("time_in_force", "day")).strip().lower()
        qty, notional = o.get("qty"), o.get("notional")
        plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
        oc = str(o.get("order_class") or "").strip().lower()
        legs = o.get("take_profit_limit_price") is not None or o.get("stop_loss_stop_price") is not None
        bracket = oc == "bracket" or (not oc and legs)
        value = None

        if paper_only and profile["market"] == "US":
            reasons.append("safety: live order transmission is disabled; set paper to true")

        # format
        if not sym:
            reasons.append("format: no symbol")
        if side not in ("buy", "sell"):
            reasons.append("format: side must be buy or sell, got %r" % o.get("side"))
        if (qty is None) == (notional is None):
            reasons.append("format: give exactly one of qty or notional")
        for k in NUMBER_FIELDS:
            if o.get(k) is not None:
                if _bad_number(o.get(k)):
                    reasons.append("format: %s must be a finite positive number, got %r" % (k, o.get(k)))
                elif k in PRICE_FIELDS and not isinstance(o.get(k), str):
                    warns.append("send %s as a string (\"%s\"), the way place_stock_order types it"
                                 % (k, o.get(k)))
        for k in PLAN_NUMBER_FIELDS:
            if _bad_number(plan.get(k)):
                reasons.append("format: plan.%s must be a finite positive number, got %r" % (k, plan.get(k)))
        if not isinstance(o.get("plan"), (dict, type(None))):
            reasons.append("format: plan must be an object, got %r" % o.get("plan"))
        if typ not in TYPES:
            reasons.append("format: unknown order type %r" % typ)
        if tif not in TIFS:
            reasons.append("format: unknown time_in_force %r" % tif)
        if notional is not None and (typ != "market" or tif != "day"):
            reasons.append("format: a notional (dollar) order must be a market order with time_in_force day")
        if typ in ("limit", "stop_limit") and o.get("limit_price") is None:
            reasons.append("format: a %s order needs a limit_price" % typ)
        if typ in ("stop", "stop_limit") and o.get("stop_price") is None:
            reasons.append("format: a %s order needs a stop_price" % typ)
        if o.get("extended_hours") and not (typ == "limit" and tif in ("day", "gtc")):
            reasons.append("format: extended hours needs a limit order with time_in_force day or gtc")
        if o.get("stop_loss_limit_price") is not None and o.get("stop_loss_stop_price") is None:
            reasons.append("format: stop_loss_limit_price needs a stop_loss_stop_price")
        if bracket:
            if notional is not None:
                reasons.append("format: a bracket order needs a whole-share qty, not a notional amount")
            elif _pos(qty) is not None and abs(_pos(qty) - round(_pos(qty))) > 1e-9:
                reasons.append("format: a bracket order takes whole shares only, got qty %r" % qty)
            if tif not in ("day", "gtc"):
                reasons.append("format: a bracket order needs time_in_force day or gtc, got %r" % tif)
            if o.get("take_profit_limit_price") is None or o.get("stop_loss_stop_price") is None:
                reasons.append("format: a bracket order needs both take_profit_limit_price and "
                               "stop_loss_stop_price")
        elif oc or o.get("advanced_instructions"):
            warns.append("advanced order (%s): check every leg before you say yes"
                         % (oc or "advanced_instructions"))

        # asset
        if sym and OCC.match(sym.replace(" ", "")):
            if not c.get("allow_options"):
                reasons.append("asset: %s is an option contract; options are off "
                               "(\"allow_options\": false)" % sym)
            else:
                warns.append("option order: options can lose 100%% of what you pay")
        elif sym and profile["market"] == "IN" and sym not in allowed_nse_symbols:
            reasons.append("asset: %s is not in the configured NSE universe; use a listed symbol from %s"
                           % (sym, profile["universe_file"]))
        elif sym and profile["market"] == "US" and ("/" in sym or not TICKER.match(sym)):
            reasons.append("asset: %s does not look like a US stock or ETF ticker; "
                           "this pack trades stocks and ETFs only" % sym)
        if profile["market"] == "IN":
            quantity = _pos(qty)
            if notional is not None:
                reasons.append("format: market=IN tickets require qty; notional orders are unsupported")
            elif (quantity is None or not math.isfinite(quantity) or quantity <= 0
                  or not quantity.is_integer()):
                reasons.append("format: market=IN ticket qty must be a positive whole number of shares")

        # the reference price: what one share costs to get in
        plan_entry = _pos(plan.get("entry"))
        live = fresh(sym)
        ref, ref_from = None, None
        if typ in ("limit", "stop_limit"):
            ref, ref_from = _pos(o.get("limit_price")), "limit"
        elif typ == "stop":
            ref, ref_from = _pos(o.get("stop_price")), "stop price"
        if ref is None:
            cands = [(p, w) for p, w in ((plan_entry, "plan"), (live, "price")) if p]
            if cands:
                ref, ref_from = max(cands, key=lambda x: x[0])
                ref = _cent(ref)
                if live and ref_from == "price" and plan_entry and live > plan_entry + CENT:
                    info.append("%s last %s is above the plan's entry %s: the risk is measured from %s"
                                % (sym, _p(ref), _p(plan_entry), _p(ref)))
            elif sym in prices:
                ref, ref_from = prices[sym], "stale price"
        if plan_entry and live is None and sym in prices and price_times is not None and typ == "market":
            warns.append("the %s price in trader/prices.json is older than %d minutes: not used"
                         % (sym, FRESH_MINUTES))
        q = _pos(qty)
        if notional is not None and _pos(notional):
            value = _pos(notional)
        elif q:
            if ref:
                value = q * ref

        # entry or exit
        held = acct["shares"].get(sym, 0.0)
        held_value = acct["values"].get(sym, 0.0)
        exiting = False
        if side == "sell" and held > 1e-9:
            if q is not None:
                exiting = q <= held + 1e-9
            elif value is not None:
                exiting = value <= held_value + CENT
        elif side == "buy" and held < -1e-9 and q is not None:
            exiting = q <= -held + 1e-9
        kind = "exit" if exiting else "entry"
        order_sector = ""
        if kind == "entry" and value is None and q:
            later.append("price: no price for %s to size a %s-share order; add it to "
                         "trader/prices.json (trader-alerts: alerts.py quote %s --write)" % (sym, qty, sym))
        if kind == "entry" and c["max_drawdown_pct"] > 0:
            if drawdown_unavailable:
                later.append("drawdown: portfolio.peak_equity is required to enforce max_drawdown_pct")
            elif drawdown_pct >= c["max_drawdown_pct"]:
                later.append("drawdown: current drawdown %.2f%% has reached your %.2f%% limit"
                             % (drawdown_pct, c["max_drawdown_pct"]))

        # blocked list and size
        if sym in blocked:
            later.append("blocked: %s is on your blocked list" % sym)
        if value is not None:
            min_order = _f(configured_amount(c, "min_order_usd")) or 0
            max_order = _f(configured_amount(c, "max_order_usd"))
            if value < min_order - CENT:
                later.append("size: %s is under your %s minimum order"
                             % (money(value), money(min_order)))
            if max_order and value > max_order + CENT:
                later.append("size: %s is over your %s max order"
                             % (money(value), money(max_order)))

        # account effects, simulated in order
        cash = acct["cash"]
        total = cash + sum(acct["values"].values())
        buffer_usd = total * float(c.get("cash_buffer_pct") or 0) / 100.0
        if value is not None and side == "buy" and kind == "entry":
            if open_cap and held <= 1e-9:
                open_count = sum(1 for shares in acct["shares"].values() if abs(shares) > 1e-9)
                if open_count >= open_cap:
                    later.append("positions: %d open position%s already at your max_open_positions limit of %d"
                                 % (open_count, "" if open_count == 1 else "s", open_cap))
            after_cash = cash - value
            if after_cash < -CENT and not c.get("allow_margin"):
                later.append("cash: needs %s but only %s cash; that would be margin (borrowed money)"
                             % (money(value), money(cash)))
            elif after_cash < buffer_usd - CENT:
                later.append("cash: leaves %s cash, under your %s%% buffer of %s"
                             % (money(max(after_cash, 0)), _pct(c["cash_buffer_pct"]), money(buffer_usd)))
            pos_after = held_value + value
            limit = total * float(c.get("max_position_pct") or 100) / 100.0
            if total > 0 and pos_after > limit + CENT:
                later.append("position: %s would be %s, %.1f%% of the %s account, over your %s%% cap"
                             % (sym, money(pos_after), 100.0 * pos_after / total, money(total),
                                _pct(c["max_position_pct"])))
        if kind == "entry" and side in ("buy", "sell"):
            if value is None:
                later.append("portfolio exposure: a current order value is required to enforce exposure limits")
            else:
                held_value = acct["values"].get(sym, 0.0)
                signed_change = value if side == "buy" else -value
                updated_value = held_value + signed_change
                exposure = (sum(abs(amount) for amount in acct["values"].values())
                            - abs(held_value) + abs(updated_value))
                exposure_limit = total * c["max_portfolio_exposure_pct"] / 100.0
                if exposure > exposure_limit + CENT:
                    later.append("portfolio exposure: %s would exceed your %.2f%% account exposure limit of %s"
                                 % (money(exposure), c["max_portfolio_exposure_pct"], money(exposure_limit)))
                if c["max_sector_exposure_pct"] > 0:
                    order_sector = str(o.get("sector") or plan.get("sector") or
                                       industry_by_symbol.get(sym) or "").strip().lower()
                    existing_sector = symbol_sectors.get(sym, "") if isinstance(portfolio, dict) else ""
                    if unknown_sector_value > CENT:
                        later.append("sector exposure: existing positions worth %s have no sector metadata"
                                     % money(unknown_sector_value))
                    if not order_sector:
                        later.append("sector exposure: no sector metadata for %s; add sector to its order or "
                                     "portfolio, or use the configured NSE universe" % sym)
                    elif held_value and existing_sector and existing_sector != order_sector:
                        later.append("sector exposure: %s has conflicting existing and proposed sector metadata"
                                     % sym)
                    else:
                        old_sector_value = abs(held_value) if existing_sector == order_sector else 0.0
                        sector_total = (sector_values.get(order_sector, 0.0) - old_sector_value
                                        + abs(updated_value))
                        sector_limit = total * c["max_sector_exposure_pct"] / 100.0
                        if sector_total > sector_limit + CENT:
                            later.append("sector exposure: %s would reach %s, over your %.2f%% account limit of %s"
                                         % (order_sector, money(sector_total), c["max_sector_exposure_pct"],
                                            money(sector_limit)))
        if c["max_correlation"] > 0 and kind == "entry" and side in ("buy", "sell"):
            held_symbols = [ticker for ticker, shares in acct["shares"].items()
                            if ticker != sym and abs(shares) > 1e-9]
            for ticker in held_symbols:
                correlation = return_correlation(
                    price_history, sym, ticker, c["correlation_lookback_sessions"], today)
                if correlation is None:
                    later.append("correlation: insufficient shared history for %s and %s; "
                                 "max_correlation cannot be checked" % (sym, ticker))
                elif correlation >= c["max_correlation"]:
                    later.append("correlation: %s and %s have %.2f correlation, at or above your %.2f limit"
                                 % (sym, ticker, correlation, c["max_correlation"]))
        if side == "sell" and sym and kind == "entry":
            if q is not None:
                over = q > held + 1e-9
            elif value is not None:
                over = value > held_value + CENT
            else:
                over = held <= 0
            if over and not c.get("allow_short"):
                reasons.append("short: selling more %s than you hold (%s shares); short selling is off. "
                               "If you bought it, record the fill first (ticket.py fill)" % (sym, _num(held)))

        # day-trade checks: stop, loss, reward:risk, daily loss, trades, window, pdt
        net_loss = None
        max_loss = risk_ps = stop_risk_ps = gap_buffer_ps = rr = stop = target = None
        if kind == "entry" and side in ("buy", "sell"):
            long = side == "buy"
            leg_stop, plan_stop = _pos(o.get("stop_loss_stop_price")), _pos(plan.get("stop"))
            stop = leg_stop if leg_stop else plan_stop
            target = _pos(o.get("take_profit_limit_price")) or _pos(plan.get("target"))
            if leg_stop and plan_stop and abs(leg_stop - plan_stop) > CENT:
                warns.append("the bracket stop %s differs from the plan's stop %s: the bracket's is the one "
                             "the broker uses" % (_p(leg_stop), _p(plan_stop)))
            if stop and not leg_stop:
                warns.append("the stop %s is in the plan only, not at the broker: set a stop alert "
                             "(trader-alerts: alerts.py add --from-plan)" % _p(stop))
            if not stop:
                if c.get("require_stop", True):
                    later.append("stop: no stop. Every entry needs one (\"require_stop\": true): a bracket "
                                 "stop_loss_stop_price, from trader-exit and trader-budget")
                else:
                    warns.append("no stop: the max loss is not capped, so it is not counted in the daily loss")
            elif ref:
                if (long and stop >= ref - CENT) or (not long and stop <= ref + CENT):
                    later.append("stop: the stop %s must be %s the entry %s for a %s"
                                 % (_p(stop), "below" if long else "above", _p(ref), side))
                elif q is not None or value is not None:     # no valid size: nothing to measure
                    stop_risk_c = int(round(abs(ref - stop) * 100))
                    stop_risk_ps = stop_risk_c / 100.0
                    atr = _f(plan.get("atr"))
                    atr_valid = atr is not None and math.isfinite(atr) and atr > 0
                    atr_stop_multiple = c["atr_stop_multiple"]
                    gap_multiple = c["gap_risk_atr_multiple"]
                    if (atr_stop_multiple > 0 or gap_multiple > 0) and not atr_valid:
                        later.append("ATR risk: a positive plan.atr is required by the configured ATR risk limits")
                    if atr_stop_multiple > 0 and atr_valid and stop_risk_c / 100.0 + CENT < \
                            atr * atr_stop_multiple:
                        later.append("ATR stop: stop distance %s is under %.2f x ATR (%s)"
                                     % (_p(stop_risk_c / 100.0), atr_stop_multiple,
                                        _p(atr * atr_stop_multiple)))
                    gap_buffer = atr * gap_multiple if atr_valid and gap_multiple > 0 else 0.0
                    gap_buffer_ps = round(gap_buffer, 2)
                    risk_c = int(round(stop_risk_c + gap_buffer * 100))
                    risk_ps = risk_c / 100.0
                    shares = q if q is not None else ((value or 0) / ref)
                    max_loss = round(shares * risk_ps, 2)
                    cost_model = _cost_model(plan)
                    if cost_model and q and float(q) == int(q) and int(q) > 0:
                        exit_px = (ref - risk_ps) if long else (ref + risk_ps)
                        est = market_costs.round_trip(ref, exit_px, int(q), cost_model,
                                                      "buy" if long else "sell")["total"]
                        net_loss = round(max_loss + est, 2)
                    cap = _f(configured_amount(c, "max_loss_per_trade_usd"))
                    if cap and net_loss is not None and net_loss > cap + CENT:
                        later.append("loss: %s shares x %s risk a share = %s at the stop, plus about %s estimated "
                                     "round-trip costs = %s, over your %s max loss per trade"
                                     % (_num(shares), _p(risk_ps), money(max_loss), money(net_loss - max_loss),
                                        money(net_loss), money(cap)))
                    elif cap and max_loss > cap + CENT:
                        later.append("loss: %s shares x %s risk a share = %s at the stop, over your %s max loss "
                                     "per trade" % (_num(shares), _p(risk_ps), money(max_loss), money(cap)))
                    min_rr = _f(c.get("min_reward_risk"))
                    if target:
                        if (long and target <= ref + CENT) or (not long and target >= ref - CENT):
                            later.append("target: the target %s must be %s the entry %s"
                                         % (_p(target), "above" if long else "below", _p(ref)))
                        else:
                            rr = round(int(round(abs(target - ref) * 100)) / float(risk_c), 2)
                            if min_rr and rr < min_rr - 1e-9:
                                later.append("reward:risk: %.2f (target %s, entry %s, stop %s) is under your "
                                             "minimum %s" % (rr, _p(target), _p(ref), _p(stop), _num(min_rr)))
                    elif min_rr:
                        later.append("reward:risk: no target to measure it against (min_reward_risk %s)"
                                     % _num(min_rr))
            daily = _f(configured_amount(c, "max_daily_loss_usd"))
            if daily and max_loss is not None:
                used = loss_today + batch_loss
                if used + max_loss > daily + CENT:
                    later.append("daily loss: %s already at risk today plus %s for this one = %s, over your %s "
                                 "daily loss limit" % (money(used), money(max_loss), money(used + max_loss),
                                                       money(daily)))
            if weekly_limit:
                if week_unknown:
                    later.append("weekly loss: an entry in the current week has no logged max loss; "
                                 "cannot safely enforce your weekly limit")
                elif max_loss is not None and week_loss + batch_loss + max_loss > weekly_limit + CENT:
                    later.append("weekly loss: %s already at risk this week plus %s for this one = %s, "
                                 "over your %s weekly limit"
                                 % (money(week_loss + batch_loss), money(max_loss),
                                    money(week_loss + batch_loss + max_loss), money(weekly_limit)))
            cap_t = int(c.get("max_trades_per_day") or 0)
            if cap_t and len(entries_today) + batch_entries >= cap_t:
                later.append("trades: %d entries placed today plus %d passed earlier in this batch, your limit "
                             "is %d a day" % (len(entries_today), batch_entries, cap_t))
            later.extend(win_reasons)
            if pdt_enabled and pdt_n >= 3:
                later.append("pdt: %d day trades in the last 5 business days (%s); a 4th trips the "
                             "pattern-day-trader rule your broker applies (\"pdt_guard\": true)"
                             % (pdt_n, ", ".join(pdt_list)))
            if stop and ref and risk_ps:
                info.append("entry %s (%s), stop %s, target %s: risk %s a share%s"
                            % (_p(ref), REF_WORDS.get(ref_from, ref_from), _p(stop),
                       _p(target) if target else "none", _p(risk_ps),
                       " including configured gap-risk allowance" if c["gap_risk_atr_multiple"] > 0 else ""))
                info.append("max loss %s%s%s, reward:risk %s%s"
                            % (money(max_loss),
                               (" (about %s with estimated costs)" % money(net_loss)) if net_loss is not None else "",
                               (" (limit %s)" % money(configured_amount(
                                c, "max_loss_per_trade_usd")))
                               if _f(configured_amount(c, "max_loss_per_trade_usd")) else "",
                               ("%.2f" % rr) if rr is not None else "n/a",
                               (" (min %s)" % _num(c["min_reward_risk"])) if _f(c.get("min_reward_risk")) else ""))
            if daily or cap_t:
                info.append("today before this: %d of %s trades, %s of %s daily loss"
                            % (len(entries_today) + batch_entries, cap_t or "unlimited",
                               money(loss_today + batch_loss), money(daily) if daily else "no limit on"))
            if weekly_limit:
                info.append("this week before this: %s at risk of %s weekly loss"
                            % (money(week_loss + batch_loss), money(weekly_limit)))

        # duplicates and the daily order limit
        key = (sym, side)
        if key in seen:
            later.append("duplicate: a second %s %s in this batch" % (side, sym))
        if key in placed_keys:
            later.append("duplicate: a %s %s was already placed today" % (side, sym))
        passed_so_far = sum(1 for r in results if r["verdict"] == "PASS")
        cap_n = int(c.get("max_orders_per_day") or 0)
        if cap_n and count_today + passed_so_far >= cap_n:
            later.append("daily limit: %d placed today plus %d passed earlier in this batch, "
                         "your limit is %d a day" % (count_today, passed_so_far, cap_n))
        seen.add(key)

        order_plan_date = str(plan.get("date") or plan_date or "")
        if order_plan_date and order_plan_date != today:
            later.append("stale: this order comes from a plan for %s and today is %s in %s; make a new "
                         "plan (trader-exit) and size it again (trader-budget)"
                         % (order_plan_date, today, market_config.current()["timezone_name"]))
        if kind == "exit" and closed_now:
            warns.append("exit, not blocked: %s; nothing fills until the market opens again"
                         % closed_now)

        if kind == "entry":
            reasons.extend(later)
        else:
            warns.extend("exit, not blocked: " + x for x in later)

        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS":
            if kind == "entry" and side in ("buy", "sell"):
                batch_entries += 1
                batch_loss += max_loss or 0.0
            if kind == "entry" and side in ("buy", "sell") and value is not None and order_sector:
                held_value = acct["values"].get(sym, 0.0)
                signed_change = value if side == "buy" else -value
                updated_value = held_value + signed_change
                existing_sector = symbol_sectors.get(sym, "") if isinstance(portfolio, dict) else ""
                if existing_sector == order_sector:
                    sector_values[order_sector] = (sector_values.get(order_sector, 0.0)
                                                   - abs(held_value) + abs(updated_value))
                else:
                    sector_values[order_sector] = sector_values.get(order_sector, 0.0) + abs(updated_value)
            if side == "buy":
                if value is not None:
                    acct["cash"] -= value
                    acct["values"][sym] = acct["values"].get(sym, 0.0) + value
                if q is not None:
                    acct["shares"][sym] = held + q
                elif ref and value is not None:
                    acct["shares"][sym] = held + value / ref
            elif side == "sell":
                if value is not None:
                    acct["cash"] += value
                    acct["values"][sym] = acct["values"].get(sym, 0.0) - value
                if q is not None:
                    acct["shares"][sym] = held - q
                elif ref and value is not None:
                    acct["shares"][sym] = held - value / ref
        results.append({
            "index": i, "symbol": sym, "side": side, "kind": kind,
            "amount": money(_f(notional) or 0) if notional is not None else ("%s shares" % qty),
            "value_usd": round(value, 2) if value is not None else None,
            "entry_ref": round(ref, 2) if ref else None, "entry_ref_from": ref_from,
            "stop": stop, "target": target, "risk_per_share": risk_ps,
            "stop_risk_per_share": stop_risk_ps, "gap_buffer_per_share": gap_buffer_ps,
            "max_loss": max_loss, "max_loss_net": net_loss,
            "reward_risk": rr, "fingerprint": fingerprint(o), "verdict": verdict,
            "reasons": reasons, "warnings": warns, "info": info,
        })

    return {
        "date": today,
        "now_new_york": now_et.strftime("%Y-%m-%d %H:%M"),
        "paper": bool(c.get("paper", True)),
        "results": results,
        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
        "block": sum(1 for r in results if r["verdict"] == "BLOCK"),
        "warnings": top_warn,
        "cash_after": round(acct["cash"], 2),
        "risk_metrics": {
            "account_equity": round(account_equity, 2),
            "drawdown_pct": round(drawdown_pct, 2) if drawdown_pct is not None else None,
            "drawdown_status": ("disabled" if c["max_drawdown_pct"] == 0 else
                                "unavailable" if drawdown_unavailable else "measured"),
            "portfolio_exposure": round(sum(max(0.0, amount) for amount in acct["values"].values()), 2),
            "weekly_loss_at_risk": round(week_loss, 2),
            "weekly_loss_status": "incomplete" if week_unknown else "measured",
        },
        "today": {"orders_placed": count_today, "entries_placed": len(entries_today),
                  "loss_at_risk": round(loss_today, 2), "day_trades_5d": pdt_n if pdt_enabled else None},
    }


def _pct(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.2f" % x)


def _num(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.4f" % x).rstrip("0")


def report(res):
    lines = []
    for w in res["warnings"]:
        lines.append(w if w.upper().startswith("WARNING:") else "WARNING: " + w)
    if res["warnings"]:
        lines.append("")
    for r in res["results"]:
        lines.append("%-5s #%d %s %s %s, %s" % (r["verdict"], r["index"], r["side"], r["symbol"], r["amount"],
                                                r["kind"]))
        for x in r.get("info", []):
            lines.append("          " + x)
        for x in r["reasons"]:
            lines.append("        - " + x)
        for x in r["warnings"]:
            lines.append("        ~ " + x)
    lines.append("")
    lines.append("%d passed, %d blocked at %s %s. Cash after the passed orders: %s (%s account)."
                 % (res["pass"], res["block"], res["now_new_york"],
                    market_config.current()["timezone_name"], money(res["cash_after"]),
                    "paper" if res["paper"] else "LIVE"))
    if res["block"]:
        lines.append("Blocked orders do not go to the broker. Fix the order or your rules, then check again.")
    else:
        lines.append("Every order passed. trader-broker still asks you yes or no for each one.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


def load_prices(pdoc):
    """prices.json -> ({SYM: price}, {SYM: price time as naive UTC or None}).

    The price time is the quote's own time (detail.time), else when it was fetched
    (detail.fetched), else the file's as_of."""
    if not isinstance(pdoc, dict):
        return {}, {}
    prices = pdoc.get("prices", pdoc)
    if not isinstance(prices, dict):
        return {}, {}
    out, times = {}, {}
    as_of = parse_utc(pdoc.get("as_of"))
    detail = pdoc.get("detail") or {}
    for s, p in prices.items():
        if _pos(p) is None:
            continue
        s = str(s).upper()
        out[s] = float(p)
        d = detail.get(s) or {}
        times[s] = parse_utc(d.get("time")) or parse_utc(d.get("fetched")) or as_of
    return out, times


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check proposed orders against your limits (trader-risk).")
    ap.add_argument("--orders", default="trader/orders.json")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; if missing, a fresh account funded with the budget")
    ap.add_argument("--prices", default="trader/prices.json")
    ap.add_argument("--state", default="trader/state/broker.json", help="what trader-broker placed today")
    ap.add_argument("--correlation-history", help="daily close CSV (symbol,date,close) for correlation limits")
    ap.add_argument("--now", help="pretend it is this market-local time, e.g. \"2026-10-19 10:15\"")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today in the configured market)")
    ap.add_argument("--out", default="trader/state/risk.json", help="where the verdicts are recorded")
    ap.add_argument("--no-write", action="store_true", help="do not record the verdicts")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        cfg = read_json(a.config, "config", required=False) or {}
        market_config.configure(cfg)
        now = parse_now(a.now)
        if a.today and not re.match(r"^\d{4}-\d{2}-\d{2}$", a.today):
            raise RiskError("--today wants a date like 2026-10-19")
        doc = read_json(a.orders, "orders file (run trader-budget first)")
        orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
        if not isinstance(orders, list) or not orders:
            raise RiskError("no orders in %s" % a.orders)
        portfolio = read_json(a.portfolio, "portfolio", required=False)
        pdoc = read_json(a.prices, "prices", required=False) or {}
        prices, times = load_prices(pdoc)
        state = read_json(a.state, "broker state", required=False)
        history_path = a.correlation_history or cfg.get("correlation_history_file") or ""
        price_history = load_price_history(history_path)
        res = check(orders, cfg, portfolio, prices, state, a.today, now, times, price_history,
                    plan_date_of(doc))
        if pdoc.get("as_of"):
            res["prices_as_of"] = pdoc["as_of"]
        if not a.no_write:
            d = os.path.dirname(a.out)
            if d:
                os.makedirs(d, exist_ok=True)
            rec = dict(res)
            rec["checked_at"] = datetime.datetime.now(datetime.timezone.utc).replace(
                microsecond=0, tzinfo=None).strftime("%Y-%m-%dT%H:%M:%SZ")
            rec["orders_file"] = a.orders
            tmp = a.out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, a.out)
    except RiskError as e:
        print("check.py: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2) if a.json else report(res))
    return 1 if res["block"] else 0


if __name__ == "__main__":
    sys.exit(main())
