"""Deterministic, causal market indicators and confirmed swing structure."""

import datetime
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


def macd(values: NumberSeries, fast: int = 12, slow: int = 26, signal: int = 9) -> Dict[str, List[Optional[float]]]:
    """Return causal MACD, signal, and histogram series using SMA-seeded EMAs."""
    fast = _period(fast, "fast")
    slow = _period(slow, "slow")
    signal = _period(signal, "signal")
    if fast >= slow:
        raise IndicatorError("fast must be shorter than slow")
    numbers = _series(values, "values")
    fast_ema = ema(numbers, fast)
    slow_ema = ema(numbers, slow)
    line = [a - b if a is not None and b is not None else None
            for a, b in zip(fast_ema, slow_ema)]
    signal_line = ema(line, signal)
    histogram = [a - b if a is not None and b is not None else None
                 for a, b in zip(line, signal_line)]
    return {"macd": line, "signal": signal_line, "histogram": histogram}


def stochastic_rsi(values: NumberSeries, rsi_period: int = 14, stoch_period: int = 14,
                   k_period: int = 3, d_period: int = 3) -> Dict[str, List[Optional[float]]]:
    """Stochastic RSI scaled to 0..100; flat RSI windows are neutral at 50."""
    stoch_period = _period(stoch_period, "stoch_period")
    k_period = _period(k_period, "k_period")
    d_period = _period(d_period, "d_period")
    rsi_values = rsi(values, rsi_period)
    raw = [None] * len(rsi_values)
    for index in range(stoch_period - 1, len(rsi_values)):
        window = rsi_values[index - stoch_period + 1:index + 1]
        if any(value is None for value in window):
            continue
        low, high = min(window), max(window)
        raw[index] = 50.0 if high == low else 100.0 * (rsi_values[index] - low) / (high - low)
    k_values = sma(raw, k_period)
    d_values = sma(k_values, d_period)
    return {"stoch_rsi": raw, "k": k_values, "d": d_values}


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


def atr_percent(bars: Sequence[Optional[Dict[str, Any]]], period: int = 14) -> List[Optional[float]]:
    """ATR as percent of the same bar's close."""
    values = atr(bars, period)
    output = []
    for index, bar in enumerate(bars):
        current = _bar_values(bar, index)
        output.append(values[index] / current[2] * 100.0
                      if current is not None and values[index] is not None else None)
    return output


def bollinger_bands(values: NumberSeries, period: int = 20, deviations: float = 2.0) -> Dict[str, List[Optional[float]]]:
    """SMA-centered Bollinger bands using population standard deviation."""
    period = _period(period)
    if isinstance(deviations, bool):
        raise IndicatorError("deviations must be a positive finite number")
    try:
        deviations = float(deviations)
    except (TypeError, ValueError, OverflowError):
        raise IndicatorError("deviations must be a positive finite number")
    if not math.isfinite(deviations) or deviations <= 0:
        raise IndicatorError("deviations must be a positive finite number")
    numbers = _series(values, "values")
    basis = sma(numbers, period)
    upper, lower = [], []
    for index, middle in enumerate(basis):
        window = numbers[index - period + 1:index + 1] if index >= period - 1 else []
        if middle is None or any(value is None for value in window):
            upper.append(None)
            lower.append(None)
            continue
        variance = sum((value - middle) ** 2 for value in window) / period
        spread = deviations * math.sqrt(variance)
        upper.append(middle + spread)
        lower.append(middle - spread)
    return {"middle": basis, "upper": upper, "lower": lower}


