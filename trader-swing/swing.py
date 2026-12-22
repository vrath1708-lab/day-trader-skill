#!/usr/bin/env python3
"""Rule-based, non-executing multi-timeframe market scanner."""

import argparse
import csv
import datetime
import importlib.util
import json
import math
import os
import sys
import time
from urllib.parse import quote

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import market_config
import market_data
import market_indicators
import market_sectors
import trade_scoring

_SCANNER_PATH = os.path.join(_ROOT, "trader-scanner", "scan.py")
_SCANNER_SPEC = importlib.util.spec_from_file_location("_trader_swing_scanner", _SCANNER_PATH)
if _SCANNER_SPEC is None or _SCANNER_SPEC.loader is None:
    raise RuntimeError("could not load shared Yahoo chart helpers from %s" % _SCANNER_PATH)
_SCANNER = importlib.util.module_from_spec(_SCANNER_SPEC)
_SCANNER_SPEC.loader.exec_module(_SCANNER)

EPOCH = datetime.datetime(1970, 1, 1)
BAR_SECONDS = {"1d": None, "60m": 3600}
TIMEFRAMES = {
    "daily": ("1d", "history_period"),
    "weekly": ("1d", "weekly_period"),
    "4h": ("60m", "four_hour_period"),
    "1h": ("60m", "intraday_period"),
}
DAILY_BASED = ("daily", "weekly")
HOURLY_BASED = ("1h", "4h")
FOUR_HOUR_SLOTS = 4


class SwingError(ValueError):
    """Swing scanner input or market-data error."""


