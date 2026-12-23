#!/usr/bin/env python3
"""Exit Planner for trader-exit: sets the stop and the target BEFORE you
enter, so you know when to get out. Standard library only. Long side only.
It never places an order.

    python3 exit.py plan                                    # from trader/entry.json: or-mid stop, 2R target
    python3 exit.py plan --stop or-mid --target 1R --write  # the reel: stop 358.32, target 370.04
    python3 exit.py plan --symbol TSLA --entry 364.18 --or-high 362.18 --or-low 354.47
    python3 exit.py plan --stop atr:1.5 --offline TSLA.json # ATR needs the session's bars
    python3 exit.py plan --symbol NVDA --entry 190.25 --setup level --stop pct:1
    python3 exit.py show                                    # the current trader/plan.json

Stops (a long's stop rounds DOWN to the cent, away from the entry):
  or-mid     the opening-range midpoint (the default for an orb entry)
  or-low     the opening-range low
  price:X    your price
  pct:X      X percent under the entry
  atr:K      K times the 14-bar ATR under the entry, on the session's bars up
             to the entry bar (--offline FILE or Yahoo). With fewer than 14
             bars by then it averages all of them and says so.
  A level setup has no opening-range default: give a stop.

Targets (round half up to the cent):
  2R (default), 1R, 1.5R ...   entry + R x risk, where risk = entry - stop
  price:X                      your price

Refused, with the reason: a stop at or above the entry, a target at or below
it, a risk under 0.05% of the price (too tight to survive the spread), an
entry.json that has not triggered (unless you give --entry), a short (v2
plans longs only), a weekend, holiday or unverified-calendar session date, and
a clock (--now or real) at or after the session's flat-by time.

flat_by (default 15:55, or "flat_by" in trader/config.json): out by then, win
or lose. On a 1:00 p.m. early close it moves up with the close (12:55).
"min_reward_risk" in the config (default 1.0) only warns here; trader-risk
enforces it.

A stop is a plan, not a guarantee: a gap or a fast market can fill past it.
Exit codes: plan 0 = a plan, 1 = refused or an error. show 0 = a plan exists.
"""

import argparse
import datetime
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config
import market_cache
import market_costs
import market_yahoo
import market_data

UA = "Mozilla/5.0 (compatible; day-trader-skill/3.0)"
BACKOFF = 5.0
CACHE_DIR = market_cache.CACHE_DIR
HOSTS = ("query2", "query1")
INTERVALS = {"1m": 60, "5m": 300}
DEFAULTS = {"flat_by": "15:55", "min_reward_risk": 1.0}
ATR_BARS = 14
MIN_RISK_PCT = Decimal("0.05")     # risk under 0.05% of the price is inside the spread's noise
CENT = Decimal("0.01")
EPOCH = datetime.datetime(1970, 1, 1)
NOTE = "A stop is a plan, not a guarantee: a gap or a fast market can fill past it."

NYSE_HOLIDAYS = market_config.US_HOLIDAYS
NYSE_EARLY_CLOSE = market_config.US_EARLY_CLOSES
OPEN = datetime.time(9, 30)
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)


class PlanError(Exception):
    pass


# ---------------------------------------------------------------- time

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


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=int(ts))


def parse_now(text):
    """--now -> naive UTC. Unqualified values use the configured market timezone."""
    if not text:
        return utc_now()
    t = text.strip()
    label = market_config.current()["timezone_label"]
    if t.upper().endswith(" " + label):
        t = t[:-(len(label) + 1)].strip()
    if re.match(r"^\d{1,2}:\d{2}$", t):
        t = "%s %s" % (to_eastern(utc_now()).date().isoformat(), t.zfill(5))
    t = t.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise PlanError('--now wants a market-local time like "2026-10-19 10:15" (or ...Z for UTC)')
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_hhmm(text, what):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise PlanError("%s wants a market-local time like 15:55, not %r" % (what, text))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def parse_clock(text, what):
    """10:15 AM, 10:15, 3:05 PM -> time."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])?\s*$", str(text))
    if not m:
        raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3):
        if not 1 <= h <= 12:
            raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
        h = h % 12 + (12 if m.group(3).upper() == "PM" else 0)
    if h > 23 or mi > 59:
        raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
    return datetime.time(h, mi)


def hm(t):
    return "%02d:%02d" % (t.hour, t.minute)


def ampm(t):
    return market_config.clock(t.hour, t.minute)


def session(d):
    return market_config.session(d)


# ---------------------------------------------------------------- money math (Decimal, to the cent)

def D(x, what="a number"):
    try:
        if isinstance(x, float):
            return Decimal(repr(x))
        return Decimal(str(x).strip().lstrip("$").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise PlanError("%s is not a number: %r" % (what, x))


def cents(x):
    """Round half up to the cent."""
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def floor_cents(x):
    """A long's stop: round down, away from the entry."""
    return D(x).quantize(CENT, rounding=ROUND_FLOOR)


def money(x):
    return market_config.format_money(D(x), decimals=2)


RAW_PLACES = Decimal("0.000001")


def raw_money(x):
    """An unrounded price, shown with the decimals it needs (2 to 6, cut down, never up), so that
    "409.165, rounded down" to 409.16 reads true."""
    d = D(x).quantize(RAW_PLACES, rounding=ROUND_FLOOR)
    places = max(2, -d.normalize().as_tuple().exponent)
    return market_config.format_money(d, decimals=places)


