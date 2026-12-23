#!/usr/bin/env python3
"""Local-only paper trading ledger. It never imports or contacts a broker."""

import argparse
import csv
import datetime
import json
import math
import os
import re
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import market_config  # noqa: E402
import market_costs
import trade_setup


SCHEMA_VERSION = 1
STATE_RELATIVE_PATH = os.path.join("trader", "paper", "state.json")
RESET_CONFIRMATION = "RESET-PAPER-ACCOUNT"
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,14}$")


class PaperError(ValueError):
    pass


def _number(value, name, positive=True):
    if isinstance(value, bool):
        constraint = "positive " if positive is True else "non-negative " if positive is False else ""
        raise PaperError("%s must be a finite %snumber" % (name, constraint))
    try:
        number = float(value)
    except (TypeError, ValueError):
        constraint = "positive " if positive is True else "non-negative " if positive is False else ""
        raise PaperError("%s must be a finite %snumber" % (name, constraint))
    if (not math.isfinite(number) or
            (positive is True and number <= 0) or (positive is False and number < 0)):
        constraint = "positive " if positive is True else "non-negative " if positive is False else ""
        raise PaperError("%s must be a finite %snumber" % (name, constraint))
    return number


def _quantity(value):
    if isinstance(value, bool):
        raise PaperError("quantity must be a positive whole number")
    try:
        quantity = int(value)
    except (TypeError, ValueError):
        raise PaperError("quantity must be a positive whole number")
    if str(value).strip() not in (str(quantity), "+%d" % quantity) or quantity < 1:
        raise PaperError("quantity must be a positive whole number")
    return quantity


def _local_timestamp(value=None):
    if value:
        try:
            parsed = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            raise PaperError("--now must be an ISO timestamp in the configured market timezone")
        if parsed.tzinfo is not None:
            utc = (parsed - parsed.utcoffset()).replace(tzinfo=None)
            parsed = market_config.to_local(utc)
    else:
        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        parsed = market_config.to_local(utc)
    return parsed.replace(microsecond=0).isoformat()


def _timestamp(value, name):
    try:
        parsed = datetime.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise PaperError("%s must be an ISO market-local timestamp" % name)
    if parsed.tzinfo is not None:
        raise PaperError("%s must be stored as a market-local timestamp" % name)
    return parsed


def _safe_state_path(project_root=None):
    project = os.path.realpath(os.path.abspath(project_root or os.getcwd()))
    trader_dir = os.path.join(project, "trader")
    paper_dir = os.path.join(trader_dir, "paper")
    state_path = os.path.join(paper_dir, "state.json")
    expected_trader = os.path.normcase(os.path.join(project, "trader"))
    expected_paper = os.path.normcase(os.path.join(project, "trader", "paper"))
    for path in (trader_dir, paper_dir, state_path):
        if os.path.islink(path):
            raise PaperError("paper state path must not be a symbolic link: %s" % path)
    if (os.path.normcase(os.path.realpath(trader_dir)) != expected_trader or
            os.path.normcase(os.path.realpath(paper_dir)) != expected_paper):
        raise PaperError("paper state must stay inside the project at %s" % STATE_RELATIVE_PATH)
    return state_path


def _atomic_write(path, state):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".paper-state-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _new_state(profile, capital, created_at):
    amount = _number(capital, "capital")
    return {
        "schema_version": SCHEMA_VERSION,
        "market": profile["market"],
        "exchange": profile["exchange_name"],
        "currency": profile["currency"],
        "initial_capital": round(amount, 2),
        "cash": round(amount, 2),
        "positions": [],
        "closed_trades": [],
        "events": [],
        "next_trade_id": 1,
        "created_at": created_at,
        "updated_at": created_at,
    }