def _utc_now():
    """The real clock, naive UTC (tests may replace this)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def parse_as_of(value, config):
    if not value:
        utc = _utc_now()
        return utc, market_config.to_local(utc, config)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        raise SwingError('--as-of wants ISO time, for example "2026-10-20 16:00"')
    if parsed.tzinfo is None:
        utc = market_config.to_utc(parsed, config)
    else:
        utc = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    real = _utc_now()
    if utc > real + datetime.timedelta(minutes=1):
        raise SwingError("--as-of %s is later than the real clock (%s %s): a future --as-of would read the "
                         "bar still in progress as a finished one. Leave --as-of out, or give a time that "
                         "has passed." % (market_config.to_local(utc, config).strftime("%Y-%m-%d %H:%M"),
                                          market_config.to_local(real, config).strftime("%Y-%m-%d %H:%M"),
                                          config.get("timezone_label", "")))
    return utc, market_config.to_local(utc, config)


def _number(value, label, allow_none=False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool):
        raise SwingError("%s must be a finite number" % label)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SwingError("%s must be a finite number" % label)
    if not math.isfinite(number):
        raise SwingError("%s must be a finite number" % label)
    return number


def validate_swing_config(config):
    settings = config.get("swing")
    if not isinstance(settings, dict):
        raise SwingError("market config swing settings must be an object")
    for key in ("history_period", "intraday_period", "weekly_period", "four_hour_period",
                "benchmark"):
        if not isinstance(settings.get(key), str) or not settings[key].strip():
            raise SwingError("market config swing.%s must be a non-empty string" % key)
    for key in ("min_history_bars", "relative_strength_bars", "max_symbols",
                "fundamental_max_age_days"):
        value = settings.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise SwingError("market config swing.%s must be a positive integer" % key)
    periods = settings.get("indicator_periods")
    period_names = ("ema_fast", "ema_mid", "ema_slow", "rsi", "macd_fast", "macd_slow",
                    "macd_signal", "volume", "atr", "weekly_fast", "weekly_slow")
    if not isinstance(periods, dict) or set(periods) != set(period_names):
        raise SwingError("swing.indicator_periods must define " + ", ".join(period_names))
    for name in period_names:
        value = periods[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise SwingError("swing.indicator_periods.%s must be a positive integer" % name)
    if periods["macd_fast"] >= periods["macd_slow"]:
        raise SwingError("swing.indicator_periods.macd_fast must be shorter than macd_slow")
    required_history = max(
        periods["ema_slow"], periods["macd_slow"] + periods["macd_signal"] - 1,
        periods["rsi"] + 1, periods["volume"] + 1, periods["atr"],
        settings["relative_strength_bars"] + 1)
    if settings["min_history_bars"] < required_history:
        raise SwingError("swing.min_history_bars must cover the longest configured indicator warmup (%d)"
                         % required_history)
    for key in ("momentum_rsi_penalty_per_point", "relative_strength_score_per_pct",
                "relative_volume_score_cap"):
        if _number(settings.get(key), "swing.%s" % key) <= 0:
            raise SwingError("swing.%s must be a positive finite number" % key)
    _number(settings.get("momentum_rsi_target"), "swing.momentum_rsi_target")
    minimum_volume = _number(settings.get("min_average_volume"), "swing.min_average_volume")
    if minimum_volume < 0:
        raise SwingError("swing.min_average_volume must be non-negative")
    if not isinstance(settings.get("fundamentals_file"), str):
        raise SwingError("swing.fundamentals_file must be a string")
    weights = settings.get("score_weights")
    expected = ("trend", "momentum", "relative_strength", "volume", "fundamentals")
    if not isinstance(weights, dict) or set(weights) != set(expected):
        raise SwingError("swing.score_weights must define trend, momentum, relative_strength, volume, fundamentals")
    if any(_number(weights[key], "swing.score_weights.%s" % key) < 0 for key in expected):
        raise SwingError("swing score weights must be non-negative")
    if sum(float(weights[key]) for key in expected) <= 0:
        raise SwingError("at least one swing score weight must be positive")
    thresholds = settings.get("fundamental_thresholds")
    required = ("roe_pct_min", "revenue_growth_yoy_pct_min", "debt_equity_max", "pe_ratio_max")
    if not isinstance(thresholds, dict) or any(key not in thresholds for key in required):
        raise SwingError("swing.fundamental_thresholds must define " + ", ".join(required))
    for key in required:
        _number(thresholds[key], "swing.fundamental_thresholds.%s" % key)
    return settings


def _local_datetime(timestamp, config):
    try:
        seconds = _number(timestamp, "Yahoo timestamp")
        return market_config.to_local(EPOCH + datetime.timedelta(seconds=seconds), config)
    except (OverflowError, OSError, TypeError, ValueError) as exc:
        raise SwingError("Yahoo returned an invalid timestamp: %s" % exc)


def normalize_bars(series, symbol, config, as_of_utc, as_of_local, timeframe):
    """Validate quote arrays and retain only complete bars knowable by the cutoff.

    Weekly input uses the daily rules. 4h input uses the hourly rules, but also
    keeps the session's short closing candle (for example NSE 15:15-15:30) once
    the session has closed, so that 4h blocks can end at the real close."""
    if timeframe not in TIMEFRAMES:
        raise SwingError("timeframe must be one of: %s" % ", ".join(TIMEFRAMES))
    timestamps = series.get("t")
    if not isinstance(timestamps, list) or not timestamps:
        raise SwingError("%s has no timestamped Yahoo bars" % symbol)
    columns = {key: series.get(key) for key in ("o", "h", "l", "c", "v")}
    if any(not isinstance(values, list) or len(values) != len(timestamps)
           for values in columns.values()):
        raise SwingError("%s has missing or misaligned OHLCV arrays" % symbol)
    interval = BAR_SECONDS["60m"] if timeframe in HOURLY_BASED else None
    bars = []
    seen = set()
    for index, timestamp in enumerate(timestamps):
        timestamp_seconds = _number(timestamp, "%s timestamp[%d]" % (symbol, index))
        if not timestamp_seconds.is_integer():
            raise SwingError("%s timestamp[%d] must have whole-second precision" % (symbol, index))
        if timestamp_seconds > (as_of_utc - EPOCH).total_seconds():
            continue
        local = _local_datetime(timestamp, config)
        day = local.date()
        end_local = None
        if timeframe in DAILY_BASED:
            close_time = market_config.parse_time(config["close_time"], "close_time")
            if day == as_of_local.date() and as_of_local.time() < close_time:
                continue
            key = day.isoformat()
        else:
            bounds = market_config.session(day, config)
            if bounds is None:
                note = market_config.calendar_note(day, config)
                if day.weekday() < 5 and note:
                    raise SwingError("%s: cannot validate %s intraday sessions: %s"
                                     % (symbol, day.isoformat(), note))
                continue
            opening, closing = bounds
            if local.time() < opening or local.time() >= closing:
                continue
            if local.second or local.microsecond or (
                    local.hour * 60 + local.minute - (opening.hour * 60 + opening.minute)) % 60 != 0:
                # Yahoo's live tick (like 13:38:31) or any bar off the 60-minute grid: never a candle
                continue
            end_local = local + datetime.timedelta(seconds=interval)
            if end_local.time() > closing or end_local.date() != day:
                if timeframe != "4h":
                    continue
                end_local = datetime.datetime.combine(day, closing)
            if market_config.to_utc(end_local, config) > as_of_utc:
                continue
            key = int(timestamp)
        if key in seen:
            raise SwingError("%s has duplicate bars for %s" % (symbol, key))
        seen.add(key)
        row = {}
        for field in ("o", "h", "l", "c"):
            row[field] = _number(columns[field][index], "%s %s[%d]" % (symbol, field, index),
                                 allow_none=True)
        row["v"] = _number(columns["v"][index], "%s volume[%d]" % (symbol, index),
                           allow_none=True)
        if any(row[field] is None for field in ("o", "h", "l", "c")):
            continue
        if min(row[field] for field in ("o", "h", "l", "c")) <= 0:
            raise SwingError("%s has non-positive OHLC prices at %s" % (symbol, key))
        if row["h"] < max(row["o"], row["c"]) or row["l"] > min(row["o"], row["c"]) \
                or row["h"] < row["l"]:
            raise SwingError("%s has inconsistent OHLC prices at %s" % (symbol, key))
        if row["v"] is not None and row["v"] < 0:
            raise SwingError("%s has negative volume at %s" % (symbol, key))
        if timeframe in HOURLY_BASED and row["v"] == 0 and row["h"] > row["l"]:
            # A candle whose price moved cannot have traded zero shares; Yahoo
            # reports 0 for many NSE 09:15 candles. Treat it as missing, not zero.
            row["v"] = None
        row["date"] = day
        row["timestamp"] = int(timestamp)
        row["local_time"] = local
        row["key"] = key
        if end_local is not None:
            row["end_local"] = end_local
        bars.append(row)
    bars.sort(key=lambda bar: bar["timestamp"])
    return bars


def aggregate_weekly(bars, as_of_local, config):
    """Aggregate only completed ISO weeks; never carry the current partial week forward."""
    grouped = {}
    for bar in bars:
        day = bar["date"]
        iso = day.isocalendar()
        key = (iso[0], iso[1])
        group = grouped.setdefault(key, {
            "date": day, "o": bar["o"], "h": bar["h"], "l": bar["l"],
            "c": bar["c"], "v": 0.0, "timestamp": bar["timestamp"], "key": key,
        })
        if bar["timestamp"] < group["timestamp"]:
            group["timestamp"], group["o"] = bar["timestamp"], bar["o"]
        group["h"] = max(group["h"], bar["h"])
        group["l"] = min(group["l"], bar["l"])
        if bar["timestamp"] >= group["timestamp"]:
            group["c"] = bar["c"]
        if bar["v"] is not None:
            group["v"] += bar["v"]
    current_iso = as_of_local.date().isocalendar()
    current_key = (current_iso[0], current_iso[1])
    week_is_closed = (as_of_local.weekday() >= 5 or
                      (as_of_local.weekday() == 4 and
                       as_of_local.time() >= market_config.parse_time(config["close_time"])))
    current_week_complete = False
    if week_is_closed and current_key in grouped:
        monday = as_of_local.date() - datetime.timedelta(days=as_of_local.weekday())
        expected_sessions = [
            monday + datetime.timedelta(days=offset)
            for offset in range(5)
            if market_config.session(monday + datetime.timedelta(days=offset), config) is not None
        ]
        latest_observed = max(
            bar["date"] for bar in bars
            if bar["date"].isocalendar()[:2] == current_key)
        current_week_complete = bool(expected_sessions) and latest_observed >= max(expected_sessions)
    output = []
    for key in sorted(grouped):
        if key == current_key and not current_week_complete:
            continue
        output.append(grouped[key])
    return output


def _session_slots(day, config):
    """Expected hourly candle starts for one session: open, open+1h, ... before the close."""
    bounds = market_config.session(day, config)
    if bounds is None:
        return []
    opening, closing = bounds
    start = datetime.datetime.combine(day, opening)
    close = datetime.datetime.combine(day, closing)
    slots = []
    while start < close:
        slots.append(start)
        start += datetime.timedelta(hours=1)
    return slots


def aggregate_four_hour(bars, config, as_of_local):
    """Group hourly candles into session-anchored 4h blocks.

    Each session is split from its open into blocks of four hourly slots; the
    last block of a session is shorter when the session is not a multiple of
    four hours (NSE 13:15-15:30, NYSE 13:30-16:00). A closed session is used
    only when every expected hourly candle is present; otherwise the whole
    session is skipped and its date reported, so no block is built from a gap.
    For a session still in progress, finished blocks are kept up to the first
    incomplete one. Returns (blocks, skipped_session_dates)."""
    by_day = {}
    for bar in bars:
        by_day.setdefault(bar["date"], {})[bar["local_time"]] = bar
    blocks, skipped = [], []
    for day in sorted(by_day):
        observed = by_day[day]
        slots = _session_slots(day, config)
        if not slots:
            skipped.append(day.isoformat())
            continue
        session_close = datetime.datetime.combine(day, market_config.session(day, config)[1])
        closed = as_of_local >= session_close
        if closed and any(slot not in observed for slot in slots):
            skipped.append(day.isoformat())
            continue
        for offset in range(0, len(slots), FOUR_HOUR_SLOTS):
            group_slots = slots[offset:offset + FOUR_HOUR_SLOTS]
            if any(slot not in observed for slot in group_slots):
                break
            group = [observed[slot] for slot in group_slots]
            end_local = group[-1].get("end_local") or (
                group[-1]["local_time"] + datetime.timedelta(hours=1))
            if end_local > as_of_local:
                break
            volumes = [bar["v"] for bar in group]
            blocks.append({
                "date": day,
                "o": group[0]["o"],
                "h": max(bar["h"] for bar in group),
                "l": min(bar["l"] for bar in group),
                "c": group[-1]["c"],
                "v": None if any(volume is None for volume in volumes) else sum(volumes),
                "timestamp": group[0]["timestamp"],
                "local_time": group[0]["local_time"],
                "end_local": end_local,
                "key": group[0]["key"],
                "hours": len(group),
            })
    return blocks, skipped


def prepare_bars(series, symbol, config, as_of_utc, as_of_local, timeframe):
    """Normalized bars for the requested timeframe, plus skipped session dates (4h only)."""
    bars = normalize_bars(series, symbol, config, as_of_utc, as_of_local, timeframe)
    if timeframe == "weekly":
        return aggregate_weekly(bars, as_of_local, config), []
    if timeframe == "4h":
        return aggregate_four_hour(bars, config, as_of_local)
    return bars, []


def relative_strength(bars, benchmark, lookback):
    stock_by_key = {bar["key"]: bar["c"] for bar in bars}
    market_by_key = {bar["key"]: bar["c"] for bar in benchmark}
    common = sorted(set(stock_by_key) & set(market_by_key))
    if len(common) <= lookback:
        return None
    start, end = common[-lookback - 1], common[-1]
    stock_return = stock_by_key[end] / stock_by_key[start] - 1.0
    market_return = market_by_key[end] / market_by_key[start] - 1.0
    return (stock_return - market_return) * 100.0


def _fundamental_component(row, thresholds):
    if row is None:
        return None
    checks = []
    rules = (
        ("roe_pct", "roe_pct_min", lambda value, limit: value >= limit),
        ("revenue_growth_yoy_pct", "revenue_growth_yoy_pct_min", lambda value, limit: value >= limit),
        ("debt_equity", "debt_equity_max", lambda value, limit: value <= limit),
        ("pe_ratio", "pe_ratio_max", lambda value, limit: 0 <= value <= limit),
    )
    for field, threshold, predicate in rules:
        value = row.get(field)
        if value is not None:
            checks.append(100.0 if predicate(value, thresholds[threshold]) else 0.0)
    return sum(checks) / len(checks) if checks else None


def score_components(bars, benchmark, settings, fundamentals=None):
    closes = [bar["c"] for bar in bars]
    highs = [bar["h"] for bar in bars]
    lows = [bar["l"] for bar in bars]
    volumes = [bar["v"] for bar in bars]
    periods = settings["indicator_periods"]
    ema_fast = market_indicators.ema(closes, periods["ema_fast"])[-1]
    ema_mid = market_indicators.ema(closes, periods["ema_mid"])[-1]
    ema_slow = market_indicators.ema(closes, periods["ema_slow"])[-1]
    rsi = market_indicators.latest_rsi(closes, periods["rsi"])
    macd = market_indicators.macd(
        closes, periods["macd_fast"], periods["macd_slow"], periods["macd_signal"])
    macd_line, macd_signal = macd["macd"][-1], macd["signal"][-1]
    average_volume = market_indicators.volume_average(volumes, periods["volume"])[-1]
    relative_volume = market_indicators.relative_volume(volumes, periods["volume"])[-1]
    atr_percent = market_indicators.atr_percent(
        [{"high": high, "low": low, "close": close} for high, low, close in zip(highs, lows, closes)],
        periods["atr"]
    )[-1]
    rs = relative_strength(bars, benchmark, settings["relative_strength_bars"])
    if any(value is None for value in (ema_fast, ema_mid, ema_slow, rsi, macd_line, macd_signal, rs)):
        raise SwingError("insufficient aligned history for configured indicators or benchmark")
    trend = (sum((closes[-1] > ema_fast, ema_fast > ema_mid, ema_mid > ema_slow)) / 3.0) * 100.0
    rsi_score = max(0.0, 100.0 - abs(rsi - settings["momentum_rsi_target"]) *
                    settings["momentum_rsi_penalty_per_point"])
    momentum = (rsi_score + (100.0 if macd_line > macd_signal else 0.0)) / 2.0
    rs_score = max(0.0, min(100.0, 50.0 + rs * settings["relative_strength_score_per_pct"]))
    volume_score = (max(0.0, min(100.0, relative_volume * 100.0 /
                                 settings["relative_volume_score_cap"]))
                    if relative_volume is not None else None)
    fundamental_score = _fundamental_component(
        fundamentals, settings["fundamental_thresholds"])
    components = {
        "trend": trend,
        "momentum": momentum,
        "relative_strength": rs_score,
        "volume": volume_score,
        "fundamentals": fundamental_score,
    }
    weights = settings["score_weights"]
    try:
        scored = trade_scoring.score(components, weights)
    except trade_scoring.ScoringError as exc:
        raise SwingError(str(exc))
    if scored["score"] is None:
        raise SwingError("no configured swing score components are available")
    return {
        "score": scored["score"],
        "score_breakdown": scored["score_breakdown"],
        "weights_used": scored["weights_used"],
        "score_interpretation": scored["interpretation"],
        "relative_strength_pct": round(rs, 2),
        "rsi": round(rsi, 1),
        "ema_fast": round(ema_fast, 2),
        "ema_mid": round(ema_mid, 2),
        "ema_slow": round(ema_slow, 2),
        "indicator_periods": dict(periods),
        "macd": round(macd_line, 4),
        "macd_signal": round(macd_signal, 4),
        "atr_pct": round(atr_percent, 2) if atr_percent is not None else None,
        "average_volume": round(average_volume, 1) if average_volume is not None else None,
        "relative_volume": round(relative_volume, 2) if relative_volume is not None else None,
    }


def load_fundamentals(path, as_of_date, max_age_days):
    if not path:
        return {}, "unavailable: no fundamentals CSV configured"
    if not os.path.isfile(path):
        raise SwingError("fundamentals CSV does not exist: %s" % path)
    numeric_fields = ("roe_pct", "revenue_growth_yoy_pct", "debt_equity", "pe_ratio")
    output = {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = {str(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
            normalized_columns = [str(name or "").strip().lower() for name in (reader.fieldnames or [])]
            if len(normalized_columns) != len(set(normalized_columns)):
                raise SwingError("fundamentals CSV has duplicate column names")
            required = ("symbol", "as_of", "source")
            missing = [field for field in required if field not in columns]
            if missing:
                raise SwingError("fundamentals CSV is missing columns: %s" % ", ".join(missing))
            for line, row in enumerate(reader, 2):
                symbol = (row.get(columns["symbol"]) or "").strip().upper()
                if not symbol:
                    raise SwingError("fundamentals CSV line %d has no symbol" % line)
                if symbol in output:
                    raise SwingError("fundamentals CSV has duplicate symbol %s" % symbol)
                source = (row.get(columns["source"]) or "").strip()
                try:
                    report_date = datetime.date.fromisoformat((row.get(columns["as_of"]) or "").strip())
                except ValueError:
                    raise SwingError("fundamentals CSV line %d needs an ISO as_of date" % line)
                if not source:
                    raise SwingError("fundamentals CSV line %d needs a source" % line)
                if report_date > as_of_date:
                    raise SwingError("fundamentals CSV line %d is dated after the analysis cutoff" % line)
                if (as_of_date - report_date).days > max_age_days:
                    output[symbol] = {"status": "stale", "as_of": report_date.isoformat(), "source": source}
                    continue
                entry = {"status": "provided", "as_of": report_date.isoformat(), "source": source}
                for field in numeric_fields:
                    key = columns.get(field)
                    raw = (row.get(key) or "").strip() if key else ""
                    entry[field] = _number(raw or None, "fundamentals %s on line %d" % (field, line),
                                           allow_none=not raw)
                    if field == "debt_equity" and entry[field] is not None and entry[field] < 0:
                        raise SwingError("fundamentals debt_equity must be non-negative on line %d" % line)
                output[symbol] = entry
    except (OSError, UnicodeError, csv.Error) as exc:
        raise SwingError("could not read fundamentals CSV %s: %s" % (path, exc))
    return output, os.path.basename(path)


def yahoo_chart_path(symbol, interval, period, config):
    yahoo_symbol = symbol if symbol.startswith("^") else market_config.yahoo_symbol(symbol, config)
    return "/v8/finance/chart/%s?range=%s&interval=%s" % (
        quote(yahoo_symbol, safe="-"), quote(period, safe=""), quote(interval, safe=""))


def fetch_chart(symbol, interval, period, config):
    try:
        result = market_data.fetch_text(
            symbol, interval, market_data.period_days(period),
            lambda: _SCANNER.yahoo_get(yahoo_chart_path(symbol, interval, period, config)),
            config, yahoo_errors=(_SCANNER.ScanError, ValueError))
        return _SCANNER.parse_chart(result.text, symbol)
    except (market_data.ProviderError, _SCANNER.ScanError, ValueError) as exc:
        raise SwingError(str(exc))


def _read_symbols(value, config):
    if value is not None:
        symbols = [item.strip().upper() for item in value.replace(",", " ").split() if item.strip()]
        if not symbols:
            raise SwingError("--symbols is empty; give tickers like INFY,TCS, or leave --symbols out "
                             "to scan the configured universe")
    else:
        path = market_config.bundled_path(config.get("universe_file") or
                                          (_SCANNER.DEFAULT_UNIVERSE if config["market"] == "US" else None))
        if not path:
            raise SwingError("no universe_file is configured; pass --symbols or set it in trader/config.json")
        try:
            symbols = _SCANNER.symbols_from_file(path)
        except _SCANNER.ScanError as exc:
            if config["market"] == "US":
                raise SwingError("%s; for US, first run `python3 trader-scanner/scan.py universe` "
                                 "or pass --symbols" % exc)
            raise SwingError(str(exc))
    result = []
    for symbol in symbols:
        base = market_config.base_symbol(symbol, config)
        if base not in result:
            result.append(base)
    if not result:
        raise SwingError("no symbols were selected")
    return result


def _industry_map(path, config, symbols):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = {str(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
            if "symbol" not in columns or "industry" not in columns:
                return {}
            selected = set(symbols)
            industries = {}
            for line, row in enumerate(reader, 2):
                symbol = market_config.base_symbol(row.get(columns["symbol"]) or "", config)
                industry = (row.get(columns["industry"]) or "").strip()
                if symbol in selected and industry:
                    prior = industries.get(symbol)
                    if prior and prior != industry:
                        raise SwingError("universe CSV line %d conflicts on industry for %s" % (line, symbol))
                    industries[symbol] = industry
    except (OSError, UnicodeError, csv.Error, market_config.MarketConfigError) as exc:
        raise SwingError("could not read industry metadata from %s: %s" % (path, exc))
    return industries


def _sector_rotation(data, symbols, config, settings, as_of_utc, as_of_local, timeframe,
                     offline, pause):
    if config["market"] != "IN":
        raise SwingError("--sector-rotation is available only for the India market")
    benchmark_symbol = "^NSEI"
    interval, period = "1d", settings["history_period"]

    def normalized_chart(symbol, source_data=None):
        series = (source_data or {}).get(symbol)
        if series is None and not offline:
            series = fetch_chart(symbol, interval, period, config)
        if series is None:
            return None
        return normalize_bars(series, symbol, config, as_of_utc, as_of_local, "daily")

    benchmark_bars = normalized_chart(benchmark_symbol, data)
    if not benchmark_bars:
        raise SwingError("sector rotation requires complete daily NIFTY 50 data (%s)" % benchmark_symbol)
    index_bars, index_failures = {}, {}
    for index, (name, symbol) in enumerate(config["sector_rotation"]["indices"].items()):
        if index and pause:
            time.sleep(pause)
        try:
            bars = normalized_chart(symbol, data)
            if bars is None:
                index_failures[name] = "offline data does not include %s" % symbol
            else:
                index_bars[name] = bars
        except SwingError as exc:
            index_failures[name] = str(exc)
    daily_data = data
    equity_failures = {}
    if timeframe not in DAILY_BASED:
        if offline:
            daily_data = {}
        else:
            daily_data, equity_failures = _fetch_symbols(
                symbols, settings, "daily", config, pause)
    industries = _industry_map(market_config.bundled_path(config.get("universe_file")), config, symbols)
    equity_bars = {}
    for symbol in symbols:
        series = daily_data.get(symbol)
        if not series:
            equity_failures.setdefault(symbol, "no daily chart data for breadth")
            continue
        try:
            equity_bars[symbol] = normalize_bars(
                series, symbol, config, as_of_utc, as_of_local, "daily")
        except SwingError as exc:
            equity_failures[symbol] = str(exc)
    try:
        result = market_sectors.analyze(
            index_bars, benchmark_bars, equity_bars, industries,
            config["sector_rotation"], benchmark_symbol, index_failures)
    except market_sectors.SectorDataError as exc:
        raise SwingError(str(exc))
    result["breadth_members_requested"] = len(symbols)
    result["breadth_data_failures"] = equity_failures
    result["industry_metadata_source"] = (
        os.path.basename(config.get("universe_file") or "") if industries else "unavailable")
    return result


def analyze(data, symbols, benchmark_data, config, as_of_utc, as_of_local,
            timeframe="daily", fundamentals=None):
    settings = validate_swing_config(config)
    if timeframe not in TIMEFRAMES:
        raise SwingError("timeframe must be one of: %s" % ", ".join(TIMEFRAMES))
    benchmark_symbol = settings["benchmark"]
    interval, _ = TIMEFRAMES[timeframe]
    benchmark_series = benchmark_data.get(benchmark_symbol)
    if not benchmark_series:
        raise SwingError("benchmark %s has no data; relative strength cannot be calculated"
                         % benchmark_symbol)
    benchmark_bars, benchmark_skipped = prepare_bars(
        benchmark_series, benchmark_symbol, config, as_of_utc, as_of_local, timeframe)
    minimum_history = settings["min_history_bars"]
    if len(benchmark_bars) < max(minimum_history, settings["relative_strength_bars"] + 1):
        raise SwingError("benchmark %s has only %d complete %s bars; need at least %d"
                         % (benchmark_symbol, len(benchmark_bars), timeframe,
                            max(minimum_history, settings["relative_strength_bars"] + 1)))
    candidates, failures = [], {}
    for symbol in symbols:
        series = data.get(symbol)
        if not series:
            failures[symbol] = "no Yahoo chart data"
            continue
        try:
            bars, skipped_sessions = prepare_bars(
                series, symbol, config, as_of_utc, as_of_local, timeframe)
            if len(bars) < minimum_history:
                raise SwingError("only %d complete %s bars; need %d"
                                 % (len(bars), timeframe, minimum_history))
            average_volume = market_indicators.volume_average(
                [bar["v"] for bar in bars], settings["indicator_periods"]["volume"])[-1]
            volume_floor = float(settings["min_average_volume"])
            if volume_floor > 0 and average_volume is None:
                raise SwingError("20-bar average volume is unavailable for configured minimum")
            if average_volume is not None and average_volume < volume_floor:
                raise SwingError("20-bar average volume is below configured minimum")
            latest = bars[-1]
            fundamental = (fundamentals or {}).get(symbol)
            valid_fundamental = fundamental if fundamental and fundamental.get("status") == "provided" else None
            metrics = score_components(bars, benchmark_bars, settings, valid_fundamental)
            weekly_trend = None
            weekly_ema_fast = weekly_ema_slow = None
            # weekly mode already scores completed weekly bars; other modes roll their bars up to weeks
            weekly_bars = bars if timeframe == "weekly" else aggregate_weekly(bars, as_of_local, config)
            if weekly_bars:
                weekly_closes = [bar["c"] for bar in weekly_bars]
                periods = settings["indicator_periods"]
                weekly_ema_fast = market_indicators.ema(weekly_closes, periods["weekly_fast"])[-1]
                weekly_ema_slow = market_indicators.ema(weekly_closes, periods["weekly_slow"])[-1]
            if weekly_ema_fast is not None and weekly_ema_slow is not None:
                weekly_trend = ("up" if weekly_closes[-1] > weekly_ema_fast > weekly_ema_slow else
                                "mixed" if weekly_closes[-1] > weekly_ema_slow or
                                weekly_ema_fast > weekly_ema_slow
                                else "down")
            candidate = {
                "symbol": symbol,
                "score": metrics["score"],
                "score_breakdown": metrics["score_breakdown"],
                "weights_used": metrics["weights_used"],
                "timeframe": timeframe,
                "history_bars": len(bars),
                "close": round(latest["c"], 2),
                "bar_date": latest["date"].isoformat(),
                "relative_strength_pct": metrics["relative_strength_pct"],
                "rsi": metrics["rsi"],
                "ema_fast": metrics["ema_fast"],
                "ema_mid": metrics["ema_mid"],
                "ema_slow": metrics["ema_slow"],
                "indicator_periods": metrics["indicator_periods"],
                "macd": metrics["macd"],
                "macd_signal": metrics["macd_signal"],
                "atr_pct": metrics["atr_pct"],
                "average_volume": metrics["average_volume"],
                "relative_volume": metrics["relative_volume"],
                "weekly_trend": weekly_trend,
                "fundamentals": ({
                    "status": fundamental.get("status"),
                    "as_of": fundamental.get("as_of"),
                    "source": fundamental.get("source"),
                    "values": ({
                        field: fundamental.get(field)
                        for field in ("roe_pct", "revenue_growth_yoy_pct", "debt_equity", "pe_ratio")
                    } if fundamental.get("status") == "provided" else None),
                } if fundamental else {
                    "status": "unavailable" if not fundamentals else "not_supplied",
                    "as_of": None,
                    "source": None,
                    "values": None,
                }),
            }
            candidate["_last_ts"] = latest.get("timestamp", 0)
            candidate["_last_label"] = (latest["date"].isoformat() if timeframe in DAILY_BASED or
                                        not latest.get("local_time") else
                                        latest["local_time"].strftime("%Y-%m-%d %H:%M"))
            if timeframe == "4h":
                candidate["skipped_incomplete_sessions"] = skipped_sessions
            if timeframe in HOURLY_BASED:
                candidate["bars_without_volume"] = sum(1 for bar in bars if bar["v"] is None)
            candidates.append(candidate)
        except (SwingError, market_indicators.IndicatorError) as exc:
            failures[symbol] = str(exc)
    candidates.sort(key=lambda item: (-item["score"], item["symbol"]))
    # A symbol whose last bar is older than the newest among the ranked ones (a provider gap) is
    # flagged, never filled: it was ranked on older data.
    if candidates:
        newest = max(item["_last_ts"] for item in candidates)
        newest_label = next(item["_last_label"] for item in candidates if item["_last_ts"] == newest)
        for item in candidates:
            last_ts, label = item.pop("_last_ts"), item.pop("_last_label")
            if last_ts < newest:
                item["lag"] = ("last bar %s is behind the others' last bar %s; ranked on older data, not filled"
                               % (label, newest_label))
    last_dates = [item["bar_date"] for item in candidates]
    benchmark_behind = None
    if benchmark_bars and last_dates:
        bench_last, newest_date = benchmark_bars[-1]["date"].isoformat(), max(last_dates)
        if bench_last < newest_date:
            # seen 23 Dec 2026: Yahoo had no 22 Dec close for ^NSEI on any daily endpoint while every
            # stock had one; relative strength then quietly ended a session earlier than the rest
            benchmark_behind = ("BENCHMARK BEHIND: %s's last bar is %s, the stocks' is %s, so relative strength "
                                "is measured only through %s (the dates both have); nothing is filled"
                                % (benchmark_symbol, bench_last, newest_date, bench_last))
    notes = [
        "Yahoo Finance is an unofficial public source; data may be delayed, incomplete, or corrected.",
        "Scores are configurable rule-based rankings, not probabilities, advice, or buy/sell signals.",
        "No orders, broker calls, or position sizing are available in this tool.",
        "Fundamentals are excluded from the score unless fresh, sourced CSV values are supplied.",
    ]
    if timeframe == "weekly":
        notes.append("Weekly bars are completed ISO weeks aggregated from daily candles; past weeks "
                     "are not checked against an exchange calendar, and bar-count settings count weeks.")
    if timeframe in HOURLY_BASED:
        notes.append("An hourly candle with a price range but zero volume is treated as missing volume, "
                     "since price cannot move without trades. When volume is missing inside the "
                     "relative-volume window the volume component is left out and the other weights "
                     "are rescaled.")
    if timeframe == "4h":
        notes.append("4h bars are session-anchored blocks of four hourly candles from the open; the "
                     "last block of a session is shorter. Sessions missing any hourly candle are skipped.")
        if benchmark_skipped:
            notes.append("Benchmark %s skipped incomplete sessions: %s"
                         % (benchmark_symbol, ", ".join(benchmark_skipped)))
    return {
        "market": config["market"],
        "exchange": config.get("exchange", config.get("exchange_name")),
        "timeframe": timeframe,
        "benchmark": benchmark_symbol,
        "as_of": as_of_local.isoformat(timespec="minutes"),
        "universe": len(symbols),
        "fetched": sum(1 for symbol in symbols if data.get(symbol)),
        "scanned": len(candidates),
        "failed": len(failures),
        "failures": failures,
        "last_bar_date": max(last_dates) if last_dates else None,
        "benchmark_last_bar_date": benchmark_bars[-1]["date"].isoformat() if benchmark_bars else None,
        "fundamentals_source": (fundamentals.get("_source") if fundamentals
                                else "unavailable: no fundamentals CSV configured"),
        "notes": notes,
        "candidates": candidates,
        "benchmark_behind": benchmark_behind,
    }


def _fetch_symbols(symbols, settings, timeframe, config, pause):
    interval = TIMEFRAMES[timeframe][0]
    period = settings[TIMEFRAMES[timeframe][1]]
    data, failures = {}, {}
    for index, symbol in enumerate(symbols):
        if index and pause:
            time.sleep(pause)
        if index and index % 25 == 0:
            print("Progress: %d of %d charts requested so far..." % (index, len(symbols)), file=sys.stderr)
        try:
            data[symbol] = fetch_chart(symbol, interval, period, config)
        except SwingError as exc:
            failures[symbol] = str(exc)
    return data, failures


def _offline(path):
    try:
        data, errors = _SCANNER.load_offline(path)
    except _SCANNER.ScanError as exc:
        raise SwingError(str(exc))
    for symbol, message in errors.items():
        if symbol not in data:
            data[symbol] = None
    return data


def _write_json(path, document):
    directory = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2)
            stream.write("\n")
    except OSError as exc:
        raise SwingError("could not write %s: %s" % (path, exc))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Rule-based multi-timeframe swing scanner; no trading.")
    parser.add_argument("--config", default="trader/config.json")
    parser.add_argument("--symbols", help="comma- or space-separated symbols")
    parser.add_argument("--limit", type=int, help="cap the configured universe")
    parser.add_argument("--timeframe", choices=tuple(TIMEFRAMES), default="daily")
    parser.add_argument("--sector-rotation", action="store_true",
                        help="include NSE sector-index performance and selected-universe industry breadth")
    parser.add_argument("--fundamentals", help="optional sourced and dated fundamentals CSV")
    parser.add_argument("--offline", help="Yahoo chart fixture file or folder; include the benchmark")
    parser.add_argument("--as-of", help="ISO local-market or offset time cutoff")
    parser.add_argument("--pause", type=float, default=_SCANNER.PAUSE)
    parser.add_argument("--out", default="trader/swing-watchlist.json")
    parser.add_argument("--no-write", action="store_true")
    parser.add_argument("--json", action="store_true")
    market_data.add_provider_argument(parser)
    args = parser.parse_args(argv)
    market_data.start_run(args)
    try:
        config = market_config.load_config(args.config)
        market_data.selected_provider(config)     # --provider groww/angelone in a US run stops here
        settings = validate_swing_config(config)
        if isinstance(args.pause, bool) or not math.isfinite(args.pause) or args.pause < 0:
            raise SwingError("--pause must be a non-negative finite number")
        symbols = _read_symbols(args.symbols, config)
        requested_universe = len(symbols)
        limit = args.limit if args.limit is not None else settings["max_symbols"]
        if isinstance(limit, bool) or limit < 1:
            raise SwingError("--limit must be a positive integer")
        symbols = symbols[:min(limit, settings["max_symbols"])]
        if not symbols:
            raise SwingError("no symbols remain after applying the configured universe cap")
        as_of_utc, as_of_local = parse_as_of(args.as_of, config)
        fundamentals_path = args.fundamentals or settings.get("fundamentals_file")
        fundamentals, source = load_fundamentals(
            fundamentals_path, as_of_local.date(), settings["fundamental_max_age_days"])
        if fundamentals:
            fundamentals["_source"] = source
        if args.offline:
            data = _offline(args.offline)
            failures = {}
        else:
            data, failures = {}, {}
        benchmark_symbol = settings["benchmark"]
        if benchmark_symbol not in data:
            if args.offline:
                raise SwingError("offline data must include benchmark chart %s" % benchmark_symbol)
            benchmark_series, benchmark_failures = _fetch_symbols(
                [benchmark_symbol], settings, args.timeframe, config, 0)
            if benchmark_symbol not in benchmark_series:
                raise SwingError("benchmark fetch failed: %s"
                                 % benchmark_failures.get(benchmark_symbol, "no data"))
            data.update(benchmark_series)
        if not args.offline:
            stocks, failures = _fetch_symbols(
                [symbol for symbol in symbols if symbol not in data],
                settings, args.timeframe, config, args.pause)
            data.update(stocks)
        recheck = None
        if (TIMEFRAMES[args.timeframe][0] == "1d" and not args.offline
                and market_data.selected_provider(config) == "yahoo"):
            recheck = _SCANNER.recheck_last_close(data, [benchmark_symbol] + list(symbols),
                                                  as_of_utc, args.pause, full_bars=True)
        stock_data = {symbol: data.get(symbol) for symbol in symbols}
        result = analyze(stock_data, symbols, {benchmark_symbol: data.get(benchmark_symbol)},
                         config, as_of_utc, as_of_local, args.timeframe, fundamentals)
        for symbol, message in failures.items():
            result["failures"][symbol] = message
        result["failed"] = len(result["failures"])
        result["requested_universe"] = requested_universe
        result["universe_cap"] = min(limit, settings["max_symbols"])
        result["created_by"] = "trader-swing"
        broker = market_data.selected_provider(config) != "yahoo" and not args.offline
        result["source"] = market_data.source_label("Yahoo Finance", config) if not args.offline else "Yahoo Finance"
        if broker:
            result["notes"][0] = ("%s candles (read-only); the provider does not document the candle "
                                  "timezone or delay, so data may be delayed, incomplete, or corrected."
                                  % result["source"])
        summary = market_data.provider_summary()
        if summary and not args.offline:
            result["notes"].append(summary)
            result["data_providers"] = summary
        result["fundamentals_source"] = source
        if args.offline:
            result["offline"] = os.path.basename(args.offline.rstrip("\\/"))
        if args.sector_rotation:
            result["sector_rotation"] = _sector_rotation(
                data, symbols, config, settings, as_of_utc, as_of_local,
                args.timeframe, bool(args.offline), args.pause)
        if args.timeframe == "daily" and result.get("last_bar_date"):
            stale = market_config.stale_close_note(
                datetime.date.fromisoformat(str(result["last_bar_date"])[:10]), as_of_utc, config)
            if stale:
                result["stale"] = stale
        if recheck:
            result["last_close_recheck"] = recheck
        if not args.no_write:
            _write_json(args.out, result)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print("Swing scan: %d symbols, %d scored, %d failed (%s, %s; benchmark %s)."
                  % (result["universe"], result["scanned"], result["failed"],
                     config["market"], args.timeframe, benchmark_symbol))
            stale = result.get("stale")
            if stale:
                print(stale)
            if _SCANNER.recheck_line(recheck):
                print(_SCANNER.recheck_line(recheck))
            if result.get("benchmark_behind"):
                print(result["benchmark_behind"])
            if result["universe"] < result["requested_universe"]:
                print("LIMITED: selected %d of %d symbols (--limit or swing.max_symbols)."
                      % (result["universe"], result["requested_universe"]))
            for item in result["candidates"][:20]:
                print("  %-12s score %5.1f  RS %+.2f%%  RSI %.1f  weekly %s"
                      % (item["symbol"], item["score"], item["relative_strength_pct"],
                         item["rsi"], item["weekly_trend"] or
                         ("n/a" if args.timeframe == "weekly" else "unavailable")))
                if item.get("lag"):
                    print("    BEHIND: %s" % item["lag"].replace(" is behind the others' last bar ",
                                                                  ", the others' last is "))
                if item.get("skipped_incomplete_sessions"):
                    print("    skipped %d incomplete session(s) for 4h bars"
                          % len(item["skipped_incomplete_sessions"]))
                if item.get("bars_without_volume"):
                    print("    %d of %d bars have no usable volume%s"
                          % (item["bars_without_volume"], item["history_bars"],
                             "" if item["score_breakdown"].get("volume") is not None
                             else "; volume left out of the score"))
            if result["failures"]:
                print("Failed:")
                for symbol, message in list(result["failures"].items())[:20]:
                    print("  %s: %s" % (symbol, message))
                if len(result["failures"]) > 20:
                    print("  ... and %d more (all are in --json under failures)" % (len(result["failures"]) - 20))
            if "sector_rotation" in result:
                rotation = result["sector_rotation"]
                print("NSE sector indices through %s (benchmark %s): leader %s, laggard %s."
                      % (rotation["observation_end"], rotation["benchmark"],
                         rotation["leading_sector"] or "unavailable",
                         rotation["lagging_sector"] or "unavailable"))
                for sector in rotation["sectors"]:
                    if sector["status"] == "ok":
                        def pct(value):
                            return "n/a" if value is None else "%+.2f%%" % value
                        print("  %-16s 1w %7s  1m %7s  3m %7s  RS 3m %7s  %s"
                              % (sector["name"], pct(sector["performance_pct"]["1w"]),
                                 pct(sector["performance_pct"]["1m"]), pct(sector["performance_pct"]["3m"]),
                                 pct(sector["relative_strength_pct"]["3m"]), sector["trend"]))
                    else:
                        print("  %-16s %s" % (sector["name"], sector.get("error", sector["status"])))
                for group in rotation["industry_breadth"]:
                    above_ema = ("n/a" if group["above_ema_pct"] is None
                                 else "%.1f%%" % group["above_ema_pct"])
                    print("  breadth %-12s %d/%d members, %d advances / %d declines, %s above EMA%d"
                          % (group["industry"], group["observed"],
                             group["members_in_selected_universe"], group["advances"],
                             group["declines"], above_ema,
                             group["above_ema_period"]))
            print("Rankings are rule-based research only, not trading advice or a signal.")
            if not args.no_write:
                print("Wrote %s." % args.out)
        return 0 if result["candidates"] else 1
    except (SwingError, market_config.MarketConfigError, market_data.ProviderError) as exc:
        print("swing.py: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("swing.py: stopped", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
