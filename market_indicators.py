"""Deterministic, causal market indicators and confirmed swing structure."""

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple


class IndicatorError(ValueError):
    """Indicator input is malformed or internally inconsistent."""


NumberSeries = Sequence[Optional[float]]


def _period(value, name="period"):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise IndicatorError("%s must be a positive whole number" % name)
    return value


def _series(values, name):
    output = []
    for index, value in enumerate(values):
        if value is None:
            output.append(None)
            continue
        if isinstance(value, bool):
            raise IndicatorError("%s[%d] must be a finite number or None" % (name, index))
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise IndicatorError("%s[%d] must be a finite number or None" % (name, index))
        if not math.isfinite(number):
            raise IndicatorError("%s[%d] must be a finite number or None" % (name, index))
        output.append(number)
    return output


def sma(values: NumberSeries, period: int) -> List[Optional[float]]:
    """Simple moving average aligned to input; missing values reset its window."""
    period = _period(period)
    numbers = _series(values, "values")
    output = []
    window = []
    for value in numbers:
        if value is None:
            window = []
            output.append(None)
            continue
        window.append(value)
        if len(window) > period:
            del window[0]
        output.append(sum(window) / period if len(window) == period else None)
    return output


def ema(values: NumberSeries, period: int) -> List[Optional[float]]:
    """EMA seeded by a full SMA; missing values reset the seed and state."""
    period = _period(period)
    numbers = _series(values, "values")
    output = []
    seed = []
    current = None
    alpha = 2.0 / (period + 1.0)
    for value in numbers:
        if value is None:
            seed = []
            current = None
            output.append(None)
            continue
        if current is None:
            seed.append(value)
            if len(seed) == period:
                current = sum(seed) / period
                output.append(current)
            else:
                output.append(None)
            continue
        current = alpha * value + (1.0 - alpha) * current
        output.append(current)
    return output


def rsi(values: NumberSeries, period: int = 14) -> List[Optional[float]]:
    """Wilder RSI aligned to closes; warmup needs period changes, gaps reset state."""
    period = _period(period)
    closes = _series(values, "values")
    output = [None] * len(closes)
    previous = None
    seed_gains = []
    seed_losses = []
    average_gain = None
    average_loss = None
    for index, close in enumerate(closes):
        if close is None:
            previous = None
            seed_gains = []
            seed_losses = []
            average_gain = None
            average_loss = None
            continue
        if previous is None:
            previous = close
            continue
        change = close - previous
        gain, loss = max(change, 0.0), max(-change, 0.0)
        previous = close
        if average_gain is None:
            seed_gains.append(gain)
            seed_losses.append(loss)
            if len(seed_gains) < period:
                continue
            average_gain = sum(seed_gains) / period
            average_loss = sum(seed_losses) / period
        else:
            average_gain = (average_gain * (period - 1) + gain) / period
            average_loss = (average_loss * (period - 1) + loss) / period
        if average_gain == 0 and average_loss == 0:
            output[index] = 50.0
        elif average_loss == 0:
            output[index] = 100.0
        else:
            output[index] = 100.0 - 100.0 / (1.0 + average_gain / average_loss)
    return output


def latest_rsi(values: NumberSeries, period: int = 14) -> Optional[float]:
    """Return RSI at the final input point, or None when not warmed up."""
    result = rsi(values, period)
    return result[-1] if result else None


def _bar_values(bar, index, needs_volume=False):
    if bar is None:
        return None
    if not isinstance(bar, dict):
        raise IndicatorError("bars[%d] must be a mapping or None" % index)

    def field(long_name, short_name=None):
        key = long_name if long_name in bar else short_name
        if key is None or key not in bar:
            raise IndicatorError("bars[%d] is missing %s" % (index, long_name))
        value = bar[key]
        if value is None:
            return None
        if isinstance(value, bool):
            raise IndicatorError("bars[%d].%s must be finite or None" % (index, long_name))
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise IndicatorError("bars[%d].%s must be finite or None" % (index, long_name))
        if not math.isfinite(number):
            raise IndicatorError("bars[%d].%s must be finite or None" % (index, long_name))
        return number

    high = field("high", "h")
    low = field("low", "l")
    close = field("close", "c")
    volume = field("volume", "v") if needs_volume else None
    if high is None or low is None or close is None or (needs_volume and volume is None):
        return None
    if low <= 0 or close <= 0 or high < max(low, close):
        raise IndicatorError("bars[%d] has inconsistent high, low, or close" % index)
    if close < low:
        raise IndicatorError("bars[%d] close is below its low" % index)
    if needs_volume and volume < 0:
        raise IndicatorError("bars[%d] volume must be non-negative" % index)
    return high, low, close, volume