def num(x):
    """1, 1.5, 2.25: a Decimal without trailing zeros."""
    s = format(D(x).normalize(), "f")
    return s


def ratio(x):
    """reward:risk for people: 1.0, 1.5, 1.37."""
    s = "%.2f" % float(x)
    return s[:-1] if s.endswith("0") else s


WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def parse_stop(text):
    t = str(text).strip().lower()
    if t in ("or-mid", "or_mid", "mid", "or-midpoint"):
        return "or_mid", None
    if t in ("or-low", "or_low", "low"):
        return "or_low", None
    if t == "auto":
        return "auto", None
    m = re.match(r"^(price|pct|atr):\s*\$?([0-9][0-9,]*\.?[0-9]*)$", t)
    if not m:
        raise PlanError("--stop is or-mid, or-low, price:X, pct:X, atr:K or auto (got %r)" % text)
    kind, val = m.group(1), D(m.group(2), "--stop")
    if val <= 0:
        raise PlanError("--stop %s needs a number above 0" % kind)
    if kind == "pct" and val >= 100:
        raise PlanError("--stop pct:X needs X under 100")
    return kind, val


def parse_target(text):
    t = str(text).strip()
    m = re.match(r"^([0-9]*\.?[0-9]+)\s*[Rr]$", t)
    if m:
        r = D(m.group(1), "--target")
        if r <= 0:
            raise PlanError("--target needs an R multiple above 0, like 1R or 2R")
        return "r", r
    m = re.match(r"^price:\s*\$?([0-9][0-9,]*\.?[0-9]*)$", t.lower())
    if m:
        return "price", D(m.group(1), "--target")
    raise PlanError("--target is 2R, 1R, 1.5R ... or price:X (got %r)" % text)


def r_label(r):
    n = int(r) if r == r.to_integral_value() else None
    return "%sR (%s times the risk)" % (num(r), WORDS.get(n, num(r)))


def compute(entry, stop_rule, stop_param, target_rule, target_param, or_high=None, or_low=None,
            atr=None, atr_bars=None):
    """The stop, the target and the risk, in exact cents. Raises PlanError with the reason."""
    e = cents(entry)
    if e <= 0:
        raise PlanError("the entry price must be above %s" % money(0))
    detail = ""
    if stop_rule in ("or_mid", "or_low"):
        if or_high is None or or_low is None:
            raise PlanError("an %s stop needs the opening range (--or-high and --or-low)" % stop_rule.replace("_", "-"))
        oh, ol = cents(or_high), cents(or_low)
        if oh <= ol:
            raise PlanError("the opening-range high %s must be above its low %s" % (money(oh), money(ol)))
        if stop_rule == "or_mid":
            raw = (oh + ol) / 2
            label = "opening-range midpoint"
            detail = "(%s + %s) / 2 = %s" % (money(oh), money(ol), raw_money(raw))
        else:
            raw, label = ol, "opening-range low"
    elif stop_rule == "price":
        raw, label = stop_param, "your price"
    elif stop_rule == "pct":
        raw = e * (1 - stop_param / 100)
        label = "%s%% under the entry" % num(stop_param)
        detail = "%s x (1 - %s%%) = %s" % (money(e), num(stop_param), raw_money(raw))
    elif stop_rule == "atr":
        if atr is None:
            raise PlanError("an atr stop needs the session's bars")
        a = D(round(atr, 6))
        raw = e - stop_param * a
        label = "%s x ATR(%d) under the entry" % (num(stop_param), atr_bars)
        detail = "ATR %s over the %d bars to the entry%s" % (
            market_config.format_money(a.quantize(Decimal("0.0001")), decimals=4), atr_bars,
            " (fewer than 14 so far)" if atr_bars < ATR_BARS else "")
    else:
        raise PlanError("unknown stop rule %r" % stop_rule)
    stop = floor_cents(raw)
    if stop != D(raw):
        detail = (detail + ", rounded down" if detail else "%s rounded down" % raw_money(raw))
    if stop >= e:
        raise PlanError("the stop %s (%s) is at or above the entry %s: a long's stop goes under the entry"
                        % (money(stop), label, money(e)))
    if stop <= 0:
        raise PlanError("the stop works out to %s: pick a stop above %s" % (money(stop), money(0)))
    risk = e - stop
    floor_risk = e * MIN_RISK_PCT / 100
    if risk < floor_risk:
        raise PlanError("the stop is %s under the entry, less than 0.05%% of the price (%s on %s): too tight to "
                        "survive the spread, normal wiggle would stop you out. Widen it."
                        % (money(risk), money(floor_risk.quantize(CENT, rounding=ROUND_HALF_UP)), money(e)))
    if target_rule == "r":
        target = cents(e + target_param * risk)
        t_label = r_label(target_param)
    else:
        target = cents(target_param)
        t_label = None
    if target <= e:
        raise PlanError("the target %s is at or below the entry %s: a long's target goes above it"
                        % (money(target), money(e)))
    rr = ((target - e) / risk).quantize(CENT, rounding=ROUND_HALF_UP)
    if t_label is None:
        t_label = "your price (%sR)" % ratio(rr)
    return {"entry": e, "stop": stop, "stop_label": label, "stop_detail": detail, "target": target,
            "target_r": target_param if target_rule == "r" else rr, "target_label": t_label,
            "risk": risk, "reward_risk": rr}


