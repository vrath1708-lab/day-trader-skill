"""Configurable cash-equity cost estimates (intraday, and delivery for swing holds); standard library only."""

import copy
import math


# Reference NSE cash-market transaction charge: Rs 306.99 per crore of turnover
# (0.0030699 %), as supplied by the user on 17 Dec 2026. Re-check it against the
# current NSE circular; check_rates() warns when a config strays from it.
NSE_EXCHANGE_RATE_REFERENCE = 306.99 / 1e7
EXCHANGE_RATE_TOLERANCE = 0.05  # a configured rate more than 5 % away is flagged

# Slippage default: 7 bps a side, a conservative middle of the 5 to 10 bps range
# for liquid NSE large caps with market orders. Fills at the exact trigger
# price (0 bps) flattered every estimate before 17 Dec 2026.
DEFAULT_SLIPPAGE_BPS = 7.0

# Brokerage is broker-dependent: confirm it against your own broker.
DEFAULT_INDIA_COST_MODEL = {
    "name": "india_equity_intraday",
    "brokerage_basis": "Zerodha reference; confirm against the selected broker",
    "rates": {
        "brokerage_rate": 0.0003,
        "brokerage_cap_per_order": 20.0,
        "stt_sell_rate": 0.00025,
        "exchange_transaction_rate": NSE_EXCHANGE_RATE_REFERENCE,
        "gst_rate": 0.18,
        "sebi_turnover_rate": 0.000001,
        "stamp_duty_buy_rate": 0.00003,
        "slippage_bps": DEFAULT_SLIPPAGE_BPS,
    },
}

_RATE_KEYS = (
    "brokerage_rate", "brokerage_cap_per_order", "stt_sell_rate",
    "exchange_transaction_rate", "gst_rate", "sebi_turnover_rate",
    "stamp_duty_buy_rate", "slippage_bps",
)
_PERCENT_RATES = {
    "brokerage_rate", "stt_sell_rate", "exchange_transaction_rate",
    "gst_rate", "sebi_turnover_rate", "stamp_duty_buy_rate",
}


INDIA_MODEL_NAMES = ("india_equity_intraday", "india_equity_delivery")

# Delivery (held overnight, a swing trade) differs from intraday in STT (0.1 % on the buy and
# the sell, not 0.025 % on the sell only), stamp duty (0.015 % on the buy, not 0.003 %) and a
# depository (DP) charge on each sell. The DP figure is Zerodha's reference (Rs 13 + 18 % GST);
# it is broker-dependent: override it in cost_model.delivery_rates. Brokerage, exchange, SEBI,
# GST and slippage stay as configured for intraday (conservative where a broker charges no
# delivery brokerage).
DELIVERY_RATE_DEFAULTS = {
    "stt_buy_rate": 0.001,
    "stt_sell_rate": 0.001,
    "stamp_duty_buy_rate": 0.00015,
    "dp_charge_per_sell": 15.34,
}
_DELIVERY_KEYS = ("stt_buy_rate", "dp_charge_per_sell")


class CostModelError(ValueError):
    pass


def delivery_model(model):
    """The delivery (swing) variant of an India intraday cost model; any other model is returned as is.

    cost_model.delivery_rates, when present, overrides the delivery defaults rate by rate."""
    if not isinstance(model, dict) or model.get("name") != "india_equity_intraday":
        return model
    out = copy.deepcopy(model)
    out["name"] = "india_equity_delivery"
    rates = dict(out.get("rates") or {})
    rates.update(DELIVERY_RATE_DEFAULTS)
    overrides = model.get("delivery_rates")
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise CostModelError("cost_model.delivery_rates must be an object")
        unknown = sorted(set(overrides) - set(_RATE_KEYS) - set(_DELIVERY_KEYS))
        if unknown:
            raise CostModelError("cost_model.delivery_rates has unknown keys: %s" % ", ".join(unknown))
        rates.update(overrides)
    out["rates"] = rates
    out["delivery_basis"] = "STT 0.1% a side, stamp duty 0.015% on the buy, DP charge per sell (Zerodha reference)"
    validate_model(out)
    return out


