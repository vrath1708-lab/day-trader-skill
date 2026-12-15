"""Deterministic sector-index and configured-universe breadth calculations."""

import market_indicators


class SectorDataError(ValueError):
    pass


def _close_by_date(bars, until=None):
    closes = {}
    for bar in bars:
        day = bar["date"].isoformat()
        if until is None or day <= until:
            closes[day] = bar["c"]
    return closes


def _return(values, lookback):
    if len(values) <= lookback:
        return None
    return (values[-1] / values[-lookback - 1] - 1.0) * 100.0


def _trend(bars, end_date, fast_period, slow_period):
    closes = [bar["c"] for bar in bars if bar["date"].isoformat() <= end_date]
    fast = market_indicators.ema(closes, fast_period)[-1]
    slow = market_indicators.ema(closes, slow_period)[-1]
    if fast is None or slow is None:
        return "insufficient_history"
    if closes[-1] > fast > slow:
        return "uptrend"
    if closes[-1] < fast < slow:
        return "downtrend"
    return "mixed"


def _sector_metric(name, symbol, bars, common_dates, benchmark_values, settings):
    values_by_date = _close_by_date(bars)
    values = [values_by_date[day] for day in common_dates]
    benchmark_returns, sector_returns, relative = {}, {}, {}
    for label, lookback in settings["periods"].items():
        sector_return = _return(values, lookback)
        benchmark_return = _return(benchmark_values, lookback)
        sector_returns[label] = round(sector_return, 2) if sector_return is not None else None
        benchmark_returns[label] = round(benchmark_return, 2) if benchmark_return is not None else None
        relative[label] = (round(sector_return - benchmark_return, 2)
                           if sector_return is not None and benchmark_return is not None else None)
    momentum_change = None
    if len(values) > settings["periods"]["1w"] * 2:
        recent = _return(values, settings["periods"]["1w"])
        prior = (values[-settings["periods"]["1w"]] /
                 values[-settings["periods"]["1w"] * 2] - 1.0) * 100.0
        momentum_change = round(recent - prior, 2)
    trend = _trend(bars, common_dates[-1], settings["ema_fast"], settings["ema_slow"])
    return {
        "name": name,
        "symbol": symbol,
        "status": "ok",
        "performance_pct": sector_returns,
        "benchmark_performance_pct": benchmark_returns,
        "relative_strength_pct": relative,
        "weekly_momentum_change_pp": momentum_change,
        "trend": trend,
        "observation_start": common_dates[0],
        "observation_end": common_dates[-1],
        "observations": len(common_dates),
    }


def _industry_breadth(equity_bars, industries, end_date, fast_period):
    groups = {}
    for symbol, industry in industries.items():
        name = str(industry or "").strip()
        if name:
            groups.setdefault(name, {"members": 0, "observed": 0, "advances": 0,
                                     "declines": 0, "unchanged": 0, "above_ema": 0})
            groups[name]["members"] += 1
            bars = equity_bars.get(symbol) or []
            closes_by_date = _close_by_date(bars, end_date)
            dates = sorted(closes_by_date)
            if end_date not in closes_by_date or len(dates) < fast_period + 1:
                continue
            closes = [closes_by_date[day] for day in dates]
            group = groups[name]
            group["observed"] += 1
            previous, latest = closes[-2], closes[-1]
            group["advances"] += int(latest > previous)
            group["declines"] += int(latest < previous)
            group["unchanged"] += int(latest == previous)
            average = market_indicators.ema(closes, fast_period)[-1]
            if average is not None:
                group["above_ema"] += int(latest > average)
    output = []
    for name in sorted(groups):
        group = groups[name]
        observed = group["observed"]
        output.append({
            "industry": name,
            "members_in_selected_universe": group["members"],
            "observed": observed,
            "coverage_pct": round(100.0 * observed / group["members"], 1),
            "advances": group["advances"],
            "declines": group["declines"],
            "unchanged": group["unchanged"],
            "above_ema_period": fast_period,
            "above_ema_count": group["above_ema"],
            "above_ema_pct": round(100.0 * group["above_ema"] / observed, 1) if observed else None,
        })
    return output


def analyze(index_bars, benchmark_bars, equity_bars, industries, settings, benchmark_symbol="^NSEI",
            index_failures=None):
    """Compare all available sector indexes on one shared set of completed dates."""
    if not benchmark_bars:
        raise SectorDataError("NIFTY 50 benchmark has no complete daily bars")
    maximum_lookback = max(settings["periods"].values())
    benchmark_closes = _close_by_date(benchmark_bars)
    eligible = {
        name: bars for name, bars in index_bars.items()
        if len(bars) > maximum_lookback
    }
    all_dates = set(benchmark_closes)
    for bars in eligible.values():
        all_dates.intersection_update(_close_by_date(bars))
    common_dates = sorted(all_dates)
    if len(common_dates) <= maximum_lookback:
        raise SectorDataError(
            "sector indexes and NIFTY 50 share only %d complete daily observations; need more than %d"
            % (len(common_dates), maximum_lookback))
    benchmark_values = [benchmark_closes[day] for day in common_dates]
    sectors = []
    for name, symbol in settings["indices"].items():
        bars = index_bars.get(name) or []
        if name not in eligible:
            status = "unavailable" if name in (index_failures or {}) else "insufficient_history"
            row = {"name": name, "symbol": symbol, "status": status, "observations": len(bars)}
            if name in (index_failures or {}):
                row["error"] = index_failures[name]
            sectors.append(row)
        else:
            sectors.append(_sector_metric(
                name, symbol, bars, common_dates, benchmark_values, settings))
    ranked = [sector for sector in sectors
              if sector["status"] == "ok" and sector["relative_strength_pct"].get("3m") is not None]
    ranked.sort(key=lambda sector: (-sector["relative_strength_pct"]["3m"], sector["name"]))
    return {
        "source": "Yahoo Finance",
        "benchmark": benchmark_symbol,
        "observation_start": common_dates[0],
        "observation_end": common_dates[-1],
        "periods_in_completed_observations": dict(settings["periods"]),
        "sectors": sectors,
        "leading_sector": ranked[0]["name"] if len(ranked) > 1 else None,
        "lagging_sector": ranked[-1]["name"] if len(ranked) > 1 else None,
        "industry_breadth": _industry_breadth(
            equity_bars, industries, common_dates[-1], settings["ema_fast"]),
        "breadth_universe": "current selected universe, grouped by source Industry; not historical index membership",
        "notes": [
            "All sector index and NIFTY 50 returns use the same common completed observation dates.",
            "Unavailable or insufficient index history is reported and is not filled.",
            "Industry breadth covers only the current selected universe and available member data.",
            "Yahoo index symbols are unofficial public chart identifiers; data may be delayed or corrected.",
        ],
    }