def _read_state(profile, project_root=None):
    path = _safe_state_path(project_root)
    if not os.path.exists(path):
        raise PaperError("no isolated paper account at %s; run `paper.py init --capital AMOUNT` first"
                         % STATE_RELATIVE_PATH)
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
    except json.JSONDecodeError as exc:
        raise PaperError("%s is not valid JSON: %s" % (STATE_RELATIVE_PATH, exc))
    except OSError as exc:
        raise PaperError("cannot read %s: %s" % (STATE_RELATIVE_PATH, exc))
    if (not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION or
            not isinstance(state.get("positions"), list) or not isinstance(state.get("closed_trades"), list) or
            not isinstance(state.get("events"), list)):
        raise PaperError("%s has an unsupported or invalid paper-account schema" % STATE_RELATIVE_PATH)
    if (state.get("market") != profile["market"] or state.get("exchange") != profile["exchange_name"] or
            state.get("currency") != profile["currency"]):
        raise PaperError("paper account is for %s/%s/%s but current config is %s/%s/%s; "
                         "use the explicit paper reset"
                         % (state.get("market"), state.get("exchange"), state.get("currency"),
                            profile["market"], profile["exchange_name"], profile["currency"]))
    _number(state.get("initial_capital"), "paper account initial_capital")
    _number(state.get("cash"), "paper account cash", positive=False)
    _timestamp(state.get("created_at"), "paper account creation time")
    _timestamp(state.get("updated_at"), "paper account update time")
    next_trade_id = state.get("next_trade_id")
    if isinstance(next_trade_id, bool) or not isinstance(next_trade_id, int) or next_trade_id < 1:
        raise PaperError("%s has an invalid next_trade_id" % STATE_RELATIVE_PATH)
    symbols = set()
    for index, position in enumerate(state["positions"]):
        if not isinstance(position, dict) or position.get("status") != "open":
            raise PaperError("%s has an invalid open position at index %d" % (STATE_RELATIVE_PATH, index))
        symbol = _symbol(position.get("symbol"), profile)
        if symbol in symbols:
            raise PaperError("%s contains duplicate open positions for %s" % (STATE_RELATIVE_PATH, symbol))
        symbols.add(symbol)
        _quantity(position.get("quantity"))
        entry = _number(position.get("entry_price"), "stored entry")
        stop = _number(position.get("stop"), "stored stop")
        target = _number(position.get("target"), "stored target")
        _number(position.get("mark_price"), "stored mark")
        _number(position.get("entry_cost"), "stored entry cost", positive=False)
        _timestamp(position.get("opened_at"), "stored entry time")
        raised = position.get("initial_stop") is not None
        if not (stop < target if raised else stop < entry < target):
            raise PaperError("%s contains invalid stop/target levels for %s" % (STATE_RELATIVE_PATH, symbol))
        if position.get("last_bar_at"):
            _timestamp(position["last_bar_at"], "stored last bar time")
    for index, trade in enumerate(state["closed_trades"]):
        if not isinstance(trade, dict) or trade.get("status") != "closed":
            raise PaperError("%s has an invalid closed trade at index %d" % (STATE_RELATIVE_PATH, index))
        _timestamp(trade.get("closed_at"), "stored exit time")
        _number(trade.get("gross_pnl"), "stored gross_pnl", positive=None)
        _number(trade.get("total_costs"), "stored total_costs", positive=False)
        _number(trade.get("net_pnl"), "stored net_pnl", positive=None)
    if any(not isinstance(event, dict) for event in state["events"]):
        raise PaperError("%s contains an invalid event record" % STATE_RELATIVE_PATH)
    return path, state


def _write(path, state, now):
    state["updated_at"] = now
    _atomic_write(path, state)


def _cost(profile, price, quantity, side, horizon=None):
    """One order's costs. A swing position (held overnight) is costed as delivery."""
    model = profile.get("cost_model") or {}
    if model.get("name") == "none":
        return {"total": 0.0, "notional": round(price * quantity, 2)}
    if horizon == "swing":
        model = market_costs.delivery_model(model)
    return market_costs.order_cost(price, quantity, side, model)


def _symbol(value, profile):
    symbol = str(value or "").strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise PaperError("symbol must be a valid bare ticker")
    suffix = profile.get("symbol_suffix", "")
    if suffix and symbol.endswith(suffix):
        raise PaperError("use the bare %s symbol; paper trading does not append Yahoo suffixes" %
                         profile["exchange_name"])
    return symbol


def initialize(capital, profile, now, project_root=None, reset=False, confirmation=None):
    path = _safe_state_path(project_root)
    if reset and confirmation != RESET_CONFIRMATION:
        raise PaperError("reset requires --confirm %s; this overwrites only the isolated paper account" %
                         RESET_CONFIRMATION)
    if not reset and os.path.exists(path):
        raise PaperError("paper account already exists; use `reset` with its explicit confirmation to replace it")
    state = _new_state(profile, capital, now)
    _write(path, state, now)
    return {"status": "reset" if reset else "initialized", "state_file": STATE_RELATIVE_PATH,
            "market": state["market"], "exchange": state["exchange"], "currency": state["currency"],
            "capital": state["initial_capital"]}