def historical_volatility(values: NumberSeries, period: int = 20,
                          periods_per_year: int = 252) -> List[Optional[float]]:
    """Annualized sample volatility of log returns, in percent; needs `period` returns."""
    period = _period(period)
    periods_per_year = _period(periods_per_year, "periods_per_year")
    numbers = _series(values, "values")
    returns = [None] * len(numbers)
    for index in range(1, len(numbers)):
        previous, current = numbers[index - 1], numbers[index]
        if previous is None or current is None:
            continue
        if previous <= 0 or current <= 0:
            raise IndicatorError("prices used for historical volatility must be positive")
        returns[index] = math.log(current / previous)
    output = [None] * len(numbers)
    for index in range(period, len(numbers)):
        window = returns[index - period + 1:index + 1]
        if any(value is None for value in window):
            continue
        average = sum(window) / period
        variance = (sum((value - average) ** 2 for value in window) / (period - 1)
                    if period > 1 else 0.0)
        output[index] = math.sqrt(variance * periods_per_year) * 100.0
    return output


def rate_of_change(values: NumberSeries, period: int = 12) -> List[Optional[float]]:
    """Percent change versus `period` observations earlier."""
    period = _period(period)
    numbers = _series(values, "values")
    output = [None] * len(numbers)
    for index in range(period, len(numbers)):
        previous, current = numbers[index - period], numbers[index]
        if previous is None or current is None:
            continue
        if previous == 0:
            raise IndicatorError("rate of change requires a non-zero base value")
        output[index] = (current / previous - 1.0) * 100.0
    return output


def _wilder_adx_components(bars, period):
    """ADX using period-bar Wilder sums and one full period of DX for its seed."""
    period = _period(period)
    output = [None] * len(bars)
    ranges, positive_dm, negative_dm, dx_seed = [], [], [], []
    tr_sum = plus_sum = minus_sum = adx_value = None
    previous = None
    for index, bar in enumerate(bars):
        current = _bar_values(bar, index)
        if current is None:
            ranges, positive_dm, negative_dm, dx_seed = [], [], [], []
            tr_sum = plus_sum = minus_sum = adx_value = None
            previous = None
            continue
        high, low, close, _ = current
        if previous is None:
            previous = (high, low, close)
            continue
        prev_high, prev_low, prev_close = previous
        true_range = max(high - low, abs(high - prev_close), abs(low - prev_close))
        up_move, down_move = high - prev_high, prev_low - low
        plus = up_move if up_move > down_move and up_move > 0 else 0.0
        minus = down_move if down_move > up_move and down_move > 0 else 0.0
        previous = (high, low, close)
        if tr_sum is None:
            ranges.append(true_range)
            positive_dm.append(plus)
            negative_dm.append(minus)
            if len(ranges) < period:
                continue
            tr_sum, plus_sum, minus_sum = sum(ranges), sum(positive_dm), sum(negative_dm)
        else:
            tr_sum = tr_sum - tr_sum / period + true_range
            plus_sum = plus_sum - plus_sum / period + plus
            minus_sum = minus_sum - minus_sum / period + minus
        if tr_sum <= 0:
            dx = 0.0
        else:
            plus_di = 100.0 * plus_sum / tr_sum
            minus_di = 100.0 * minus_sum / tr_sum
            denominator = plus_di + minus_di
            dx = 100.0 * abs(plus_di - minus_di) / denominator if denominator else 0.0
        if adx_value is None:
            dx_seed.append(dx)
            if len(dx_seed) == period:
                adx_value = sum(dx_seed) / period
                output[index] = adx_value
        else:
            adx_value = (adx_value * (period - 1) + dx) / period
            output[index] = adx_value
    return output


def adx(bars: Sequence[Optional[Dict[str, Any]]], period: int = 14) -> List[Optional[float]]:
    """Wilder ADX; output begins after period ranges and period DX observations."""
    return _wilder_adx_components(bars, period)


def relative_volume(volumes: NumberSeries, period: int = 20) -> List[Optional[float]]:
    """Current volume divided by the SMA of the preceding `period` bars (excludes current)."""
    period = _period(period)
    numbers = _series(volumes, "volumes")
    if any(value is not None and value < 0 for value in numbers):
        raise IndicatorError("volumes must be non-negative")
    output = [None] * len(numbers)
    for index in range(period, len(numbers)):
        prior = numbers[index - period:index]
        current = numbers[index]
        if current is None or any(value is None for value in prior):
            continue
        average = sum(prior) / period
        if average > 0:
            output[index] = current / average
    return output