def true_ranges(bars: Sequence[Optional[Dict[str, Any]]]) -> List[Optional[float]]:
    """True range by bar; the first bar after a gap uses only high minus low."""
    output = []
    previous_close = None
    for index, bar in enumerate(bars):
        current = _bar_values(bar, index)
        if current is None:
            output.append(None)
            previous_close = None
            continue
        high, low, close, _ = current
        if previous_close is None:
            value = high - low
        else:
            value = max(high - low, abs(high - previous_close), abs(low - previous_close))
        output.append(value)
        previous_close = close
    return output


def atr(bars: Sequence[Optional[Dict[str, Any]]], period: int = 14) -> List[Optional[float]]:
    """Wilder ATR aligned to bars; missing OHLC resets its warmup and state."""
    period = _period(period)
    ranges = true_ranges(bars)
    output = [None] * len(ranges)
    seed = []
    current = None
    for index, value in enumerate(ranges):
        if value is None:
            seed = []
            current = None
            continue
        if current is None:
            seed.append(value)
            if len(seed) < period:
                continue
            current = sum(seed) / period
            output[index] = current
            continue
        current = (current * (period - 1) + value) / period
        output[index] = current
    return output


def vwap(bars: Sequence[Optional[Dict[str, Any]]],
         session_ids: Sequence[Any]) -> List[Optional[float]]:
    """Cumulative typical-price VWAP, reset by session; a gap taints that session."""
    if len(bars) != len(session_ids):
        raise IndicatorError("bars and session_ids must have the same length")
    output = []
    active_session = None
    cumulative_pv = 0.0
    cumulative_volume = 0.0
    tainted = False
    for index, (bar, session_id) in enumerate(zip(bars, session_ids)):
        if session_id is None:
            raise IndicatorError("session_ids[%d] must not be None" % index)
        if session_id != active_session:
            active_session = session_id
            cumulative_pv = 0.0
            cumulative_volume = 0.0
            tainted = False
        current = _bar_values(bar, index, needs_volume=True)
        if current is None:
            tainted = True
            output.append(None)
            continue
        if tainted:
            output.append(None)
            continue
        high, low, close, volume = current
        cumulative_pv += ((high + low + close) / 3.0) * volume
        cumulative_volume += volume
        output.append(cumulative_pv / cumulative_volume if cumulative_volume else None)
    return output


def confirmed_market_structure(highs: NumberSeries, lows: NumberSeries,
                               left: int = 2, right: int = 2) -> List[Dict[str, Any]]:
    """Return unique swing pivots only at their confirmation bar (after `right` bars).

    Equal highs/lows are not pivots. A missing value in the comparison window
    suppresses that candidate. Each event includes both the pivot index and
    the later index at which it becomes knowable.
    """
    left = _period(left, "left")
    right = _period(right, "right")
    high_values = _series(highs, "highs")
    low_values = _series(lows, "lows")
    if len(high_values) != len(low_values):
        raise IndicatorError("highs and lows must have the same length")
    for index, (high, low) in enumerate(zip(high_values, low_values)):
        if high is not None and low is not None and (low <= 0 or high < low):
            raise IndicatorError("highs and lows are inconsistent at index %d" % index)
    events = []
    for pivot_index in range(left, len(high_values) - right):
        start, end = pivot_index - left, pivot_index + right + 1
        window_highs = high_values[start:end]
        window_lows = low_values[start:end]
        candidate_high = high_values[pivot_index]
        candidate_low = low_values[pivot_index]
        if candidate_high is None or candidate_low is None or \
                any(value is None for value in window_highs + window_lows):
            continue
        if all(candidate_high > value for index, value in enumerate(window_highs)
               if start + index != pivot_index):
            events.append({"type": "high", "index": pivot_index, "confirmed_at": pivot_index + right,
                           "price": candidate_high})
        if all(candidate_low < value for index, value in enumerate(window_lows)
               if start + index != pivot_index):
            events.append({"type": "low", "index": pivot_index, "confirmed_at": pivot_index + right,
                           "price": candidate_low})
    events.sort(key=lambda event: (event["confirmed_at"], event["index"], event["type"]))
    previous = {"high": None, "low": None}
    for event in events:
        prior = previous[event["type"]]
        if prior is None:
            event["relation"] = "initial_high" if event["type"] == "high" else "initial_low"
        elif event["type"] == "high":
            event["relation"] = ("higher_high" if event["price"] > prior["price"] else
                                 "lower_high" if event["price"] < prior["price"] else "equal_high")
        else:
            event["relation"] = ("higher_low" if event["price"] > prior["price"] else
                                 "lower_low" if event["price"] < prior["price"] else "equal_low")
        previous[event["type"]] = event
    return events