def open_trade(symbol, quantity, entry, stop, target, order_type, profile, now, project_root=None, setup=None,
               horizon=None, swing_plan=None):
    """setup: an optional trade_setup tag ({"setup", "setup_params", "setup_version"}) kept on the trade.
    horizon: "swing" for a position held overnight (delivery costs); also read from the tag's setup_params."""
    params = (setup or {}).get("setup_params") if isinstance((setup or {}).get("setup_params"), dict) else {}
    if horizon is None and params.get("horizon") == "swing":
        horizon = "swing"
    if horizon not in (None, "intraday", "swing"):
        raise PaperError("horizon must be intraday or swing")
    path, state = _read_state(profile, project_root)
    symbol = _symbol(symbol, profile)
    quantity = _quantity(quantity)
    entry = _number(entry, "entry")
    stop = _number(stop, "stop")
    target = _number(target, "target")
    if not stop < entry < target:
        raise PaperError("a paper long entry requires stop < entry < target")
    order_type = str(order_type or "").lower()
    if order_type not in ("market", "limit"):
        raise PaperError("order type must be market or limit")
    if any(position.get("symbol") == symbol for position in state["positions"]):
        raise PaperError("%s already has an open paper position" % symbol)
    timestamp = _timestamp(now, "entry time")
    if timestamp < _timestamp(state["created_at"], "paper account creation time"):
        raise PaperError("entry time cannot be earlier than the paper account creation time")
    entry_costs = _cost(profile, entry, quantity, "buy", horizon)
    notional = round(entry * quantity, 2)
    debit = round(notional + entry_costs["total"], 2)
    if debit > state["cash"]:
        raise PaperError("paper order needs %s including entry costs, but only %s cash is available" %
                         (market_config.format_money(debit), market_config.format_money(state["cash"])))
    trade_id = state["next_trade_id"]
    position = {
        "trade_id": trade_id,
        "symbol": symbol,
        "side": "buy",
        "quantity": quantity,
        "order_type": order_type,
        "entry_price": entry,
        "stop": stop,
        "target": target,
        "entry_notional": notional,
        "entry_costs": entry_costs,
        "entry_cost": entry_costs["total"],
        "mark_price": entry,
        "opened_at": now,
        "last_bar_at": None,
        "status": "open",
    }
    if horizon == "swing":
        position["horizon"] = "swing"
        for key in ("exit_by", "max_hold_sessions", "exit_rule"):
            if (swing_plan or {}).get(key) is not None:
                position[key] = swing_plan[key]
    name, params, version = trade_setup.read(setup or {})
    if name is not None:
        position.update({"setup": name, "setup_params": params,
                         "setup_version": version if version is not None else trade_setup.SETUP_VERSION})
    if trade_setup.provider(setup or {}):
        position["data_provider"] = trade_setup.provider(setup)
    state["cash"] = round(state["cash"] - debit, 2)
    state["positions"].append(position)
    state["next_trade_id"] += 1
    state["events"].append({
        "type": "simulated_entry_fill",
        "trade_id": trade_id,
        "symbol": symbol,
        "quantity": quantity,
        "order_type": order_type,
        "price": entry,
        "at": now,
    })
    _write(path, state, now)
    return {"status": "paper_filled", "market": state["market"], "exchange": state["exchange"],
            "symbol": symbol, "side": "buy", "quantity": quantity, "order_type": order_type, "entry": entry,
            "stop_loss": stop, "target": target, "entry_cost": entry_costs["total"],
            "cash_after": state["cash"], "trade_id": trade_id,
            "safety": "LOCAL SIMULATION ONLY - NOT SENT TO A BROKER"}


def _finish_position(state, position, exit_price, reason, now, profile):
    quantity = position["quantity"]
    exit_costs = _cost(profile, exit_price, quantity, "sell", position.get("horizon"))
    gross = round((exit_price - position["entry_price"]) * quantity, 2)
    total_costs = round(position["entry_cost"] + exit_costs["total"], 2)
    net = round(gross - total_costs, 2)
    proceeds = round(exit_price * quantity - exit_costs["total"], 2)
    state["cash"] = round(state["cash"] + proceeds, 2)
    closed = dict(position)
    closed.update({
        "status": "closed",
        "exit_price": exit_price,
        "mark_price": exit_price,
        "exit_costs": exit_costs,
        "exit_cost": exit_costs["total"],
        "total_costs": total_costs,
        "gross_pnl": gross,
        "net_pnl": net,
        "exit_reason": reason,
        "closed_at": now,
    })
    state["positions"].remove(position)
    state["closed_trades"].append(closed)
    state["events"].append({
        "type": "simulated_exit_fill",
        "trade_id": position["trade_id"],
        "symbol": position["symbol"],
        "quantity": quantity,
        "price": exit_price,
        "reason": reason,
        "at": now,
    })
    return closed


def _qty_text(qty):
    return "%d" % qty if float(qty).is_integer() else ("%f" % qty).rstrip("0").rstrip(".")