def volume_average(volumes: NumberSeries, period: int = 20) -> List[Optional[float]]:
    """Simple moving average of volume; missing values reset its warmup."""
    numbers = _series(volumes, "volumes")
    if any(value is not None and value < 0 for value in numbers):
        raise IndicatorError("volumes must be non-negative")
    return sma(numbers, period)


def volume_spikes(volumes: NumberSeries, period: int = 20,
                  threshold: float = 1.5) -> List[Optional[bool]]:
    """Mark a spike when current volume exceeds the preceding-volume average by threshold."""
    if isinstance(threshold, bool):
        raise IndicatorError("threshold must be a positive finite number")
    try:
        threshold = float(threshold)
    except (TypeError, ValueError, OverflowError):
        raise IndicatorError("threshold must be a positive finite number")
    if not math.isfinite(threshold) or threshold <= 0:
        raise IndicatorError("threshold must be a positive finite number")
    ratios = relative_volume(volumes, period)
    return [None if value is None else value >= threshold for value in ratios]


def on_balance_volume(closes: NumberSeries, volumes: NumberSeries) -> List[Optional[float]]:
    """OBV; starts each contiguous segment at its first volume and resets after missing data."""
    close_values = _series(closes, "closes")
    volume_values = _series(volumes, "volumes")
    if len(close_values) != len(volume_values):
        raise IndicatorError("closes and volumes must have the same length")
    if any(value is not None and value < 0 for value in volume_values):
        raise IndicatorError("volumes must be non-negative")
    output = []
    previous_close = None
    current_obv = None
    for close, volume in zip(close_values, volume_values):
        if close is None or volume is None:
            output.append(None)
            previous_close = current_obv = None
            continue
        if current_obv is None:
            current_obv = volume
        elif close > previous_close:
            current_obv += volume
        elif close < previous_close:
            current_obv -= volume
        output.append(current_obv)
        previous_close = close
    return output


def delivery_percentage(delivery_volume: Optional[float],
                        traded_volume: Optional[float]) -> Optional[float]:
    """Calculate delivery share only from supplied, validated exchange delivery data."""
    if delivery_volume is None or traded_volume is None:
        return None
    delivery = _series([delivery_volume], "delivery_volume")[0]
    traded = _series([traded_volume], "traded_volume")[0]
    if delivery < 0 or traded <= 0 or delivery > traded:
        raise IndicatorError("delivery volume must be between zero and positive traded volume")
    return delivery / traded * 100.0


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


def anchored_vwap(bars: Sequence[Optional[Dict[str, Any]]],
                  anchor_index: int) -> List[Optional[float]]:
    """Cumulative VWAP from an explicit, already-known bar; missing data taints the remainder."""
    if isinstance(anchor_index, bool) or not isinstance(anchor_index, int) or \
            not 0 <= anchor_index < len(bars):
        raise IndicatorError("anchor_index must refer to an existing bar")
    output = [None] * len(bars)
    cumulative_pv = cumulative_volume = 0.0
    tainted = False
    for index in range(anchor_index, len(bars)):
        current = _bar_values(bars[index], index, needs_volume=True)
        if current is None:
            tainted = True
            continue
        if tainted:
            continue
        high, low, close, volume = current
        cumulative_pv += ((high + low + close) / 3.0) * volume
        cumulative_volume += volume
        if cumulative_volume:
            output[index] = cumulative_pv / cumulative_volume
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
        if (high is not None and high <= 0) or (low is not None and low <= 0) or \
                (high is not None and low is not None and high < low):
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


