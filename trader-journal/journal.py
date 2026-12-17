#!/usr/bin/env python3
"""Trade journal: a read-only review of completed trades. Standard library only.

It reads the records the other tools already wrote and nothing else:

  trader/paper/state.json     trader-paper's isolated ledger ("closed_trades")
  trader/state/broker.json    trader-broker's decision log ("orders": approvals,
                              results and "filled" records)

It never fetches data, never writes a file and never places an order. A field a
record does not carry (a stop, a setup, broker costs) is reported as not
recorded; nothing is estimated in its place.

    python3 trader-journal/journal.py                     # the last 7 market-local days
    python3 trader-journal/journal.py --days 30 --source paper
    python3 trader-journal/journal.py --from 2026-10-01 --to 2026-10-31 --json
"""

import argparse
import datetime
import json
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import market_config  # noqa: E402
import trade_setup

PAPER_STATE = os.path.join("trader", "paper", "state.json")
BROKER_STATE = os.path.join("trader", "state", "broker.json")
PAPER_SCHEMA_VERSION = 1
SMALL_SAMPLE = 20
NOT_RECORDED = "not recorded"
SAFETY = "READ-ONLY REVIEW OF PAST RECORDS. Education only, not financial advice; no orders are placed."

# trader-paper's exit reasons, grouped into the four the journal reports
EXIT_GROUPS = {
    "stop": "stop",
    "stop_gap": "stop",
    "stop_and_target_same_bar_stop_first": "stop",
    "target": "target",
    "target_gap_conservative_fill": "target",
    "flat_by": "flat_by",
    "manual": "manual",
}
EXIT_WORDS = {"stop": "the stop", "target": "the target", "flat_by": "the flat-by time",
              "manual": "a manual close", NOT_RECORDED: "an unrecorded exit"}


class JournalError(ValueError):
    pass


# ---------------------------------------------------------------- small helpers