def _shares_text(qty):
    return "%s share%s" % (_qty_text(qty), "" if qty == 1 else "s")


def update_bar(symbol, open_price, high, low, close, profile, now, project_root=None):
    path, state = _read_state(profile, project_root)
    symbol = _symbol(symbol, profile)
    prices = {name: _number(value, name) for name, value in
              (("open", open_price), ("high", high), ("low", low), ("close", close))}
    if prices["high"] < max(prices["open"], prices["low"], prices["close"]) or \
            prices["low"] > min(prices["open"], prices["high"], prices["close"]):
        raise PaperError("bar OHLC is invalid: high must be the maximum and low the minimum")
    matching = [position for position in state["positions"] if position["symbol"] == symbol]
    if not matching:
        raise PaperError("no open paper position for %s" % symbol)
    timestamp = _timestamp(now, "bar time")
    results = []
    for position in matching:
        if timestamp <= _timestamp(position["opened_at"], "entry time"):
            raise PaperError("bar time must be after the paper entry")
        if position.get("last_bar_at") and timestamp <= _timestamp(position["last_bar_at"], "last bar time"):
            raise PaperError("bar time must be later than the last processed bar")
        stop_hit = prices["low"] <= position["stop"]
        target_hit = prices["high"] >= position["target"]
        exit_price = None
        reason = None
        if prices["open"] <= position["stop"]:
            exit_price, reason = prices["open"], "stop_gap"
        elif stop_hit and target_hit:
            exit_price, reason = position["stop"], "stop_and_target_same_bar_stop_first"
        elif stop_hit:
            exit_price, reason = position["stop"], "stop"
        elif prices["open"] >= position["target"]:
            exit_price, reason = position["target"], "target_gap_conservative_fill"
        elif target_hit:
            exit_price, reason = position["target"], "target"
        if exit_price is not None:
            position["last_bar_at"] = now
            closed = _finish_position(state, position, exit_price, reason, now, profile)
            results.append({"status": "closed", "trade_id": closed["trade_id"], "symbol": symbol,
                            "exit": exit_price, "reason": reason, "gross_pnl": closed["gross_pnl"],
                            "costs": closed["total_costs"], "net_pnl": closed["net_pnl"]})
        else:
            position["mark_price"] = prices["close"]
            position["last_bar_at"] = now
            mark_cost = _cost(profile, prices["close"], position["quantity"], "sell", position.get("horizon"))
            gross = round((prices["close"] - position["entry_price"]) * position["quantity"], 2)
            net = round(gross - position["entry_cost"] - mark_cost["total"], 2)
            results.append({"status": "open", "trade_id": position["trade_id"], "symbol": symbol,
                            "mark": prices["close"], "unrealized_gross_pnl": gross,
                            "estimated_exit_cost": mark_cost["total"], "unrealized_net_pnl": net})
    _write(path, state, now)
    return {"market": state["market"], "exchange": state["exchange"], "bar_at": now, "results": results,
            "safety": "PAPER SIMULATION ONLY - NO BROKER OR MARKET-DATA REQUEST"}


def close_trade(symbol, price, profile, now, reason="manual", project_root=None):
    path, state = _read_state(profile, project_root)
    symbol = _symbol(symbol, profile)
    price = _number(price, "exit price")
    matching = [position for position in state["positions"] if position["symbol"] == symbol]
    if not matching:
        raise PaperError("no open paper position for %s" % symbol)
    timestamp = _timestamp(now, "exit time")
    closed = []
    for position in matching:
        if timestamp <= _timestamp(position["opened_at"], "entry time"):
            raise PaperError("exit time must be after the paper entry")
        if position.get("last_bar_at") and timestamp <= _timestamp(position["last_bar_at"], "last bar time"):
            raise PaperError("exit time must be later than the last processed bar")
        closed.append(_finish_position(state, position, price, reason, now, profile))
    _write(path, state, now)
    return {"status": "closed", "market": state["market"], "exchange": state["exchange"],
            "trades": closed, "cash_after": state["cash"],
            "safety": "PAPER SIMULATION ONLY - NOT SENT TO A BROKER"}


