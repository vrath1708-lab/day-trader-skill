#!/usr/bin/env python3
"""Time Machine for trader-timemachine. Standard library only.

Replays a planned day trade before you risk a dollar: 10,000 simulated runs of
the rest of the session from your entry, plus the same rule on every past
session in the data.

    python3 timemachine.py run                          # trader/plan.json, 10,000 replays, seed 19
    python3 timemachine.py run --write                  # also save trader/timemachine.json
    python3 timemachine.py run --until 15:10            # optionally end each replay earlier
    python3 timemachine.py run --qty 25                 # India cost estimate for 25 shares
    python3 timemachine.py run --seed 7 --replays 20000 --json
    python3 timemachine.py run --symbol TSLA --date 2026-10-19 --entry 364.18 \\
        --stop 358.32 --target 370.04 --entry-time "10:15 AM"
    python3 timemachine.py chart                        # ASCII fan chart of the replays
    python3 timemachine.py chart --from trader/timemachine.json

How the replays work (the reel's sim.py, same algorithm, same random draws):
  1. Fetch Yahoo's available 5-minute history (range=60d interval=5m; one
     request). Keep only exchange-calendar sessions with every expected slot
     through the selected replay cutoff; half days, gaps, duplicate candles,
     and today are left out. Select the latest cutoff supported by at least
     20 complete prior sessions, without synthesizing missing candles.
  2. The pool: for every five-minute slot after the open, each past session's bar as
     ratios to the previous bar's close: (open, high, low, close) / prev close.
  3. One replay starts at the entry price and walks the rest of the session.
     For each bar i it picks a slot j = i + randint(-window, window), kept in
     1..the last configured history slot, then one past bar from pool[j],
     and scales it to the current price. The stop is checked before the target in every bar,
     so a bar that touches both counts as the stop (the conservative call).
  4. Outcomes: "target" or "stop" (whichever was touched first), or "neither"
     when the trade is still open at --until (US close or India flat_by,
     capped at the available history close).
     "green" = target first, or above the entry at --until (below for a sell).
     R = the target's R at the target, -1 at the stop, otherwise
     (price at --until - entry) / risk. A gap through the stop still counts
     -1R here; a real fill can be worse.
  5. The price at --until: median and the 5th to 95th percentile of all
     replays (pct(a, q) = sorted a at index int(q * n)). The fan chart uses a
     second run of 2,000 paths with the same seed. The histogram has 24 bins
     between the 1st and 99th percentile.
  6. History: the plan's own rule (an opening-range breakout with the same
     opening range, stop rule and target R) re-run on every one of those past
     full sessions, first close beyond the range = entry, same stop-first rule.

The verdict line looks at the replays that hit one side (target or stop) and
compares the target's share of them, target / (target + stop), with the share
that breaks even at the plan's target R: 1 / (1 + R), so 50 % at 1R and 33 % at
2R. The gap, in percentage points:
  less than 5 points    "Close to a coin flip" (1R) / "Close to break-even" (other R)
  5 to 15 points        "Leans toward the target" / "Leans toward the stop"
  15 points or more     "Strongly toward the target" / "Strongly toward the stop"
Below it: a note when more than 40 % of the replays hit neither (the price at
--until decides those), and the average R when its sign goes against the lean.

5-minute bars only: Yahoo keeps 60 days of 5-min bars but only about 7 days of
1-min bars, too few sessions for a fair pool. The run refuses with a plain
message when there are fewer than 20 full sessions or the entry bar is not in
the data. Provider delay is reported only when Yahoo explicitly supplies its
delay field; bar age is not proof of real-time or delayed delivery. Same plan,
same data and same --seed give the same numbers on any machine. A simulation built from the stock's own recent bars is not a
prediction: earnings, news and halts can do what the last 60 days never did.

Data: https://query2.finance.yahoo.com/v8/finance/chart/<T>?range=60d&interval=5m
(unofficial and free, can lag; falls back to query1 on 429 or 5xx).
--offline FILE reads a saved chart JSON (.json or .json.gz) or a validated
user-supplied CSV instead; --fallback-csv FILE opts into that CSV only if
Yahoo fails.
Times are configured market-local wall-clock; --now "2026-10-19 10:15" pins the clock.
"""

import argparse
import datetime
import gzip
import json
import math
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config
import market_cache
import market_data
import market_costs
import trade_scoring

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
PAUSE = 0.5          # seconds between requests: be polite to free endpoints
BACKOFF = 5.0        # seconds to wait once after a 429
HOSTS = ("query2", "query1")
INTERVAL = 300       # 5-minute bars, in seconds
SESSION_BARS = 78
OPEN_MIN = 9 * 60 + 30
CLOSE_MIN = 16 * 60
HISTORY_CLOSE_MIN = CLOSE_MIN
MIN_SESSIONS = 20
CACHE_DIR = market_cache.CACHE_DIR
SAMPLE_PATHS = 160
BAND_PATHS = 2000
BAND_Q = (0.05, 0.25, 0.5, 0.75, 0.95)
HIST_BINS = 24
COIN_FLIP = 0.05     # verdict thresholds, see the docstring
STRONG = 0.15
MANY_NEITHER = 0.40
EPOCH = datetime.datetime(1970, 1, 1)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
NYSE_EARLY_CLOSE = market_config.US_EARLY_CLOSES
EARLY_MIN = 13 * 60


class TMError(Exception):
    pass


# ---------------------------------------------------------------- time (copied from trader-alerts)

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    return market_config.utc_offset_hours(utc)


def to_eastern(utc):
    return market_config.to_local(utc)


def eastern_to_utc(local):
    return market_config.to_utc(local)


def configure_market(values=None):
    global SESSION_BARS, OPEN_MIN, CLOSE_MIN, HISTORY_CLOSE_MIN, EARLY_MIN, NYSE_EARLY_CLOSE
    try:
        cfg = (market_config.load_config(values) if isinstance(values, str)
               else market_config.configure(values or {}))
    except market_config.MarketConfigError as e:
        raise TMError(str(e))
    opening = market_config.parse_time(cfg["open_time"])
    closing = market_config.parse_time(cfg["close_time"])
    history_close = market_config.parse_time(cfg.get("history_close_time", cfg["close_time"]),
                                             "history_close_time")
    if market_config.session_minutes(cfg) % 5:
        raise TMError("market session length must be a multiple of the five-minute replay interval")
    OPEN_MIN = opening.hour * 60 + opening.minute
    CLOSE_MIN = closing.hour * 60 + closing.minute
    HISTORY_CLOSE_MIN = history_close.hour * 60 + history_close.minute
    if (HISTORY_CLOSE_MIN - OPEN_MIN) % 5:
        raise TMError("history session length must be a multiple of the five-minute replay interval")
    SESSION_BARS = (HISTORY_CLOSE_MIN - OPEN_MIN) // 5
    early = market_config.parse_time(cfg["early_close_time"])
    EARLY_MIN = early.hour * 60 + early.minute
    NYSE_EARLY_CLOSE = cfg.get("early_closes", {})
    return cfg