def support_resistance(highs: NumberSeries, lows: NumberSeries,
                       left: int = 2, right: int = 2,
                       lookback: Optional[int] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Return confirmed swing lows as support and swing highs as resistance."""
    events = confirmed_market_structure(highs, lows, left, right)
    if lookback is not None:
        lookback = _period(lookback, "lookback")
        first_index = max(0, len(highs) - lookback)
        events = [event for event in events if event["index"] >= first_index]
    return {
        "support": [dict(event) for event in events if event["type"] == "low"],
        "resistance": [dict(event) for event in events if event["type"] == "high"],
    }


def market_structure_events(highs: NumberSeries, lows: NumberSeries, closes: NumberSeries,
                            left: int = 2, right: int = 2) -> List[Dict[str, Any]]:
    """Confirmed swings plus causal breaks of structure, changes of character, and sweeps.

    A close through the latest confirmed swing level is a BOS when it agrees
    with the established direction and a CHoCH when it reverses that direction.
    A wick through a level that closes back inside is a one-time liquidity sweep.
    """
    high_values = _series(highs, "highs")
    low_values = _series(lows, "lows")
    close_values = _series(closes, "closes")
    if len(high_values) != len(low_values) or len(high_values) != len(close_values):
        raise IndicatorError("highs, lows, and closes must have the same length")
    for index, (high, low, close) in enumerate(zip(high_values, low_values, close_values)):
        if (high is not None and high <= 0) or (low is not None and low <= 0) or \
                (high is not None and low is not None and high < low):
            raise IndicatorError("highs and lows are inconsistent at index %d" % index)
        if close is not None and close <= 0:
            raise IndicatorError("close must be positive at index %d" % index)
        if close is not None and ((high is not None and close > high) or
                                  (low is not None and close < low)):
            raise IndicatorError("close is outside its high-low range at index %d" % index)
    pivots = confirmed_market_structure(high_values, low_values, left, right)
    confirmations = {}
    for pivot in pivots:
        confirmations.setdefault(pivot["confirmed_at"], []).append(pivot)
    latest = {"high": None, "low": None}
    direction = None
    events = []
    for index, (high, low, close) in enumerate(zip(high_values, low_values, close_values)):
        for pivot in confirmations.get(index, []):
            current = dict(pivot)
            current["event"] = "swing_" + pivot["type"]
            current["available_at"] = index
            current["broken"] = False
            current["swept"] = False
            latest[pivot["type"]] = current
            events.append({key: value for key, value in current.items()
                           if key not in ("broken", "swept")})
        if high is None or low is None or close is None:
            latest = {"high": None, "low": None}
            direction = None
            continue
        resistance = latest["high"]
        if resistance and not resistance["broken"]:
            level = resistance["price"]
            if high > level and close <= level and not resistance["swept"]:
                resistance["swept"] = True
                events.append({
                    "event": "liquidity_sweep", "side": "bearish", "index": index,
                    "available_at": index, "level": level, "pivot_index": resistance["index"],
                })
            elif close > level:
                kind = "CHoCH" if direction == "bearish" else "BOS"
                events.append({
                    "event": kind, "side": "bullish", "index": index,
                    "available_at": index, "level": level, "pivot_index": resistance["index"],
                })
                resistance["broken"] = True
                direction = "bullish"
        support = latest["low"]
        if support and not support["broken"]:
            level = support["price"]
            if low < level and close >= level and not support["swept"]:
                support["swept"] = True
                events.append({
                    "event": "liquidity_sweep", "side": "bullish", "index": index,
                    "available_at": index, "level": level, "pivot_index": support["index"],
                })
            elif close < level:
                kind = "CHoCH" if direction == "bullish" else "BOS"
                events.append({
                    "event": kind, "side": "bearish", "index": index,
                    "available_at": index, "level": level, "pivot_index": support["index"],
                })
                support["broken"] = True
                direction = "bearish"
    events.sort(key=lambda event: (event["available_at"], event["index"], event["event"]))
    return events


def fair_value_gaps(bars: Sequence[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Three-candle gaps: bullish when low[i] > high[i-2], bearish when high[i] < low[i-2]."""
    normalized = [_bar_values(bar, index) for index, bar in enumerate(bars)]
    output = []
    for index in range(2, len(normalized)):
        first, current = normalized[index - 2], normalized[index]
        middle = normalized[index - 1]
        if first is None or middle is None or current is None:
            continue
        if current[1] > first[0]:
            output.append({
                "type": "bullish_fvg", "from_index": index - 2, "index": index,
                "available_at": index, "lower": first[0], "upper": current[1],
            })
        elif current[0] < first[1]:
            output.append({
                "type": "bearish_fvg", "from_index": index - 2, "index": index,
                "available_at": index, "lower": current[0], "upper": first[1],
            })
    return output


def supply_demand_zones(bars: Sequence[Optional[Dict[str, Any]]],
                        left: int = 2, right: int = 2) -> List[Dict[str, Any]]:
    """Use a confirmed pivot candle's full range as a demand or supply zone."""
    highs, lows = [], []
    normalized = []
    for index, bar in enumerate(bars):
        current = _bar_values(bar, index)
        normalized.append(current)
        highs.append(current[0] if current is not None else None)
        lows.append(current[1] if current is not None else None)
    zones = []
    for pivot in confirmed_market_structure(highs, lows, left, right):
        current = normalized[pivot["index"]]
        zones.append({
            "type": "supply" if pivot["type"] == "high" else "demand",
            "from_index": pivot["index"], "available_at": pivot["confirmed_at"],
            "low": current[1], "high": current[0], "pivot_price": pivot["price"],
        })
    return zones


def previous_period_levels(bars: Sequence[Optional[Dict[str, Any]]]) -> Dict[str, Dict[str, List[Optional[float]]]]:
    """Causal previous trading-session, ISO-week, and calendar-month high/low levels.

    Input dates may be ISO strings or ``datetime.date`` values. Daily bars are
    expected; the previous-day values refer to the preceding input session.
    """
    names = ("day", "week", "month")
    outputs = {name: {"high": [], "low": []} for name in names}
    active_keys = {name: None for name in names}
    active_ranges = {name: None for name in names}
    previous_ranges = {name: None for name in names}
    last_date = None
    for index, bar in enumerate(bars):
        if bar is None:
            for name in names:
                outputs[name]["high"].append(None)
                outputs[name]["low"].append(None)
            continue
        raw_date = bar.get("date")
        try:
            if isinstance(raw_date, datetime.datetime):
                current_date = raw_date.date()
            elif isinstance(raw_date, datetime.date):
                current_date = raw_date
            else:
                current_date = datetime.date.fromisoformat(str(raw_date))
        except (TypeError, ValueError):
            raise IndicatorError("bars[%d] needs an ISO date for period levels" % index)
        if last_date and current_date < last_date:
            raise IndicatorError("bars must be ordered by date for period levels")
        last_date = current_date
        current = _bar_values(bar, index)
        if current is None:
            for name in names:
                outputs[name]["high"].append(None)
                outputs[name]["low"].append(None)
            continue
        high, low = current[0], current[1]
        iso = current_date.isocalendar()
        keys = {
            "day": current_date,
            "week": (iso[0], iso[1]),
            "month": (current_date.year, current_date.month),
        }
        for name in names:
            key = keys[name]
            if active_keys[name] != key:
                if active_keys[name] is not None:
                    previous_ranges[name] = active_ranges[name]
                active_keys[name] = key
                active_ranges[name] = (high, low)
            else:
                old_high, old_low = active_ranges[name]
                active_ranges[name] = (max(old_high, high), min(old_low, low))
            prior = previous_ranges[name]
            outputs[name]["high"].append(prior[0] if prior else None)
            outputs[name]["low"].append(prior[1] if prior else None)
    return outputs