def raise_stop(symbol, new_stop, profile, now, project_root=None, why="manual"):
    """Raise an open position's stop (a trailing stop). Never lowers it, never at or above the last
    mark or the target. The first raise keeps the original as initial_stop."""
    path, state = _read_state(profile, project_root)
    symbol = _symbol(symbol, profile)
    new_stop = _number(new_stop, "new stop")
    matching = [position for position in state["positions"] if position["symbol"] == symbol]
    if not matching:
        raise PaperError("no open paper position for %s" % symbol)
    position = matching[0]
    old = position["stop"]
    if new_stop <= old:
        raise PaperError("a stop is only ever raised: %s is not above the current stop %s"
                         % (market_config.format_money(new_stop), market_config.format_money(old)))
    if new_stop >= position["mark_price"]:
        raise PaperError("the new stop %s is at or above the last price %s: it would already be hit"
                         % (market_config.format_money(new_stop), market_config.format_money(position["mark_price"])))
    if new_stop >= position["target"]:
        raise PaperError("the new stop is at or above the target")
    timestamp = _timestamp(now, "time")
    if timestamp < _timestamp(position["opened_at"], "entry time"):
        raise PaperError("cannot raise a stop before the entry")
    position.setdefault("initial_stop", old)
    position["stop"] = new_stop
    state["events"].append({"type": "stop_raised", "trade_id": position["trade_id"], "symbol": symbol,
                            "from": old, "to": new_stop, "why": why, "at": now})
    _write(path, state, now)
    return {"status": "stop_raised", "symbol": symbol, "trade_id": position["trade_id"], "from": old,
            "to": new_stop, "safety": "PAPER SIMULATION ONLY - NOT SENT TO A BROKER"}


REASON_WORDS = {
    "stop": "stop",
    "stop_gap": "opened through the stop; filled at the open",
    "stop_and_target_same_bar_stop_first": "stop and target in one bar; stop assumed first",
    "target": "target",
    "target_gap_conservative_fill": "opened past the target; filled at the target",
    "flat_by": "flat-by time; closed at the bar's close",
    "manual": "manual",
    "time_exit": "the swing hold's exit date; closed at the close",
}


