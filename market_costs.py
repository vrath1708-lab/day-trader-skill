"""Configurable cash-equity intraday cost estimates; standard library only."""

import math


# TODO: Re-verify broker-dependent rates and set a realistic slippage assumption for deployment.
DEFAULT_INDIA_COST_MODEL = {
    "name": "india_equity_intraday",
    "brokerage_basis": "Zerodha reference; confirm against the selected broker",
    "rates": {
        "brokerage_rate": 0.0003,
        "brokerage_cap_per_order": 20.0,
        "stt_sell_rate": 0.00025,
        "exchange_transaction_rate": 0.0000307,
        "gst_rate": 0.18,
        "sebi_turnover_rate": 0.000001,
        "stamp_duty_buy_rate": 0.00003,
        "slippage_bps": 0.0,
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


class CostModelError(ValueError):
    pass


def validate_model(model):
    if not isinstance(model, dict) or model.get("name") != "india_equity_intraday":
        raise CostModelError("cost_model.name must be 'india_equity_intraday'")
    rates = model.get("rates")
    if not isinstance(rates, dict):
        raise CostModelError("cost_model.rates must be an object")
    missing = [key for key in _RATE_KEYS if key not in rates]
    if missing:
        raise CostModelError("cost_model.rates is missing: %s" % ", ".join(missing))
    for key in _RATE_KEYS:
        value = rates[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CostModelError("cost_model.rates.%s must be a non-negative number" % key)
        number = float(value)
        if not math.isfinite(number) or number < 0:
            raise CostModelError("cost_model.rates.%s must be a finite non-negative number" % key)
        if key in _PERCENT_RATES and number > 1:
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
    stt = value * rates["stt_sell_rate"] if order_side == "sell" else 0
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
    result = {key: round(entry_costs[key] + exit_costs[key], 2) for key in keys}
    result["total"] = round(sum(result[key] for key in keys), 2)
    result["entry_cost"] = entry_costs["total"]
    result["exit_cost"] = exit_costs["total"]
    result["buy_value"] = entry_costs["notional"] if entry_side == "buy" else exit_costs["notional"]
    result["sell_value"] = entry_costs["notional"] if entry_side == "sell" else exit_costs["notional"]
    return result
