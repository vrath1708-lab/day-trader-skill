"""Report only: where do Indian intraday costs stop dominating the risk?

For a capital, a max loss per trade and a slippage assumption, it sizes a long trade the way
trader-budget does (whole shares inside the max loss and inside the capital, no leverage),
prices the round trip at the stop with market_costs, and finds the narrowest stop (as a % of
the price) at which costs fall under a chosen share of the risk (10% by default).

It changes no setting and no limit. Optionally it reads a scanner watchlist JSON (trader-scanner
orb output) and shows each hit's actual stop width next to that floor.

    python3 scripts/cost_floor.py --capital 50000 --max-loss 500
    python3 scripts/cost_floor.py --capital 50000 --max-loss 500 --watchlist trader/watchlist.json
"""

import argparse
import copy
import json
import math
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import market_costs  # noqa: E402

PRICES = (100.0, 400.0, 1500.0, 4000.0)
SLIPPAGE_BPS = (0.0, 5.0, 7.0, 10.0)     # 0, 0.05 %, the 0.07 % default and 0.10 % a side
STOPS_PCT = [round(0.05 * i, 2) for i in range(1, 201)]   # 0.05 % .. 10 %


def model_with_slippage(bps, base=None):
    model = copy.deepcopy(base or market_costs.DEFAULT_INDIA_COST_MODEL)
    model["rates"]["slippage_bps"] = float(bps)
    return model


def size(price, stop_pct, capital, max_loss):
    """Whole shares inside the max loss and the capital (no leverage) -> qty (0 if none fit)."""
    dist = price * stop_pct / 100.0
    by_risk = math.floor(max_loss / dist + 1e-9)
    by_cash = math.floor(capital / price + 1e-9)
    return max(0, min(by_risk, by_cash))


def cost_share(price, stop_pct, capital, max_loss, model):
    """(qty, cost, risk, share) for one stop width; share is None when no share fits."""
    qty = size(price, stop_pct, capital, max_loss)
    if qty < 1:
        return qty, None, None, None
    stop = price * (1 - stop_pct / 100.0)
    cost = market_costs.round_trip(price, stop, qty, model)["total"]
    risk = qty * (price - stop)
    return qty, cost, risk, cost / risk


def floor_for(price, capital, max_loss, model, limit):
    """The narrowest stop % (on the grid) where costs are under `limit` of the risk, or None."""
    for pct in STOPS_PCT:
        qty, cost, risk, share = cost_share(price, pct, capital, max_loss, model)
        if share is not None and share < limit:
            return {"stop_pct": pct, "qty": qty, "notional": round(qty * price, 2), "cost": cost,
                    "risk": round(risk, 2), "share": round(share, 4)}
    return None


def report(capital, max_loss, limit, watchlist=None):
    lines = ["Cost floor: capital INR %s, max loss INR %s a trade, costs under %.0f%% of the risk."
             % ("{:,.0f}".format(capital), "{:,.0f}".format(max_loss), limit * 100),
             "Sizing: whole shares inside the max loss and the capital (no leverage). Report only: no setting changes.",
             ""]
    lines.append("%-10s %-14s %-12s %-8s %-12s %-10s %s" % ("price", "slippage/side", "min stop", "shares",
                                                            "notional", "costs", "share of risk"))
    floors = {}
    for bps in SLIPPAGE_BPS:
        model = model_with_slippage(bps)
        for price in PRICES:
            f = floor_for(price, capital, max_loss, model, limit)
            floors[(bps, price)] = f
            if f is None:
                lines.append("%-10s %-14s none up to %.0f%%" % ("%g" % price, "%.2f%%" % (bps / 100), STOPS_PCT[-1]))
            else:
                lines.append("%-10s %-14s %-12s %-8d %-12s %-10s %.1f%%" % (
                    "%g" % price, "%.2f%%" % (bps / 100), "%.2f%%" % f["stop_pct"], f["qty"],
                    "{:,.0f}".format(f["notional"]), "%.2f" % f["cost"], f["share"] * 100))
    lines += ["", "Why: below the INR 20 brokerage cap every charge is a percentage of the traded value, so the "
                  "round trip costs about the same share of the notional at any account size. The cost share of "
                  "the risk is then roughly (costs as % of notional) / (stop as % of price): stop width decides it, "
                  "the max loss barely does."]
    hits = _watchlist_hits(watchlist) if watchlist else []
    if hits:
        bps = market_costs.DEFAULT_SLIPPAGE_BPS
        lines += ["", "Watchlist hits against the floor (opening-range midpoint stop, slippage %g bps a side):" % bps]
        model = model_with_slippage(bps)
        for h in hits:
            pct = (h["entry"] - h["stop"]) / h["entry"] * 100
            qty, cost, risk, share = cost_share(h["entry"], pct, capital, max_loss, model)
            lines.append("  %-12s entry %-9.2f stop %-9.2f width %.2f%%  costs %s of the risk" % (
                h["symbol"], h["entry"], h["stop"], pct, "n/a" if share is None else "%.1f%%" % (share * 100)))
    return "\n".join(lines), floors


def _watchlist_hits(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    out = []
    for h in (doc.get("hits") or []) + (doc.get("left_out_for_costs") or []):
        entry, hi, lo = h.get("price"), h.get("or_high"), h.get("or_low")   # trader-scanner orb hit fields
        if not (entry and hi and lo):
            continue
        stop = (hi + lo) / 2.0
        if stop < entry:
            out.append({"symbol": h.get("symbol"), "entry": float(entry), "stop": float(stop)})
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="Report only: the stop width where Indian intraday costs stop "
                                            "dominating the risk.")
    p.add_argument("--capital", type=float, default=50000)
    p.add_argument("--max-loss", type=float, default=500, help="INR at the stop (default 1%% of 50,000)")
    p.add_argument("--limit", type=float, default=0.10, help="cost share of the risk to stay under (0.10 = 10%%)")
    p.add_argument("--watchlist", help="optional trader-scanner orb watchlist JSON")
    a = p.parse_args(argv)
    if a.capital <= 0 or a.max_loss <= 0 or not 0 < a.limit < 1:
        p.error("capital and max loss must be positive; limit between 0 and 1")
    text, _ = report(a.capital, a.max_loss, a.limit, a.watchlist)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
