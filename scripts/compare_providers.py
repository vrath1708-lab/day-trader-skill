"""Compare two providers' candles for the same symbol and dates. Report only.

Two ways to run it:

    # saved chart files (Yahoo-shaped chart JSON, .json or .json.gz), e.g. from two providers
    python3 scripts/compare_providers.py --a yahoo.json --b angelone.json

    # live: fetch the same symbols from two providers (needs each provider's credentials)
    python3 scripts/compare_providers.py --live --a yahoo --b angelone --symbols INFY,TCS \\
        --interval 5m --days 5 --config trader/config.json

It lists, per symbol: bars only one side has, bars whose open, high, low or close
differ by more than --price-tol (percent), volume differences beyond --volume-tol
(percent), and any consistent timestamp offset (one provider labelling bars by
their end, or a timezone slip). It never fills, merges or corrects data, and it
makes no claim about which provider is right.
"""

import argparse
import datetime
import gzip
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import market_config  # noqa: E402
import market_data  # noqa: E402

FIELDS = ("open", "high", "low", "close")


def read_chart(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def bars_of(chart):
    """{utc seconds: {open, high, low, close, volume}} from Yahoo-shaped chart JSON; null closes dropped."""
    try:
        res = chart["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError):
        raise ValueError("not a chart document")
    def at(field, i):
        column = q.get(field) or []
        return column[i] if i < len(column) else None

    out = {}
    for i, t in enumerate(res.get("timestamp") or []):
        row = {f: at(f, i) for f in FIELDS + ("volume",)}
        if row["close"] is None:
            continue
        out[int(t)] = row
    return out


def best_offset(a, b, step, max_steps=4):
    """The shift (seconds, a multiple of step) that lines up the most bars by close; 0 if none is better."""
    if not a or not b or not step:
        return 0, 0
    best, best_hits = 0, -1
    for k in range(-max_steps, max_steps + 1):
        shift = k * step
        hits = sum(1 for t, row in a.items()
                   if (t + shift) in b and _close(row["close"], b[t + shift]["close"], 0.0001))
        if hits > best_hits or (hits == best_hits and abs(shift) < abs(best)):
            best, best_hits = shift, hits
    return best, best_hits


def _close(x, y, tol):
    if x is None or y is None:
        return x is y
    base = max(abs(x), abs(y), 1e-9)
    return abs(x - y) / base <= tol


def compare(chart_a, chart_b, price_tol_pct=0.1, volume_tol_pct=5.0, step=None, limit=10):
    a, b = bars_of(chart_a), bars_of(chart_b)
    if step is None:
        stamps = sorted(a) or sorted(b)
        gaps = [y - x for x, y in zip(stamps, stamps[1:]) if y > x]
        step = min(gaps) if gaps else 0
    shift, shift_hits = best_offset(a, b, step)
    common = sorted(set(a) & set(b))
    only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    price_diffs, volume_diffs = [], []
    for t in common:
        for f in FIELDS:
            if not _close(a[t][f], b[t][f], price_tol_pct / 100.0):
                price_diffs.append((t, f, a[t][f], b[t][f]))
        va, vb = a[t]["volume"], b[t]["volume"]
        if va is not None and vb is not None and not _close(float(va), float(vb), volume_tol_pct / 100.0):
            volume_diffs.append((t, va, vb))
    aligned_now = sum(1 for t in common if _close(a[t]["close"], b[t]["close"], 0.0001))
    return {
        "bars_a": len(a), "bars_b": len(b), "common": len(common),
        "only_a": only_a, "only_b": only_b,
        "price_diffs": price_diffs, "volume_diffs": volume_diffs,
        "step_seconds": step,
        "suggested_offset_seconds": shift if shift and shift_hits > aligned_now else 0,
        "limit": limit,
    }


def _when(t, config):
    utc = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).replace(tzinfo=None)
    return market_config.to_local(utc, config).strftime("%Y-%m-%d %H:%M")


def report(symbol, r, name_a, name_b, config):
    lim = r["limit"]
    lines = ["%s: %s %d bars, %s %d bars, %d in common." % (symbol, name_a, r["bars_a"], name_b, r["bars_b"],
                                                          r["common"])]
    for label, items in (("only in " + name_a, r["only_a"]), ("only in " + name_b, r["only_b"])):
        if items:
            lines.append("  %d bars %s: %s%s" % (len(items), label, ", ".join(_when(t, config) for t in items[:lim]),
                                                 " ..." if len(items) > lim else ""))
    if r["price_diffs"]:
        lines.append("  %d price differences beyond tolerance, first %d:" % (len(r["price_diffs"]),
                                                                            min(lim, len(r["price_diffs"]))))
        for t, f, x, y in r["price_diffs"][:lim]:
            lines.append("    %s %-5s %s %s vs %s %s" % (_when(t, config), f, name_a, x, name_b, y))
    if r["volume_diffs"]:
        lines.append("  %d volume differences beyond tolerance, first %d:" % (len(r["volume_diffs"]),
                                                                             min(lim, len(r["volume_diffs"]))))
        for t, x, y in r["volume_diffs"][:lim]:
            lines.append("    %s volume %s %s vs %s %s" % (_when(t, config), name_a, x, name_b, y))
    if r["suggested_offset_seconds"]:
        lines.append("  TIMESTAMP OFFSET: %s's bars line up best shifted by %+d minutes: check whether one "
                     "provider labels bars by their end." % (name_b, -r["suggested_offset_seconds"] // 60))
    if not (r["only_a"] or r["only_b"] or r["price_diffs"] or r["volume_diffs"] or r["suggested_offset_seconds"]):
        lines.append("  No differences beyond tolerance.")
    return lines


def fetch_live(name, symbol, interval, days, config, yahoo_get=None):
    provider = market_data.broker_provider(interval, days, config, name)
    if provider is not None:
        return json.loads(provider.fetch(symbol).text)
    if yahoo_get is None:
        import time
        import urllib.request
        import market_cache
        import market_yahoo

        def open_url(url):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8", "replace")

        def yahoo_get(path):
            return market_yahoo.get(path, open_url, time.sleep, market_data.ProviderError,
                                    market_cache.CACHE_DIR, 5.0)
    return json.loads(yahoo_get("/v8/finance/chart/%s?range=%dd&interval=%s" % (
        market_config.yahoo_url_symbol(symbol, config), days, interval)))


def main(argv=None, fetch=None):
    ap = argparse.ArgumentParser(description="Compare two providers' candles. Report only.")
    ap.add_argument("--a", required=True, help="a chart file, or with --live a provider name")
    ap.add_argument("--b", required=True, help="a chart file, or with --live a provider name")
    ap.add_argument("--live", action="store_true", help="fetch from the two named providers")
    ap.add_argument("--symbols", default="", help="with --live: comma-separated symbols")
    ap.add_argument("--interval", default="5m")
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--symbol", default=None, help="file mode: the symbol name for the report")
    ap.add_argument("--price-tol", type=float, default=0.1, help="percent (default 0.1)")
    ap.add_argument("--volume-tol", type=float, default=5.0, help="percent (default 5)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        config = (market_config.load_config(a.config) if os.path.exists(a.config)
                  else market_config.configure({"market": "IN"}))
    except market_config.MarketConfigError as exc:
        print("compare_providers.py: %s" % exc, file=sys.stderr)
        return 1
    pairs = []
    try:
        if a.live:
            for name in (a.a, a.b):
                market_config.check_provider(name, config.get("market"), "--a/--b")
            symbols = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
            if not symbols:
                raise ValueError("--live needs --symbols")
            get = fetch or fetch_live
            for s in symbols:
                pairs.append((s, a.a, a.b, get(a.a, s, a.interval, a.days, config),
                              get(a.b, s, a.interval, a.days, config)))
        else:
            pairs.append((a.symbol or os.path.basename(a.a).split(".")[0], os.path.basename(a.a),
                          os.path.basename(a.b), read_chart(a.a), read_chart(a.b)))
    except (OSError, ValueError, market_data.ProviderError, market_config.MarketConfigError) as exc:
        print("compare_providers.py: %s" % exc, file=sys.stderr)
        return 1
    out, docs = [], {}
    for symbol, na, nb, ca, cb in pairs:
        try:
            r = compare(ca, cb, a.price_tol, a.volume_tol)
        except ValueError as exc:
            print("compare_providers.py: %s: %s" % (symbol, exc), file=sys.stderr)
            return 1
        docs[symbol] = r
        out += report(symbol, r, na, nb, config)
    if a.json:
        print(json.dumps(docs, indent=2))
    else:
        print("\n".join(out))
        print("Report only: nothing was filled, merged or corrected, and neither provider is assumed right.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