def _num(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _local_parts(stamp):
    """'2026-10-19T10:15:00-04:00' or a naive local ISO -> (date text, hour) or (None, None).

    Both tools store market-local clock times (the broker adds the UTC offset), so the
    wall-clock part is read as it is written."""
    try:
        parsed = datetime.datetime.fromisoformat(str(stamp).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None, None
    return parsed.date().isoformat(), parsed.hour


def _sort_key(stamp):
    return str(stamp or "")[:19]


def _parse_day(text, name):
    try:
        return datetime.date.fromisoformat(str(text))
    except (TypeError, ValueError):
        raise JournalError("%s wants a date like 2026-10-19" % name)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise JournalError("%s is not valid JSON: %s" % (path, exc))
    except OSError as exc:
        raise JournalError("cannot read %s: %s" % (path, exc))


def _r(pnl, risk):
    if pnl is None or not risk:
        return None
    return round(pnl / risk, 4)


def _finish(trade):
    """Add initial risk and R where entry, stop and quantity are all on the record."""
    stop, entry, qty = trade.get("stop"), trade.get("entry_price"), trade.get("quantity")
    risk, why = None, None
    if stop is None:
        why = "no stop on the record"
    elif entry is None or qty is None:
        why = "no entry price or quantity on the record"
    elif stop >= entry:
        why = "the recorded stop is not below the entry"
    else:
        risk = round((entry - stop) * qty, 2)
    trade["initial_risk"] = risk
    trade["r_unavailable_reason"] = why
    trade["r_gross"] = _r(trade["gross_pnl"], risk)
    trade["r_net"] = _r(trade["net_pnl"], risk)
    trade["close_date"], _ = _local_parts(trade["closed_at"])
    _, trade["entry_hour"] = _local_parts(trade["opened_at"])
    try:
        trade["entry_minute"] = datetime.datetime.fromisoformat(
            str(trade["opened_at"]).strip().replace("Z", "+00:00")).minute
    except (TypeError, ValueError):
        trade["entry_minute"] = None
    return trade


# ---------------------------------------------------------------- source: trader-paper

def paper_trades(path, profile):
    """Closed trades from trader-paper's state file -> (trades, notes)."""
    if not os.path.exists(path):
        return [], ["no paper ledger at %s" % path]
    state = _read_json(path)
    if (not isinstance(state, dict) or state.get("schema_version") != PAPER_SCHEMA_VERSION
            or not isinstance(state.get("closed_trades"), list)):
        return [], ["%s has an unsupported paper-ledger schema; skipped" % path]
    if state.get("market") != profile["market"] or state.get("currency") != profile["currency"]:
        return [], ["%s is a %s/%s ledger but the config is %s/%s; skipped" % (
            path, state.get("market"), state.get("currency"), profile["market"], profile["currency"])]
    trades, notes, bad = [], [], 0
    for raw in state["closed_trades"]:
        if not isinstance(raw, dict) or raw.get("status") != "closed":
            bad += 1
            continue
        gross, costs, net = _num(raw.get("gross_pnl")), _num(raw.get("total_costs")), _num(raw.get("net_pnl"))
        qty, entry = _num(raw.get("quantity")), _num(raw.get("entry_price"))
        if gross is None or net is None or _local_parts(raw.get("closed_at"))[0] is None:
            bad += 1
            continue
        reason = raw.get("exit_reason") or NOT_RECORDED
        setup = trade_setup.label(*trade_setup.read(raw))
        trades.append(_finish({
            "source": "paper",
            "trade_id": "P%s" % raw.get("trade_id"),
            "symbol": str(raw.get("symbol") or "?").upper(),
            "quantity": qty,
            "entry_price": entry,
            "exit_price": _num(raw.get("exit_price")),
            "stop": _num(raw.get("stop")),
            "target": _num(raw.get("target")),
            "opened_at": raw.get("opened_at"),
            "closed_at": raw.get("closed_at"),
            "exit_reason_raw": reason,
            "exit_reason": EXIT_GROUPS.get(reason, reason),
            "setup": setup,
            "data_provider": trade_setup.provider(raw) or NOT_RECORDED,
            "gross_pnl": round(gross, 2),
            "costs": round(costs, 2) if costs is not None else None,
            "net_pnl": round(net, 2),
            "planned_max_loss": None,
        }))
    if bad:
        notes.append("%d malformed closed trade%s in %s skipped" % (bad, "" if bad == 1 else "s", path))
    return trades, notes


# ---------------------------------------------------------------- source: trader-broker

def broker_trades(path):
    """Round trips rebuilt from trader-broker's "filled" records -> (trades, notes).

    Buys and sells of one symbol are matched first in, first out. The stop and the
    logged max loss come from the latest "placed" (else "approved") buy record for the
    symbol on the same day before the buy fill. The log records no commissions or fees,
    no exit reason and no setup, so those stay unavailable."""
    if not os.path.exists(path):
        return [], ["no broker log at %s" % path]
    state = _read_json(path)
    records = state.get("orders") if isinstance(state, dict) else None
    if not isinstance(records, list):
        return [], ["%s has no \"orders\" list; skipped" % path]
    lots, trades, notes = {}, [], []
    unmatched, bad = 0, 0
    for index, rec in enumerate(records):
        if not isinstance(rec, dict) or rec.get("status") != "filled":
            continue
        symbol = str(rec.get("symbol") or "").upper()
        side = str(rec.get("side") or "").lower()
        qty, price = _num(rec.get("qty")), _num(rec.get("price"))
        if not symbol or side not in ("buy", "sell") or not qty or not price or qty <= 0 or price <= 0:
            bad += 1
            continue
        if side == "buy":
            day = str(rec.get("date") or str(rec.get("at", ""))[:10])
            plan = _entry_decision(records, index, symbol, day)
            lots.setdefault(symbol, []).append({
                "lot": index, "qty": qty, "price": price, "at": rec.get("at"),
                "setup": _entry_setup(records, index, symbol, day),
                "data_provider": _entry_setup(records, index, symbol, day, trade_setup.provider),
                "stop": _num(plan.get("stop")) if plan else None,
                "max_loss": _num(plan.get("max_loss")) if plan else None})
            continue
        left = qty
        queue = lots.get(symbol, [])
        while left > 1e-9 and queue:
            lot = queue[0]
            take = min(left, lot["qty"])
            gross = round((price - lot["price"]) * take, 2)
            share = take / lot["qty"] if lot["qty"] else 0
            planned = round(lot["max_loss"] * share, 2) if lot["max_loss"] is not None else None
            trades.append(_finish({
                "lot": lot["lot"],
                "source": "broker",
                "trade_id": "B%d" % (len(trades) + 1),
                "symbol": symbol,
                "quantity": take,
                "entry_price": lot["price"],
                "exit_price": price,
                "stop": lot["stop"],
                "target": None,
                "opened_at": lot["at"],
                "closed_at": rec.get("at") or rec.get("date"),
                "exit_reason_raw": None,
                "exit_reason": NOT_RECORDED,
                "setup": lot["setup"],
                "data_provider": lot["data_provider"] or NOT_RECORDED,
                "gross_pnl": gross,
                "costs": None,
                "net_pnl": None,
                "planned_max_loss": planned,
            }))
            # the period filter uses the day the sell was recorded under
            if rec.get("date"):
                trades[-1]["close_date"] = str(rec["date"])
            lot["qty"] = round(lot["qty"] - take, 6)
            if lot["max_loss"] is not None:
                lot["max_loss"] = round(lot["max_loss"] - (planned or 0), 2)
            left = round(left - take, 6)
            if lot["qty"] <= 1e-9:
                queue.pop(0)
        if left > 1e-9:
            unmatched += 1
    open_lots = sum(1 for queue in lots.values() for _ in queue)
    trades = _merge_legs(trades)
    if trades:
        notes.append("broker log records no commissions or fees or exit reasons; "
                     "broker trades show gross P&L only (setups are recorded on approvals from this version on)")
    if unmatched:
        notes.append("%d sell fill%s in %s had no earlier logged buy to match and %s left out"
                     % (unmatched, "" if unmatched == 1 else "s", path, "was" if unmatched == 1 else "were"))
    if open_lots:
        notes.append("%d buy fill%s in %s still open (no matching sell logged); not counted"
                     % (open_lots, "" if open_lots == 1 else "s", path))
    if bad:
        notes.append("%d malformed fill record%s in %s skipped" % (bad, "" if bad == 1 else "s", path))
    return trades, notes


def _merge_legs(legs):
    """One entry closed by several sells is ONE trade: quantity and P&L summed, the exit price
    quantity-weighted, the close time the last leg's. The legs stay listed under "legs"."""
    by_lot, order = {}, []
    for leg in legs:
        lot = leg.pop("lot")
        if lot not in by_lot:
            by_lot[lot] = []
            order.append(lot)
        by_lot[lot].append(leg)
    trades = []
    for lot in order:
        items = by_lot[lot]
        first, last = items[0], items[-1]
        if len(items) == 1:
            trade = first
        else:
            qty = round(sum(t["quantity"] for t in items), 6)
            planned = [t["planned_max_loss"] for t in items]
            trade = dict(first)
            trade.update({
                "quantity": qty,
                "exit_price": round(sum(t["exit_price"] * t["quantity"] for t in items) / qty, 4),
                "closed_at": last["closed_at"],
                "gross_pnl": round(sum(t["gross_pnl"] for t in items), 2),
                "planned_max_loss": round(sum(planned), 2) if None not in planned else None,
            })
            trade = _finish(trade)
            if last.get("close_date"):
                trade["close_date"] = last["close_date"]
        trade["legs"] = [{"quantity": t["quantity"], "exit_price": t["exit_price"], "closed_at": t["closed_at"],
                          "gross_pnl": t["gross_pnl"]} for t in items]
        trade["trade_id"] = "B%d" % (len(trades) + 1)
        trades.append(trade)
    return trades


def _entry_decision(records, fill_index, symbol, day):
    """The latest placed (else approved) buy decision for this symbol and day before the fill."""
    found = {}
    for rec in records[:fill_index]:
        if not isinstance(rec, dict):
            continue
        if (str(rec.get("symbol") or "").upper() == symbol and str(rec.get("side") or "").lower() == "buy"
                and str(rec.get("date") or str(rec.get("at", ""))[:10]) == day
                and rec.get("status") in ("placed", "approved")):
            found[rec["status"]] = rec
    return found.get("placed") or found.get("approved")


def _entry_setup(records, fill_index, symbol, day, value=None):
    """The setup label (or value(rec)) from the latest placed or approved buy record that carries one."""
    value = value or (lambda rec: trade_setup.label(*trade_setup.read(rec)))
    found = None
    for rec in records[:fill_index]:
        if (isinstance(rec, dict) and str(rec.get("symbol") or "").upper() == symbol
                and str(rec.get("side") or "").lower() == "buy"
                and str(rec.get("date") or str(rec.get("at", ""))[:10]) == day
                and rec.get("status") in ("placed", "approved")):
            name = value(rec)
            if name:
                found = name
    return found


# ---------------------------------------------------------------- period

def resolve_period(days=None, date_from=None, date_to=None, today=None):
    if days is not None and (date_from or date_to):
        raise JournalError("use --days or --from/--to, not both")
    if today is None:
        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        today = market_config.to_local(utc).date()
    elif not isinstance(today, datetime.date):
        today = _parse_day(today, "--today")
    if date_from or date_to:
        end = _parse_day(date_to, "--to") if date_to else today
        start = _parse_day(date_from, "--from") if date_from else end - datetime.timedelta(days=6)
    else:
        n = 7 if days is None else days
        if n < 1:
            raise JournalError("--days wants a whole number of at least 1")
        end, start = today, today - datetime.timedelta(days=n - 1)
    if start > end:
        raise JournalError("--from %s is after --to %s" % (start, end))
    return start, end


def in_period(trades, start, end):
    lo, hi = start.isoformat(), end.isoformat()
    return [t for t in trades if t.get("close_date") and lo <= t["close_date"] <= hi]


# ---------------------------------------------------------------- metrics

def _ratio(part, whole):
    return round(part / whole, 4) if whole else None


def _avg(values):
    return round(sum(values) / len(values), 4) if values else None


def _group(trades, key):
    groups = {}
    for t in trades:
        groups.setdefault(key(t), []).append(t)
    rows = []
    for name, items in groups.items():
        pnls = [t["pnl"] for t in items]
        rs = [t["r_basis"] for t in items if t["r_basis"] is not None]
        rows.append({"name": name, "trades": len(items), "wins": sum(1 for p in pnls if p > 0),
                     "losses": sum(1 for p in pnls if p < 0),
                     "win_rate": _ratio(sum(1 for p in pnls if p > 0), len(items)),
                     "pnl": round(sum(pnls), 2), "avg_r": _avg(rs), "r_trades": len(rs),
                     "max_drawdown_r": _drawdown(rs, 4) if len(rs) == len(items) else None,
                     "confidence": confidence_label(len(items))})
    rows.sort(key=lambda row: (-row["trades"], str(row["name"])))
    return rows


def _hour_bucket(trade):
    hour = trade.get("entry_hour")
    return NOT_RECORDED if hour is None else "%02d:00-%02d:59" % (hour, hour)


def compute(trades):
    """Every metric for one list of normalized trades (already filtered to the period)."""
    trades = sorted(trades, key=lambda t: (_sort_key(t["closed_at"]), str(t["trade_id"])))
    n = len(trades)
    costs_known = [t for t in trades if t["costs"] is not None]
    basis = "net" if n and len(costs_known) == n else "gross"
    for t in trades:
        t["pnl"] = t["net_pnl"] if basis == "net" else t["gross_pnl"]
        t["r_basis"] = t["r_net"] if basis == "net" else t["r_gross"]
    out = {"trades": n, "pnl_basis": basis, "costs_recorded_trades": len(costs_known)}
    if not n:
        return out
    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_loss = -sum(t["gross_pnl"] for t in trades if t["gross_pnl"] < 0)
    costs = round(sum(t["costs"] for t in costs_known), 2)
    net_known = [t for t in trades if t["net_pnl"] is not None]
    net_loss = -sum(t["net_pnl"] for t in net_known if t["net_pnl"] < 0)
    with_r = [t for t in trades if t["initial_risk"]]
    risk_and_costs = [t for t in with_r if t["costs"] is not None]
    out.update({
        "wins": len(wins), "losses": len(losses), "breakeven": n - len(wins) - len(losses),
        "win_rate": _ratio(len(wins), n),
        "gross_pnl": round(sum(t["gross_pnl"] for t in trades), 2),
        "costs": costs if costs_known else None,
        "net_pnl": round(sum(t["net_pnl"] for t in trades), 2) if basis == "net" else None,
        "gross_losses": round(gross_loss, 2),
        "net_losses": round(net_loss, 2) if net_known else None,
        "costs_pct_of_gross_losses": _ratio(costs, gross_loss) if costs_known else None,
        "costs_pct_of_net_losses": _ratio(costs, net_loss) if costs_known else None,
        "costs_pct_of_risk": _ratio(sum(t["costs"] for t in risk_and_costs),
                                    sum(t["initial_risk"] for t in risk_and_costs)) if risk_and_costs else None,
        "r_trades": len(with_r), "r_unavailable_trades": n - len(with_r),
        "avg_r_before_costs": _avg([t["r_gross"] for t in with_r]),
        "avg_r_after_costs": _avg([t["r_net"] for t in with_r if t["r_net"] is not None]),
        "avg_r_after_costs_trades": sum(1 for t in with_r if t["r_net"] is not None),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
        "expectancy": round(sum(pnls) / n, 2),
        "expectancy_r": _avg([t["r_basis"] for t in with_r]) if len(with_r) == n else None,
    })
    best = max(trades, key=lambda t: t["pnl"])
    worst = min(trades, key=lambda t: t["pnl"])
    out["largest_win"] = ({"trade_id": best["trade_id"], "symbol": best["symbol"], "pnl": best["pnl"]}
                          if best["pnl"] > 0 else None)
    out["largest_loss"] = ({"trade_id": worst["trade_id"], "symbol": worst["symbol"], "pnl": worst["pnl"]}
                           if worst["pnl"] < 0 else None)
    out["max_drawdown"] = _drawdown(pnls)
    out["max_drawdown_r"] = _drawdown([t["r_basis"] for t in trades], 4) if len(with_r) == n else None
    streak = best_streak = 0
    for p in pnls:
        streak = streak + 1 if p < 0 else 0
        best_streak = max(best_streak, streak)
    out["longest_losing_streak"] = best_streak
    out["streaks"] = streaks(pnls)
    out["confidence"] = confidence_label(n)
    out["by_setup"] = _group(trades, lambda t: t["setup"] or NOT_RECORDED)
    out["setup_comparison"] = compare_setups(trades)
    out["by_symbol"] = _group(trades, lambda t: t["symbol"])
    out["by_exit_reason"] = _group(trades, lambda t: t["exit_reason"])
    out["by_entry_hour"] = sorted(_group(trades, _hour_bucket), key=lambda row: row["name"])
    out["by_time_of_day"] = sorted(_group(trades, _time_of_day), key=lambda row: TIME_OF_DAY_ORDER.get(row["name"], 9))
    out["by_data_provider"] = _group(trades, lambda t: t.get("data_provider") or NOT_RECORDED)
    return out


# Indian session thirds by entry time (market-local); a US session gets the same three labels.
TIME_OF_DAY_ORDER = {"open (first hour)": 0, "midday": 1, "last 90 minutes": 2, NOT_RECORDED: 3}


def _time_of_day(trade):
    hour, minute = trade.get("entry_hour"), trade.get("entry_minute")
    if hour is None:
        return NOT_RECORDED
    minutes = hour * 60 + (minute or 0)
    profile = market_config.current()
    try:
        oh, om = (int(x) for x in str(profile["open_time"]).split(":"))
        ch, cm = (int(x) for x in str(profile["close_time"]).split(":"))
    except (KeyError, ValueError):
        return NOT_RECORDED
    opening, closing = oh * 60 + om, ch * 60 + cm
    if minutes < opening + 60:
        return "open (first hour)"
    if minutes >= closing - 90:
        return "last 90 minutes"
    return "midday"


def streaks(pnls):
    """Longest winning and losing runs, and the run the period ends on (breakeven ends a run)."""
    longest_win = longest_loss = run = 0
    kind = None
    for p in pnls:
        now = "win" if p > 0 else "loss" if p < 0 else None
        run = run + 1 if now is not None and now == kind else (1 if now else 0)
        kind = now
        if kind == "win":
            longest_win = max(longest_win, run)
        elif kind == "loss":
            longest_loss = max(longest_loss, run)
    return {"longest_win": longest_win, "longest_loss": longest_loss,
            "current": {"kind": kind, "length": run} if kind else {"kind": None, "length": 0}}


def confidence_label(n):
    """How much a trade count can say: under 30 noise, 30 to 99 weak, 100+ usable."""
    if n < NOISE_TRADES:
        return NOISE_NOTE
    if n < USABLE_TRADES:
        return "weak (30 to 99 trades)"
    return "usable (100+ trades; still check against random entry)"


NOISE_TRADES = 30
USABLE_TRADES = 100
NOISE_NOTE = "under 30 trades = noise"


def compare_setups(trades):
    """One row per setup label: trades, win rate, average win and loss in R, expectancy in R.

    R is after costs only when every trade of that setup has costs on the record (paper trades);
    otherwise it is gross and labelled so. A setup with no stop on any trade has no R figures."""
    groups = {}
    for t in trades:
        groups.setdefault(t["setup"] or NOT_RECORDED, []).append(t)
    rows = []
    for name, items in groups.items():
        net_ok = all(t["r_net"] is not None for t in items)
        rs = [t["r_net"] if net_ok else t["r_gross"] for t in items]
        rs = [r for r in rs if r is not None]
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r < 0]
        n = len(items)
        rows.append({
            "setup": name, "trades": n, "r_trades": len(rs),
            "r_basis": "net of costs" if net_ok and rs else ("gross (costs not recorded)" if rs else None),
            "win_rate": _ratio(sum(1 for t in items if t["pnl"] > 0), n),
            "avg_win_r": _avg(wins), "avg_loss_r": _avg(losses),
            "expectancy_r": _avg(rs) if len(rs) == n else None,
            "confidence": confidence_label(n),
        })
    rows.sort(key=lambda row: (-row["trades"], str(row["setup"])))
    return rows


def _drawdown(series, digits=2):
    """Largest fall of the cumulative curve from a running peak (the curve starts at 0)."""
    equity = peak = worst = 0.0
    for value in series:
        equity += value
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return round(worst, digits)


# ---------------------------------------------------------------- findings (descriptive only)

def _pct(x):
    return "%.0f%%" % (x * 100)


def findings(m, start, end, money):
    n = m["trades"]
    lines = []
    if not n:
        return ["No closed trades between %s and %s in the selected records." % (start, end)]
    word = "net" if m["pnl_basis"] == "net" else "gross"
    lines.append("%d closed trade%s from %s to %s: %d win%s, %d loss%s%s (win rate %s, on %s P&L)."
                 % (n, "" if n == 1 else "s", start, end, m["wins"], "" if m["wins"] == 1 else "s",
                    m["losses"], "" if m["losses"] == 1 else "es",
                    (", %d breakeven" % m["breakeven"]) if m["breakeven"] else "", _pct(m["win_rate"]), word))
    if m["pnl_basis"] == "net":
        lines.append("Net P&L was %s: gross %s less %s of costs." % (money(m["net_pnl"]), money(m["gross_pnl"]),
                                                                    money(m["costs"])))
    else:
        missing = n - m["costs_recorded_trades"]
        lines.append("Gross P&L was %s. Costs are not recorded for %d of %d trades, so totals are before costs."
                     % (money(m["gross_pnl"]), missing, n))
    if m.get("costs_pct_of_net_losses") is not None and m["costs"]:
        lines.append("Costs were %s of net losses." % _pct(m["costs_pct_of_net_losses"]))
    elif m.get("costs_pct_of_gross_losses") is not None and m["costs"]:
        lines.append("Costs were %s of gross losses." % _pct(m["costs_pct_of_gross_losses"]))
    if m.get("costs_pct_of_risk") is not None and m["costs"]:
        lines.append("Costs were %s of the initial risk taken on trades with a recorded stop."
                     % _pct(m["costs_pct_of_risk"]))
    exits = sorted(m["by_exit_reason"], key=lambda row: -row["trades"])
    if exits:
        parts = ["%s on %d of %d trades" % (EXIT_WORDS.get(row["name"], row["name"]), row["trades"], n)
                 for row in exits]
        lines.append("Exits: " + "; ".join(parts) + ".")
    if m["r_trades"]:
        text = "Average R was %+.2f before costs" % m["avg_r_before_costs"]
        if m["avg_r_after_costs"] is not None:
            text += " and %+.2f after costs" % m["avg_r_after_costs"]
        lines.append(text + " on the %d trade%s with a recorded stop." % (m["r_trades"],
                                                                         "" if m["r_trades"] == 1 else "s"))
    if m["r_unavailable_trades"]:
        lines.append("R is unavailable for %d of %d trades: no usable stop on the record."
                     % (m["r_unavailable_trades"], n))
    if m["largest_win"] or m["largest_loss"]:
        bits = []
        if m["largest_win"]:
            bits.append("largest win %s (%s)" % (money(m["largest_win"]["pnl"]), m["largest_win"]["symbol"]))
        if m["largest_loss"]:
            bits.append("largest loss %s (%s)" % (money(m["largest_loss"]["pnl"]), m["largest_loss"]["symbol"]))
        text = " and ".join(bits)
        lines.append(text[0].upper() + text[1:] + ".")
    dd = "The %s equity curve fell at most %s from a peak" % (word, money(m["max_drawdown"]))
    if m["max_drawdown_r"] is not None:
        dd += " (%.2fR)" % m["max_drawdown_r"]
    lines.append(dd + "; the longest losing streak was %d trade%s."
                 % (m["longest_losing_streak"], "" if m["longest_losing_streak"] == 1 else "s"))
    if len(m["by_symbol"]) > 1:
        top = max(m["by_symbol"], key=lambda row: row["pnl"])
        low = min(m["by_symbol"], key=lambda row: row["pnl"])
        lines.append("By symbol, %s had the highest %s P&L (%s over %d trade%s) and %s the lowest (%s over %d)."
                     % (top["name"], word, money(top["pnl"]), top["trades"], "" if top["trades"] == 1 else "s",
                        low["name"], money(low["pnl"]), low["trades"]))
    if all(row["name"] == NOT_RECORDED for row in m["by_setup"]):
        lines.append("No setup is recorded on these trades, so there is no setup breakdown.")
    if n < SMALL_SAMPLE:
        lines.append("Small sample: %d trade%s is too few to tell skill from chance. These figures describe "
                     "what happened; they say nothing about what happens next." % (n, "" if n == 1 else "s"))
    return lines


# ---------------------------------------------------------------- report

def build(profile, source="all", start=None, end=None, paper_path=PAPER_STATE, broker_path=BROKER_STATE):
    if source not in ("paper", "broker", "all"):
        raise JournalError("--source must be paper, broker or all")
    trades, notes = [], []
    if source in ("paper", "all"):
        found, more = paper_trades(paper_path, profile)
        trades += found
        notes += more
    if source in ("broker", "all"):
        found, more = broker_trades(broker_path)
        trades += found
        notes += more
    chosen = in_period(trades, start, end)
    metrics = compute(chosen)
    money = lambda v: market_config.format_money(v, profile)  # noqa: E731
    rows = sorted(chosen, key=lambda t: (_sort_key(t["closed_at"]), str(t["trade_id"])))
    return {"market": profile["market"], "exchange": profile["exchange_name"], "currency": profile["currency"],
            "source": source, "period": {"from": start.isoformat(), "to": end.isoformat()},
            "notes": notes, "metrics": metrics, "trades": rows,
            "findings": findings(metrics, start.isoformat(), end.isoformat(), money), "safety": SAFETY}


def _r_text(value):
    return "n/a" if value is None else "%+.2fR" % value


def _pct_text(value):
    return "n/a" if value is None else _pct(value)


def render(report, profile):
    money = lambda v: "n/a" if v is None else market_config.format_money(v, profile)  # noqa: E731
    m = report["metrics"]
    lines = ["Trade journal, %s %s, %s to %s (source: %s)" % (
        report["market"], report["exchange"], report["period"]["from"], report["period"]["to"], report["source"])]
    for note in report["notes"]:
        lines.append("  note: " + note)
    if not m["trades"]:
        lines.append("")
        lines.extend(report["findings"])
        lines.append("")
        lines.append(report["safety"])
        return "\n".join(lines)
    lines += [
        "",
        "Trades %d   wins %d   losses %d   breakeven %d   win rate %s" % (
            m["trades"], m["wins"], m["losses"], m["breakeven"], _pct_text(m["win_rate"])),
        "Gross P&L %s   costs %s   net P&L %s" % (money(m["gross_pnl"]), money(m["costs"]), money(m["net_pnl"])),
        "Costs as share of gross losses %s, of net losses %s, of initial risk %s" % (
            _pct_text(m["costs_pct_of_gross_losses"]), _pct_text(m["costs_pct_of_net_losses"]),
            _pct_text(m["costs_pct_of_risk"])),
        "Average R %s before costs, %s after costs (R known on %d of %d trades)" % (
            _r_text(m["avg_r_before_costs"]), _r_text(m["avg_r_after_costs"]), m["r_trades"], m["trades"]),
        "Expectancy %s per trade (%s P&L)%s; average win %s, average loss %s" % (
            money(m["expectancy"]), m["pnl_basis"],
            (", %s" % _r_text(m["expectancy_r"])) if m["expectancy_r"] is not None else "",
            money(m["avg_win"]), money(m["avg_loss"])),
        "Largest win %s, largest loss %s" % (
            money(m["largest_win"]["pnl"]) if m["largest_win"] else "none",
            money(m["largest_loss"]["pnl"]) if m["largest_loss"] else "none"),
        "Max drawdown %s (%s)   longest losing streak %d" % (
            money(m["max_drawdown"]),
            ("%.2fR" % m["max_drawdown_r"]) if m["max_drawdown_r"] is not None else "R n/a",
            m["longest_losing_streak"]),
        "Streaks: longest %d win%s, longest %d loss%s; ends on %s" % (
            m["streaks"]["longest_win"], "" if m["streaks"]["longest_win"] == 1 else "s",
            m["streaks"]["longest_loss"], "" if m["streaks"]["longest_loss"] == 1 else "es",
            ("%d %s%s in a row" % (m["streaks"]["current"]["length"], m["streaks"]["current"]["kind"],
                                   "" if m["streaks"]["current"]["length"] == 1 else
                                   ("s" if m["streaks"]["current"]["kind"] == "win" else "es"))
             if m["streaks"]["current"]["kind"] else "a breakeven trade")),
        "Confidence: %s (%d trade%s)" % (m["confidence"], m["trades"], "" if m["trades"] == 1 else "s"),
    ]
    for title, key in (("By setup", "by_setup"), ("By symbol", "by_symbol"),
                       ("By exit reason", "by_exit_reason"), ("By entry hour", "by_entry_hour"),
                       ("By time of day", "by_time_of_day"), ("By data provider", "by_data_provider")):
        lines.append("")
        lines.append(title + ":")
        for row in m[key]:
            lines.append("  %-16s %3d trade%s  %d W / %d L  win rate %-4s  P&L %s  avg R %s  max DD %s  [%s]" % (
                row["name"], row["trades"], " " if row["trades"] == 1 else "s", row["wins"], row["losses"],
                _pct_text(row["win_rate"]),
                money(row["pnl"]), _r_text(row["avg_r"]),
                ("%.2fR" % row["max_drawdown_r"]) if row.get("max_drawdown_r") is not None else "R n/a",
                row["confidence"].split(" (")[0].split(";")[0]))
    if m.get("setup_comparison"):
        lines.append("")
        lines.append("Setups compared (%s):" % NOISE_NOTE)
        for row in m["setup_comparison"]:
            lines.append("  %-34s %3d trade%s  win rate %-4s  avg win %s  avg loss %s  expectancy %s  [%s; %s]" % (
                row["setup"], row["trades"], " " if row["trades"] == 1 else "s", _pct_text(row["win_rate"]),
                _r_text(row["avg_win_r"]), _r_text(row["avg_loss_r"]), _r_text(row["expectancy_r"]),
                row["r_basis"] or "no stop recorded, R n/a", row["confidence"]))
    lines.append("")
    lines.append("Trades:")
    for t in report["trades"]:
        lines.append("  %s %s %s x %s -> %s (%s to %s, %s); gross %s, costs %s, net %s, R %s" % (
            t["trade_id"], t["symbol"], ("%g" % t["quantity"]) if t["quantity"] is not None else "?",
            money(t["entry_price"]), money(t["exit_price"]), str(t["opened_at"])[:16].replace("T", " "),
            str(t["closed_at"])[:16].replace("T", " "), t["exit_reason_raw"] or NOT_RECORDED,
            money(t["gross_pnl"]), money(t["costs"]), money(t["net_pnl"]),
            _r_text(t["r_net"] if t["r_net"] is not None else t["r_gross"])) +
            ("" if t.get("data_provider") in (None, NOT_RECORDED) else "; data %s" % t["data_provider"]))
        if len(t.get("legs") or []) > 1:
            for leg in t["legs"]:
                lines.append("      leg: %g -> %s at %s, gross %s" % (
                    leg["quantity"], money(leg["exit_price"]), str(leg["closed_at"])[:16].replace("T", " "),
                    money(leg["gross_pnl"])))
    lines.append("")
    lines.append("Findings:")
    for finding in report["findings"]:
        lines.append("  - " + finding)
    lines.append("")
    lines.append(report["safety"])
    return "\n".join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        description="Read-only review of completed trades from trader-paper and trader-broker records. "
                    "No network, no writes, no orders.")
    parser.add_argument("--days", type=int, help="the last N market-local days, today included (default 7)")
    parser.add_argument("--from", dest="date_from", help="first close date, YYYY-MM-DD (market-local)")
    parser.add_argument("--to", dest="date_to", help="last close date, YYYY-MM-DD (default today)")
    parser.add_argument("--source", choices=("paper", "broker", "all"), default="all")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--config", default="trader/config.json")
    parser.add_argument("--paper-state", default=PAPER_STATE)
    parser.add_argument("--broker-state", default=BROKER_STATE)
    parser.add_argument("--today", help="pin today's market-local date, YYYY-MM-DD (for reproducible reviews)")
    parser.add_argument("--now", help='the same as --today, in the other tools\' style: "YYYY-MM-DD HH:MM" '
                                      "(only the date is used)")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        profile = market_config.load_config(args.config)
        if args.now and args.today and args.now[:10] != args.today:
            raise JournalError("--now %s and --today %s disagree: give one" % (args.now, args.today))
        start, end = resolve_period(args.days, args.date_from, args.date_to,
                                    args.today or (args.now.strip()[:10] if args.now else None))
        report = build(profile, args.source, start, end, args.paper_state, args.broker_state)
    except (JournalError, market_config.MarketConfigError) as exc:
        print("journal.py: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render(report, profile))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