def parse_now(text):
    """ISO time -> naive UTC. A time without an offset is market-local."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip()
    label = market_config.current()["timezone_label"]
    if t.upper().endswith(" " + label):
        t = t[:-(len(label) + 1)].strip()
    t = t.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise TMError("--now wants a market-local time like \"2026-10-19 10:15\" or ...Z (UTC)")
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=int(ts))


def parse_clock(text, what):
    """'10:15 AM', '10:15am', '15:55' or '3:55' (a bare 1 to 8 o'clock means p.m.) -> minutes after midnight."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*(?:([AaPp])\.?\s*[Mm]\.?)?\s*$", str(text or ""))
    if not m:
        raise TMError("%s wants a %s time like 10:15 AM or 15:55, not %r" % (
            what, market_config.current()["timezone_name"], text))
    h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    if mi > 59 or h > 23 or (ap and not 1 <= h <= 12):
        raise TMError("%s %r is not a clock time" % (what, text))
    if ap == "p" and h != 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    elif not ap and 1 <= h <= 8 and not m.group(1).startswith("0"):  # "08:30" is 24-hour, as written
        h += 12
    return h * 60 + mi


REGIME_LABELS = {"insufficient_history": "too few prior sessions"}


def clock12(minutes):
    h, m = divmod(minutes, 60)
    return market_config.clock(h, m)


def clock24(minutes):
    return "%02d:%02d" % divmod(minutes, 60)


# ---------------------------------------------------------------- data

def chart_url(sym, host="query2"):
    return "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=60d&interval=5m" % (
        host, urllib.parse.quote(market_config.yahoo_symbol(sym)))


def chart_symbol_matches(symbol, yahoo_symbol):
    return not yahoo_symbol or yahoo_symbol.upper() == market_config.yahoo_symbol(symbol).upper()


def _sleep(seconds):
    time.sleep(seconds)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_chart(sym):
    """One request for 60 days of 5-min bars. query2 first, one retry after a 429,
    then query1 on 429 or 5xx."""
    last = None
    network_error = None
    for n, host in enumerate(HOSTS):
        if n:
            _sleep(PAUSE)
        for attempt in (0, 1):
            url = chart_url(sym, host)
            try:
                return market_cache.cached_get(url, lambda: _get(url), CACHE_DIR)
            except market_cache.CacheError as e:
                raise TMError(str(e))
            except urllib.error.HTTPError as e:
                last = e.code
                try:
                    e.close()
                except OSError as exc:
                    raise TMError("could not close Yahoo's HTTP %d response: %s" % (e.code, exc))
                if e.code == 429 and attempt == 0:
                    _sleep(BACKOFF)
                    continue
                if e.code == 429 or e.code >= 500:
                    break
                if e.code == 404:
                    raise TMError("Yahoo has no chart for %s (HTTP 404): check the ticker" % sym.upper())
                raise TMError("Yahoo answered HTTP %d for %s" % (e.code, sym.upper()))
            except urllib.error.URLError as e:
                network_error = str(e.reason)
                break
            except OSError as e:
                network_error = str(e)
                break
    if last == 429:
        raise TMError("Yahoo is rate limiting (HTTP 429). Wait a minute and run it again.")
    if network_error:
        raise TMError("could not reach Yahoo on either host: %s" % network_error)
    raise TMError("Yahoo answered HTTP %s for %s on both hosts. Try again later." % (last, sym.upper()))


def read_offline(path, sym):
    """A saved Yahoo chart file (.json or .json.gz), or a folder holding <SYM>-60d5m.json(.gz)."""
    if os.path.isdir(path):
        for name in ("%s-60d5m.json" % sym.upper(), "%s-60d5m.json.gz" % sym.upper()):
            if os.path.exists(os.path.join(path, name)):
                path = os.path.join(path, name)
                break
        else:
            raise TMError("no %s-60d5m.json(.gz) in %s" % (sym.upper(), path))
    if not os.path.exists(path):
        raise TMError("no offline chart file %s" % path)
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    except OSError as e:
        raise TMError("could not read %s: %s" % (path, e))


def chart_result(text, sym):
    try:
        data = json.loads(text)
    except ValueError:
        raise TMError("Yahoo returned something that is not JSON for %s" % sym.upper())
    chart = data.get("chart") if isinstance(data, dict) else None
    if not isinstance(chart, dict):
        raise TMError("Yahoo returned something unexpected for %s" % sym.upper())
    res = chart.get("result")
    if not res:
        err = chart.get("error") or {}
        raise TMError("Yahoo has no data for %s: %s" % (sym.upper(), err.get("description") or "unknown ticker"))
    return res[0]


def parse_bars(result, now_utc):
    """Yahoo chart result -> (meta, bars, dropped). Regular-session 5-min bars only,
    oldest first. Dropped: bars with a missing price, bars off the 5-minute grid
    (the live tick, e.g. 10:49:45), bars not complete yet (now < start + 5 min,
    where now is the earlier of --now and the data's own regularMarketTime), and
    bars outside the configured market session."""
    meta = result.get("meta") or {}
    profile = market_config.current()
    exchange_timezone = meta.get("exchangeTimezoneName")
    if exchange_timezone and exchange_timezone != profile["timezone"]:
        raise TMError("the data timezone is %s but %s uses %s"
                      % (exchange_timezone, profile["exchange_name"], profile["timezone"]))
    stamps = result.get("timestamp") or []
    q = ((result.get("indicators") or {}).get("quote") or [{}])[0] or {}
    cols = [q.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
    as_of = now_utc
    if as_of.tzinfo is not None:
        as_of = as_of.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    rmt = meta.get("regularMarketTime")
    if (isinstance(rmt, (int, float)) and not isinstance(rmt, bool) and math.isfinite(rmt)
            and utc_of(rmt) < as_of):
        as_of = utc_of(rmt)
    dropped = {"no_price": 0, "off_grid": 0, "not_complete": 0, "outside_hours": 0,
               "invalid_timestamp": 0, "invalid_ohlc": 0, "invalid_volume": 0,
               "duplicate_timestamp": 0}
    bars = {}
    for i, ts in enumerate(stamps):
        o, h, l, c, v = [col[i] if i < len(col) else None for col in cols]
        if ts is None:
            dropped["no_price"] += 1
            continue
        try:
            if isinstance(ts, bool) or (isinstance(ts, float) and not ts.is_integer()):
                raise ValueError("timestamp is not a whole number")
            ts = int(ts)
        except (TypeError, ValueError, OverflowError):
            dropped["invalid_timestamp"] += 1
            continue
        if ts % INTERVAL:
            dropped["off_grid"] += 1
            continue
        start = utc_of(ts)
        local = to_eastern(start)
        day_session = market_config.session(local.date(), profile)
        if profile["market"] == "IN" and not market_config.calendar_known(local.date(), profile):
            raise TMError(market_config.calendar_note(local.date(), profile))
        if day_session is None:
            dropped["outside_hours"] += 1
            continue
        session_open, session_close = day_session
        open_min = session_open.hour * 60 + session_open.minute
        close_min = session_close.hour * 60 + session_close.minute
        mins = local.hour * 60 + local.minute - open_min
        if mins < 0 or mins >= close_min - open_min:
            dropped["outside_hours"] += 1
            continue
        if None in (o, h, l, c):
            dropped["no_price"] += 1
            continue
        try:
            o, h, l, c = float(o), float(h), float(l), float(c)
        except (TypeError, ValueError, OverflowError):
            dropped["invalid_ohlc"] += 1
            continue
        if (not all(math.isfinite(x) for x in (o, h, l, c)) or
                min(o, h, l, c) <= 0 or h < max(o, l, c) or l > min(o, h, c)):
            dropped["invalid_ohlc"] += 1
            continue
        try:
            volume = float(v or 0)
        except (TypeError, ValueError, OverflowError):
            dropped["invalid_volume"] += 1
            continue
        if not math.isfinite(volume) or volume < 0:
            dropped["invalid_volume"] += 1
            continue
        if start + datetime.timedelta(seconds=INTERVAL) > as_of:
            dropped["not_complete"] += 1
            continue
        if ts in bars:
            dropped["duplicate_timestamp"] += 1
            bars[ts]["duplicate_count"] = bars[ts].get("duplicate_count", 0) + 1
            continue
        bars[ts] = {"date": local.date().isoformat(), "slot": mins // 5, "start": local.strftime("%H:%M"),
                    "o": o, "h": h, "l": l, "c": c, "v": volume}
    return meta, [bars[t] for t in sorted(bars)], dropped


def split_sessions(bars):
    """{date: {slot: bar}}."""
    days = {}
    for b in bars:
        days.setdefault(b["date"], {})[b["slot"]] = b
    return days


def full_sessions(days, before, session_bars=None):
    """Calendar-complete, gap-free sessions before the plan's date, oldest first."""
    required_bars = SESSION_BARS if session_bars is None else int(session_bars)
    profile = market_config.current()
    full, short = [], []
    for d in sorted(days):
        if d >= before:
            continue
        s = days[d]
        day = datetime.date.fromisoformat(d)
        if profile["market"] == "IN" and not market_config.calendar_known(day, profile):
            raise TMError(market_config.calendar_note(day, profile))
        scheduled = market_config.session(day, profile)
        if scheduled is None:
            continue
        opening, closing = scheduled
        open_min = opening.hour * 60 + opening.minute
        scheduled_bars = (closing.hour * 60 + closing.minute - open_min) // 5
        configured_close = market_config.parse_time(
            profile.get("history_close_time", profile["close_time"]))
        available_close = min(closing, configured_close)
        available_bars = (available_close.hour * 60 + available_close.minute - open_min) // 5
        expected_bars = min(scheduled_bars, available_bars)
        complete = (expected_bars >= required_bars and
                    all(i in s and not s[i].get("duplicate_count") for i in range(required_bars)))
        if complete:
            full.append((d, [s[i] for i in range(required_bars)]))
        else:
            short.append({"date": d, "bars": len(s)})
    return full, short


# ---------------------------------------------------------------- the simulation (sim.py)

def select_history(days, before, minimum_bars):
    """Choose the latest cutoff supported by at least MIN_SESSIONS complete days."""
    best_sessions, best_short = [], []
    for count in range(SESSION_BARS, max(0, minimum_bars - 1), -1):
        sessions, short = full_sessions(days, before, count)
        if len(sessions) >= MIN_SESSIONS:
            return count, sessions, short
        if len(sessions) > len(best_sessions):
            best_sessions, best_short = sessions, short
    return None, best_sessions, best_short


def _slot_intervals(slots, opening_min):
    intervals = []
    ordered = sorted(slots)
    if not ordered:
        return intervals
    start = previous = ordered[0]
    for slot in ordered[1:]:
        if slot != previous + 1:
            intervals.append({"from": clock24(opening_min + start * 5),
                              "to": clock24(opening_min + (previous + 1) * 5)})
            start = slot
        previous = slot
    intervals.append({"from": clock24(opening_min + start * 5),
                      "to": clock24(opening_min + (previous + 1) * 5)})
    return intervals


def _effective_asof(meta, now_utc):
    asof = now_utc
    if asof.tzinfo is not None:
        asof = asof.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    reported = meta.get("regularMarketTime")
    if isinstance(reported, (int, float)) and math.isfinite(reported):
        provider_time = utc_of(reported)
        if provider_time < asof:
            asof = provider_time
    return asof


def data_quality(meta, bars, dropped, plan_date, now_utc, cutoff_bars, provider_metadata=None):
    """Report candle coverage without treating absent bars as valid or fabricated."""
    profile = market_config.current()
    days = split_sessions(bars)
    asof = _effective_asof(meta, now_utc)
    asof_local = to_eastern(asof)
    first = min(days) if days else None
    last_seen = max(days) if days else None
    last_day = min(max(last_seen, plan_date), asof_local.date().isoformat()) if last_seen else None
    sessions = []
    day = datetime.date.fromisoformat(first) if first else None
    end_day = datetime.date.fromisoformat(last_day) if last_day else None
    while day and end_day and day <= end_day:
        schedule = market_config.session(day, profile)
        if profile["market"] == "IN" and not market_config.calendar_known(day, profile):
            raise TMError(market_config.calendar_note(day, profile))
        if schedule:
            opening, closing = schedule
            open_min = opening.hour * 60 + opening.minute
            close_min = closing.hour * 60 + closing.minute
            expected = (close_min - open_min) // 5
            if day < asof_local.date():
                elapsed = expected
            elif day == asof_local.date():
                elapsed = min(expected, max(0, int((asof_local.hour * 60 + asof_local.minute - open_min) // 5)))
            else:
                elapsed = 0
            observed = days.get(day.isoformat(), {})
            present = {slot for slot in observed if 0 <= slot < expected}
            missing = [slot for slot in range(elapsed) if slot not in present]
            duplicates = sum(int(bar.get("duplicate_count", 0)) for bar in observed.values())
            duplicate_slots = {slot for slot, bar in observed.items()
                                if bar.get("duplicate_count") and 0 <= slot < expected}
            selected_cutoff_complete = (
                day.isoformat() < plan_date and expected >= cutoff_bars and
                all(slot in present and not observed[slot].get("duplicate_count")
                    for slot in range(cutoff_bars))
            )
            complete = elapsed == expected and not missing and not duplicates
            if missing or duplicates:
                status = "incomplete"
            elif complete:
                status = "complete"
            else:
                status = "in_progress"
            configured_window = max(0, int(profile.get("flatten_minutes_before_close", 0)))
            late_start = max(open_min, close_min - configured_window)
            first_late = int(math.ceil((late_start - open_min) / 5.0))
            late_slots = list(range(first_late, expected))
            late_missing = [slot for slot in late_slots if slot < elapsed and slot not in present]
            late_duplicates = [slot for slot in late_slots if slot < elapsed and slot in duplicate_slots]
            if not late_slots:
                late_status = "not_configured"
            elif late_missing or late_duplicates:
                late_status = "incomplete"
            elif elapsed <= first_late:
                late_status = "not_reached"
            elif elapsed < expected:
                late_status = "in_progress"
            else:
                late_status = "complete"
            sessions.append({
                "date": day.isoformat(),
                "status": status,
                "expected_bars": expected,
                "elapsed_bars": elapsed,
                "observed_bars": len(present),
                "missing_intervals": _slot_intervals(missing, open_min),
                "duplicate_timestamps": duplicates,
                "duplicate_intervals": _slot_intervals(duplicate_slots, open_min),
                "selected_cutoff_complete": selected_cutoff_complete,
                "late_window": {
                    "from": clock24(open_min + first_late * 5),
                    "to": clock24(close_min),
                    "status": late_status,
                    "missing_intervals": _slot_intervals(late_missing, open_min),
                    "duplicate_intervals": _slot_intervals(late_duplicates, open_min),
                },
            })
        day += datetime.timedelta(days=1)

    before_plan = [row for row in sessions if row["date"] < plan_date]
    late_evaluated = [row for row in before_plan if row["late_window"]["status"] != "not_configured"]
    delay = meta.get("exchangeDataDelayedBy")
    if isinstance(delay, (int, float)) and not isinstance(delay, bool) and math.isfinite(delay) and delay >= 0:
        delay_status = "reported_delayed" if delay > 0 else "provider_reports_zero_delay"
        delay_seconds = int(delay)
    else:
        delay_status = "unknown"
        delay_seconds = None
    latest = bars[-1] if bars else None
    latest_age = None
    if latest:
        latest_local = datetime.datetime.combine(
            datetime.date.fromisoformat(latest["date"]),
            datetime.time(int(latest["start"][:2]), int(latest["start"][3:])),
        ) + datetime.timedelta(minutes=5)
        latest_utc = market_config.to_utc(latest_local, profile)
        latest_age = max(0, int((asof - latest_utc).total_seconds()))
    history_close = market_config.parse_time(
        profile.get("history_close_time", profile["close_time"]))
    cutoff_minutes = (market_config.parse_time(profile["open_time"]).hour * 60 +
                      market_config.parse_time(profile["open_time"]).minute + cutoff_bars * 5)
    return {
        "provider": dict(provider_metadata or {}),
        "provider_delay": {
            "status": delay_status,
            "reported_seconds": delay_seconds,
            "latest_completed_bar_age_seconds": latest_age,
            "meaning": "bar age is not proof of real-time or delayed delivery",
        },
        "timezone_basis": meta.get("exchangeTimezoneName") or profile["timezone"],
        "configured_history_limit": history_close.strftime("%H:%M"),
        "selected_cutoff": clock24(cutoff_minutes),
        "sessions": sessions,
        "summary": {
            "complete_sessions_before_plan": sum(1 for row in before_plan if row["status"] == "complete"),
            "incomplete_sessions_before_plan": sum(1 for row in before_plan if row["status"] == "incomplete"),
            "selected_cutoff_complete_sessions": sum(
                1 for row in before_plan if row["selected_cutoff_complete"]),
            "late_window_complete_before_plan": sum(
                1 for row in late_evaluated if row["late_window"]["status"] == "complete"),
            "late_window_sessions_before_plan": len(late_evaluated),
            "duplicate_timestamps": sum(row["duplicate_timestamps"] for row in sessions),
            "dropped": dict(dropped),
        },
    }


def build_pool(sessions, session_bars=None):
    """pool[i] = every past session's bar i as (o, h, l, c) / bar i-1's close, in date order."""
    count = SESSION_BARS if session_bars is None else int(session_bars)
    pool = [[] for _ in range(count)]
    for _, D in sessions:
        for i in range(1, count):
            pc = D[i - 1]["c"]
            pool[i].append((D[i]["o"] / pc, D[i]["h"] / pc, D[i]["l"] / pc, D[i]["c"] / pc))
    return pool


def pct(a, q):
    return a[min(len(a) - 1, int(q * len(a)))]


def simulate(pool, entry, stop, target, k, last, replays=10000, seed=19, window=2, side="buy",
             cost_model=None, quantity=1, session_bars=None):
    """Monte Carlo replays of bars k+1..last. Same draws and order as the reel's sim.py."""
    long = side == "buy"
    count = len(pool) if session_bars is None else int(session_bars)
    risk = (entry - stop) if long else (stop - entry)
    r_target = round(((target - entry) if long else (entry - target)) / risk, 4)

    def slot(rng, i):
        return i if window == 0 else min(count - 1, max(1, i + rng.randint(-window, window)))

    rng = random.Random(seed)
    choice = rng.choice
    outcomes, closes, paths = [], [], []
    gross_pnls, costs = [], []
    for n in range(replays):
        p = entry
        outcome = None
        keep = n < SAMPLE_PATHS
        path = [entry]
        for i in range(k + 1, last + 1):
            o, h, l, c = choice(pool[slot(rng, i)])
            hi, lo, cl = p * h, p * l, p * c
            if outcome is None:
                if long:
                    if lo <= stop:
                        outcome = "stop"        # both inside one bar: count the loss (conservative)
                    elif hi >= target:
                        outcome = "target"
                else:
                    if hi >= stop:
                        outcome = "stop"
                    elif lo <= target:
                        outcome = "target"
            p = cl
            if keep:
                path.append(round(p, 2))
        outcomes.append(outcome or "close")
        closes.append(p)
        if cost_model:
            exit_price = target if outcome == "target" else stop if outcome == "stop" else p
            gross_pnls.append(((exit_price - entry) if long else (entry - exit_price)) * quantity)
            costs.append(market_costs.round_trip(entry, exit_price, quantity, cost_model, side)["total"])
        if keep:
            paths.append(path)
    cnt = {x: outcomes.count(x) for x in ("target", "stop", "close")}
    green = sum(1 for o, p in zip(outcomes, closes)
                if o == "target" or (o == "close" and (p > entry if long else p < entry)))
    Rs = [r_target if o == "target" else -1.0 if o == "stop" else ((p - entry) if long else (entry - p)) / risk
          for o, p in zip(outcomes, closes)]
    srt = sorted(closes)
    # percentile bands per bar for the fan chart: a second run of 2,000 paths, same seed
    rng = random.Random(seed)
    choice = rng.choice
    allp = []
    for n in range(BAND_PATHS):
        p = entry
        path = [entry]
        for i in range(k + 1, last + 1):
            o, h, l, c = choice(pool[slot(rng, i)])
            p = p * c
            path.append(p)
        allp.append(path)
    bands = []
    for j in range(last - k + 1):
        col = sorted(pp[j] for pp in allp)
        bands.append([round(pct(col, q), 2) for q in BAND_Q])
    lo_, hi_ = pct(srt, 0.01), pct(srt, 0.99)
    W = (hi_ - lo_) / HIST_BINS
    bins = [0] * HIST_BINS
    for c in srt:
        b = int((c - lo_) / W) if W > 0 else 0
        if 0 <= b < HIST_BINS:
            bins[b] += 1
    result = {
        "replays": replays, "seed": seed, "window": window, "bars_left": last - k,
        "p_target": round(cnt["target"] / replays, 4), "p_stop": round(cnt["stop"] / replays, 4),
        "p_neither": round(cnt["close"] / replays, 4), "p_green": round(green / replays, 4),
        "median_close": round(pct(srt, 0.5), 2), "p5_close": round(pct(srt, 0.05), 2),
        "p95_close": round(pct(srt, 0.95), 2), "avg_R": round(statistics.mean(Rs), 3),
        "r_at_target": r_target, "band_paths": BAND_PATHS, "bands": bands, "sample_paths": paths,
        "hist": {"lo": round(lo_, 2), "hi": round(hi_, 2), "bins": bins},
    }
    if cost_model:
        result.update(
            quantity=quantity,
            avg_gross_pnl=round(statistics.mean(gross_pnls), 2),
            avg_costs=round(statistics.mean(costs), 2),
            avg_net_pnl=round(statistics.mean(g - c for g, c in zip(gross_pnls, costs)), 2),
        )
        if risk > 0:
            cost_r = statistics.mean(costs) / (risk * quantity)
            result.update(avg_cost_R=round(cost_r, 3), avg_net_R=round(statistics.mean(Rs) - cost_r, 3))
    return result


# ---------------------------------------------------------------- stop rules and the history replay

def cents_away(x, long):
    """Round a stop to the cent, away from the entry: down for a buy, up for a sell."""
    c = round(x * 100, 4)
    return (math.floor(c) if long else math.ceil(c)) / 100.0


def opening_range(D, n):
    """(high, low) of the first n bars of a session given as {slot: bar} or a list."""
    rows = [D[i] for i in range(n)]
    return max(b["h"] for b in rows), min(b["l"] for b in rows)


def rule_stop(rule, oh, ol, entry, long):
    r = rule["stop_rule"]
    if r == "or_mid":
        return cents_away((oh + ol) / 2, long)
    if r in ("or_low", "or_high"):
        return cents_away(ol if long else oh, long)
    frac = rule["stop_pct"] / 100.0
    return cents_away(entry * (1 - frac) if long else entry * (1 + frac), long)


def _wilson_bounds(successes, trials, confidence_level):
    if trials <= 0:
        return None
    z = statistics.NormalDist().inv_cdf((1.0 + confidence_level) / 2.0)
    proportion = successes / float(trials)
    z_squared = z * z
    denominator = 1.0 + z_squared / trials
    center = (proportion + z_squared / (2.0 * trials)) / denominator
    margin = (z * math.sqrt(proportion * (1.0 - proportion) / trials +
                            z_squared / (4.0 * trials * trials)) / denominator)
    return max(0.0, center - margin), min(1.0, center + margin)


def wilson_interval(successes, trials, confidence_level):
    """Return a rounded Wilson score interval for a binomial proportion."""
    bounds = _wilson_bounds(successes, trials, confidence_level)
    return [round(bound, 4) for bound in bounds] if bounds is not None else None


def outcome_validation(trades, target_r, confidence_level):
    decisive = sum(1 for trade in trades if trade["outcome"] in ("target", "stop"))
    targets = sum(1 for trade in trades if trade["outcome"] == "target")
    break_even = 1.0 / (1.0 + target_r)
    bounds = _wilson_bounds(targets, decisive, confidence_level)
    interval = [round(bound, 4) for bound in bounds] if bounds is not None else None
    if bounds is None:
        assessment = "insufficient_decisive_outcomes"
        target_rate = None
    else:
        target_rate = targets / float(decisive)
        assessment = ("above_break_even" if bounds[0] > break_even else
                      "below_break_even" if bounds[1] < break_even else "inconclusive")
    return {
        "decisive_trades": decisive,
        "target_share": round(target_rate, 4) if target_rate is not None else None,
        "target_share_wilson_interval": interval,
        "confidence_level": confidence_level,
        "gross_break_even_target_share": round(break_even, 4),
        "assessment": assessment,
    }


METRIC_ASSUMPTIONS = (
    "Computed from the fixed-rule history trades in chronological order; no parameters are fitted.",
    "R per trade uses the planned stop distance; a gap through the stop still counts -1R.",
    "Sharpe and Sortino are per trade with a zero benchmark return and are not annualized.",
    "Sortino uses downside deviation below 0R over all trades.",
    "Drawdown is peak-to-trough on cumulative R starting from zero before the first trade.",
    "Past sessions in the data are a small sample; these figures are diagnostics, not forecasts.",
)


def _drawdown(values, dates):
    """Largest peak-to-trough fall of the running sum, starting from zero."""
    equity, peak, peak_date = 0.0, 0.0, None
    worst, worst_from, worst_to = 0.0, None, None
    for value, day in zip(values, dates):
        equity += value
        if equity > peak:
            peak, peak_date = equity, day
        if peak - equity > worst:
            worst, worst_from, worst_to = peak - equity, peak_date, day
    return worst, worst_from, worst_to


def _ratio(gains, losses):
    return round(gains / losses, 3) if losses > 0 else None


def performance_metrics(trades):
    """Per-trade performance figures for chronologically ordered history trades."""
    rs = [float(trade["R"]) for trade in trades]
    dates = [trade.get("date") for trade in trades]
    count = len(rs)
    result = {
        "trades": count,
        "wins": sum(1 for r in rs if r > 0),
        "losses": sum(1 for r in rs if r < 0),
        "flat": sum(1 for r in rs if r == 0),
        "win_rate": None, "expectancy_r": None, "total_r": None, "profit_factor_r": None,
        "sharpe_per_trade": None, "sortino_per_trade": None, "max_drawdown_r": None,
        "max_drawdown_from": None, "max_drawdown_to": None,
        "longest_losing_streak": 0, "longest_winning_streak": 0,
        "assumptions": list(METRIC_ASSUMPTIONS),
    }
    if not count:
        return result
    mean = statistics.mean(rs)
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    stdev = statistics.stdev(rs) if count >= 2 else 0.0
    downside = math.sqrt(sum(min(r, 0.0) ** 2 for r in rs) / count)
    worst, worst_from, worst_to = _drawdown(rs, dates)
    streaks = {"win": 0, "loss": 0}
    run_sign, run_length = 0, 0
    for r in rs:
        sign = (r > 0) - (r < 0)
        run_length = run_length + 1 if sign == run_sign and sign else (1 if sign else 0)
        run_sign = sign
        if sign > 0:
            streaks["win"] = max(streaks["win"], run_length)
        elif sign < 0:
            streaks["loss"] = max(streaks["loss"], run_length)
    result.update(
        win_rate=round(result["wins"] / float(count), 4),
        expectancy_r=round(mean, 3),
        total_r=round(sum(rs), 3),
        profit_factor_r=_ratio(gains, losses),
        sharpe_per_trade=round(mean / stdev, 3) if stdev > 0 else None,
        sortino_per_trade=round(mean / downside, 3) if downside > 0 else None,
        max_drawdown_r=round(worst, 3),
        max_drawdown_from=worst_from,
        max_drawdown_to=worst_to,
        longest_losing_streak=streaks["loss"],
        longest_winning_streak=streaks["win"],
    )
    if any("net_pnl" in trade for trade in trades):
        net = [float(trade["net_pnl"]) for trade in trades]
        net_worst, net_from, net_to = _drawdown(net, dates)
        result["net_pnl"] = {
            "total": round(sum(net), 2),
            "average": round(statistics.mean(net), 2),
            "profit_factor": _ratio(sum(v for v in net if v > 0), -sum(v for v in net if v < 0)),
            "max_drawdown": round(net_worst, 2),
            "max_drawdown_from": net_from,
            "max_drawdown_to": net_to,
            "basis": "estimated costs from the configured cost model; not actual fills",
        }
    return result


BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_MIN_TRADES = 10


def _percentile(sorted_values, q):
    """Nearest-rank percentile of an already sorted list."""
    return sorted_values[int(round(q * (len(sorted_values) - 1)))]


def trade_bootstrap(rs, seed=19, resamples=BOOTSTRAP_RESAMPLES, block=None):
    """Circular block bootstrap of a chronological R sequence.

    Each resample stitches randomly started blocks of consecutive trades (wrapping
    at the end) until it has as many trades as the history, so short runs of
    dependent outcomes stay together. The block length defaults to the cube root
    of the trade count, a common rule of thumb; it is not tuned to the data.
    """
    rs = [float(r) for r in rs]
    count = len(rs)
    if count < BOOTSTRAP_MIN_TRADES:
        return {"available": False,
                "reason": "needs at least %d trades; history has %d" % (BOOTSTRAP_MIN_TRADES, count)}
    block = block or max(1, int(round(count ** (1.0 / 3.0))))
    rng = random.Random(seed)
    totals, drawdowns = [], []
    for _ in range(resamples):
        sample = []
        while len(sample) < count:
            start = rng.randrange(count)
            sample.extend(rs[(start + offset) % count] for offset in range(block))
        sample = sample[:count]
        totals.append(sum(sample))
        drawdowns.append(_drawdown(sample, [None] * count)[0])
    totals.sort()
    drawdowns.sort()
    return {
        "available": True,
        "method": "circular block bootstrap of the chronological trade R sequence",
        "resamples": resamples,
        "block_length": block,
        "seed": seed,
        "trades_per_resample": count,
        "total_r": {"p05": round(_percentile(totals, 0.05), 3),
                    "p50": round(_percentile(totals, 0.5), 3),
                    "p95": round(_percentile(totals, 0.95), 3)},
        "max_drawdown_r": {"p50": round(_percentile(drawdowns, 0.5), 3),
                           "p95": round(_percentile(drawdowns, 0.95), 3)},
        "share_total_r_below_zero": round(sum(1 for t in totals if t < 0) / float(resamples), 4),
        "assumptions": [
            "Resamples only the trades this history produced; it cannot create conditions the "
            "sample never saw.",
            "Block length is the rounded cube root of the trade count, not fitted to the data.",
            "Spread across resamples describes sampling uncertainty in this history, not a forecast.",
        ],
    }


def _session_regimes(sessions, lookback, neutral_band_pct):
    """Classify each session using only closes from earlier complete sessions."""
    prior_closes = []
    regimes = {}
    for day, bars in sessions:
        regime = "insufficient_history"
        if len(prior_closes) >= lookback:
            baseline = statistics.mean(prior_closes[-lookback:])
            change_pct = (prior_closes[-1] / baseline - 1.0) * 100.0
            regime = ("uptrend" if change_pct > neutral_band_pct else
                      "downtrend" if change_pct < -neutral_band_pct else "sideways")
        regimes[day] = regime
        if bars:
            last_bar = bars[max(bars)] if isinstance(bars, dict) else bars[-1]
            prior_closes.append(last_bar["c"])
    return regimes


def _period_summary(sessions, trades, target_r, confidence_level):
    dates = {day for day, _ in sessions}
    period_trades = [trade for trade in trades if trade["date"] in dates]
    return {
        "sessions": len(sessions),
        "from": min(dates) if dates else None,
        "to": max(dates) if dates else None,
        "triggered": len(period_trades),
        "target": sum(1 for trade in period_trades if trade["outcome"] == "target"),
        "stop": sum(1 for trade in period_trades if trade["outcome"] == "stop"),
        "close": sum(1 for trade in period_trades if trade["outcome"] == "close"),
        "avg_R": (round(statistics.mean(trade["R"] for trade in period_trades), 3)
                  if period_trades else None),
        "validation": outcome_validation(period_trades, target_r, confidence_level),
        "metrics": performance_metrics(period_trades),
    }


def _walk_forward_summary(sessions, trades, holdout_fraction, target_r, confidence_level,
                          forward_folds=3):
    if len(sessions) < 2:
        earlier, holdout = sessions, []
    else:
        split = max(1, min(len(sessions) - 1,
                           int(len(sessions) * (1.0 - holdout_fraction))))
        earlier, holdout = sessions[:split], sessions[split:]
    fold_count = min(forward_folds, len(holdout))
    folds = []
    for index in range(fold_count):
        start = int(index * len(holdout) / fold_count)
        end = int((index + 1) * len(holdout) / fold_count)
        folds.append(_period_summary(
            holdout[start:end], trades, target_r, confidence_level))
    holdout_dates = {day for day, _ in holdout}
    score_rows = [{"score": trade["score"], "outcome_r": trade["R"]}
                  for trade in trades
                  if trade.get("date") in holdout_dates and trade.get("score") is not None]
    return {
        "method": "chronological fixed-rule holdout in sequential folds; no parameters are fitted",
        "holdout_fraction": holdout_fraction,
        "earlier": _period_summary(earlier, trades, target_r, confidence_level),
        "holdout": _period_summary(holdout, trades, target_r, confidence_level),
        "folds": folds,
        "score_validation": trade_scoring.outcome_buckets(score_rows),
    }


def _regime_summary(trades, target_r, confidence_level):
    groups = {}
    for trade in trades:
        groups.setdefault(trade["regime"], []).append(trade)
    return {
        regime: {
            "triggered": len(rows),
            "target": sum(1 for trade in rows if trade["outcome"] == "target"),
            "stop": sum(1 for trade in rows if trade["outcome"] == "stop"),
            "close": sum(1 for trade in rows if trade["outcome"] == "close"),
            "avg_R": round(statistics.mean(trade["R"] for trade in rows), 3),
            "validation": outcome_validation(rows, target_r, confidence_level),
        }
        for regime, rows in sorted(groups.items())
    }


EVIDENCE_MIN_TRADES = 30       # below this the evidence verdict is always INCONCLUSIVE
PROVEN_MIN_TRADES = 100        # PROVEN also needs a declared one-time holdout and both benchmarks beaten
EVIDENCE_CONFIDENCE = 0.90     # before the multiple-testing adjustment
EVIDENCE_RESAMPLES = 2000
BENCHMARK_RUNS = 200


def _exit_r(D, k, e, s, t, last, long):
    """R of a long/short entered at bar k's close e, stop s, target t, stop checked first, else the close."""
    risk = (e - s) if long else (s - e)
    for b in D[k + 1:last + 1]:
        if (b["l"] <= s) if long else (b["h"] >= s):
            return -1.0
        if (b["h"] >= t) if long else (b["l"] <= t):
            return ((t - e) if long else (e - t)) / risk
    cl = D[last]["c"]
    return ((cl - e) if long else (e - cl)) / risk


def benchmarks(sessions, rule, last, trades, side="buy", seed=19, runs=BENCHMARK_RUNS):
    """Gross-R benchmarks on the sessions where the rule fired, with the same risk per share.

    random entry: a random bar after the opening range (seeded), same stop distance and target R.
    buy and hold: in at the close of the last opening-range bar, out at the --until close.
    Both are gross, so they are compared with the rule's gross R."""
    long = side == "buy"
    n = rule["or_minutes"] // 5
    by_day = dict(sessions)
    rows = []
    for tr in trades:
        D = by_day.get(tr["date"])
        risk = abs(tr["entry"] - tr["stop"])
        if D is None or risk <= 0 or last <= n:
            continue
        rows.append((D, risk, tr["R"]))
    if not rows:
        return {"available": False, "reason": "no trades to compare"}
    rng = random.Random(seed)
    rule_mean = statistics.mean(r for _, _, r in rows)
    run_means = []
    for _ in range(runs):
        rs = []
        for D, risk, _ in rows:
            k = rng.randrange(n, last)
            e = D[k]["c"]
            s = e - risk if long else e + risk
            t = e + rule["target_r"] * risk if long else e - rule["target_r"] * risk
            rs.append(_exit_r(D, k, e, s, t, last, long))
        run_means.append(statistics.mean(rs))
    run_means.sort()
    bh = [((D[last]["c"] - D[n - 1]["c"]) if long else (D[n - 1]["c"] - D[last]["c"])) / risk
          for D, risk, _ in rows]
    diffs = [r - b for (_, _, r), b in zip(rows, bh)]
    diff_lo = _mean_interval(diffs, seed, EVIDENCE_CONFIDENCE)[0] if len(diffs) >= 2 else None
    share_ge = sum(1 for m in run_means if m >= rule_mean) / float(runs)
    return {
        "available": True, "trades": len(rows), "basis": "gross R",
        "rule_mean_r": round(rule_mean, 3),
        "random_entry": {"runs": runs, "seed": seed, "median_mean_r": round(_percentile(run_means, 0.5), 3),
                         "p95_mean_r": round(_percentile(run_means, 0.95), 3),
                         "share_of_runs_at_or_above_rule": round(share_ge, 4),
                         "beaten": share_ge <= 1.0 - EVIDENCE_CONFIDENCE},
        "buy_and_hold": {"mean_r": round(statistics.mean(bh), 3),
                         "rule_minus_hold_lower_bound": round(diff_lo, 3) if diff_lo is not None else None,
                         "beaten": diff_lo is not None and diff_lo > 0},
    }


def _mean_interval(values, seed, confidence, resamples=EVIDENCE_RESAMPLES):
    """Seeded i.i.d. bootstrap interval of the mean -> (low, high)."""
    rng = random.Random(seed)
    count = len(values)
    means = sorted(sum(values[rng.randrange(count)] for _ in range(count)) / float(count)
                   for _ in range(resamples))
    tail = (1.0 - confidence) / 2.0
    return _percentile(means, tail), _percentile(means, 1.0 - tail)


def evidence(history, bench=None, variants_tried=1, holdout_once=False, seed=19):
    """The evidence block for the real past trades -> dict with a verdict.

    Verdicts: INCONCLUSIVE, REJECTED, PROMISING (needs paper evidence) and PROVEN, which also needs
    at least 100 trades, a holdout the user declares was looked at once, and both benchmarks beaten."""
    trades = history.get("trades") or []
    n = len(trades)
    variants = max(1, int(variants_tried or 1))
    confidence = 1.0 - (1.0 - EVIDENCE_CONFIDENCE) / variants    # Bonferroni
    net = n and all("net_R" in t for t in trades)
    rs = [float(t["net_R"] if net else t["R"]) for t in trades]
    out = {"trades": n, "basis": "net of estimated costs" if net else "gross (no cost model)",
           "variants_tried": variants, "confidence": round(confidence, 4),
           "multiple_testing_note": (
               "%d variant%s tried. Each extra stop, target, symbol or time tried makes a lucky result more "
               "likely: at %.0f%% confidence about 1 in %d variants looks good by chance alone, so the range "
               "uses %.1f%% confidence (Bonferroni). Pass --variants-tried N honestly."
               % (variants, "" if variants == 1 else "s", EVIDENCE_CONFIDENCE * 100,
                  int(round(1 / (1 - EVIDENCE_CONFIDENCE))), confidence * 100)),
           "benchmarks": bench or {"available": False, "reason": "not computed"}}
    if n:
        out["expectancy_r"] = round(statistics.mean(rs), 3)
    if n >= 2:
        lo, hi = _mean_interval(rs, seed, confidence)
        out["expectancy_range"] = [round(lo, 3), round(hi, 3)]
    if n < EVIDENCE_MIN_TRADES:
        verdict_, why = "INCONCLUSIVE", "%d trades is under %d: noise" % (n, EVIDENCE_MIN_TRADES)
    elif out["expectancy_range"][1] < 0:
        verdict_, why = "REJECTED", "even the top of the range is below 0R"
    elif out["expectancy_range"][0] > 0:
        b = bench or {}
        beat_all = bool(b.get("available") and b["random_entry"]["beaten"] and b["buy_and_hold"]["beaten"])
        if n >= PROVEN_MIN_TRADES and holdout_once and beat_all and net:
            verdict_, why = "PROVEN", ("%d trades, the whole range above 0R after costs, both benchmarks beaten, "
                                       "holdout declared looked at once (not verifiable by this tool)" % n)
        else:
            missing = []
            if n < PROVEN_MIN_TRADES:
                missing.append("%d trades (needs %d)" % (n, PROVEN_MIN_TRADES))
            if not holdout_once:
                missing.append("no one-time holdout declared")
            if not beat_all:
                missing.append("benchmarks not both beaten")
            if not net:
                missing.append("no costs")
            verdict_, why = "PROMISING", "range above 0R, but not proven: %s; needs paper evidence" % "; ".join(missing)
    else:
        verdict_, why = "INCONCLUSIVE", "the range spans 0R"
    out["verdict"] = verdict_
    out["why"] = why
    return out


def history_replay(sessions, rule, last, side="buy", cost_model=None, quantity=1):
    """The plan's rule on every past full session: entry = the first bar after the
    opening range to close beyond it (up to the --until bar), then stop first, then
    target, bar by bar, else the close at --until."""
    long = side == "buy"
    n = rule["or_minutes"] // 5
    trades = []
    validation_settings = market_config.current()["timemachine_validation"]
    regimes = _session_regimes(
        sessions, validation_settings["lookback_sessions"],
        validation_settings["neutral_band_pct"])
    for d, D in sessions:
        oh, ol = opening_range(D, n)
        kk = next((i for i in range(n, last + 1) if (D[i]["c"] > oh if long else D[i]["c"] < ol)), None)
        if kk is None:
            continue
        e = round(D[kk]["c"], 2)
        s = rule_stop(rule, oh, ol, e, long)
        risk = (e - s) if long else (s - e)
        if risk <= 0:
            continue
        t = round(e + rule["target_r"] * risk, 2) if long else round(e - rule["target_r"] * risk, 2)
        oc, exit_price = None, None
        for b in D[kk + 1:last + 1]:
            if (b["l"] <= s) if long else (b["h"] >= s):
                oc = "stop"
                exit_price = s
                break
            if (b["h"] >= t) if long else (b["l"] <= t):
                oc = "target"
                exit_price = t
                break
        cl = D[last]["c"]
        if exit_price is None:
            exit_price = cl
        R = ((t - e) if long else (e - t)) / risk if oc == "target" else -1.0 if oc == "stop" else \
            ((cl - e) if long else (e - cl)) / risk
        breakout_pct = ((e / oh - 1.0) if long else (ol / e - 1.0)) * 100.0
        score_config = market_config.current()["trade_scoring"]
        momentum_score = min(
            100.0, max(0.0, breakout_pct / score_config["orb_breakout_scale_pct"] * 100.0))
        score = trade_scoring.score(
            {"market_structure": 100.0, "momentum": momentum_score, "data_quality": 100.0},
            score_config["orb_weights"])
        trade = {"date": d, "time": clock12(OPEN_MIN + 5 * (kk + 1)), "entry": e, "stop": s, "target": t,
                 "outcome": oc or "close", "R": round(R, 2), "regime": regimes[d],
                 "score": score["score"], "score_breakdown": score["score_breakdown"],
                 "weights_used": score["weights_used"]}
        if cost_model:
            gross = ((exit_price - e) if long else (e - exit_price)) * quantity
            charge = market_costs.round_trip(e, exit_price, quantity, cost_model, side)
            trade.update(exit_price=round(exit_price, 2), gross_pnl=round(gross, 2),
                         costs=charge["total"], net_pnl=round(gross - charge["total"], 2))
            if risk > 0:
                trade["net_R"] = round(R - charge["total"] / (risk * quantity), 3)
        trades.append(trade)
    result = {
        "sessions": len(sessions), "triggered": len(trades),
        "target": sum(1 for x in trades if x["outcome"] == "target"),
        "stop": sum(1 for x in trades if x["outcome"] == "stop"),
        "close": sum(1 for x in trades if x["outcome"] == "close"),
        "green": sum(1 for x in trades if x["R"] > 0),
        "avg_R": round(statistics.mean(x["R"] for x in trades), 3) if trades else None,
        "rule": rule, "trades": trades,
        "walk_forward": _walk_forward_summary(
            sessions, trades, validation_settings["holdout_fraction"], rule["target_r"],
            validation_settings["confidence_level"], validation_settings["forward_folds"]),
        "regime_settings": {
            "lookback_sessions": validation_settings["lookback_sessions"],
            "neutral_band_pct": validation_settings["neutral_band_pct"],
        },
        "validation": outcome_validation(
            trades, rule["target_r"], validation_settings["confidence_level"]),
        "regimes": _regime_summary(
            trades, rule["target_r"], validation_settings["confidence_level"]),
    }
    if cost_model:
        gross = [trade["gross_pnl"] for trade in trades]
        charge = [trade["costs"] for trade in trades]
        result.update(
            quantity=quantity,
            total_gross_pnl=round(sum(gross), 2),
            total_costs=round(sum(charge), 2),
            total_net_pnl=round(sum(g - c for g, c in zip(gross, charge)), 2),
            avg_gross_pnl=round(statistics.mean(gross), 2) if gross else None,
            avg_costs=round(statistics.mean(charge), 2) if charge else None,
            avg_net_pnl=round(statistics.mean(g - c for g, c in zip(gross, charge)), 2) if gross else None,
        )
        net_rs = [trade["net_R"] for trade in trades if "net_R" in trade]
        if net_rs:
            result["avg_net_R"] = round(statistics.mean(net_rs), 3)
    result["metrics"] = performance_metrics(trades)
    return result


# ---------------------------------------------------------------- the plan

def _num(v, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise TMError("the plan needs a number for %s, got %r" % (what, v))
    if not x > 0 or math.isinf(x):
        raise TMError("the plan's %s must be a positive price, got %r" % (what, v))
    return x


def load_plan(a, now_utc):
    """The plan from --plan (trader/plan.json) or from the flags, checked and normalized."""
    if a.symbol:
        missing = [f for f in ("entry", "stop", "target", "entry_time") if getattr(a, f) is None]
        if missing:
            raise TMError("with --symbol also give %s" % ", ".join("--" + m.replace("_", "-") for m in missing))
        raw = {"symbol": a.symbol, "side": a.side, "date": a.date or to_eastern(now_utc).date().isoformat(),
               "entry": a.entry, "stop": a.stop, "target": a.target, "entry_time": a.entry_time,
               "setup": a.setup, "opening_range": {"minutes": a.or_minutes}, "stop_rule": a.stop_rule,
               "interval": "5m", "qty": a.qty}
        src = "flags"
    else:
        if not os.path.exists(a.plan):
            raise TMError("no plan at %s: run /trader-exit first, or pass --symbol --date --entry --stop "
                          "--target --entry-time" % a.plan)
        try:
            with open(a.plan, encoding="utf-8") as fh:
                raw = json.load(fh)
        except ValueError as e:
            raise TMError("%s is not valid JSON: %s" % (a.plan, e))
        if not isinstance(raw, dict):
            raise TMError("%s is not a plan" % a.plan)
        src = a.plan
    if a.qty is not None:
        raw = dict(raw, qty=a.qty)
    return normalize_plan(raw, src)


def normalize_plan(raw, src="flags"):
    """A plan dict (trader/plan.json shape) -> the checked plan the time machine runs."""
    sym = str(raw.get("symbol") or "").strip().upper()
    if not re.match(r"^[A-Z][A-Z0-9.\-]{0,9}$", sym):
        raise TMError("the plan needs a ticker symbol, got %r" % raw.get("symbol"))
    if raw.get("horizon") == "swing":
        raise TMError("this is a swing plan (held up to %s sessions): the Time Machine replays one session's "
                      "5-minute bars, so its odds would not describe a multi-day hold. Nothing was replayed"
                      % (raw.get("max_hold_sessions") or "several"))
    side = str(raw.get("side") or "buy").lower()
    if side not in ("buy", "sell"):
        raise TMError("side must be buy or sell, got %r" % raw.get("side"))
    interval = str(raw.get("interval") or "5m")
    if interval != "5m":
        raise TMError("5-minute bars only (the plan says %s): Yahoo keeps 60 days of 5-min bars but only about "
                      "7 days of 1-min bars, too few sessions for a fair replay pool" % interval)
    try:
        date = datetime.date.fromisoformat(str(raw.get("date") or "")).isoformat()
    except ValueError:
        raise TMError("the plan needs a date like 2026-10-19, got %r" % raw.get("date"))
    entry, stop, target = (_num(raw.get(k), k) for k in ("entry", "stop", "target"))
    long = side == "buy"
    if long and not stop < entry < target:
        raise TMError("a buy needs stop < entry < target (got stop %s, entry %s, target %s)" % (stop, entry, target))
    if not long and not target < entry < stop:
        raise TMError("a sell needs target < entry < stop (got target %s, entry %s, stop %s)" % (target, entry, stop))
    k = None
    if raw.get("entry_time"):
        close_min = parse_clock(raw["entry_time"], "entry_time")
        if (close_min - OPEN_MIN) % 5:
            raise TMError("entry_time %s is not on the 5-minute grid (use the bar's close, e.g. 10:15 AM)"
                          % raw["entry_time"])
        k = (close_min - OPEN_MIN) // 5 - 1
    if raw.get("entry_bar") is not None:
        try:
            kb = int(raw["entry_bar"])
        except (TypeError, ValueError):
            raise TMError("entry_bar must be a bar number, got %r" % raw["entry_bar"])
        if k is not None and kb != k:
            raise TMError("the plan disagrees with itself: entry_bar %d but entry_time %s is bar %d"
                          % (kb, raw["entry_time"], k))
        k = kb
    if k is None:
        raise TMError("the plan needs entry_time (the entry bar's close, e.g. 10:15 AM) or entry_bar")
    if not 0 <= k <= SESSION_BARS - 2:
        raise TMError("the entry must close between %s and %s to leave bars to replay (got %s)" % (
            clock12(OPEN_MIN + 5), clock12(HISTORY_CLOSE_MIN - 5),
            clock12(OPEN_MIN + 5 * (k + 1))))
    quantity = raw.get("qty")
    if quantity is not None and (isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1):
        raise TMError("qty must be a positive whole number")
    orng = raw.get("opening_range") or {}
    or_min = orng.get("minutes", 15) if isinstance(orng, dict) else 15
    try:
        or_min = int(or_min)
    except (TypeError, ValueError):
        raise TMError("opening_range.minutes must be a number")
    if or_min < 5 or or_min % 5 or or_min >= SESSION_BARS * 5:
        raise TMError("opening_range.minutes must be a multiple of 5 (got %s)" % or_min)
    risk = (entry - stop) if long else (stop - entry)
    return {
        "symbol": sym, "side": side, "date": date, "setup": str(raw.get("setup") or "orb"),
        "entry": entry, "entry_time": clock12(OPEN_MIN + 5 * (k + 1)), "entry_bar": k,
        "stop": stop, "target": target, "risk_per_share": round(risk, 2),
        "target_r": round(((target - entry) if long else (entry - target)) / risk, 2),
        "opening_range": dict(orng, minutes=or_min) if isinstance(orng, dict) else {"minutes": or_min},
        "stop_rule": str(raw.get("stop_rule") or "auto"), "interval": "5m",
        "flat_by": raw.get("flat_by"), "qty": quantity, "from": src,
        "late_check": dict(raw["late_check"]) if isinstance(raw.get("late_check"), dict) else None,
    }


STALE_MINUTES = 30      # an entry older than this is not the price you would get now
LATE_STATUS = {"at_or_below_stop": "is at or below the stop: this setup has already failed. Do not enter on this plan",
               "at_or_past_target": "is already at or past the target: the planned move is spent",
               "inside_noise": "sits so close to the stop that the stop is inside ordinary bar-to-bar noise"}


def _age(minutes):
    if minutes < 120:
        return "%d minutes" % minutes
    if minutes < 48 * 60:
        return "%.1f hours" % (minutes / 60.0)
    return "%d days" % (minutes // (24 * 60))


def staleness(plan, now_utc):
    """Notes that the plan is LATE (trader-exit's late_check) or its entry is old, for the top of the output."""
    notes = []
    late = plan.get("late_check") or {}
    status = late.get("status")
    if status in LATE_STATUS or (status and status != "open"):
        close = late.get("last_close")
        notes.append("LATE: trader-exit's late check says the last close%s%s %s. These replays start at the "
                     "plan's trigger price %.2f, not where the price is now."
                     % ((" %.2f" % close) if isinstance(close, (int, float)) else "",
                        (" (%s bar)" % late["bar_start"]) if late.get("bar_start") else "",
                        LATE_STATUS.get(status, "has status %r" % status), plan["entry"]))
    close_min = OPEN_MIN + 5 * (plan["entry_bar"] + 1)
    entry_local = datetime.datetime.combine(datetime.date.fromisoformat(plan["date"]),
                                            datetime.time(close_min // 60, close_min % 60))
    age = int((to_eastern(now_utc) - entry_local).total_seconds() // 60)
    if age > STALE_MINUTES:
        notes.append("STALE: the plan's entry (%s on %s) is %s old. The odds below are for that entry; "
                     "the price has moved since. Check where it is now before you act on them."
                     % (plan["entry_time"], plan["date"], _age(age)))
    return notes


def resolve_rule(plan, entry_day):
    """The rule the history replay uses: orb, the plan's opening range, its stop rule
    (or_mid, or_low / or_high, or 'pct' = the plan's stop distance as a percent of
    the entry), and the plan's target R. 'auto' works the stop rule out from the
    plan day's own opening range. None when the setup is not orb."""
    if plan["setup"].lower() != "orb":
        return None
    long = plan["side"] == "buy"
    n = plan["opening_range"]["minutes"] // 5
    rule = {"setup": "orb", "or_minutes": plan["opening_range"]["minutes"], "stop_rule": plan["stop_rule"],
            "target_r": plan["target_r"],
            "stop_pct": round(100.0 * plan["risk_per_share"] / plan["entry"], 4)}
    far = "or_low" if long else "or_high"
    if rule["stop_rule"] == "auto":
        rule["stop_rule"] = "pct"
        if all(i in entry_day for i in range(n)):
            oh, ol = opening_range(entry_day, n)
            if abs(cents_away((oh + ol) / 2, long) - plan["stop"]) < 0.005:
                rule["stop_rule"] = "or_mid"
            elif abs(cents_away(ol if long else oh, long) - plan["stop"]) < 0.005:
                rule["stop_rule"] = far
    elif rule["stop_rule"] in ("or_low", "or_high") and rule["stop_rule"] != far:
        rule["stop_rule"] = "pct"
    elif rule["stop_rule"] not in ("or_mid", far):
        rule["stop_rule"] = "pct"
    if rule["stop_rule"] != "pct":
        del rule["stop_pct"]
    return rule


# ---------------------------------------------------------------- the run

def _until12(mc):
    cfg = market_config.current()
    t = mc.get("until")
    if not t:
        t = cfg.get("history_close_time", cfg["close_time"])
        if cfg["market"] == "IN":
            flat_by = cfg.get("flat_by") or t
            t = min((t, flat_by))
    return clock12(int(t[:2]) * 60 + int(t[3:]))


def lean(mc):
    """(gap, share, break_even): the target's share of the replays that hit one side,
    minus the share that breaks even at the target's R. None when nothing hit a side."""
    pt, ps = mc["p_target"], mc["p_stop"]
    if pt + ps <= 0:
        return None
    r = mc.get("r_at_target") or 1.0
    share, even = pt / (pt + ps), 1.0 / (1.0 + r)
    return share - even, share, even


def verdict(mc):
    """One line from the numbers, see the docstring for the thresholds."""
    pt, ps = mc["p_target"], mc["p_stop"]
    lv = lean(mc)
    if lv is None:
        return "No replay reached the target or the stop by %s: the price at %s decides every one." % (
            _until12(mc), _until12(mc))
    d, share, even = lv
    r = mc.get("r_at_target") or 1.0
    one_r = abs(r - 1.0) < 0.005
    if abs(d) < COIN_FLIP:
        head = "Close to a coin flip" if one_r else "Close to break-even"
    elif abs(d) < STRONG:
        head = "Leans toward the target" if d > 0 else "Leans toward the stop"
    else:
        head = "Strongly toward the target" if d > 0 else "Strongly toward the stop"
    net = mc.get("avg_net_R")
    if d >= COIN_FLIP and net is not None and net <= 0:
        head += " before costs only"
    odds = "target first %.1f %% vs stop first %.1f %%" % (100 * pt, 100 * ps)
    if one_r:
        return "%s: %s." % (head, odds)
    return ("%s: at %gR the target has to come first in %.0f %% of the replays that hit one side; "
            "it did in %.0f %% (%s)." % (head, round(r, 2), 100 * even, 100 * share, odds))


COSTLY_R = 0.10   # estimated round-trip costs at or above this share of the risk get a note


def verdict_notes(mc, history=None):
    """The lines printed right below the verdict, so nothing reads as one-sided."""
    notes = []
    if mc.get("avg_net_R") is not None:
        notes.append("After estimated costs (about %.2fR a trade), the replays average %+.3fR, not %+.3fR."
                     % (mc["avg_cost_R"], mc["avg_net_R"], mc["avg_R"]))
        if mc["avg_cost_R"] >= COSTLY_R:
            notes.append("Costs take %.0f %% of the risk on every trade: a tight stop makes them weigh more. "
                         "The same money at risk with a wider stop and fewer shares pays less in costs per R."
                         % (100 * mc["avg_cost_R"]))
    if history and history.get("avg_net_R") is not None and history.get("avg_R") is not None:
        notes.append("The %d real-session trades average %+.3fR after costs (%+.3fR before)."
                     % (history["triggered"], history["avg_net_R"], history["avg_R"]))
    pn = mc.get("p_neither", 0)
    if pn > MANY_NEITHER and lean(mc) is not None:
        notes.append("%.1f %% of the replays hit neither by %s; the price at %s decides those."
                     % (100 * pn, _until12(mc), _until12(mc)))
    lv = lean(mc)
    avg = mc.get("avg_R")
    if lv and abs(lv[0]) >= COIN_FLIP and avg is not None and avg != 0 and (avg > 0) != (lv[0] > 0):
        notes.append("Average R is %+.3f all the same: the replays that hit neither pull it the other way." % avg)
    return notes


def time_machine(text, plan, now_utc, replays=10000, seed=19, window=2, until=None, source="yahoo",
                 provider_metadata=None, variants_tried=1, holdout_once=False):
    """Chart JSON text + a normalized plan -> the timemachine.json document."""
    if not 1 <= replays <= 1000000:
        raise TMError("--replays must be between 1 and 1,000,000")
    if not 0 <= window <= 10:
        raise TMError("--window must be between 0 and 10 bars")
    sym = plan["symbol"]
    result = chart_result(text, sym)
    meta, bars, dropped = parse_bars(result, now_utc)
    msym = str(meta.get("symbol") or "").upper()
    if not chart_symbol_matches(sym, msym):
        raise TMError("the data is for %s but the plan is for %s" % (msym, sym))
    gran = meta.get("dataGranularity")
    if gran and gran != "5m":
        raise TMError("the data has %s bars; the time machine needs 5-minute bars" % gran)
    if not bars:
        raise TMError("no complete 5-minute bars for %s in the data" % sym)
    profile = market_config.current()
    plan_day = datetime.date.fromisoformat(plan["date"])
    if profile["market"] == "IN" and not market_config.calendar_known(plan_day, profile):
        raise TMError(market_config.calendar_note(plan_day, profile))
    scheduled = market_config.session(plan_day, profile)
    if scheduled is None:
        raise TMError("%s is not a scheduled %s trading session"
                      % (plan["date"], profile["exchange_name"]))
    session_open, session_close = scheduled
    session_open_min = session_open.hour * 60 + session_open.minute
    session_close_min = session_close.hour * 60 + session_close.minute
    early = session_close < market_config.parse_time(profile["close_time"])
    k = plan["entry_bar"]
    days = split_sessions(bars)
    entry_day = days.get(plan["date"], {})
    if k not in entry_day:
        reason = ("no bars for that day" if not entry_day else
                  "the data stops at the %s bar" % entry_day[max(entry_day)]["start"])
        raise TMError("the entry is not in the data: no complete %s bar (closing %s) on %s for %s (%s)"
                      % (clock24(OPEN_MIN + 5 * k), plan["entry_time"], plan["date"], sym, reason))
    eb = entry_day[k]
    if eb.get("duplicate_count"):
        raise TMError("the plan's entry bar has duplicate timestamps; verify the data before replaying")
    warn = []
    if not eb["l"] - 0.01 <= plan["entry"] <= eb["h"] + 0.01:
        warn.append("the plan's entry %.2f is outside that bar's range %.2f to %.2f"
                    % (plan["entry"], eb["l"], eb["h"]))
    or_bars = plan["opening_range"]["minutes"] // 5
    minimum_bars = max(k + 2, or_bars + 1)
    cutoff_bars, sessions, short = select_history(days, plan["date"], minimum_bars)
    if cutoff_bars is None:
        raise TMError("only %d full session(s) of %s before %s in the data; the time machine needs at least %d"
                      % (len(sessions), sym, plan["date"], MIN_SESSIONS))
    cutoff_min = OPEN_MIN + cutoff_bars * 5
    end_min = min(session_close_min, cutoff_min)
    if until is None and profile["market"] == "IN":
        configured_until = plan.get("flat_by") or profile["flat_by"]
        until_min = min(end_min, parse_clock(configured_until, "flat_by"))
    else:
        until_min = end_min if until is None else parse_clock(until, "--until")
    if (until_min - session_open_min) % 5 or until_min > end_min:
        raise TMError("--until must be on the 5-minute grid and no later than %s%s"
                      % (clock12(end_min), " (an early close)" if early else ""))
    last = (until_min - session_open_min) // 5 - 1
    if last <= k:
        raise TMError("--until %s leaves nothing to replay after the %s entry" % (clock12(until_min),
                                                                             plan["entry_time"]))
    if cutoff_min < market_config.parse_time(profile.get("history_close_time", profile["close_time"])).hour * 60 + \
            market_config.parse_time(profile.get("history_close_time", profile["close_time"])).minute:
        warn.append("Only complete 5-minute history through %s is supported by at least %d prior sessions."
                    % (clock12(cutoff_min), MIN_SESSIONS))
    if cutoff_min < market_config.parse_time(profile["close_time"]).hour * 60 + \
            market_config.parse_time(profile["close_time"]).minute:
        warn.append("The replay does not cover the final part of the %s session, which closes at %s."
                    % (profile["exchange_name"], profile["close_time"]))
    delay_value = meta.get("exchangeDataDelayedBy")
    if (not isinstance(delay_value, (int, float)) or isinstance(delay_value, bool) or
            not math.isfinite(delay_value) or delay_value < 0):
        warn.append("The provider did not report exchangeDataDelayedBy; data-delay status is unknown.")
    pool = build_pool(sessions, cutoff_bars)
    cost_model = profile.get("cost_model") if profile.get("market") == "IN" else None
    quantity = plan.get("qty") or 1
    mc = simulate(pool, plan["entry"], plan["stop"], plan["target"], k, last, replays, seed, window,
                  plan["side"], cost_model, quantity, cutoff_bars)
    mc = dict(mc, until=clock24(until_min), pool_sessions=len(sessions), pool_from=sessions[0][0],
              pool_to=sessions[-1][0],
              band_times=[clock24(OPEN_MIN + 5 * (j + 1)) for j in range(k, last + 1)])
    rule = resolve_rule(plan, entry_day)
    plan_out = {kk: v for kk, v in plan.items() if v is not None}
    if rule:
        plan_out["stop_rule"] = rule["stop_rule"]
        history = history_replay(sessions, rule, last, plan["side"], cost_model, quantity)
    else:
        history = {"sessions": len(sessions), "triggered": 0, "rule": None, "trades": [],
                   "note": "skipped: the history replay knows the opening-range breakout (orb) only, "
                           "this plan's setup is %r" % plan["setup"]}
    if history.get("metrics") is not None:
        history["metrics"]["bootstrap"] = trade_bootstrap(
            [trade["R"] for trade in history["trades"]], seed)
    if rule:
        bench = benchmarks(sessions, rule, last, history["trades"], plan["side"], seed) \
            if history["trades"] else None
        history["evidence"] = evidence(history, bench, variants_tried, holdout_once, seed)
    if cost_model:
        warn.append("Costs are estimates (brokerage basis: %s); confirm the schedule with your broker. "
                    "Slippage is set to %.2f bps and is not empirically estimated"
                    % (cost_model.get("brokerage_basis", "India intraday"),
                       cost_model["rates"]["slippage_bps"]))
        if not plan.get("qty"):
            warn.append("Net P&L uses a 1-share example because the plan has no quantity; "
                        "pass --qty or set qty in the plan for position-level estimates.")
    last_bar = bars[-1]
    quality = data_quality(meta, bars, dropped, plan["date"], now_utc, cutoff_bars, provider_metadata)
    if (provider_metadata or {}).get("fallback_used"):
        attempts = (provider_metadata or {}).get("fallback_attempts") or []
        warn.append("Used the explicitly configured local data fallback after provider failure: %s"
                    % "; ".join(attempts))
    doc = {
        "created_by": "trader-timemachine",
        "created_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source,
        "data": {"symbol": msym or sym, "interval": "5m", "range": "60d",
                 "history_cutoff": clock24(cutoff_min),
                 "market_close": profile["close_time"],
                 "last_bar": "%s %s %s" % (
                     last_bar["date"], last_bar["start"],
                     market_config.current()["timezone_label"]),
                 "provider": (provider_metadata or {}).get("provider", source),
                 "provider_metadata": dict(provider_metadata or {}),
                 "quality": quality,
                 "dropped": dropped, "short_sessions_left_out": short},
        "plan": plan_out,
        "mc": mc,
        "history": history,
        "verdict": verdict(mc),
        "verdict_notes": verdict_notes(mc, history),
        "warnings": warn,
        "stale": staleness(plan, now_utc),
        "note": ("A simulation built from %s's own last %d full sessions. It is not a prediction: earnings, "
                 "news and halts can do things those sessions never did. Same seed, same numbers." % (sym, len(sessions))),
    }
    if cost_model:
        doc["cost_model"] = cost_model
    return doc


# ---------------------------------------------------------------- output

def pc(x):
    return "%.1f %%" % (100.0 * x)


def report(doc):
    p, m, h = doc["plan"], doc["mc"], doc["history"]
    long = p["side"] == "buy"
    until = clock12(int(m["until"][:2]) * 60 + int(m["until"][3:]))
    wd = WEEKDAYS[datetime.date.fromisoformat(p["date"]).weekday()]
    r = p["target_r"]
    lines = list(doc.get("stale") or [])
    lines += [
        "%s %s, %s %s: entry %.2f at %s (bar %d), stop %.2f, target %.2f (%sR, risk %.2f a share)."
        % (p["symbol"], p["side"], wd, p["date"], p["entry"], p["entry_time"], p["entry_bar"], p["stop"],
           p["target"], ("%g" % r), p["risk_per_share"]),
        "%s replays of the rest of the session, %s to %s (%d five-minute bars), seed %d."
        % ("{:,}".format(m["replays"]), p["entry_time"], until, m["bars_left"], m["seed"]),
        "Each bar is drawn whole from %s's own 5-min bars at the same time of day (+-%d bars) over its last "
        "%d full sessions (%s to %s)." % (p["symbol"], m["window"], m["pool_sessions"], m["pool_from"], m["pool_to"]),
        "Market data: provider %s; delay %s; replay cutoff %s; late-window coverage %d/%d prior sessions."
        % (doc["data"].get("provider", doc.get("source", "unknown")),
           doc["data"]["quality"]["provider_delay"]["status"],
           doc["data"]["history_cutoff"],
           doc["data"]["quality"]["summary"]["late_window_complete_before_plan"],
           doc["data"]["quality"]["summary"]["late_window_sessions_before_plan"]),
        "Data quality: %d sessions complete through the selected cutoff, %d complete through the exchange close, "
        "%d incomplete, %d duplicate timestamps; %d invalid OHLCV bars dropped."
        % (doc["data"]["quality"]["summary"]["selected_cutoff_complete_sessions"],
           doc["data"]["quality"]["summary"]["complete_sessions_before_plan"],
           doc["data"]["quality"]["summary"]["incomplete_sessions_before_plan"],
           doc["data"]["quality"]["summary"]["duplicate_timestamps"],
           sum(doc["data"]["dropped"].get(name, 0)
               for name in ("invalid_timestamp", "invalid_ohlc", "invalid_volume"))),
        "",
        "  target first   %s" % pc(m["p_target"]),
        "  stop first     %s" % pc(m["p_stop"]),
        "  neither        %-8s still open at %s" % (pc(m["p_neither"]), until),
        "  green          %-8s target first, or %s the entry at %s" % (pc(m["p_green"]),
                                                                       "above" if long else "below", until),
        "",
        "  Price at %s: median %.2f, 90 %% of replays between %.2f and %.2f."
        % (until, m["median_close"], m["p5_close"], m["p95_close"]),
        "  Average R: %+.3f (R = the %.2f risk: %sR at the target, -1R at the stop)."
        % (m["avg_R"], p["risk_per_share"], ("+%g" % m["r_at_target"]), ),
        "",
    ]
    if "avg_net_pnl" in m:
        lines += [
            "Average simulated P&L for %d share%s: gross %s, estimated costs %s, net %s."
            % (m["quantity"], "" if m["quantity"] == 1 else "s",
               market_config.format_money(m["avg_gross_pnl"]),
               market_config.format_money(m["avg_costs"]),
               market_config.format_money(m["avg_net_pnl"])),
            "",
        ]
    if h.get("rule"):
        ru = h["rule"]
        stop_words = {"or_mid": "opening-range midpoint", "or_low": "opening-range low",
                      "or_high": "opening-range high"}.get(ru["stop_rule"],
                                                           "%.2f %% from the entry" % ru.get("stop_pct", 0))
        if h["triggered"]:
            lines.append("History: the same rule (%d-min opening range, stop at the %s, %gR target) on each of "
                         "those %d real sessions fired %d times: %d target, %d stop, %d neither. Average R %+.3f."
                         % (ru["or_minutes"], stop_words, ru["target_r"], h["sessions"], h["triggered"],
                            h["target"], h["stop"], h["close"], h["avg_R"]))
            validation = h["walk_forward"]
            lines.append("Chronological holdout (fixed rule; no parameter fitting): earlier %d/%d triggered, "
                         "later %.0f%% period %d/%d triggered across %d sequential folds."
                         % (validation["earlier"]["triggered"], validation["earlier"]["sessions"],
                            validation["holdout_fraction"] * 100.0,
                            validation["holdout"]["triggered"], validation["holdout"]["sessions"],
                            len(validation["folds"])))
            for label, period in (("Earlier period", validation["earlier"]),
                                  ("Later holdout", validation["holdout"])):
                lines.append(_validation_line(label, period["validation"]))
            for index, fold in enumerate(validation["folds"], 1):
                lines.append("Forward fold %d (%s to %s): %d/%d triggered."
                             % (index, fold["from"], fold["to"],
                                fold["triggered"], fold["sessions"]))
                lines.append("  " + _validation_line("Fold %d" % index, fold["validation"]))
            regimes = h["regimes"]
            if regimes:
                regime_settings = h["regime_settings"]
                lines.append("Prior-session trend regimes (%d-session mean; neutral band +/-%.2f%%):"
                             % (regime_settings["lookback_sessions"],
                                regime_settings["neutral_band_pct"]))
                for regime, summary in regimes.items():
                    label = REGIME_LABELS.get(regime, regime)
                    lines.append("  %s: %d triggered, average R %+.3f."
                                 % (label, summary["triggered"], summary["avg_R"]))
                    lines.append("  " + _validation_line(label, summary["validation"]))
            lines.append(_validation_line("Full history", h["validation"]))
            lines.append("Wilson intervals assume independent decisive outcomes; serial dependence and costs are not adjusted.")
            if h.get("metrics"):
                lines.append("Trade metrics (per trade, R units, not annualized):")
                lines.append("  " + _metrics_line("Full history", h["metrics"]))
                lines.append("  " + _metrics_line("Later holdout", validation["holdout"]["metrics"]))
                lines.append("  " + _bootstrap_line(h["metrics"].get("bootstrap")))
                lines.extend(evidence_lines(h.get("evidence")))
                net = h["metrics"].get("net_pnl")
                if net:
                    lines.append("  Net P&L metrics (estimated costs): total %s, max drawdown %s, "
                                 "gain/loss ratio %s."
                                 % (market_config.format_money(net["total"]),
                                    market_config.format_money(net["max_drawdown"]),
                                    _fmt(net["profit_factor"], "%.2f")))
            if "total_net_pnl" in h:
                lines.append("History P&L for %d share%s per triggered trade: gross %s, estimated costs %s, net %s."
                             % (h["quantity"], "" if h["quantity"] == 1 else "s",
                                market_config.format_money(h["total_gross_pnl"]),
                                market_config.format_money(h["total_costs"]),
                                market_config.format_money(h["total_net_pnl"])))
        else:
            lines.append("History: the same rule never fired in those %d sessions." % h["sessions"])
    else:
        lines.append("History: " + h.get("note", "skipped."))
    lines += ["", doc["verdict"]] + list(doc.get("verdict_notes") or []) + [""]
    for w in doc.get("warnings") or []:
        lines.append("Note: " + w.rstrip(".") + ".")
    if doc["data"]["short_sessions_left_out"]:
        lines.append("Left out %d short session(s) (half days or gaps): %s."
                     % (len(doc["data"]["short_sessions_left_out"]),
                        ", ".join(x["date"] for x in doc["data"]["short_sessions_left_out"])))
    lines.append(doc["note"] + " Repeat this run with --seed %d." % m["seed"])
    return lines


def _fmt(value, pattern):
    return "n/a" if value is None else pattern % value


def _metrics_line(label, metrics):
    if not metrics["trades"]:
        return "%s: no triggered trades." % label
    drawdown = "max drawdown %.2fR" % metrics["max_drawdown_r"]
    if metrics["max_drawdown_to"]:
        drawdown += " (%s to %s)" % (metrics["max_drawdown_from"] or "start",
                                     metrics["max_drawdown_to"])
    return ("%s: %d trades, win rate %.1f%%, expectancy %+.3fR, R won/lost %s, %s, "
            "Sharpe %s, Sortino %s, longest losing streak %d."
            % (label, metrics["trades"], metrics["win_rate"] * 100.0, metrics["expectancy_r"],
               _fmt(metrics["profit_factor_r"], "%.2f"), drawdown,
               _fmt(metrics["sharpe_per_trade"], "%.2f"), _fmt(metrics["sortino_per_trade"], "%.2f"),
               metrics["longest_losing_streak"]))


def evidence_lines(ev):
    """Printed lines for the evidence block (always with the verdict and its reason)."""
    if not ev:
        return []
    lines = ["Evidence (real past trades, %s): %d trade%s" % (ev["basis"], ev["trades"],
                                                            "" if ev["trades"] == 1 else "s")
             + (", expectancy %+.3fR" % ev["expectancy_r"] if ev.get("expectancy_r") is not None else "")
             + (", %.1f%% bootstrap range %+.3fR to %+.3fR" % (ev["confidence"] * 100, ev["expectancy_range"][0],
                                                               ev["expectancy_range"][1])
                if ev.get("expectancy_range") else "") + "."]
    b = ev.get("benchmarks") or {}
    if b.get("available"):
        r, h = b["random_entry"], b["buy_and_hold"]
        lines.append("  Benchmarks (gross R, same risk): rule %+.3fR; random entry median %+.3fR (%.0f%% of %d "
                     "random runs did as well or better: %s); buy and hold %+.3fR (%s)."
                     % (b["rule_mean_r"], r["median_mean_r"], r["share_of_runs_at_or_above_rule"] * 100, r["runs"],
                        "beaten" if r["beaten"] else "not beaten", h["mean_r"],
                        "beaten" if h["beaten"] else "not beaten"))
    lines.append("  " + ev["multiple_testing_note"])
    lines.append("Evidence verdict: %s (%s)." % (ev["verdict"], ev["why"]))
    return lines


def _bootstrap_line(boot):
    if not boot:
        return "Trade bootstrap: not run."
    if not boot["available"]:
        return "Trade bootstrap: skipped (%s)." % boot["reason"]
    return ("Trade bootstrap (%s resamples, blocks of %d trades, seed %d): total %+.2fR to %+.2fR "
            "(5th-95th percentile, median %+.2fR), max drawdown median %.2fR, 95th percentile %.2fR; "
            "%.0f%% of resamples end below 0R."
            % ("{:,}".format(boot["resamples"]), boot["block_length"], boot["seed"],
               boot["total_r"]["p05"], boot["total_r"]["p95"], boot["total_r"]["p50"],
               boot["max_drawdown_r"]["p50"], boot["max_drawdown_r"]["p95"],
               boot["share_total_r_below_zero"] * 100.0))


def _validation_line(label, validation):
    share = validation["target_share"]
    interval = validation["target_share_wilson_interval"]
    if share is None or interval is None:
        return "%s: no decisive target/stop outcomes." % label
    confidence_pct = validation["confidence_level"] * 100.0
    assessment = {
        "above_break_even": "interval above gross break-even",
        "below_break_even": "interval below gross break-even",
        "inconclusive": "inconclusive",
    }.get(validation["assessment"], "insufficient data")
    return ("%s: target share %.1f%% (%g%% Wilson interval %.1f-%.1f%%, gross break-even %.1f%%, "
            "%d decisive); %s."
            % (label, share * 100.0, confidence_pct, interval[0] * 100.0,
               interval[1] * 100.0, validation["gross_break_even_target_share"] * 100.0,
               validation["decisive_trades"], assessment))


def render_chart(doc, height=17):
    """ASCII fan chart of the bands: one column per 5-min bar."""
    p, m = doc["plan"], doc["mc"]
    bands, times = m["bands"], m["band_times"]
    lo = min([b[0] for b in bands] + [p["stop"], p["target"]])
    hi = max([b[4] for b in bands] + [p["stop"], p["target"]])
    pad = (hi - lo) * 0.04 or 0.01
    lo, hi = lo - pad, hi + pad
    step = (hi - lo) / (height - 1)

    def row(price):
        return max(0, min(height - 1, int(round((hi - price) / step))))
    grid = [[" "] * len(bands) for _ in range(height)]
    for j, b in enumerate(bands):
        r5, r25, r50, r75, r95 = [row(x) for x in b]
        for r in range(r95, r5 + 1):
            grid[r][j] = "."
        for r in range(r75, r25 + 1):
            grid[r][j] = ":"
        grid[r50][j] = "*"
    marks = {row(p["target"]): "target", row(p["stop"]): "stop"}
    if row(p["entry"]) not in marks:
        marks[row(p["entry"])] = "entry"
    for r in (row(p["target"]), row(p["stop"])):
        grid[r] = ["-" if ch == " " else ch for ch in grid[r]]
    out = ["%s %s, %s replay paths from the %s entry (seed %d)" % (
        p["symbol"], p["date"], "{:,}".format(m.get("band_paths", BAND_PATHS)), p["entry_time"], m["seed"])]
    for r in range(height):
        label = marks.get(r)
        price = {"target": p["target"], "stop": p["stop"], "entry": p["entry"]}.get(label, hi - r * step)
        left = ("%9.2f |" % price) if (label or r in (0, height - 1)) else "          |"
        out.append(left + "".join(grid[r]) + ("  " + label if label else ""))
    axis = [" "] * len(bands)
    for j in sorted({0, len(bands) // 2, len(bands) - 1}):
        t = times[j]
        hh, mm = int(t[:2]), t[3:]
        lab = t if market_config.current()["market"] == "IN" else "%d:%s" % (hh % 12 or 12, mm)
        s = max(0, min(j, len(bands) - len(lab)))
        axis[s:s + len(lab)] = list(lab)
    out.append("          +" + "-" * len(bands))
    out.append("           " + "".join(axis))
    out.append("* median   : middle half of the paths   . 90 % of the paths   - stop and target")
    return out


# ---------------------------------------------------------------- commands

def _write(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")


class YahooChartProvider:
    name = "yahoo"

    def fetch(self, symbol):
        try:
            text = fetch_chart(symbol)
            result = chart_result(text, symbol)
        except TMError as exc:
            raise market_data.ProviderError(str(exc))
        meta = result.get("meta") or {}
        return market_data.ProviderResult(
            self.name, text, {
                "provider": self.name,
                "symbol": meta.get("symbol"),
                "interval": meta.get("dataGranularity"),
                "exchange_timezone": meta.get("exchangeTimezoneName"),
                "exchange_delay_seconds": meta.get("exchangeDataDelayedBy"),
                "fallback_used": False,
            },
        )


def compute(a):
    if getattr(a, "variants_tried", 1) < 1:
        raise TMError("--variants-tried must be at least 1 (this variant counts)")
    now = parse_now(a.now)
    plan = load_plan(a, now)
    if a.offline:
        if a.fallback_csv:
            raise TMError("--fallback-csv cannot be combined with --offline")
        if a.offline.lower().endswith(".csv"):
            result = market_data.LocalCSVProvider(a.offline).fetch(plan["symbol"])
            metadata = result.metadata
        else:
            text = read_offline(a.offline, plan["symbol"])
            result = market_data.ProviderResult(
                "offline_yahoo_chart_json", text,
                {"provider": "offline_yahoo_chart_json", "fallback_used": False,
                 "file": os.path.basename(a.offline)},
            )
            metadata = result.metadata
        source = "offline"
    else:
        cfg = market_config.current()
        names = [market_data.selected_provider(cfg)]
        names += [n for n in cfg.get("data_fallback") or [] if n not in names]
        try:
            providers = [market_data.broker_provider("5m", 60, cfg, n) or YahooChartProvider() for n in names]
        except market_data.ProviderError as exc:
            raise TMError(str(exc))
        if a.fallback_csv:
            providers.append(market_data.LocalCSVProvider(a.fallback_csv))
        try:
            result = market_data.ProviderChain(providers).fetch(plan["symbol"])
        except market_data.ProviderError as exc:
            raise TMError(str(exc))
        metadata = result.metadata
        source = result.provider
    return time_machine(result.text, plan, now, a.replays, a.seed, a.window, a.until, source, metadata,
                        variants_tried=a.variants_tried, holdout_once=a.holdout_once)


def cmd_run(a):
    doc = compute(a)
    if a.write:
        _write(a.write, doc)
    if a.json:
        slim = dict(doc, mc={k: v for k, v in doc["mc"].items() if k != "sample_paths"})
        print(json.dumps(slim, indent=2))
    else:
        print("\n".join(report(doc)))
        if a.write:
            print("Wrote %s." % a.write)
        print("Next: /trader-budget sizes it to your budget and your max loss per trade.")
    return 0


def cmd_chart(a):
    if a.from_file:
        if not os.path.exists(a.from_file):
            raise TMError("no %s: run timemachine.py run --write first" % a.from_file)
        try:
            with open(a.from_file, encoding="utf-8") as fh:
                doc = json.load(fh)
            doc["mc"]["bands"]
        except (ValueError, KeyError, TypeError):
            raise TMError("%s is not a time machine result" % a.from_file)
    else:
        doc = compute(a)
    print("\n".join(list(doc.get("stale") or []) + render_chart(doc)))
    print("\n".join([doc.get("verdict", "")] + list(doc.get("verdict_notes") or [])))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Time Machine: replay a planned day trade (trader-timemachine).")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--config", default="trader/config.json", help="JSON market configuration file")
        p.add_argument("--plan", default="trader/plan.json", help="the plan from trader-exit")
        p.add_argument("--symbol", help="or give the plan as flags: ticker")
        p.add_argument("--side", default="buy", choices=["buy", "sell"])
        p.add_argument("--date", help="the plan's day, YYYY-MM-DD (default today, market local)")
        p.add_argument("--entry", type=float)
        p.add_argument("--stop", type=float)
        p.add_argument("--target", type=float)
        p.add_argument("--qty", type=int, help="quantity for gross/net cost estimates (default: plan qty or 1)")
        p.add_argument("--entry-time", help='the entry bar\'s close, e.g. "10:15 AM"')
        p.add_argument("--setup", default="orb")
        p.add_argument("--or-minutes", type=int, default=15)
        p.add_argument("--stop-rule", default="auto", choices=["auto", "or_mid", "or_low", "or_high", "pct"])
        p.add_argument("--replays", type=int, default=10000)
        p.add_argument("--seed", type=int, default=19)
        p.add_argument("--variants-tried", type=int, default=1,
                       help="how many stop/target/symbol/time variants you have tried, this one included "
                            "(widens the evidence range; be honest)")
        p.add_argument("--holdout-once", action="store_true",
                       help="declare this is the first and only look at this variant's later holdout "
                            "(needed, with 100+ trades and both benchmarks beaten, for PROVEN)")
        p.add_argument("--window", type=int, default=2, help="draw from the same time of day +- this many bars")
        p.add_argument("--until", help="end each replay at this time (India defaults to configured flat_by)")
        p.add_argument("--offline", metavar="FILE", help="saved Yahoo chart JSON or validated OHLCV CSV, no network")
        p.add_argument("--fallback-csv", metavar="FILE", help="try a validated local OHLCV CSV if Yahoo fails")
        p.add_argument("--now", help='pretend it is this time ("2026-10-19 10:15" market local, or ISO with Z)')

    p = sub.add_parser("run", help="replay the plan: 10,000 simulated sessions plus the history")
    common(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", nargs="?", const="trader/timemachine.json", metavar="PATH",
                   help="save the result (default trader/timemachine.json)")
    p = sub.add_parser("chart", help="ASCII fan chart of the replays")
    common(p)
    p.add_argument("--from", dest="from_file", nargs="?", const="trader/timemachine.json", metavar="PATH",
                   help="draw a saved result instead of running again")
    market_data.add_provider_argument(ap)
    a = ap.parse_args(argv)
    market_data.start_run(a)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        configure_market(a.config)
        return {"run": cmd_run, "chart": cmd_chart}[a.cmd](a)
    except TMError as e:
        print("timemachine.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