def replay_bars(symbol, csv_path, profile, flat_by=None, project_root=None):
    """Feed a user-supplied CSV of bars (time,open,high,low,close) until the position closes.

    time is when the bar CLOSED, market-local ISO (2026-12-16T09:40). Bars at or before the
    entry are skipped. With flat_by (HH:MM), a position still open on the first bar that closes
    at or after that time is closed at that bar's close. Flat-by compares date and time: if the
    file has no bar at or after flat_by on the position's day and the next bar is on a later date,
    replay stops with an error before that bar (the position stays open, nothing is assumed about
    the price at flat-by). No network: the file is the only data.
    """
    path, state = _read_state(profile, project_root)
    symbol = _symbol(symbol, profile)
    position = next((pos for pos in state["positions"] if pos["symbol"] == symbol), None)
    if position is None:
        raise PaperError("no open paper position for %s" % symbol)
    opened = _timestamp(position["opened_at"], "entry time")
    cutoff = None
    if flat_by:
        try:
            cutoff = datetime.datetime.strptime(flat_by, "%H:%M").time()
        except ValueError:
            raise PaperError("--flat-by wants HH:MM")
    try:
        with open(csv_path, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
    except OSError as exc:
        raise PaperError("cannot read %s: %s" % (csv_path, exc))
    need = {"time", "open", "high", "low", "close"}
    if not rows or not need.issubset({(k or "").strip().lower() for k in rows[0]}):
        raise PaperError("%s needs a header row with time,open,high,low,close" % csv_path)
    processed, last = 0, None
    day = _timestamp(position.get("last_bar_at") or position["opened_at"], "last bar time").date()
    for raw in rows:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        try:
            when = datetime.datetime.fromisoformat(row["time"].replace(" ", "T"))
        except ValueError:
            raise PaperError("bar time %r is not a market-local ISO timestamp" % row["time"])
        if when.tzinfo is not None:
            raise PaperError("bar times must be market-local, without an offset")
        if when <= opened:
            continue
        if last is not None and when <= last:
            raise PaperError("bar times must increase: %s after %s" % (when.isoformat(), last.isoformat()))
        stamp = when.replace(microsecond=0).isoformat()
        if cutoff and when.date() > day:
            raise PaperError(
                "%s has no bar at or after the flat-by %s on %s; the next bar is %s, a later day. "
                "Stopped before it (%d bar%s processed): the %s position is still open and was not closed "
                "at any assumed price. Record the exit with `paper.py close` at the price you would have got"
                % (csv_path, flat_by, day.isoformat(), stamp, processed, "" if processed == 1 else "s", symbol))
        result = update_bar(symbol, row["open"], row["high"], row["low"], row["close"], profile, stamp,
                            project_root)
        processed += 1
        last = when
        day = when.date()
        item = result["results"][0]
        if item["status"] == "closed":
            return dict(result, bars_processed=processed)
        if cutoff and when.time() >= cutoff:
            closed = close_trade(symbol, float(row["close"]), profile,
                                 (when + datetime.timedelta(seconds=1)).isoformat(),
                                 reason="flat_by", project_root=project_root)
            return dict(closed, bars_processed=processed)
    return dict(result, bars_processed=processed) if processed else {
        "status": "no_bars", "symbol": symbol, "bars_processed": 0,
        "safety": "PAPER SIMULATION ONLY - NO BROKER OR MARKET-DATA REQUEST"}


def _open_metrics(position, profile):
    price = position["mark_price"]
    exit_cost = _cost(profile, price, position["quantity"], "sell", position.get("horizon"))["total"]
    gross = round((price - position["entry_price"]) * position["quantity"], 2)
    costs = round(position["entry_cost"] + exit_cost, 2)
    return {"trade_id": position["trade_id"], "symbol": position["symbol"],
            "quantity": position["quantity"], "entry": position["entry_price"], "mark": price,
            "stop": position["stop"], "target": position["target"], "unrealized_gross_pnl": gross,
            "estimated_total_costs": costs, "unrealized_net_pnl": round(gross - costs, 2)}


def report(profile, now, report_date=None, project_root=None):
    _, state = _read_state(profile, project_root)
    today = report_date or now[:10]
    try:
        datetime.date.fromisoformat(today)
    except (TypeError, ValueError):
        raise PaperError("report date must use YYYY-MM-DD")
    closed_today = [trade for trade in state["closed_trades"] if trade["closed_at"][:10] == today]
    open_rows = [_open_metrics(position, profile) for position in state["positions"]]
    gross = round(sum(trade["gross_pnl"] for trade in closed_today), 2)
    net = round(sum(trade["net_pnl"] for trade in closed_today), 2)
    costs = round(sum(trade["total_costs"] for trade in closed_today), 2)
    unrealized_gross = round(sum(row["unrealized_gross_pnl"] for row in open_rows), 2)
    unrealized_net = round(sum(row["unrealized_net_pnl"] for row in open_rows), 2)
    equity = round(state["cash"] + sum(position["quantity"] * position["mark_price"]
                                       for position in state["positions"]), 2)
    return {
        "date": today,
        "market": state["market"],
        "exchange": state["exchange"],
        "currency": state["currency"],
        "initial_capital": state["initial_capital"],
        "cash": state["cash"],
        "equity": equity,
        "total_pnl": round(equity - state["initial_capital"], 2),
        "closed_count_today": len(closed_today),
        "realized_gross_pnl_today": gross,
        "realized_costs_today": costs,
        "realized_net_pnl_today": net,
        "open_positions": open_rows,
        "unrealized_gross_pnl": unrealized_gross,
        "unrealized_net_pnl": unrealized_net,
        "closed_trades_today": closed_today,
        "safety": "ISOLATED LOCAL PAPER ACCOUNT",
    }


def history(profile, project_root=None):
    _, state = _read_state(profile, project_root)
    return {"market": state["market"], "exchange": state["exchange"], "currency": state["currency"],
            "open_positions": state["positions"], "closed_trades": state["closed_trades"],
            "events": state["events"], "safety": "ISOLATED LOCAL PAPER ACCOUNT"}


def _emit(value, as_json):
    if as_json:
        print(json.dumps(value, indent=2, sort_keys=True))
        return
    if value.get("status") in ("initialized", "reset"):
        print("Paper account %s: %s %s %s, stored only in %s." %
              (value["status"], value["market"], value["exchange"],
               market_config.format_money(value["capital"]), value["state_file"]))
    elif value.get("status") == "paper_filled":
        print("PAPER SIMULATION ONLY - NOT SENT TO A BROKER")
        print("Filled %s %s %s %s %s at %s; stop %s, target %s; entry cost %s." %
              (value["market"], value["exchange"], value["symbol"], value["side"], value["quantity"],
               market_config.format_money(value["entry"]), market_config.format_money(value["stop_loss"]),
               market_config.format_money(value["target"]), market_config.format_money(value["entry_cost"])))
    elif value.get("status") == "stop_raised":
        print(value["safety"])
        print("Raised the %s stop (trade %s) from %s to %s." % (
            value["symbol"], value["trade_id"], market_config.format_money(value["from"]),
            market_config.format_money(value["to"])))
    elif "results" in value:
        print(value["safety"])
        for item in value["results"]:
            if item["status"] == "closed":
                print("Closed %s (trade %s) at %s (%s); gross P&L %s, costs %s, net P&L %s." %
                      (item["symbol"], item["trade_id"], market_config.format_money(item["exit"]),
                       REASON_WORDS.get(item["reason"], item["reason"]),
                       market_config.format_money(item["gross_pnl"]), market_config.format_money(item["costs"]),
                       market_config.format_money(item["net_pnl"])))
            else:
                print("%s (trade %s) remains open at %s; estimated net unrealized P&L %s." %
                      (item["symbol"], item["trade_id"], market_config.format_money(item["mark"]),
                       market_config.format_money(item["unrealized_net_pnl"])))
        if "bars_processed" in value:
            print("Processed %d bar%s from the file." % (value["bars_processed"],
                                                         "" if value["bars_processed"] == 1 else "s"))
    elif value.get("status") == "closed" and "trades" in value:
        print(value["safety"])
        for trade in value["trades"]:
            qty = trade.get("quantity")
            reason = trade.get("exit_reason") or trade.get("reason")
            print("Closed %s (trade %s%s) at %s%s; gross P&L %s, costs %s, net P&L %s." %
                  (trade["symbol"], trade["trade_id"],
                   (", " + _shares_text(qty)) if qty is not None else "",
                   market_config.format_money(trade["exit_price"]),
                   (" (%s)" % REASON_WORDS.get(reason, reason)) if reason and reason != "manual" else "",
                   market_config.format_money(trade["gross_pnl"]),
                   market_config.format_money(trade["total_costs"]),
                   market_config.format_money(trade["net_pnl"])))
        if "bars_processed" in value:
            print("Processed %d bar%s from the file." % (value["bars_processed"],
                                                         "" if value["bars_processed"] == 1 else "s"))
    elif value.get("status") == "no_bars":
        print(value["safety"])
        print("No bars after the %s entry in the file; nothing changed." % value["symbol"])
    elif "total_pnl" in value:
        print("Paper performance for %s (%s %s): cash %s, equity %s, total P&L %s." %
              (value["date"], value["market"], value["exchange"],
               market_config.format_money(value["cash"]), market_config.format_money(value["equity"]),
               market_config.format_money(value["total_pnl"])))
        print("Today: %d closed, realized gross %s, costs %s, realized net %s; open net unrealized %s." %
              (value["closed_count_today"], market_config.format_money(value["realized_gross_pnl_today"]),
               market_config.format_money(value["realized_costs_today"]),
               market_config.format_money(value["realized_net_pnl_today"]),
               market_config.format_money(value["unrealized_net_pnl"])))
    elif "closed_trades" in value and "open_positions" in value:
        _print_history(value)
    else:
        print(json.dumps(value, indent=2, sort_keys=True))


def _print_history(value):
    money = market_config.format_money
    print("%s: %s %s paper ledger (--json shows every fill and cost line)."
          % (value["safety"], value["market"], value["exchange"]))
    rows = value["open_positions"]
    print("Open positions: %d" % len(rows))
    for p in rows:
        print("  #%s %s %s at %s (opened %s); stop %s, target %s, last mark %s."
              % (p["trade_id"], p["symbol"], _shares_text(p["quantity"]), money(p["entry_price"]),
                 str(p["opened_at"]).replace("T", " ")[:16], money(p["stop"]), money(p["target"]),
                 money(p["mark_price"])))
    rows = value["closed_trades"]
    print("Closed trades: %d" % len(rows))
    for t in rows:
        print("  #%s %s %s, %s -> %s (%s to %s, %s); net P&L %s after costs %s."
              % (t["trade_id"], t["symbol"], _shares_text(t["quantity"]), money(t["entry_price"]),
                 money(t["exit_price"]), str(t["opened_at"]).replace("T", " ")[:16],
                 str(t["closed_at"]).replace("T", " ")[11:16], REASON_WORDS.get(t.get("exit_reason"), t.get("exit_reason") or "exit"),
                 money(t["net_pnl"]), money(t["total_costs"])))
    if rows:
        print("Total net P&L on closed trades: %s." % money(round(sum(t["net_pnl"] for t in rows), 2)))


def _parser():
    parser = argparse.ArgumentParser(description="Isolated local paper trading; no broker or external data connection.")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(command):
        command.add_argument("--config", default="trader/config.json")
        command.add_argument("--now", help="market-local ISO timestamp (for reproducible simulations)")
        command.add_argument("--json", action="store_true", help="print machine-readable JSON")

    p = sub.add_parser("init", help="create an isolated virtual account")
    common(p)
    p.add_argument("--capital", required=True, type=float)

    p = sub.add_parser("reset", help="reset only the isolated paper account")
    common(p)
    p.add_argument("--capital", required=True, type=float)
    p.add_argument("--confirm", required=True)

    p = sub.add_parser("open", help="record a simulated filled long entry")
    common(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--qty", required=True)
    p.add_argument("--entry", required=True, type=float)
    p.add_argument("--stop", required=True, type=float)
    p.add_argument("--target", required=True, type=float)
    p.add_argument("--order-type", choices=("market", "limit"), default="market")
    p.add_argument("--setup", help="setup name to record on the trade (for example orb or level)")
    p.add_argument("--from-plan", help="read the setup name and parameters from a trader-exit plan.json "
                                       "(entry, stop and target still come from the flags)")
    p.add_argument("--hold", choices=("intraday", "swing"),
                   help="swing: held overnight, costed as delivery (a swing plan from --from-plan sets it)")

    p = sub.add_parser("bar", help="process a user-supplied OHLC bar for stop/target simulation")
    common(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--open", required=True, type=float)
    p.add_argument("--high", required=True, type=float)
    p.add_argument("--low", required=True, type=float)
    p.add_argument("--close", required=True, type=float)

    p = sub.add_parser("bars", help="replay a user-supplied CSV of bars (time,open,high,low,close) "
                                    "until the position closes")
    common(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--file", required=True, help="CSV; time = when each bar closed, market-local ISO")
    p.add_argument("--flat-by", help="HH:MM: close a still-open position at the first bar closing then or later")

    p = sub.add_parser("close", help="simulate a manual exit at a supplied price")
    common(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--price", required=True, type=float)

    p = sub.add_parser("raise-stop", help="raise an open position's stop (a trailing stop; never lowered)")
    common(p)
    p.add_argument("--symbol", required=True)
    p.add_argument("--stop", required=True, type=float)

    p = sub.add_parser("report", help="show daily realized and current unrealized performance")
    common(p)
    p.add_argument("--date", help="market-local report date, YYYY-MM-DD")

    p = sub.add_parser("history", help="show the paper trade ledger")
    common(p)
    return parser


def _read_plan(path):
    try:
        with open(path, encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError) as exc:
        raise PaperError("could not read --from-plan %s: %s" % (path, exc))
    return plan if isinstance(plan, dict) else {}


def _setup_arg(args):
    tag = {}
    if args.from_plan:
        try:
            with open(args.from_plan, encoding="utf-8") as handle:
                plan = json.load(handle)
        except (OSError, ValueError) as exc:
            raise PaperError("could not read --from-plan %s: %s" % (args.from_plan, exc))
        tag = trade_setup.from_plan(plan)
        if not tag:
            raise PaperError("%s names no setup" % args.from_plan)
        plan_symbol = str(plan.get("symbol") or "").upper()
        if plan_symbol and plan_symbol != str(args.symbol).upper():
            raise PaperError("--from-plan is for %s, not %s" % (plan_symbol, args.symbol.upper()))
    if args.setup:
        if tag and tag["setup"] != args.setup.strip():
            raise PaperError("--setup %s disagrees with the plan's setup %s" % (args.setup, tag["setup"]))
        tag = tag or {"setup": args.setup.strip(), "setup_params": {}, "setup_version": trade_setup.SETUP_VERSION}
    return tag or None


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        profile = market_config.load_config(args.config)
        now = _local_timestamp(args.now)
        if args.command == "init":
            result = initialize(args.capital, profile, now)
        elif args.command == "reset":
            result = initialize(args.capital, profile, now, reset=True, confirmation=args.confirm)
        elif args.command == "open":
            tag = _setup_arg(args)
            plan_hold = "swing" if ((tag or {}).get("setup_params") or {}).get("horizon") == "swing" else None
            if args.hold == "intraday" and plan_hold == "swing":
                raise PaperError("--hold intraday disagrees with the swing plan in --from-plan")
            result = open_trade(args.symbol, args.qty, args.entry, args.stop, args.target,
                                args.order_type, profile, now, setup=tag, horizon=args.hold or plan_hold,
                                swing_plan=_read_plan(args.from_plan) if plan_hold else None)
        elif args.command == "bar":
            result = update_bar(args.symbol, args.open, args.high, args.low, args.close, profile, now)
        elif args.command == "bars":
            result = replay_bars(args.symbol, args.file, profile, args.flat_by)
        elif args.command == "close":
            result = close_trade(args.symbol, args.price, profile, now)
        elif args.command == "raise-stop":
            result = raise_stop(args.symbol, args.stop, profile, now)
        elif args.command == "report":
            result = report(profile, now, args.date)
        else:
            result = history(profile)
        _emit(result, args.json)
        return 0
    except (PaperError, market_config.MarketConfigError, market_costs.CostModelError, OSError) as exc:
        print("ERROR: %s" % exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