# ---------------------------------------------------------------- bars for ATR (same reader as trader-entry)

def _open_url(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _sleep(seconds):
    time.sleep(seconds)


def yahoo_get(path):
    """query2 first, query1 on 429 or 5xx; one retry after a pause on 429."""
    return market_yahoo.get(path, lambda url: _open_url(url), lambda s: _sleep(s), PlanError, CACHE_DIR, BACKOFF,
                            HOSTS)


def read_text(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load_chart(sym, interval, day, offline=None):
    ysym = sym.upper().replace(".", "-")
    fetched_at = None
    if offline:
        path = offline
        if os.path.isdir(offline):
            path = os.path.join(offline, ysym + ".json")
            if not os.path.exists(path):
                path += ".gz"
        if not os.path.exists(path):
            raise PlanError("no offline file %s" % path)
        try:
            text = read_text(path)
        except (OSError, ValueError) as e:
            raise PlanError("could not read %s: %s" % (path, e))
    else:
        now = utc_now()
        today = to_eastern(now).date()

        def yahoo():
            back = (to_eastern(utc_now()).date() - day).days
            rng = "1d" if back <= 0 else "5d" if back <= 6 else "1mo" if back <= 28 else "60d"
            if interval == "1m" and back > 6:
                raise PlanError("Yahoo keeps 1-minute bars for about a week")
            return yahoo_get("/v8/finance/chart/%s?range=%s&interval=%s"
                             % (market_config.yahoo_url_symbol(sym), rng, interval))
        try:
            result = market_data.fetch_text(sym, interval, market_data.groww_days_back(day or today, today),
                                            yahoo, yahoo_errors=(PlanError,))
        except market_data.ProviderError as e:
            raise PlanError(str(e))
        text = result.text
        if result.provider != "yahoo":
            # Broker candles carry no last-trade time; the fetch time keeps a still-forming bar out.
            fetched_at = int((now - datetime.datetime(1970, 1, 1)).total_seconds())
    try:
        data = json.loads(text)
        res = data["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        raise PlanError("Yahoo returned something unexpected for %s" % sym)
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise PlanError("Yahoo has no data for %s: %s" % (sym, err.get("description") or "unknown ticker"))
    r = res[0] or {}
    meta = r.get("meta") or {}
    if market_config.yahoo_symbol(str(meta.get("symbol") or sym)) != market_config.yahoo_symbol(sym):
        raise PlanError("the chart file holds %s, not %s" % (meta.get("symbol"), sym))
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0] or {}

    def at(key, i):
        arr = q.get(key) or []
        return arr[i] if i < len(arr) else None

    bars = []
    for i, t in enumerate(r.get("timestamp") or []):
        c = at("close", i)
        if t is None or c is None:
            continue
        h, lo = at("high", i), at("low", i)
        bars.append({"t": int(t), "h": float(c if h is None else h), "l": float(c if lo is None else lo),
                     "c": float(c)})
    return {"bars": bars, "data_time": meta.get("regularMarketTime") or fetched_at}


def session_bars(chart, day, interval, upto_slot=None, now_utc=None):
    """Closed, on-grid bars of one New York session, oldest first (the live tick is dropped)."""
    step = INTERVALS[interval]
    s = session(day)
    if not s:
        return []
    open_dt = datetime.datetime.combine(day, s[0])
    close_dt = datetime.datetime.combine(day, s[1])
    if now_utc is None and chart.get("data_time"):
        now_utc = utc_of(chart["data_time"])
    local = to_eastern(now_utc) if now_utc else None
    out = {}
    for b in chart["bars"]:
        if b["t"] % step:
            continue
        et = to_eastern(utc_of(b["t"]))
        if et.date() != day or not (open_dt <= et < close_dt):
            continue
        if local and et + datetime.timedelta(seconds=step) > local:
            continue
        slot = int((et - open_dt).total_seconds()) // step
        if upto_slot is not None and slot > upto_slot:
            continue
        out[slot] = b
    return [out[k] for k in sorted(out)]


def atr_of(bars, n=ATR_BARS):
    """Average true range of the last n bars (all of them if fewer). The first
    bar of the session uses its own high - low (no overnight gap)."""
    trs, prev = [], None
    for b in bars:
        tr = b["h"] - b["l"]
        if prev is not None:
            tr = max(tr, abs(b["h"] - prev), abs(b["l"] - prev))
        trs.append(tr)
        prev = b["c"]
    use = trs[-n:]
    return sum(use) / len(use), len(use)


# ---------------------------------------------------------------- plan

def read_json(path, what):
    if not path or not os.path.exists(path):
        raise PlanError("no %s at %s" % (what, path))
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise PlanError("%s is not valid JSON: %s" % (path, e))


def read_config(path):
    try:
        cfg = dict(DEFAULTS)
        cfg.update(market_config.load_config(path))
    except market_config.MarketConfigError as e:
        raise PlanError(str(e))
    return cfg


def resolve_flat_by(day, explicit, cfg, entry_time):
    """(HH:MM, note). The configured time moves with an early close."""
    t = parse_hhmm(explicit or cfg.get("flat_by") or DEFAULTS["flat_by"], "--flat-by" if explicit else "flat_by")
    note = ""
    s = session(day) if day else None
    if s:
        close_dt = datetime.datetime.combine(day, s[1])
        at = datetime.datetime.combine(day, t)
        if at >= close_dt:
            if explicit:
                raise PlanError("--flat-by %s is at or after the %s close on %s" % (hm(t), ampm(s[1]), day))
            profile = market_config.current()
            normal_close = market_config.parse_time(profile["close_time"])
            opening = market_config.parse_time(profile["open_time"])
            moved = at - (datetime.datetime.combine(day, normal_close) - close_dt)
            if moved.time() <= opening:
                raise PlanError("flat_by %s in the config is at or after the close" % hm(t))
            t = moved.time()
            note = "moved up for the early close (%s)" % (market_config.early_close(day) or "")
    if entry_time and entry_time >= t:
        raise PlanError("the entry at %s is at or after your flat-by %s: there is no time left to hold it"
                        % (ampm(entry_time), hm(t)))
    return hm(t), note


def gather(a):
    """The entry facts, from trader/entry.json or the flags."""
    if a.symbol and a.from_path:
        raise PlanError("use --from or --symbol, not both")
    if a.side in ("sell", "short"):
        raise PlanError("v2 plans longs only: no stops above a short entry. Plan a buy instead.")
    if a.symbol:
        if a.entry is None:
            raise PlanError("--symbol needs --entry PRICE")
        if (a.or_high is None) != (a.or_low is None):
            raise PlanError("give both --or-high and --or-low, or neither")
        info = {"symbol": a.symbol.upper(), "entry": a.entry, "setup": a.setup or ("orb" if a.or_high is not None else "level"),
                "date": a.date, "entry_time": a.time, "entry_bar": a.entry_bar, "interval": a.interval or "5m",
                "or_high": a.or_high, "or_low": a.or_low, "or_minutes": a.or_minutes, "source": "flags"}
    else:
        path = a.from_path or "trader/entry.json"
        doc = read_json(path, "entry (run /trader-entry first, or give --symbol and --entry)")
        if str(doc.get("side") or "buy").lower() not in ("buy", "long"):
            raise PlanError("%s is a %s: v2 plans longs only" % (path, doc.get("side")))
        if doc.get("status") != "triggered" and a.entry is None:
            raise PlanError("%s says %s is %s, not triggered: plan once it triggers, or give --entry PRICE to plan ahead"
                            % (path, doc.get("symbol"), doc.get("status") or "unknown"))
        orr = doc.get("opening_range") or {}
        info = {"symbol": str(doc.get("symbol") or "").upper(), "entry": a.entry if a.entry is not None else doc.get("price"),
                "setup": a.setup or doc.get("setup") or "orb", "date": a.date or doc.get("date"),
                "entry_time": a.time or (doc.get("time") if a.entry is None else None),
                "entry_bar": a.entry_bar if a.entry_bar is not None else (doc.get("bar_index") if a.entry is None else None),
                "interval": a.interval or doc.get("interval") or "5m",
                "or_high": a.or_high if a.or_high is not None else orr.get("high"),
                "or_low": a.or_low if a.or_low is not None else orr.get("low"),
                "or_minutes": orr.get("minutes") or a.or_minutes, "source": path,
                "last": doc.get("last") if a.entry is None else None,
                "level": doc.get("level") if a.entry is None else None,
                "data_provider": doc.get("data_provider")}
        if not info["symbol"] or info["entry"] is None:
            raise PlanError("%s has no symbol or price" % path)
    if info["interval"] not in INTERVALS:
        raise PlanError("interval is 5m or 1m")
    return info


LATE_NOISE = Decimal("0.25")   # under this share of the planned risk left above the stop = inside the noise


def late_entry_check(last, c, level=None):
    """What entering at the entry timer's last close would look like, when it has moved off the trigger.
    `level` is the breakout level the entry closed above (the opening-range high, or --level)."""
    if not last or last.get("close") is None:
        return None
    px = cents(last["close"])
    if px == c["entry"]:
        return None
    stop, target, risk = c["stop"], c["target"], c["risk"]
    when = " (%s bar)" % last["bar_start"] if last.get("bar_start") else ""
    check = {"last_close": float(px), "bar_start": last.get("bar_start")}
    if px <= stop:
        check["status"] = "at_or_below_stop"
        return {"check": check, "warnings": [
            "LATE: the last close %s%s is at or below the stop %s: this setup has already failed. "
            "Do not enter on this plan." % (money(px), when, money(stop))]}
    if px >= target:
        check["status"] = "at_or_past_target"
        return {"check": check, "warnings": [
            "LATE: the last close %s%s is already at or past the target %s: the planned move is spent."
            % (money(px), when, money(target))]}
    if level is not None and px < cents(level):
        check["status"] = "below_level"
        return {"check": check, "warnings": [
            "LATE: the last close %s%s is back below the breakout level %s: the breakout has not held. "
            "Entering now buys a failed breakout, not this plan; re-run /trader-entry if it closes above "
            "the level again." % (money(px), when, money(cents(level)))]}
    risk_now = px - stop
    rr_now = (target - px) / risk_now
    check.update(status="open", risk_per_share=float(risk_now), reward_risk=float(rr_now.quantize(CENT)))
    lines = ["The plan uses the trigger price %s. Entering at the last close %s%s instead: risk %s a share, "
             "reward:risk %s." % (money(c["entry"]), money(px), when, money(risk_now), ratio(rr_now))]
    if risk_now < risk * LATE_NOISE:
        check["status"] = "inside_noise"
        lines.append("LATE: only %s is left above the stop (under a quarter of the planned risk): a stop that "
                     "close sits inside ordinary bar-to-bar noise. The higher reward:risk is not a better trade."
                     % money(risk_now))
    return {"check": check, "warnings": lines}


def check_trading_day(day):
    """Refuse a plan for a weekend, a holiday or a year whose holiday calendar is not verified."""
    if not market_config.calendar_known(day):
        raise PlanError("the %s holiday calendar for %d is not verified, so %s cannot be confirmed as a "
                        "trading day: no plan is made" % (market_config.current()["market"], day.year, day))
    ok, why = market_config.trading_day(day)
    if not ok:
        raise PlanError("%s is not a trading day (%s): no plan is made" % (day, why))


SWING_HOLD_DEFAULT = 10     # sessions, counting the entry day
SWING_HOLD_LIMIT = 60
SWING_FILE_MAX_DAYS = 7     # calendar days between the swing research's last bar and the plan's day


AUTO_ATR_MULTIPLE = 2       # --stop auto: at least 2 x the daily ATR under the entry
TRAIL_DEFAULT = 3           # --exit trail: the chandelier exit's textbook 3 x ATR, not a tuned value


def parse_exit(text):
    """--exit: "target" (default) or "trail:K" (a stop K x daily ATR under the highest close, raised only)."""
    t = str(text or "target").strip().lower()
    if t == "target":
        return None
    if t == "trail":
        return D(TRAIL_DEFAULT)
    m = re.match(r"^trail:\s*([0-9]+\.?[0-9]*)$", t)
    if not m:
        raise PlanError("--exit is target or trail:K (got %r)" % text)
    k = D(m.group(1), "--exit")
    if not D("0.5") <= k <= D(10):
        raise PlanError("--exit trail:K wants K from 0.5 to 10, got %s" % num(k))
    return k


def auto_stop_pct(entry, atr, cfg):
    """(stop % of the entry, detail) for --stop auto: the wider of 2 x the daily ATR and the narrowest
    stop at which a position sized to the max loss pays costs under max_cost_share of its risk
    (delivery costs, as a swing trade is held overnight)."""
    atr_pct = float(atr) / float(entry) * 100.0
    floor, why = None, ""
    model = cfg.get("cost_model") if market_config.current()["market"] == "IN" else None
    if model and model.get("name") != "none":
        max_loss = cfg.get("max_loss_per_trade_inr")
        if not isinstance(max_loss, (int, float)) or isinstance(max_loss, bool) or max_loss <= 0:
            raise PlanError("--stop auto needs max_loss_per_trade_inr in the config to find the cost floor")
        limit = cfg.get("max_cost_share", market_costs.DEFAULT_MAX_COST_SHARE)
        floor = market_costs.risk_floor_pct(float(entry), float(max_loss), market_costs.delivery_model(model),
                                            float(limit))
        if floor is None:
            raise PlanError("no stop up to 20%% keeps delivery costs under %.0f%% of a %s risk at %s: no plan is "
                            "made" % (float(limit) * 100, market_config.format_money(max_loss), money(entry)))
        why = "; cost floor %s%% (delivery costs under %.0f%% of a %s risk)" % (
            "%.2f" % floor, float(limit) * 100, market_config.format_money(max_loss))
    pct = max(AUTO_ATR_MULTIPLE * atr_pct, floor or 0)
    chosen = "the cost floor" if floor is not None and floor >= AUTO_ATR_MULTIPLE * atr_pct else \
        "%d x daily ATR" % AUTO_ATR_MULTIPLE
    return pct, "auto, %s: %d x daily ATR is %.2f%%%s" % (chosen, AUTO_ATR_MULTIPLE, AUTO_ATR_MULTIPLE * atr_pct, why)


def swing_window(day, sessions):
    """(exit_by date, closures) for a swing hold of `sessions` sessions, the entry day being the first.

    closures lists each run of closed days inside the hold that includes a holiday or lasts three days
    or more, so the gap risk is shown. A day in a year whose holiday calendar is not verified stops
    the plan: the exit date would be a guess."""
    held, d, closures, run = 1, day, [], []
    while held < sessions:
        d += datetime.timedelta(days=1)
        if not market_config.calendar_known(d):
            raise PlanError("a %d-session hold from %s runs into %d, whose %s holiday calendar is not verified, "
                            "so the exit date cannot be counted: use a shorter --max-hold"
                            % (sessions, day, d.year, market_config.current()["market"]))
        ok, why = market_config.trading_day(d)
        if ok:
            if run:
                closures.append(run)
                run = []
            held += 1
        else:
            run.append((d, why))
    out = []
    for r in closures:
        holidays = [why.split(": ", 1)[-1] for _, why in r if why != "weekend"]
        if holidays or len(r) >= 3:
            out.append({"from": r[0][0].isoformat(), "to": r[-1][0].isoformat(), "days": len(r),
                        "why": ", ".join(holidays) or "weekend"})
    return d, out


def swing_atr(path, sym, day):
    """(ATR, detail) from the daily swing research file: atr_pct times its close, as of a bar before `day`."""
    doc = read_json(path, "swing research (run trader-swing/swing.py --timeframe daily first)")
    if doc.get("timeframe") != "daily":
        raise PlanError("%s is %s research; a swing atr stop needs daily bars (swing.py --timeframe daily)"
                        % (path, doc.get("timeframe")))
    row = next((c for c in doc.get("candidates") or [] if isinstance(c, dict)
                and str(c.get("symbol") or "").upper() == sym), None)
    if row is None:
        raise PlanError("%s has no %s row: give --stop price:X or pct:X instead" % (path, sym))
    atr_pct, close, bar_date = row.get("atr_pct"), row.get("close"), row.get("bar_date")
    if not isinstance(atr_pct, (int, float)) or not isinstance(close, (int, float)) or atr_pct <= 0 or close <= 0:
        raise PlanError("%s has no usable ATR for %s" % (path, sym))
    try:
        bar_day = datetime.date.fromisoformat(str(bar_date))
    except ValueError:
        raise PlanError("%s has no bar date for %s" % (path, sym))
    if bar_day >= day:
        raise PlanError("the swing research for %s is dated %s, not before the plan's day %s: that would use "
                        "the entry day's own bar" % (sym, bar_day, day))
    if (day - bar_day).days > SWING_FILE_MAX_DAYS:
        raise PlanError("the swing research for %s is from %s, more than %d days before %s: re-run swing.py "
                        "--timeframe daily" % (sym, bar_day, SWING_FILE_MAX_DAYS, day))
    atr = atr_pct / 100.0 * close
    return atr, "daily ATR(14) %s (%s%% of the %s close %s, from %s)" % (
        market_config.format_money(round(atr, 4), decimals=4), atr_pct, bar_day, num(D(close)), path)


def check_not_past_flat_by(day, flat_by, now_utc):
    """Refuse a plan once its session's flat-by time has passed on the --now (or real) clock."""
    cutoff = datetime.datetime.combine(day, parse_hhmm(flat_by, "flat_by"))
    local = to_eastern(now_utc)
    if local >= cutoff:
        raise PlanError("it is %s %s, at or after the flat-by %s on %s: a day trade opened now has no time "
                        "left, so no plan is made" % (local.strftime("%Y-%m-%d %H:%M"),
                                                      market_config.current()["timezone_label"], flat_by, day))


def build_plan(a, now_utc):
    info = gather(a)
    cfg = read_config(a.config)
    stop_text = a.stop
    if not stop_text:
        if info["setup"] != "orb":
            raise PlanError("a %s setup has no opening-range stop to default to: give --stop price:X, pct:X or atr:K"
                            % info["setup"])
        stop_text = "or-mid"
    stop_rule, stop_param = parse_stop(stop_text)
    target_rule, target_param = parse_target(a.target or "2R")
    swing = getattr(a, "hold", "intraday") == "swing"
    trail = parse_exit(getattr(a, "exit", None))
    if not swing and (stop_rule == "auto" or trail is not None):
        raise PlanError("--stop auto and --exit trail are for a swing plan: add --hold swing")
    max_hold = getattr(a, "max_hold", None)
    if not swing and max_hold is not None:
        raise PlanError("--max-hold is for a swing plan: add --hold swing")
    if swing:
        max_hold = SWING_HOLD_DEFAULT if max_hold is None else max_hold
        if not 2 <= max_hold <= SWING_HOLD_LIMIT:
            raise PlanError("--max-hold wants 2 to %d sessions, got %s" % (SWING_HOLD_LIMIT, max_hold))
        if a.flat_by:
            raise PlanError("a swing plan has no flat-by time: drop --flat-by")
    day = None
    if info["date"]:
        try:
            day = datetime.date.fromisoformat(str(info["date"]))
        except ValueError:
            raise PlanError("date wants YYYY-MM-DD, not %r" % info["date"])
    else:
        day = to_eastern(now_utc).date()
    check_trading_day(day)
    entry_time = parse_clock(info["entry_time"], "the entry time") if info["entry_time"] else None
    atr = atr_n = None
    swing_detail = None
    auto_detail = None
    if (stop_rule in ("atr", "auto") or trail is not None) and swing:
        atr, swing_detail = swing_atr(getattr(a, "swing_file", None) or "trader/swing-watchlist.json",
                                      info["symbol"], day)
        atr_n = ATR_BARS
        if stop_rule == "auto":
            pct, auto_detail = auto_stop_pct(info["entry"], atr, cfg)
            stop_rule, stop_param = "pct", D("%.4f" % pct)
        elif stop_rule != "atr":
            swing_detail = None
    elif stop_rule == "atr":
        chart = load_chart(info["symbol"], info["interval"], day, a.offline)
        bars = session_bars(chart, day, info["interval"], info["entry_bar"], parse_now(a.now) if a.now else None)
        if len(bars) < 3:
            raise PlanError("an atr stop needs at least 3 closed %s bars of %s on %s by the entry; found %d"
                            % (info["interval"], info["symbol"], day, len(bars)))
        atr, atr_n = atr_of(bars)
    c = compute(info["entry"], stop_rule, stop_param, target_rule, target_param, info["or_high"], info["or_low"],
                atr, atr_n)
    if auto_detail:
        c["stop_label"] = "%s%% under the entry (auto)" % num(stop_param.quantize(Decimal("0.01")))
        c["stop_detail"] = "%s; %s" % (auto_detail, swing_detail)
        stop_rule = "auto"
    elif swing_detail:
        c["stop_label"] = "%s x daily ATR(14) under the entry" % num(stop_param)
        c["stop_detail"] = swing_detail
    exit_by = closures = None
    if swing:
        s = session(day)
        if entry_time and s and entry_time >= s[1]:
            raise PlanError("the entry at %s is at or after the %s close on %s" % (ampm(entry_time), ampm(s[1]), day))
        flat_by, flat_note = None, ""
        exit_by, closures = swing_window(day, max_hold)
    else:
        flat_by, flat_note = resolve_flat_by(day, a.flat_by, cfg, entry_time)
        check_not_past_flat_by(day, flat_by, now_utc)
    orr = None
    if info["or_high"] is not None and info["or_low"] is not None:
        orr = {"high": float(cents(info["or_high"])), "low": float(cents(info["or_low"])),
               "minutes": int(info["or_minutes"] or 15)}
    plan = {"created_by": "trader-exit", "symbol": info["symbol"], "side": "buy", "date": day.isoformat(),
            "setup": info["setup"], "entry": float(c["entry"]),
            "entry_time": ampm(entry_time) if entry_time else None,
            "entry_bar": info["entry_bar"], "interval": info["interval"], "opening_range": orr,
            "stop": float(c["stop"]), "stop_rule": stop_rule, "stop_label": c["stop_label"],
            "target": float(c["target"]), "target_r": float(c["target_r"]), "target_label": c["target_label"],
            "risk_per_share": float(c["risk"]), "reward_risk": float(c["reward_risk"]), "flat_by": flat_by,
            "stop_detail": c["stop_detail"], "created_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "note": NOTE}
    provider = info.get("data_provider") or market_data.provider_for(info["symbol"])
    if provider:
        plan["data_provider"] = provider
    if swing:
        plan["setup"] = "swing-" + info["setup"]
        plan["horizon"] = "swing"
        plan["max_hold_sessions"] = max_hold
        plan["exit_by"] = exit_by.isoformat()
        plan["closures"] = closures
        plan["setup_params"] = {"horizon": "swing", "max_hold_sessions": max_hold}
        if trail is not None:
            plan["exit_rule"] = {"type": "trail", "atr_multiple": float(trail), "atr": round(atr, 4)}
            plan["setup_params"]["exit_rule"] = "trail:%s" % num(trail)
    if atr is not None:
        plan["atr"] = round(atr, 4)
        plan["atr_bars"] = atr_n
    warnings = []
    if flat_note:
        warnings.append("Flat-by %s: %s." % (flat_by, flat_note))
    mrr = cfg.get("min_reward_risk")
    if mrr is not None:
        min_reward_risk = D(mrr)
        if c["reward_risk"] < min_reward_risk:
            warnings.append("Reward:risk %s is under your min_reward_risk %s in the config: trader-risk checks that."
                            % (ratio(c["reward_risk"]), num(min_reward_risk)))
    late = late_entry_check(info.get("last"), c, info.get("level"))
    if late:
        plan["late_check"] = late["check"]
        warnings.extend(late["warnings"])
    today = to_eastern(now_utc).date()
    if day != today:
        warnings.append("This plan is for %s, not today (%s)." % (day.isoformat(), today.isoformat()))
    note = market_config.calendar_note(day)
    if note:
        warnings.append(note)
    return plan, warnings


def describe(plan):
    day = datetime.date.fromisoformat(plan["date"])
    setup = {"orb": "opening-range breakout", "level": "close above a level",
             "swing-level": "swing: close above a level",
             "swing-orb": "swing: opening-range breakout"}.get(plan["setup"], plan["setup"])
    e = D(plan["entry"])
    risk = D(plan["risk_per_share"])
    pct = (risk / e * 100).quantize(CENT, rounding=ROUND_HALF_UP)
    when = ""
    if plan.get("entry_time"):
        when = " at %s" % plan["entry_time"]
        if plan.get("entry_bar") is not None:
            when += " (bar %d)" % plan["entry_bar"]
    out = ["Exit plan: %s long, %s, %s on %s bars" % (
        plan["symbol"], day.strftime("%a %Y-%m-%d"), setup, "5-minute" if plan["interval"] == "5m" else "1-minute")]
    out.append("  Entry         %s%s" % (money(plan["entry"]), when))
    out.append("  Stop          %s  %s%s" % (money(plan["stop"]), plan["stop_label"],
                                             (": " + plan["stop_detail"]) if plan.get("stop_detail") else ""))
    out.append("  Target        %s  %s" % (money(plan["target"]), plan["target_label"]))
    out.append("  Risk a share  %s (%s%% of the entry)" % (money(plan["risk_per_share"]), pct))
    out.append("  Reward:risk   %s" % ratio(plan["reward_risk"]))
    if plan.get("horizon") == "swing":
        out.extend(swing_lines(plan))
    else:
        out.append("  Flat by       %s %s, win or lose: no overnight hold"
                   % (plan["flat_by"], market_config.current()["timezone_label"]))
    out.append("Set before the entry. If price hits the stop, you are out; never move it further away.")
    out.append(NOTE)
    return out


def swing_lines(plan):
    """The hold and gap-risk lines of a swing plan (shared with trader-budget's wording)."""
    exit_by = datetime.date.fromisoformat(plan["exit_by"])
    n = int(plan["max_hold_sessions"])
    out = ["  Hold          swing, up to %d sessions: exit at the close on %s if neither the stop nor the "
           "target hits" % (n, exit_by.strftime("%a %Y-%m-%d"))]
    rule = plan.get("exit_rule") or {}
    if rule.get("type") == "trail":
        out.append("  Trailing stop %s x daily ATR (%s) under the highest close since the entry, raised each "
                   "evening, never lowered" % (num(D(str(rule["atr_multiple"]))), money(rule["atr"])))
    gap = "%d overnight hold%s" % (n - 1, "" if n == 2 else "s")
    long_ones = ["%s (%s, %d day%s)" % (span(c), c["why"], c["days"], "" if c["days"] == 1 else "s")
                 for c in plan.get("closures") or []]
    if long_ones:
        gap += ", including the closure%s %s" % ("" if len(long_ones) == 1 else "s", "; ".join(long_ones))
    out.append("  Gap risk      %s: the price can open past the stop, so the loss can be larger than planned"
               % gap)
    return out


def span(c):
    a, b = datetime.date.fromisoformat(c["from"]), datetime.date.fromisoformat(c["to"])
    if a == b:
        return a.strftime("%d %b %Y")
    if a.year == b.year and a.month == b.month:
        return "%s-%s" % (a.strftime("%d"), b.strftime("%d %b %Y"))
    return "%s to %s" % (a.strftime("%d %b %Y"), b.strftime("%d %b %Y"))


def cmd_plan(a):
    now = parse_now(a.now)
    plan, warnings = build_plan(a, now)
    if a.write:
        d = os.path.dirname(a.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, indent=2)
            fh.write("\n")
    if a.json:
        print(json.dumps(dict(plan, warnings=warnings), indent=2))
        return 0
    for line in describe(plan):
        print(line)
    for w in warnings:
        print("Note: " + w)
    if a.write:
        print("Wrote %s." % a.write)
    if plan.get("horizon") == "swing":
        print("Next: /trader-budget sizes it to your max loss (the Time Machine replays day trades only). "
              "Nothing was placed.")
    else:
        print("Next: /trader-timemachine replays it, then /trader-budget sizes it to your max loss. Nothing was placed.")
    return 0


def cmd_show(a):
    if not os.path.exists(a.plan):
        print("No plan at %s yet. Make one: exit.py plan --write" % a.plan)
        return 1
    plan = read_json(a.plan, "plan")
    need = ("symbol", "date", "entry", "stop", "target", "risk_per_share", "reward_risk")
    need += ("max_hold_sessions", "exit_by") if plan.get("horizon") == "swing" else ("flat_by",)
    for k in need:
        if plan.get(k) is None:
            raise PlanError("%s is missing %r: make a new plan with exit.py plan --write" % (a.plan, k))
    if a.json:
        print(json.dumps(plan, indent=2))
        return 0
    for line in describe(dict({"setup": "orb", "interval": "5m", "stop_label": "", "target_label": ""}, **plan)):
        print(line)
    today = to_eastern(parse_now(a.now)).date().isoformat()
    if plan["date"] != today:
        print("Note: this plan is for %s, not today (%s)." % (plan["date"], today))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Exit Planner (trader-exit): the stop and target before the entry.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan", help="set the stop and target")
    p.add_argument("--from", dest="from_path", metavar="PATH", help="entry.json to plan from (default trader/entry.json)")
    p.add_argument("--symbol")
    p.add_argument("--entry", type=float, help="entry price (or a plan-ahead price with --from)")
    p.add_argument("--or-high", type=float)
    p.add_argument("--or-low", type=float)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--setup", choices=["orb", "level"])
    p.add_argument("--date", help="session date YYYY-MM-DD (default: the entry's, or today)")
    p.add_argument("--time", help="entry time, e.g. 10:15 AM")
    p.add_argument("--entry-bar", type=int)
    p.add_argument("--interval", choices=["5m", "1m"])
    p.add_argument("--side", default="buy", choices=["buy", "long", "sell", "short"], help="v2: buy only")
    p.add_argument("--stop", help="or-mid (orb default), or-low, price:X, pct:X, atr:K")
    p.add_argument("--target", help="2R (default), 1R, 1.5R, price:X")
    p.add_argument("--flat-by", help="HH:MM market-local (default: configured flat-by time)")
    p.add_argument("--hold", choices=["intraday", "swing"], default="intraday",
                   help="intraday (default: flat by the close) or swing (held overnight, up to --max-hold sessions)")
    p.add_argument("--max-hold", type=int, help="swing only: sessions to hold at most, the entry day included "
                   "(default %d)" % SWING_HOLD_DEFAULT)
    p.add_argument("--exit", help="swing only: target (default) or trail:K, a stop K x daily ATR under the "
                   "highest close, raised each evening (trail alone means trail:%d)" % TRAIL_DEFAULT)
    p.add_argument("--swing-file", default="trader/swing-watchlist.json",
                   help="swing only: daily swing research whose ATR an atr:K stop uses")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--offline", metavar="PATH", help="saved Yahoo chart JSON for an atr stop")
    p.add_argument("--now", help='pretend it is this market-local time, e.g. "2026-10-19 10:15"')
    p.add_argument("--write", nargs="?", const="trader/plan.json", metavar="PATH",
                   help="save the plan (default trader/plan.json)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show", help="print the current plan")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    market_data.add_provider_argument(ap)
    a = ap.parse_args(argv)
    market_data.start_run(a)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        market_config.load_config(getattr(a, "config", "trader/config.json"))
        return {"plan": cmd_plan, "show": cmd_show}[a.cmd](a)
    except PlanError as e:
        print("exit.py: %s" % e, file=sys.stderr)
        return 1
    except market_config.MarketConfigError as e:
        print("exit.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