def validate_model(model):
    if not isinstance(model, dict) or model.get("name") not in INDIA_MODEL_NAMES:
        raise CostModelError("cost_model.name must be 'india_equity_intraday'")
    rates = model.get("rates")
    if not isinstance(rates, dict):
        raise CostModelError("cost_model.rates must be an object")
    keys = _RATE_KEYS + (_DELIVERY_KEYS if model["name"] == "india_equity_delivery" else ())
    missing = [key for key in keys if key not in rates]
    if missing:
        raise CostModelError("cost_model.rates is missing: %s" % ", ".join(missing))
    for key in keys:
        value = rates[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CostModelError("cost_model.rates.%s must be a non-negative number" % key)
        number = float(value)
        if not math.isfinite(number) or number < 0:
            raise CostModelError("cost_model.rates.%s must be a finite non-negative number" % key)
        if (key in _PERCENT_RATES or key == "stt_buy_rate") and number > 1:
            raise CostModelError("cost_model.rates.%s must be a decimal rate no greater than 1" % key)
        if key == "slippage_bps" and number > 10000:
            raise CostModelError("cost_model.rates.slippage_bps must not exceed 10000")
        if key == "brokerage_cap_per_order" and number <= 0:
            raise CostModelError("cost_model.rates.brokerage_cap_per_order must be greater than zero")
    return model


def order_cost(price, quantity, order_side, model):
    """Estimate one buy or sell order, returning INR amounts rounded to paise."""
    validate_model(model)
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise CostModelError("quantity must be a positive whole number")
    if order_side not in ("buy", "sell"):
        raise CostModelError("order_side must be 'buy' or 'sell'")
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise CostModelError("price must be a positive number")
    if not math.isfinite(price) or price <= 0:
        raise CostModelError("price must be a finite positive number")

    rates = model["rates"]
    value = price * quantity
    brokerage = min(value * rates["brokerage_rate"], rates["brokerage_cap_per_order"])
    exchange = value * rates["exchange_transaction_rate"]
    sebi = value * rates["sebi_turnover_rate"]
    stt = value * (rates["stt_sell_rate"] if order_side == "sell" else rates.get("stt_buy_rate", 0))
    stamp = value * rates["stamp_duty_buy_rate"] if order_side == "buy" else 0
    gst = (brokerage + exchange + sebi) * rates["gst_rate"]
    slippage = value * rates["slippage_bps"] / 10000.0
    parts = {
        "brokerage": brokerage,
        "stt": stt,
        "exchange_transaction": exchange,
        "gst": gst,
        "sebi": sebi,
        "stamp_duty": stamp,
        "slippage": slippage,
    }
    if "dp_charge_per_sell" in rates:   # delivery only: a flat depository charge per sell, GST included
        parts["dp_charge"] = rates["dp_charge_per_sell"] if order_side == "sell" else 0
    parts = {key: round(value + 1e-10, 2) for key, value in parts.items()}
    parts["total"] = round(sum(parts.values()), 2)
    parts["notional"] = round(value, 2)
    return parts


def round_trip(entry, exit_price, quantity, model, side="buy"):
    """Estimate a completed round trip, returning INR amounts rounded to paise."""
    if side not in ("buy", "sell"):
        raise CostModelError("side must be 'buy' or 'sell'")
    entry_side, exit_side = (("buy", "sell") if side == "buy" else ("sell", "buy"))
    entry_costs = order_cost(entry, quantity, entry_side, model)
    exit_costs = order_cost(exit_price, quantity, exit_side, model)
    keys = ("brokerage", "stt", "exchange_transaction", "gst", "sebi", "stamp_duty", "slippage")
    if "dp_charge" in exit_costs:
        keys += ("dp_charge",)
    result = {key: round(entry_costs[key] + exit_costs[key], 2) for key in keys}
    result["total"] = round(sum(result[key] for key in keys), 2)
    result["entry_cost"] = entry_costs["total"]
    result["exit_cost"] = exit_costs["total"]
    result["buy_value"] = entry_costs["notional"] if entry_side == "buy" else exit_costs["notional"]
    result["sell_value"] = entry_costs["notional"] if entry_side == "sell" else exit_costs["notional"]
    return result


def check_rates(model):
    """Plain-language warnings about a cost model; an empty list when nothing stands out.

    Never changes the model: a warning is for the user to read, not a correction.
    """
    notes = []
    if not isinstance(model, dict) or model.get("name") not in INDIA_MODEL_NAMES:
        return notes
    rates = model.get("rates") or {}
    exch = rates.get("exchange_transaction_rate")
    if isinstance(exch, (int, float)) and NSE_EXCHANGE_RATE_REFERENCE > 0:
        drift = abs(exch - NSE_EXCHANGE_RATE_REFERENCE) / NSE_EXCHANGE_RATE_REFERENCE
        if drift > EXCHANGE_RATE_TOLERANCE:
            notes.append(
                "exchange charge is Rs %.2f per crore, %.0f%% away from the Rs %.2f reference: "
                "check cost_model.rates.exchange_transaction_rate against the NSE circular"
                % (exch * 1e7, drift * 100, NSE_EXCHANGE_RATE_REFERENCE * 1e7))
    slip = rates.get("slippage_bps")
    if isinstance(slip, (int, float)) and slip < 5:
        notes.append(
            "slippage is %g bps a side; real market-order fills usually cost 5 to 10 bps, "
            "so these costs are likely understated" % slip)
    return notes


DEFAULT_MAX_COST_SHARE = 0.10   # costs at or above this share of the risk: the setup is cost-dominated
_FLOOR_GRID = [round(0.05 * i, 2) for i in range(1, 401)]   # 0.05 % .. 20 % of the price


def cost_floor_pct(price, qty, model, limit=DEFAULT_MAX_COST_SHARE, side="buy"):
    """The narrowest stop, in % of the price on a 0.05 % grid, where the round trip for `qty`
    shares costs under `limit` of the risk. None when even a 20 % stop does not get there."""
    if not price or price <= 0 or not qty or qty < 1:
        return None
    for pct in _FLOOR_GRID:
        stop = price * (1 - pct / 100.0) if side == "buy" else price * (1 + pct / 100.0)
        risk = qty * abs(price - stop)
        if risk > 0 and round_trip(price, stop, qty, model, side)["total"] / risk < limit:
            return pct
    return None


def risk_floor_pct(price, max_loss, model, limit=DEFAULT_MAX_COST_SHARE):
    """The narrowest long stop, in % of the price on a 0.05 % grid, at which a position sized to
    `max_loss` (whole shares whose loss at the stop plus round-trip costs fits it) pays round-trip
    costs under `limit` of its risk. None when no stop up to 20 % gets there, or when the risk buys no whole share.

    Unlike cost_floor_pct, the share count shrinks as the stop widens, as trader-budget sizes it."""
    if not price or price <= 0 or not max_loss or max_loss <= 0:
        return None
    for pct in _FLOOR_GRID:
        per_share = price * pct / 100.0
        stop = price - per_share
        qty = int(max_loss // per_share)
        # as trader-budget sizes it: the loss at the stop plus the round-trip costs fit the max loss
        while qty >= 1 and qty * per_share + round_trip(price, stop, qty, model)["total"] > max_loss:
            qty -= 1
        if qty < 1:
            return None
        if round_trip(price, stop, qty, model)["total"] / (qty * per_share) < limit:
            return pct
    return None


def cost_dominated(entry, stop, qty, model, limit=DEFAULT_MAX_COST_SHARE):
    """None when costs are under `limit` of the risk; else the numbers behind a
    "COST-DOMINATED: skip" label (stop width, the cost floor, the cost share).

    A label for the user, not a limit: it never changes a size, a stop or a risk setting."""
    if not model or model.get("name") not in INDIA_MODEL_NAMES or not limit or limit <= 0:
        return None
    try:
        entry, stop, qty = float(entry), float(stop), int(qty)
    except (TypeError, ValueError):
        return None
    if qty < 1 or entry <= 0 or stop <= 0 or stop == entry:
        return None
    side = "buy" if stop < entry else "sell"
    risk = qty * abs(entry - stop)
    costs = round_trip(entry, stop, qty, model, side)["total"]
    share = costs / risk
    if share < limit:
        return None
    stop_pct = abs(entry - stop) / entry * 100.0
    floor = cost_floor_pct(entry, qty, model, limit, side)
    label = ("COST-DOMINATED: skip. Stop %.2f%% of the price is below the %s cost floor; costs %.2f are "
             "%.1f%% of the %.2f risk (limit %.0f%%)." % (
                 stop_pct, ("%.2f%%" % floor) if floor is not None else "20%+", costs, share * 100, risk,
                 limit * 100))
    return {"stop_pct": round(stop_pct, 2), "floor_stop_pct": floor, "costs": costs,
            "risk": round(risk, 2), "cost_share": round(share, 4), "limit": limit, "label": label}
