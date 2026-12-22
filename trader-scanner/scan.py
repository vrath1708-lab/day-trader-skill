#!/usr/bin/env python3
"""Chart Scanner for trader-scanner: scan thousands of charts for setups. Standard library only.

    python3 scan.py universe                          # configured market's editable universe
    python3 scan.py daily                             # before the open: daily setups -> trader/watchlist.json
    python3 scan.py daily --symbols TSLA,NVDA,AMD     # or --watchlist FILE, or --limit 200
    python3 scan.py orb                               # after 9:50 AM ET: opening-range breakouts so far
    python3 scan.py orb --at 10:15 --or-minutes 15    # cut the clock at 10:15 AM ET
    python3 scan.py orb --offline wall5m.json.gz --now "2026-10-19 10:15" --min-price 0

universe  US downloads Nasdaq Trader's symbol directories (nasdaqlisted.txt and
          otherlisted.txt) and keeps US-listed common stocks, ordinary shares
          and ADRs. The rule, in order:
            1. not a test issue, not an ETF, not NextShares
            2. a plain ticker: 1 to 5 letters, or 1 to 4 letters plus one
               class letter after a dot (BRK.B); a .U / .W / .R suffix
               (units, warrants, rights) is out, and so is a $ preferred
            3. out, whatever else the name says: warrants; SPAC units and
               rights ("Units, each consisting of", "Rights to receive");
               notes, ETNs, debentures; a % coupon; "Depositary Shares" that
               are not American or Global (those carry a preferred)
            4. in: the name calls it common stock / shares / units, ordinary
               shares, shares of beneficial interest, ADS / ADR / American or
               Global depositary shares, or partnership / trust units
            5. out: the name still says unit, right, bond, preferred or preference
            6. in: everything else (plain names like "AMETEK, Inc.")
            India loads the configured universe_file CSV (NIFTY 50 by default;
            NIFTY 200 is also supplied).

daily     Pre-market scan of daily CLOSES (Yahoo spark: 20 symbols a request,
          3 months of 1-day bars, closes only). Liquidity from the spark meta:
          regularMarketPrice >= --min-price (5) and regularMarketVolume >=
          --min-volume (1,000,000). Setups, from closes only:
            breakout_20d     the last close is above every close of the 20 before it
            bull_flag        up more than 10 % over the 10 sessions before the
                             last 5, then the last 5 closes inside a 5 % range
            reclaim_ma20     closed under the 20-day average, then closed above it
            oversold         RSI 14 (Wilder) under 30
            oversold_bounce  RSI 14 was under 30 yesterday and today closed up
          Today's daily bar is dropped until the session's close.

orb       Opening-range breakouts, 5-minute bars. The range is the first
          --or-minutes (15) of the session. Stage 1: spark closes for every
          symbol (1 day of 5-minute bars, 20 a request); a chart goes on only
          if a completed bar after the range closed at or above the highest
          close of the range (a necessary condition). Stage 2: each candidate's
          v8 chart (real highs and lows): range high = the highest high of the
          range bars, a hit = the first completed bar to CLOSE above it, at that
          bar's close time. Stage 2 fetches at most --max-confirm (200) charts,
          the most traded candidates first (price x volume so far), and says
          so when it stops short. A chart is usable only when every 5-minute
          bar from 9:30 to the cutoff is there (a missing bar is a halt or no
          trades). Floors: --min-price 5 (last close), --min-volume 0.

Bars: null closes are dropped, a bar off the 5-minute grid (the live tick,
like 10:49:45) is dropped, and a bar counts only once it is complete
(start + 5 minutes <= the clock). Times use the configured market timezone.
--now pins the clock ("2026-10-19 10:15" market-local; ...Z for UTC).

Yahoo's endpoints are free, unofficial and can lag. query2 first, query1 on
a 429 or 5xx, one retry after a pause on a 429. A polite pause between
requests (--pause). Partial results are reported as partial.

--offline PATH reads files instead of the network: US universe wants a folder
with nasdaqlisted.txt and otherlisted.txt; India universe uses its configured
CSV; daily and orb take a folder of
<T>.json v8 chart files or spark responses, or one file that is a spark
response, a v8 chart, or a bundle {"TSLA": <v8 json>, ...}. .json.gz is fine.

India cost filter (orb only; the US is untouched): each hit is checked at
trader-exit's default stop, the opening-range midpoint rounded down to the
paisa. risk = close - stop; qty = whole shares sized to max_loss_per_trade_inr
net of costs (at least 1); cost_share = round-trip costs (market_costs) /
(risk x qty). A hit with cost_share >= --max-cost-share (config
max_cost_share, 0.10; 0 = off) is left out of the hits, printed on its own
line and written under left_out_for_costs. No cost model = no check.

A scan is a list of charts that match a rule, not a list of stocks to buy.
Exit code 0 when the scan found something, 1 when it did not or could not run.
"""

import argparse
import csv
import datetime
import decimal
import gzip
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config
import market_cache
import market_context
import market_costs
import market_data
import market_yahoo
import market_indicators
import trade_scoring

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
YAHOO_HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
NASDAQ_FILES = ("nasdaqlisted.txt", "otherlisted.txt")
NASDAQ_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/"
SPARK_MAX = 20      # Yahoo's spark answers 400 above 20 symbols
PAUSE = 0.3         # seconds between requests: be polite to free endpoints
BACKOFF = 5.0       # seconds to wait before the one retry after a 429
SLEEP = time.sleep  # tests swap this out
BAR_MIN = 5
MAX_CONFIRM = 200   # stage-2 v8 charts per orb scan, most traded first
MIN_DAILY_BARS = 30
DEFAULT_UNIVERSE = "trader/universe.txt"
CACHE_DIR = market_cache.CACHE_DIR
MAX_COST_SHARE = 0.10  # India orb: estimated round-trip costs at or above this share of the risk are left out
NOTE = "A scan is a list of charts that match a rule, not a list of stocks to buy."

NYSE_HOLIDAYS = market_config.US_HOLIDAYS
NYSE_EARLY_CLOSE = market_config.US_EARLY_CLOSES
CALENDAR_YEARS = market_config.PROFILES["US"]["calendar_years"]
OPEN = datetime.time(9, 30)       # compatibility aliases; active sessions come from market_config
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)

SETUPS = [
    ("breakout_20d", "20-day closing-high breakout"),
    ("bull_flag", "bull flag"),
    ("reclaim_ma20", "reclaimed the 20-day average"),
    ("oversold", "oversold (RSI under 30)"),
    ("oversold_bounce", "oversold bounce"),
]
LABEL = dict(SETUPS)


class ScanError(Exception):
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


def ts_to_eastern(ts):
    """Unix seconds -> naive market-local time. Never uses the machine's time zone."""
    return to_eastern(datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(ts)))


def parse_now(text):
    """ISO time -> naive UTC. Unqualified values use the configured market timezone."""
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
        raise ScanError('--now wants a market-local time like "2026-10-19 10:15" or ...Z (UTC)')
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def refuse_future_now(a, now_utc):
    """A --now later than the real clock would read the bar still in progress as finished
    (today's partial daily bar as a close, a 5-minute bar as complete): refuse it."""
    if not getattr(a, "now", None):
        return
    real = parse_now(None)
    if now_utc > real + datetime.timedelta(minutes=1):
        label = market_config.current()["timezone_label"]
        raise ScanError("--now %s is later than the real clock (%s %s): a future --now would read the bar "
                        "still in progress as a finished one. Leave --now out, or give a time that has passed."
                        % (to_eastern(now_utc).strftime("%Y-%m-%d %H:%M"),
                           to_eastern(real).strftime("%Y-%m-%d %H:%M"), label))


def parse_hhmm(text, flag="--at"):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", text or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ScanError("%s wants a market-local time like 10:15" % flag)
    return datetime.time(int(m.group(1)), int(m.group(2)))


def trading_day(d):
    return market_config.trading_day(d)


def session(d):
    return market_config.session(d)


def clock_label(t):
    """datetime or time -> '10:15 AM' (US) or '10:15' (India)."""
    return market_config.clock(t.hour, t.minute)


def day_label(d):
    return "%s %s" % (d.strftime("%a"), d.isoformat())


# ---------------------------------------------------------------- network

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def yahoo_get(path):
    """GET a Yahoo Finance path. query2 first, query1 on a 429 or 5xx, and one
    more round after BACKOFF seconds if a 429 was seen. 4xx other than 429 is final."""
    last = "no answer"
    for attempt in (0, 1):
        saw_429 = False
        for host in YAHOO_HOSTS:
            try:
                url = host + path
                return market_cache.cached_get(
                    url, lambda: http_get(url), CACHE_DIR)
            except market_cache.CacheError as e:
                raise ScanError(str(e))
            except urllib.error.HTTPError as e:
                code = e.code
                last = "HTTP %d" % code
                try:
                    body = e.read().decode("utf-8", "replace") if 400 <= code < 500 and code != 429 else ""
                except OSError as exc:
                    raise ScanError("could not read Yahoo's HTTP %d response: %s" % (code, exc))
                finally:
                    try:
                        e.close()
                    except OSError as exc:
                        raise ScanError("could not close Yahoo's HTTP %d response: %s" % (code, exc))
                if code == 429:
                    saw_429 = True
                    continue
                if code >= 500:
                    continue
                if body.strip().startswith("{"):
                    return body  # Yahoo's JSON error ("No data found"), parsed by the caller
                raise ScanError("Yahoo answered %s for %s" % (last, path.split("?")[0]))
            except (urllib.error.URLError, OSError) as e:
                last = str(getattr(e, "reason", e))
                continue
        if attempt == 0 and saw_429:
            SLEEP(BACKOFF)
            continue
        break
    raise ScanError("Yahoo answered %s for %s" % (last, path.split("?")[0]))


def to_yahoo(sym):
    if str(sym).startswith("^"):
        return str(sym).upper()   # an index (^NSEI, ^GSPC) is sent as it is
    return market_config.yahoo_symbol(sym)


def _requests(n):
    return "%d spark request%s" % (n, "" if n == 1 else "s")


def _widths(hits):
    """Column widths for the symbol and price columns, so long NSE names line up."""
    sw = max([6] + [len(h["symbol"]) for h in hits])
    pw = max([10] + [len(money(h["price"])) for h in hits])
    return sw, pw


def spark_path(symbols, rng, interval):
    return "/v7/finance/spark?symbols=%s&range=%s&interval=%s" % (
        ",".join(market_config.yahoo_url_symbol(s) for s in symbols), rng, interval)


def chart_path(sym, rng, interval):
    return "/v8/finance/chart/%s?range=%s&interval=%s" % (market_config.yahoo_url_symbol(sym), rng, interval)


# ---------------------------------------------------------------- parsing

def series_from_result(res):
    """A Yahoo chart result (v8 or one spark response) -> plain lists. An exact repeat of a bar
    is dropped; a conflicting repeat or an out-of-order bar raises ScanError."""
    try:
        res, _ = market_yahoo.dedupe_result(res, (res.get("meta") or {}).get("symbol") or "")
    except market_yahoo.ChartShapeError as exc:
        raise ScanError(str(exc))
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    t = res.get("timestamp") or []
    n = len(t)

    def col(k):
        v = q.get(k)
        return list(v) + [None] * (n - len(v)) if isinstance(v, list) else None
    return {"t": list(t), "c": col("close") or [None] * n, "o": col("open"), "h": col("high"),
            "l": col("low"), "v": col("volume"), "meta": res.get("meta") or {}}


def parse_spark(text_or_doc, wanted=None):
    """Spark JSON -> {SYM: series}. Symbols Yahoo does not know are simply missing
    from the answer. `wanted` maps Yahoo symbols back to ours (BRK-B -> BRK.B)."""
    doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
    sp = (doc or {}).get("spark") if isinstance(doc, dict) else None
    if not isinstance(sp, dict):
        raise ScanError("Yahoo's spark answer is not the shape this tool knows")
    err = sp.get("error")
    out = {}
    for item in sp.get("result") or []:
        resp = item.get("response") or []
        if not resp:
            continue
        ysym = item.get("symbol") or (resp[0].get("meta") or {}).get("symbol") or ""
        sym = (wanted or {}).get(ysym.upper(), ysym.upper().replace("-", "."))
        out[sym] = series_from_result(resp[0])
    if err and not out:
        raise ScanError("Yahoo spark: %s" % (err.get("description") or err.get("code") or err))
    return out


def parse_chart(text_or_doc, sym=""):
    """v8 chart JSON -> series. Raises ScanError for Yahoo's 'no data' answers."""
    try:
        doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
        chart = doc["chart"]
    except (ValueError, KeyError, TypeError):
        raise ScanError("Yahoo returned something unexpected for %s" % sym)
    res = chart.get("result")
    if not res:
        err = chart.get("error") or {}
        raise ScanError("no data for %s: %s" % (sym, err.get("description", "unknown ticker")))
    return series_from_result(res[0])


def _read_maybe_gz(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _stem(name):
    for ext in (".json.gz", ".json"):
        if name.endswith(ext):
            return name[:-len(ext)]
    return name


def _absorb(doc, name_hint, data, errors):
    """One parsed offline JSON doc -> data / errors."""
    if isinstance(doc, dict) and "spark" in doc:
        data.update(parse_spark(doc))
    elif isinstance(doc, dict) and "chart" in doc:
        sym = name_hint
        if not sym:
            try:
                sym = (doc["chart"].get("result") or [{}])[0]["meta"]["symbol"]
            except (AttributeError, KeyError, TypeError, IndexError):
                raise ScanError("an offline v8 chart without a symbol: name the file <TICKER>.json")
        sym = market_config.base_symbol(sym.upper().replace("-", "."))
        try:
            data[sym] = parse_chart(doc, sym)
        except ScanError as e:
            errors[sym] = str(e)
    elif isinstance(doc, dict):
        for k, v in doc.items():
            _absorb(v, k, data, errors)
    else:
        raise ScanError("offline file %s is not a spark answer, a v8 chart or a bundle" % name_hint)


def load_offline(path):
    """A folder of <T>.json(.gz) files or one file -> ({SYM: series}, {SYM: error})."""
    data, errors = {}, {}
    if os.path.isdir(path):
        names = sorted(f for f in os.listdir(path) if f.endswith((".json", ".json.gz")))
        if not names:
            raise ScanError("no .json files in %s" % path)
        for f in names:
            try:
                doc = json.loads(_read_maybe_gz(os.path.join(path, f)))
            except ValueError as e:
                raise ScanError("%s is not valid JSON: %s" % (f, e))
            if isinstance(doc, dict) and ("chart" in doc or "spark" in doc):
                _absorb(doc, "" if "spark" in doc else _stem(f), data, errors)
            else:
                _absorb(doc, "", data, errors)
    elif os.path.isfile(path):
        try:
            doc = json.loads(_read_maybe_gz(path))
        except ValueError as e:
            raise ScanError("%s is not valid JSON: %s" % (path, e))
        _absorb(doc, "", data, errors)
    else:
        raise ScanError("no offline file or folder at %s" % path)
    return data, errors


# ---------------------------------------------------------------- universe

TICKER = re.compile(r"^[A-Z]{1,5}$|^[A-Z]{1,4}\.[A-Z]$")
ALWAYS_OUT = [
    ("warrant", re.compile(r"\bwarrants?\b")),
    ("unit or right", re.compile(r"\b(units?|rights?),? (each|that|entitling)\b|(?<!the )\brights? to\b")),
    ("note", re.compile(r"\b(notes?|etns?|debentures?)\b")),
    ("coupon", re.compile(r"%")),
    ("depositary", re.compile(r"(?<!american )(?<!global )\bdepositary shares?\b")),
]
COMMON = re.compile(
    r"\bcommon (stock|shares?|units?)\b|\bord(inary)? shares?\b|\bshares? of beneficial interest\b"
    r"|\b(american|global) deposit[ao]ry\b|\bads[s]?\b|\badrs?\b"
    r"|\b(limited partnership|partnership|trust) units?\b|\bl\.?p\.? units?\b"
    r"|\bunits? (of|representing)\b.*\b(limited partner|partnership|beneficial interest|limited liability)")
SOFT_OUT = [
    ("unit", re.compile(r"\bunits?\b")),
    ("right", re.compile(r"\brights?\b")),
    ("bond", re.compile(r"\bbonds?\b")),
    ("preferred", re.compile(r"\bpreferred\b|\bpreference\b")),
]


def classify(row):
    """One symbol-directory row -> 'keep' or the rule that drops it."""
    sym = (row.get("Symbol") or row.get("ACT Symbol") or "").strip()
    if (row.get("Test Issue") or "").strip() != "N":
        return "test issue"
    if (row.get("ETF") or "").strip() != "N":
        return "ETF"
    if (row.get("NextShares") or "N").strip() != "N":
        return "NextShares"
    if not TICKER.match(sym):
        return "not a plain ticker"
    if re.search(r"\.[UWR]$", sym):
        return "unit / warrant / right suffix"
    name = " ".join((row.get("Security Name") or "").lower().split())
    for tag, rx in ALWAYS_OUT:
        if rx.search(name):
            return tag
    if COMMON.search(name):
        return "keep"
    for tag, rx in SOFT_OUT:
        if rx.search(name):
            return tag
    return "keep"


def parse_symdir(text):
    """Nasdaq Trader pipe file -> (rows, file_created). The last line is 'File Creation Time: ...'."""
    lines = [ln for ln in text.replace("\r", "").split("\n") if ln.strip()]
    if not lines or "|" not in lines[0]:
        raise ScanError("not a Nasdaq Trader symbol directory")
    hdr = [h.strip() for h in lines[0].split("|")]
    if "Security Name" not in hdr or not ({"Symbol", "ACT Symbol"} & set(hdr)):
        raise ScanError("not a Nasdaq Trader symbol directory (header %s)" % lines[0][:60])
    rows, created = [], None
    for ln in lines[1:]:
        if ln.startswith("File Creation Time"):
            m = re.search(r"(\d{2})(\d{2})(\d{4})(\d{2}):(\d{2})", ln)
            if m:
                created = "%s-%s-%s %s:%s" % (m.group(3), m.group(1), m.group(2), m.group(4), m.group(5))
            continue
        rows.append(dict(zip(hdr, ln.split("|"))))
    return rows, created


def build_universe(texts):
    """{filename: text} -> (kept [(SYM, name)], counts, created)."""
    kept, counts, created = {}, {}, None
    for fname in NASDAQ_FILES:
        if fname not in texts:
            raise ScanError("missing %s" % fname)
        rows, c = parse_symdir(texts[fname])
        created = created or c
        counts["rows"] = counts.get("rows", 0) + len(rows)
        for r in rows:
            why = classify(r)
            counts[why] = counts.get(why, 0) + 1
            if why == "keep":
                sym = (r.get("Symbol") or r.get("ACT Symbol")).strip()
                kept[sym] = " ".join((r.get("Security Name") or "").split())
    return sorted(kept.items()), counts, created


# ---------------------------------------------------------------- daily setups

def rsi(closes, n=14):
    """Wilder's RSI on closes (the same math as the reel's refs/scan.py)."""
    try:
        return market_indicators.latest_rsi(closes, n)
    except market_indicators.IndicatorError as exc:
        raise ScanError("could not calculate RSI: %s" % exc)


def daily_closes(series, now_utc):
    """[(date, close)] of COMPLETE daily bars: null closes dropped, today's bar dropped
    until the session closes, anything dated after the clock dropped."""
    now = to_eastern(now_utc)
    today = now.date()
    s = session(today)
    today_done = s is None or now.time() >= s[1]
    out = {}
    for ts, c in zip(series["t"], series["c"]):
        if c is None:
            continue
        d = ts_to_eastern(ts).date()
        if d > today or (d == today and not today_done):
            continue
        out[d] = float(c)  # one bar a day: a late duplicate (the live tick) wins
    return sorted(out.items())


def find_setups(closes):
    """closes (oldest first, >= 30) -> (setup keys, numbers)."""
    c = closes
    last = c[-1]
    hi20 = max(c[-21:-1])
    ma20 = sum(c[-20:]) / 20.0
    ma20_prev = sum(c[-21:-1]) / 20.0
    run = c[-6] / c[-16] - 1
    rng5 = (max(c[-5:]) - min(c[-5:])) / last
    r = rsi(c)
    r_prev = rsi(c[:-1])
    tags = []
    if last > hi20:
        tags.append("breakout_20d")
    if run > 0.10 and rng5 < 0.05:
        tags.append("bull_flag")
    if c[-2] < ma20_prev and last > ma20:
        tags.append("reclaim_ma20")
    if r is not None and r < 30:
        tags.append("oversold")
    if r_prev is not None and r_prev < 30 and last > c[-2]:
        tags.append("oversold_bounce")
    return tags, {"rsi": r, "rsi_prev": r_prev, "high20": hi20, "ma20": ma20,
                  "run_pct": run * 100, "range5_pct": rng5 * 100}


def scan_daily(data, symbols, now_utc, min_price, min_volume, context=None):
    """Pure. data = {SYM: series}. Returns (hits, counts, last_date)."""
    hits, dates, last_by_symbol = [], {}, {}
    counts = {"requested": len(symbols), "fetched": 0, "illiquid": 0, "short": 0, "scanned": 0}
    for sym in symbols:
        s = data.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = daily_closes(s, now_utc)
        meta = s.get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None and bars:
            price = bars[-1][1]
        vol = meta.get("regularMarketVolume")
        if vol is None and s.get("v"):
            # Groww charts carry no market-volume metadata: use the latest daily
            # candle's volume, which is what Yahoo's figure reports.
            volumes = [v for v in s["v"] if v is not None]
            vol = volumes[-1] if volumes else None
        if price is None or price < min_price or (min_volume > 0 and (vol is None or vol < min_volume)):
            counts["illiquid"] += 1
            continue
        if len(bars) < MIN_DAILY_BARS:
            counts["short"] += 1
            continue
        counts["scanned"] += 1
        d_last = bars[-1][0]
        dates[d_last] = dates.get(d_last, 0) + 1
        last_by_symbol[sym] = d_last
        closes = [c for _, c in bars]
        tags, nums = find_setups(closes)
        if tags:
            components = {
                "trend_alignment": 100.0 if closes[-1] > nums["ma20"] else 0.0,
                "market_structure": 100.0 if any(
                    setup in tags for setup in ("breakout_20d", "bull_flag", "reclaim_ma20")) else None,
                "momentum": nums["rsi"],
            }
            extra, detail = context(sym) if context else ({}, {})
            components.update(extra)
            weights = market_config.current()["trade_scoring"]["daily_weights"]
            score = trade_scoring.score(components, weights)
            hits.append({
                "symbol": sym, "setups": tags, "price": round(closes[-1], 2),
                "close_date": d_last.isoformat(), "rsi": round(nums["rsi"], 1),
                "volume": int(vol) if vol is not None else None,
                "score_strategy": "intraday_daily", "score": score["score"],
                "score_breakdown": score["score_breakdown"],
                "weights_used": score["weights_used"],
                "score_interpretation": score["interpretation"],
            })
            if detail:
                hits[-1]["context"] = detail
    hits.sort(key=lambda h: (-(h["price"] * (h["volume"] or 0)), h["symbol"]))  # most dollars traded first
    last_date = max(dates, key=lambda d: (dates[d], d)) if dates else None
    counts["hits"] = len(hits)
    # A symbol whose newest close is older than the scan's (a null close from the provider) is
    # flagged, never filled: it was scored on that older close.
    counts["behind"] = {sym: d.isoformat() for sym, d in sorted(last_by_symbol.items())
                        if last_date and d < last_date}
    for h in hits:
        if h["symbol"] in counts["behind"]:
            h["behind"] = "close is from %s, behind the scan's %s close" % (h["close_date"], last_date.isoformat())
    return hits, counts, last_date


# ---------------------------------------------------------------- opening-range breakout

def slot(day, k):
    session_today = session(day)
    opening = session_today[0] if session_today else market_config.parse_time(market_config.current()["open_time"])
    return datetime.datetime.combine(day, opening) + datetime.timedelta(minutes=BAR_MIN * k)


def session_bars(series, day, cutoff):
    """5-minute bars of `day` that are complete at `cutoff` (naive New York time),
    on the grid, with a close. Sorted, one per slot."""
    s = session(day)
    cfg = market_config.current()
    open_t = s[0] if s else market_config.parse_time(cfg["open_time"])
    close_t = s[1] if s else market_config.parse_time(cfg["close_time"])
    out = {}
    hs, ls = series.get("h"), series.get("l")
    for i, ts in enumerate(series["t"]):
        c = series["c"][i]
        if c is None:
            continue
        et = ts_to_eastern(ts)
        if et.date() != day or et.second or et.minute % BAR_MIN:
            continue  # another day, or the live tick off the grid
        if et.time() < open_t or et.time() >= close_t:
            continue  # pre-market, after hours, the 4:00 PM closing print
        if et + datetime.timedelta(minutes=BAR_MIN) > cutoff:
            continue  # still in progress at the cutoff
        v = series.get("v")
        out[et] = {"start": et, "c": float(c),
                   "h": None if not hs or hs[i] is None else float(hs[i]),
                   "l": None if not ls or ls[i] is None else float(ls[i]),
                   "v": (v[i] or 0) if v else 0}
    return [out[k] for k in sorted(out)]


def usable(bars, day, cutoff, n_range):
    """Every slot from 9:30 to the cutoff is there, and at least the range."""
    want = int((cutoff - slot(day, 0)).total_seconds() // (BAR_MIN * 60))
    s = session(day)
    if s:
        want = min(want, int((datetime.datetime.combine(day, s[1]) - slot(day, 0)).total_seconds()
                             // (BAR_MIN * 60)))
    if want < n_range or len(bars) != want:
        return False
    return all(b["start"] == slot(day, k) for k, b in enumerate(bars))


def orb_candidate(bars, n_range):
    """Stage 1, closes only: some completed bar after the range closed at or above
    the highest close of the range. Necessary for a breakout (range high >= any range close)."""
    top = max(b["c"] for b in bars[:n_range])
    return any(b["c"] >= top for b in bars[n_range:])


def orb_hit(bars, n_range):
    """Stage 2, real highs and lows: the first completed bar to CLOSE above the range high."""
    rng = bars[:n_range]
    if any(b["h"] is None or b["l"] is None for b in rng):
        return None
    oh = max(b["h"] for b in rng)
    ol = min(b["l"] for b in rng)
    for k in range(n_range, len(bars)):
        b = bars[k]
        if b["c"] > oh:
            closes_at = b["start"] + datetime.timedelta(minutes=BAR_MIN)
            return {"price": round(b["c"], 2), "at": clock_label(closes_at),
                    "bar_start": b["start"].strftime("%H:%M"), "bar_index": k,
                    "or_high": round(oh, 2), "or_low": round(ol, 2),
                    "pct_over": round((b["c"] / oh - 1) * 100, 2), "_t": closes_at}
    return None


def orb_window(now_utc, at, or_minutes, until, explicit_day=None):
    """-> (day, cutoff in market-local time) or raise ScanError."""
    now = to_eastern(now_utc)
    day = explicit_day or now.date()
    label = market_config.current()["timezone_label"]
    if or_minutes < BAR_MIN or or_minutes % BAR_MIN or or_minutes > 120:
        raise ScanError("--or-minutes wants a multiple of 5 from 5 to 120 (15 is the classic)")
    ok, why = trading_day(day)
    if not ok:
        raise ScanError("No session on %s (%s): the market is closed. Run orb on a trading day "
                        "after the opening range, or replay a past day with --offline." % (day_label(day), why))
    s = session(day)
    range_end = slot(day, or_minutes // BAR_MIN)
    first_close = range_end + datetime.timedelta(minutes=BAR_MIN)
    close_dt = datetime.datetime.combine(day, s[1])
    if at is not None:
        cutoff = datetime.datetime.combine(day, at)
        if explicit_day is None and cutoff > now + datetime.timedelta(seconds=59):
            raise ScanError("--at %s is later than now (%s %s)." % (at.strftime("%H:%M"), clock_label(now), label))
        if cutoff > close_dt:
            raise ScanError("--at %s is after the %s close on %s." % (at.strftime("%H:%M"), clock_label(close_dt),
                                                                       day_label(day)))
    else:
        cutoff = now.replace(second=0, microsecond=0)
        if cutoff >= close_dt:
            raise ScanError("The market closed at %s %s on %s. Replay the session with --at HH:MM."
                            % (clock_label(close_dt), label, day_label(day)))
    if cutoff < first_close:
        raise ScanError("It is %s %s: the %d-minute opening range runs %s to %s and the first bar after it "
                        "closes at %s. Run orb again after %s."
                        % (clock_label(cutoff), label, or_minutes, clock_label(s[0]), clock_label(range_end),
                           clock_label(first_close), clock_label(first_close)))
    if until is not None and cutoff.time() > until:
        raise ScanError("It is %s %s, after %s, your last time for new entries (no_entries_after): an "
                        "opening-range breakout found now is expired. Run orb tomorrow after %s, or replay "
                        "today with --at HH:MM." % (clock_label(cutoff), label, until.strftime("%H:%M"),
                                                      clock_label(first_close)))
    return day, cutoff


def scan_orb(stage1, symbols, day, cutoff, or_minutes, min_price=0.0, min_volume=0, confirm=None,
             max_confirm=None, context=None):
    """stage1 = {SYM: series} with closes (spark or v8). confirm(sym) -> series with highs/lows
    (None = use the stage-1 series). With confirm and max_confirm, only the max_confirm most
    traded candidates (price x volume so far) are confirmed; the rest are counted as unconfirmed.

    With confirm, stage 1 only selects: a chart whose stage-1 (spark) bars have a gap but which
    has bars today is rechecked on its v8 chart (spark skips some bars the v8 chart has), and is
    dropped as unusable only when the v8 chart has the gap too (named in unusable_on_v8). The
    rechecks are capped by max_confirm as well, most traded first; any not rechecked stay unusable.
    Returns (hits, counts, failed {sym: why})."""
    n_range = or_minutes // BAR_MIN
    counts = {"requested": len(symbols), "fetched": 0, "unusable": 0, "illiquid": 0, "scanned": 0,
              "candidates": 0, "confirmed": 0, "unconfirmed": 0, "unusable_symbols": [],
              "rechecked": 0, "unusable_on_v8": [], "not_rechecked": []}
    hits, failed, cands, gaps = [], {}, [], []

    def volume_of(series, bars):
        return sum(b["v"] for b in bars) if series.get("v") else \
            (series.get("meta") or {}).get("regularMarketVolume") or 0

    for sym in symbols:
        s = stage1.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = session_bars(s, day, cutoff)
        if not usable(bars, day, cutoff, n_range):
            if confirm is not None and bars:
                gaps.append((sym, bars[-1]["c"] * volume_of(s, bars)))
                continue
            counts["unusable"] += 1
            counts["unusable_symbols"].append(sym)
            continue
        vol = volume_of(s, bars)
        if bars[-1]["c"] < min_price or vol < min_volume:
            counts["illiquid"] += 1
            continue
        counts["scanned"] += 1
        if orb_candidate(bars, n_range):
            cands.append((sym, bars, bars[-1]["c"] * vol))
    counts["candidates"] = len(cands)
    if confirm is not None and max_confirm and len(cands) > max_confirm:
        cands.sort(key=lambda x: -x[2])
        counts["unconfirmed"] = len(cands) - max_confirm
        cands = cands[:max_confirm]
    if gaps and max_confirm and len(gaps) > max_confirm:
        gaps.sort(key=lambda x: -x[1])
        for sym, _ in gaps[max_confirm:]:
            counts["unusable"] += 1
            counts["unusable_symbols"].append(sym)
            counts["not_rechecked"].append(sym)
        gaps = gaps[:max_confirm]
    for sym, _ in gaps:
        counts["rechecked"] += 1
        try:
            s2 = confirm(sym)
        except ScanError as e:
            failed[sym] = str(e)
            continue
        full = session_bars(s2, day, cutoff)
        if not usable(full, day, cutoff, n_range):
            counts["unusable"] += 1
            counts["unusable_symbols"].append(sym)
            counts["unusable_on_v8"].append(sym)
            continue
        vol = volume_of(s2, full)
        if full[-1]["c"] < min_price or vol < min_volume:
            counts["illiquid"] += 1
            continue
        counts["scanned"] += 1
        if orb_candidate(full, n_range):
            cands.append((sym, full, None))
    for sym, bars, value in cands:
        full = bars
        if confirm is not None and value is not None:
            try:
                s2 = confirm(sym)
            except ScanError as e:
                failed[sym] = str(e)
                continue
            full = session_bars(s2, day, cutoff)
            if not usable(full, day, cutoff, n_range):
                failed[sym] = "the v8 chart has a missing bar"
                continue
        counts["confirmed"] += 1
        h = orb_hit(full, n_range)
        if h:
            profile = market_config.current()
            components = {
                "market_structure": 100.0,
                "momentum": min(100.0, h["pct_over"] /
                                profile["trade_scoring"]["orb_breakout_scale_pct"] * 100.0),
                "data_quality": 100.0,
            }
            extra, detail = context(sym) if context else ({}, {})
            components.update(extra)
            score = trade_scoring.score(components, profile["trade_scoring"]["orb_weights"])
            h.update({
                "score_strategy": "intraday_orb", "score": score["score"],
                "score_breakdown": score["score_breakdown"],
                "weights_used": score["weights_used"],
                "score_interpretation": score["interpretation"],
            })
            if detail:
                h["context"] = detail
            hits.append(dict({"symbol": sym, "setups": ["orb"]}, **h))
    hits.sort(key=lambda x: (x["_t"], x["symbol"]))
    for h in hits:
        del h["_t"]
    counts["hits"] = len(hits)
    return hits, counts, failed


# ---------------------------------------------------------------- India cost filter (orb)

def _cost_model():
    """India's configured cost model, or None when costs are not modelled (US, or name "none").
    Same rule as trader-risk/check.py."""
    profile = market_config.current()
    model = profile.get("cost_model") if profile["market"] == "IN" else None
    return model if model and model.get("name") != "none" else None


def _configured_amount(cfg, key, market):
    """trader-budget/size.py's rule: an India config may give the _inr twin of a _usd key."""
    if market == "IN" and key.endswith("_usd"):
        inr_key = key[:-4] + "_inr"
        if inr_key in cfg:
            return cfg[inr_key]
    return cfg.get(key)


def max_cost_share(cfg, cli_value=None):
    """--max-cost-share, else the config's max_cost_share, else 0.10. 0 turns the filter off."""
    raw = cli_value if cli_value is not None else cfg.get("max_cost_share", MAX_COST_SHARE)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ScanError("max_cost_share wants a number from 0 to 1 (0.10 = 10%%; 0 turns it off), got %r" % (raw,))
    if isinstance(raw, bool) or not math.isfinite(value) or value < 0 or value > 1:
        raise ScanError("max_cost_share wants a number from 0 to 1 (0.10 = 10%%; 0 turns it off), got %r" % (raw,))
    return value


def or_mid_stop(or_high, or_low):
    """trader-exit's default stop: the opening-range midpoint, rounded DOWN to the paisa / cent."""
    cent = decimal.Decimal("0.01")
    oh = decimal.Decimal(str(or_high)).quantize(cent, rounding=decimal.ROUND_HALF_UP)
    ol = decimal.Decimal(str(or_low)).quantize(cent, rounding=decimal.ROUND_HALF_UP)
    return float(((oh + ol) / 2).quantize(cent, rounding=decimal.ROUND_FLOOR))


def _qty_for_net_loss(max_loss, entry, stop, model):
    """trader-budget/size.py shares_for_net_loss: the most whole shares whose loss at the stop plus
    estimated round-trip costs fits max_loss. At least 1."""
    risk_p = int(round((entry - stop) * 100))
    high = int(round(max_loss * 100)) // risk_p if risk_p > 0 else 0
    low = 0
    while low < high:
        mid = (low + high + 1) // 2
        charges = market_costs.round_trip(entry, stop, mid, model)["total"]
        if round(mid * risk_p / 100.0 + charges, 2) <= max_loss + 1e-9:
            low = mid
        else:
            high = mid - 1
    return max(1, low)


def position_cap(cfg):
    """The smallest rupee cap trader-budget applies to one position: budget x max_position_pct,
    max_order and the budget itself. None when none is configured."""
    caps = []
    try:
        budget = float(cfg.get("budget") or 0)
    except (TypeError, ValueError):
        budget = 0
    pct = cfg.get("max_position_pct")
    if budget > 0:
        caps.append(budget)
        if isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct > 0:
            caps.append(budget * pct / 100.0)
    try:
        order = float(_configured_amount(cfg, "max_order_usd", cfg.get("market", "US")) or 0)
    except (TypeError, ValueError):
        order = 0
    if order > 0:
        caps.append(order)
    return min(caps) if caps else None


def cost_check(hit, model, max_loss, cap=None):
    """-> (cost_check dict, None) or (None, why it was skipped). Entry = the hit's close, stop = or-mid.

    Shares are sized like trader-budget: inside the max loss including costs AND inside the
    position cap (cap, in rupees), so the INR 20 brokerage cap is never applied to a position
    the account could not hold."""
    if not model:
        return None, "no cost model is configured"
    entry = float(hit["price"])
    stop = or_mid_stop(hit["or_high"], hit["or_low"])
    risk = round(entry - stop, 2)
    if risk <= 0:
        return None, "the risk at the opening-range-midpoint stop %s is not above 0" % _p(stop)
    qty = _qty_for_net_loss(max_loss, entry, stop, model) if max_loss else 1
    capped = False
    if cap:
        by_cap = int(math.floor(cap / entry + 1e-9))
        if 1 <= by_cap < qty:
            qty, capped = by_cap, True
    try:
        est = market_costs.round_trip(entry, stop, qty, model, "buy")["total"]
    except market_costs.CostModelError as e:
        return None, "the cost model refused it: %s" % e
    return {"stop": stop, "risk_per_share": risk, "qty": qty, "est_costs": est,
            "cost_share": round(est / (risk * qty), 4), "bound_by_position_cap": capped}, None


def apply_cost_filter(hits, limit, cfg):
    """India only. Adds cost_check to each hit it can check; moves hits whose cost_share >= limit
    (limit > 0) out of the list. -> (kept, left_out, skipped [(sym, why)], info dict)."""
    model = _cost_model()
    raw_loss = _configured_amount(cfg, "max_loss_per_trade_usd", cfg["market"])
    try:
        max_loss = float(raw_loss) if raw_loss is not None else None
    except (TypeError, ValueError):
        max_loss = None
    if max_loss is not None and (not math.isfinite(max_loss) or max_loss <= 0):
        max_loss = None
    cap = position_cap(cfg)
    info = {"max_cost_share": limit, "stop_rule": "or-mid", "enabled": bool(limit > 0 and model),
            "cost_model": model.get("name") if model else None, "max_loss_per_trade": max_loss,
            "position_cap": round(cap, 2) if cap else None}
    kept, left_out, skipped = [], [], []
    if not model:
        info["skipped"] = "no cost model is configured (cost_model name is none): nothing was checked"
        return list(hits), left_out, skipped, info
    for h in hits:
        check, why = cost_check(h, model, max_loss, cap)
        if check is None:
            skipped.append((h["symbol"], why))
            h["cost_check_skipped"] = why
            kept.append(h)
            continue
        h["cost_check"] = check
        entry = float(h["price"])
        check["stop_pct"] = round((entry - check["stop"]) / entry * 100.0, 2)
        if limit > 0:
            check["min_stop_pct"] = market_costs.cost_floor_pct(entry, check["qty"], model, limit)
        if limit > 0 and check["cost_share"] >= limit - 1e-12:
            dominated = market_costs.cost_dominated(float(h["price"]), check["stop"], check["qty"], model, limit)
            if dominated:
                check.update(cost_dominated=True, stop_pct=dominated["stop_pct"],
                             floor_stop_pct=dominated["floor_stop_pct"])
            left_out.append(h)
        else:
            kept.append(h)
    return kept, left_out, skipped, info


def _pct(share):
    return "%.1f%%" % (share * 100.0)


# ---------------------------------------------------------------- fetching

def progress(a, msg):
    if not getattr(a, "json", False) and not getattr(a, "quiet", False):
        print(msg, file=sys.stderr)


def fetch_spark(symbols, rng, interval, pause, a=None):
    """Batches of 20. -> ({SYM: series}, {SYM: error})."""
    data, failed = {}, {}
    batches = [symbols[i:i + SPARK_MAX] for i in range(0, len(symbols), SPARK_MAX)]
    for k, batch in enumerate(batches):
        if k and pause:
            SLEEP(pause)
        wanted = {to_yahoo(s): s for s in batch}
        try:
            got = parse_spark(yahoo_get(spark_path(batch, rng, interval)), wanted)
        except (ScanError, ValueError) as e:
            for s in batch:
                failed[s] = str(e)
            continue
        for s in batch:
            if s in got:
                data[s] = got[s]
            else:
                failed[s] = "no data from Yahoo"
        if a is not None and len(batches) > 25 and (k + 1) % 50 == 0:
            progress(a, "  spark %d of %d requests" % (k + 1, len(batches)))
    return data, failed


def recheck_last_close(data, symbols, now_utc, pause, full_bars=False):
    """Yahoo's multi-day daily series can carry the last session's bar with no close for hours
    after the close, while its 1-day chart already has that bar complete (seen on NSE on
    17 Dec 2026). For each symbol missing the close of the last completed session, ask the
    1-day spark (20 symbols a request) and use its bar only when it is dated that session and
    has a close. Nothing is derived or filled: the bar is Yahoo's own. Spark carries closes
    only; with full_bars (swing needs OHLCV) each symbol's 1-day v8 chart is asked instead,
    one request each. Changes `data` in place.
    -> {"date", "rechecked", "recovered", "still_missing"} or None."""
    expected = market_config.last_completed_session(now_utc)
    if expected is None:
        return None
    need = []
    for sym in symbols:
        s = data.get(sym)
        if not s or not s.get("t"):
            continue
        if any(c is not None and ts_to_eastern(t).date() == expected for t, c in zip(s["t"], s["c"])):
            continue
        if ts_to_eastern(s["t"][-1]).date() < expected - datetime.timedelta(days=10):
            continue   # a long-dead series: a one-day recheck would not make it current
        need.append(sym)
    if not need:
        return None
    if full_bars:
        got = {}
        for k, sym in enumerate(need):
            if k and pause:
                SLEEP(pause)
            try:
                got[sym] = parse_chart(yahoo_get(chart_path(sym, "1d", "1d")), sym)
            except (ScanError, ValueError):
                continue
    else:
        got, _ = fetch_spark(need, "1d", "1d", pause)
    recovered = []
    for sym in need:
        g = got.get(sym) or {}
        for i, (t, c) in enumerate(zip(g.get("t") or [], g.get("c") or [])):
            if c is None or ts_to_eastern(t).date() != expected:
                continue
            s = data[sym]
            at = next((j for j, tt in enumerate(s["t"]) if ts_to_eastern(tt).date() == expected), None)
            for key in ("o", "h", "l", "v"):
                col = s.get(key)
                if not isinstance(col, list):
                    continue
                value = (g.get(key) or [None] * len(g["t"]))[i]
                if at is None:
                    s[key] = list(col) + [value]
                else:
                    col[at] = value
            if at is None:
                s["t"], s["c"] = list(s["t"]) + [t], list(s["c"]) + [c]
            else:
                s["c"][at] = c
            recovered.append(sym)
            break
    return {"date": expected.isoformat(), "rechecked": len(need), "recovered": recovered,
            "still_missing": [sym for sym in need if sym not in recovered]}


def recheck_line(info):
    """One plain line on a last-close recheck, or None."""
    if not info:
        return None
    line = ("%s closes: %d of %d came from Yahoo's 1-day chart (its longer daily series had no %s "
            "close yet)." % (info["date"], len(info["recovered"]), info["rechecked"], info["date"]))
    if info["still_missing"]:
        line += " Not in either, still missing: %s%s." % (", ".join(info["still_missing"][:10]),
                                           " and %d more" % (len(info["still_missing"]) - 10)
                                           if len(info["still_missing"]) > 10 else "")
    return line


def load_context(a, symbols, now_utc):
    """Optional --sectors / --news inputs -> (per-symbol context function, output summary)."""
    if not (getattr(a, "sectors", None) or getattr(a, "news", None)):
        return None, None
    profile = market_config.current()
    settings = profile["trade_scoring"]["context"]
    summary, sectors, news, industries = {}, None, None, {}
    try:
        if a.sectors:
            sectors = market_context.load_sectors(a.sectors, to_eastern(now_utc).date(), settings)
            path = market_config.bundled_path(a.universe or profile.get("universe_file"))
            industries = market_context.industry_map(path, profile, symbols)
            summary["sectors"] = {key: sectors[key] for key in ("file", "observation_end", "age_days", "stale")}
            summary["sectors"]["industry_source"] = os.path.basename(path) if industries else "unavailable"
        if a.news:
            news = market_context.load_news(a.news, now_utc, settings, profile)
            summary["news"] = {key: news[key] for key in ("file", "checked", "age_hours", "usable", "reason")}
    except market_context.ContextError as e:
        raise ScanError(str(e))

    def context(sym):
        components, detail = {}, {}
        value, info = market_context.industry_component(sym, industries, sectors, settings)
        if info is not None:
            components["industry_breadth"], detail["industry_breadth"] = value, info
        value, info = market_context.event_component(sym, news, now_utc, settings)
        if info is not None:
            components["event_risk"], detail["event_risk"] = value, info
        return components, detail
    return context, summary


def context_note(hit):
    """One short line on a hit's context inputs, or None."""
    detail = hit.get("context") or {}
    parts = []
    breadth = detail.get("industry_breadth")
    if breadth:
        parts.append("%s %.0f%% above EMA" % (breadth["industry"], breadth["above_ema_pct"])
                     if breadth["status"] == "ok" else "industry breadth n/a (%s)" % breadth["reason"])
    event = detail.get("event_risk")
    if event:
        if event["status"] != "ok":
            parts.append("news n/a (%s)" % event["reason"])
        elif event["scored_labels"]:
            parts.append("news risk: " + ", ".join("%s (score %g)" % item for item in event["scored_labels"].items()))
        elif event["items"]:
            parts.append("news: %d item%s, no risk events" % (event["items"], "" if event["items"] == 1 else "s"))
        else:
            parts.append("news: none in the window")
    return "; ".join(parts) or None


def _local_stamp(value):
    """ISO time from a context file -> '2026-12-16 23:09 IST'; unparseable text is shown as given."""
    try:
        moment = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if moment.tzinfo is None:
        return str(value)
    local = to_eastern(moment.astimezone(datetime.timezone.utc).replace(tzinfo=None))
    return "%s %s" % (local.strftime("%Y-%m-%d %H:%M"), market_config.current()["timezone_label"])


def context_summary_line(summary):
    parts = []
    if summary.get("sectors"):
        sec = summary["sectors"]
        parts.append("industry breadth from %s through %s%s" % (
            sec["file"], sec["observation_end"], " (STALE: left out)" if sec["stale"] else ""))
    if summary.get("news"):
        new = summary["news"]
        parts.append("news from %s checked %s%s" % (
            new["file"], _local_stamp(new["checked"]), "" if new["usable"] else " (left out: %s)" % new["reason"]))
    return "Context: " + "; ".join(parts) + "."


def using_broker(a):
    """True when a broker data provider (Groww or Angel One) supplies this scan, not Yahoo."""
    return market_data.selected_provider() != "yahoo" and not a.offline


def source_name(a, yahoo_label):
    return market_data.PROVIDER_LABELS.get(market_data.selected_provider(), yahoo_label) \
        if using_broker(a) else yahoo_label


def provider_label():
    """The selected provider's display name (Groww Trade API, Angel One SmartAPI, ...)."""
    name = market_data.selected_provider()
    return market_data.PROVIDER_LABELS.get(name, name)


def failure_reasons(failures, limit=3):
    """{sym: why} -> lines "SYM, SYM: why" for the first `limit` distinct reasons."""
    groups = {}
    for sym, why in failures.items():
        why = str(why)
        if why.startswith("not requested: "):
            why = why[len("not requested: "):]
        groups.setdefault(why, []).append(sym)
    lines = []
    for why, syms in list(groups.items())[:limit]:
        lines.append("%s%s: %s" % (", ".join(syms[:5]), " and %d more" % (len(syms) - 5) if len(syms) > 5 else "",
                                   why))
    if len(groups) > limit:
        lines.append("... and %d other reason%s (all are in --json under failures)"
                     % (len(groups) - limit, "" if len(groups) - limit == 1 else "s"))
    return lines


def print_failures(failures):
    if failures:
        print("Failed:")
        for line in failure_reasons(failures):
            print("  " + line)


def could_not_run(a, n, failures):
    """Every symbol failed: say so plainly, keep the existing watchlist, exit 1."""
    print("Could not run: none of the %s chart%s came back, so nothing was scanned and %s was not changed."
          % ("{:,}".format(n), "" if n == 1 else "s", a.out))
    print_failures(failures)
    return 1


def fetch_broker(symbols, interval, days, a=None):
    """One broker chart per symbol (neither broker documents a batch endpoint). A refused
    token or account (HTTP 401/403) or missing credentials stop the run instead of repeating
    it per symbol. The scan has no per-symbol Yahoo fallback: a failed symbol is listed as
    failed, so one scan never mixes providers."""
    name = market_data.selected_provider()
    data, failed = {}, {}
    for k, s in enumerate(symbols):
        if k and name == "groww":
            SLEEP(market_data.GROWW_PAUSE)   # Angel One paces itself with its rate limiter
        try:
            data[s] = parse_chart(market_data.broker_provider(interval, days).fetch(s).text, s)
            market_data.FETCH_LOG.append((s, name, None, None))
        except (market_data.ProviderError, ScanError) as e:
            failed[s] = str(e)
            if ("HTTP 401" in str(e) or "HTTP 403" in str(e) or "not configured" in str(e)):
                for rest in symbols[k + 1:]:
                    failed[rest] = "not requested: " + str(e)
                break
        if a is not None and (k + 1) % 50 == 0:
            progress(a, "  %s: %d of %d charts" % (market_data.PROVIDER_LABELS.get(name, name), k + 1,
                                                  len(symbols)))
    return data, failed


def read_symbols(a, offline_syms=None):
    if a.symbols:
        syms = [s for s in re.split(r"[,\s]+", a.symbols.upper()) if s]
    elif a.watchlist:
        syms = symbols_from_file(a.watchlist)
    elif offline_syms is not None and not a.universe:
        syms = sorted(offline_syms)  # offline: every chart in the file, unless a list was given
    else:
        path = market_config.bundled_path(a.universe or market_config.current().get("universe_file")
                                          or DEFAULT_UNIVERSE)
        if not os.path.exists(path):
            raise ScanError("no universe file at %s; run `scan.py universe`, set universe_file in "
                            "trader/config.json or pass --symbols" % path)
        syms = symbols_from_file(path)
    if market_config.current()["market"] == "IN":
        try:
            syms = [market_config.base_symbol(s) for s in syms]   # TCS.NS -> TCS, as the other skills want
        except market_config.MarketConfigError as e:
            raise ScanError(str(e))
    out = []
    for s in syms:
        if s not in out:
            out.append(s)
    if a.limit:
        out = out[:a.limit]
    if not out:
        raise ScanError("no symbols to scan")
    return out


def symbols_from_file(path):
    if not os.path.exists(path):
        raise ScanError("no file at %s" % path)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if text.lstrip().startswith(("{", "[")):
        try:
            doc = json.loads(text)
        except ValueError as e:
            raise ScanError("%s is not valid JSON: %s" % (path, e))
        items = doc.get("hits", []) if isinstance(doc, dict) else doc
        return [str(x.get("symbol") if isinstance(x, dict) else x).upper() for x in items if x]
    if path.lower().endswith(".csv"):
        try:
            reader = csv.DictReader(io.StringIO(text))
            fields = {str(name).strip().lower(): name for name in (reader.fieldnames or [])}
            symbol_field = fields.get("symbol") or fields.get("ticker")
            if not symbol_field:
                raise ScanError("%s must have a Symbol or Ticker CSV column" % path)
            out = []
            for line_number, row in enumerate(reader, 2):
                symbol = (row.get(symbol_field) or "").strip().upper()
                if symbol:
                    out.append(symbol)
                elif any(value for value in row.values() if value):
                    raise ScanError("%s has a row without a symbol at line %d" % (path, line_number))
        except csv.Error as e:
            raise ScanError("%s is not a valid CSV: %s" % (path, e))
        if not out:
            raise ScanError("%s contains no ticker rows" % path)
        return out
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            out.append(ln.split("|")[0].strip().upper())
    return out


def read_config(path):
    try:
        return market_config.load_config(path)
    except market_config.MarketConfigError as e:
        raise ScanError(str(e))


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def money(x):
    return market_config.format_money(x)


# ---------------------------------------------------------------- commands

def cmd_universe(a):
    t0 = time.time()
    cfg = market_config.current()
    if cfg["market"] == "IN" or a.input:
        source = market_config.bundled_path(a.input or cfg.get("universe_file"))
        if not source:
            raise ScanError("no CSV universe_file is configured for %s" % cfg["market"])
        symbols = symbols_from_file(source)
        out_path = a.out or (None if cfg["market"] == "IN" else DEFAULT_UNIVERSE)
        if out_path and not a.no_write:
            directory = os.path.dirname(out_path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as fh:
                for symbol in symbols:
                    fh.write(symbol + "\n")
        if a.json:
            print(json.dumps({"count": len(symbols), "source": source,
                              "out": out_path if out_path and not a.no_write else None,
                              "seconds": round(time.time() - t0, 1)}, indent=2))
        else:
            print("Loaded %s symbols from %s." % ("{:,}".format(len(symbols)), source))
            if out_path and not a.no_write:
                print("Wrote %s (one ticker per line)." % out_path)
        return 0

    texts = {}
    for k, fname in enumerate(NASDAQ_FILES):
        if a.offline:
            p = os.path.join(a.offline, fname)
            if not os.path.exists(p):
                raise ScanError("no %s in %s" % (fname, a.offline))
            with open(p, encoding="utf-8", errors="replace") as fh:
                texts[fname] = fh.read()
        else:
            if k and a.pause:
                SLEEP(a.pause)
            try:
                texts[fname] = http_get(NASDAQ_URL + fname, timeout=60)
            except urllib.error.HTTPError as e:
                raise ScanError("nasdaqtrader.com answered HTTP %d for %s" % (e.code, fname))
            except (urllib.error.URLError, OSError) as e:
                raise ScanError("could not reach nasdaqtrader.com: %s" % getattr(e, "reason", e))
    kept, counts, created = build_universe(texts)
    if not a.no_write:
        out_path = a.out or DEFAULT_UNIVERSE
        d = os.path.dirname(out_path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            for sym, name in kept:
                fh.write("%s|%s\n" % (sym, name))
    dropped = {k: v for k, v in counts.items() if k not in ("keep", "rows")}
    if a.json:
        print(json.dumps({"count": len(kept), "rows": counts.get("rows", 0), "files_created": created,
                          "dropped": dropped, "out": None if a.no_write else (a.out or DEFAULT_UNIVERSE),
                          "seconds": round(time.time() - t0, 1)}, indent=2))
    else:
        print("Nasdaq Trader symbol directories%s: %s rows." % (
            (", files of %s %s" % (created, market_config.current()["timezone_label"]))
            if created else "", "{:,}".format(counts.get("rows", 0))))
        print("Kept %s US-listed common stocks, ordinary shares and ADRs." % "{:,}".format(len(kept)))
        print("Dropped: " + ", ".join("%s %s" % ("{:,}".format(v), k)
                                      for k, v in sorted(dropped.items(), key=lambda kv: -kv[1])) + ".")
        if not a.no_write:
            print("Wrote %s (one SYMBOL|Name a line)." % (a.out or DEFAULT_UNIVERSE))
    return 0 if kept else 1


def cmd_daily(a):
    t0 = time.time()
    now = parse_now(a.now)
    refuse_future_now(a, now)
    offline_syms = None
    if a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
    symbols = read_symbols(a, offline_syms)
    context, context_summary = load_context(a, symbols, now)   # a bad --news/--sectors file stops here
    if using_broker(a):
        progress(a, "Fetching daily candles for %s symbols from %s (one request each)..."
                 % ("{:,}".format(len(symbols)), provider_label()))
        data, failed = fetch_broker(symbols, "1d", market_data.period_days("3mo"), a)
    elif not a.offline:
        progress(a, "Fetching daily closes for %s symbols (%s)..."
                 % ("{:,}".format(len(symbols)), _requests((len(symbols) + SPARK_MAX - 1) // SPARK_MAX)))
        data, failed = fetch_spark(symbols, "3mo", "1d", a.pause, a)
    recheck = None
    if not a.offline and not using_broker(a):
        recheck = recheck_last_close(data, symbols, now, a.pause)
    hits, counts, last_date = scan_daily(data, symbols, now, a.min_price, a.min_volume, context)
    nfailed = len(symbols) - counts["fetched"]
    failures = {sym: (failed or {}).get(sym) or "no data" for sym in symbols if not data.get(sym)}
    local = to_eastern(now)
    sess = session(local.date())
    partial_volume = None
    if sess and sess[0] <= local.time() < sess[1]:
        partial_volume = ("DURING THE SESSION: volume is the day so far (at %s %s), so the volume floor "
                          "used a partial day; today's daily bar is left out until the close."
                          % (clock_label(local.time()), market_config.current()["timezone_label"]))
    as_of = ("%s close" % last_date.isoformat()) if last_date else None
    doc = {"created_by": "trader-scanner", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "daily",
           "as_of": as_of, "universe": len(symbols), "scanned": counts["scanned"], "failed": nfailed,
           "source": market_data.selected_provider() if using_broker(a) else "yahoo",
           "filters": {"min_price": a.min_price, "min_volume": a.min_volume},
           "note": NOTE, "hits": hits}
    stale = market_config.stale_close_note(last_date, now)
    if stale:
        doc["stale"] = stale
    if recheck:
        doc["last_close_recheck"] = recheck
    if counts["behind"]:
        doc["behind"] = counts["behind"]
    if partial_volume:
        doc["partial_volume"] = partial_volume
    if failures:
        doc["failures"] = failures
    if context_summary:
        doc["context"] = context_summary
    if a.offline:
        doc["offline"] = os.path.basename(a.offline.rstrip("/"))
    if not counts["fetched"]:
        doc["could_not_run"] = True
        if a.json:
            print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
            return 1
        return could_not_run(a, len(symbols), failures)
    if not a.no_write:
        write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
        return 0 if hits else 1
    cfg = market_config.current()
    print("Daily scan, %s %s, closes through %s (%s, daily closes only)." % (
        local.strftime("%a %Y-%m-%d %H:%M"), cfg["timezone_label"],
        last_date.isoformat() if last_date else "nothing",
        source_name(a, "Yahoo spark")))
    if stale:
        print(stale)
    if recheck_line(recheck):
        print(recheck_line(recheck))
    if partial_volume:
        print(partial_volume)
    print("Fetched %s of %s charts%s. %s passed the liquidity filter (%s+ and %s+ shares)%s; "
          "%s scanned." % ("{:,}".format(counts["fetched"]), "{:,}".format(len(symbols)),
                           (" (%s failed or had no data)" % "{:,}".format(nfailed)) if nfailed else "",
                           "{:,}".format(counts["fetched"] - counts["illiquid"]), money(a.min_price),
                           "{:,}".format(a.min_volume),
                           (", %d had under %d days" % (counts["short"], MIN_DAILY_BARS)) if counts["short"] else "",
                           "{:,}".format(counts["scanned"])))
    print_failures(failures)
    if counts["behind"]:
        print("BEHIND (scored on an older close, not filled): %s."
              % "; ".join("%s close is from %s" % (sym, d) for sym, d in list(counts["behind"].items())[:10])
              + (" and %d more" % (len(counts["behind"]) - 10) if len(counts["behind"]) > 10 else ""))
    note = market_config.calendar_note(local.date(), cfg)
    if note:
        print("Calendar note: " + note)
    expiry = market_config.calendar_expiry_note(local.date(), cfg)
    if expiry:
        print(expiry)
    if hits:
        per = [(k, sum(1 for h in hits if k in h["setups"])) for k, _ in SETUPS]
        print("%d chart%s matched a setup: %s." % (len(hits), "" if len(hits) == 1 else "s",
                                                  ", ".join("%d %s" % (n, LABEL[k]) for k, n in per if n)))
        print("Most traded first (price x volume):")
    else:
        print("No setups.")
    if context_summary:
        print(context_summary_line(context_summary))
    sw, pw = _widths(hits[:a.show])
    for h in hits[:a.show]:
        print("  %-*s %*s  RSI %5.1f  score %5.1f  %s" % (
            sw, h["symbol"], pw, money(h["price"]), h["rsi"], h["score"],
            ", ".join(LABEL[t] for t in h["setups"])) + ("  (BEHIND: %s)" % h["behind"] if "behind" in h else ""))
        if context_note(h):
            print("         " + context_note(h))
    if len(hits) > a.show:
        print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    if not a.no_write:
        print("Wrote %s (mode daily, %d hit%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s"))
    print(NOTE + (" Next: pick one chart, then /trader-news TICKER." if hits else ""))
    return 0 if hits else 1


def _n(x):
    x = float(x)
    return str(int(x)) if x == int(x) else "%.2f" % x


def cmd_orb(a):
    t0 = time.time()
    now = parse_now(a.now)
    refuse_future_now(a, now)
    at = parse_hhmm(a.at) if a.at else None
    cfg = read_config(a.config)
    until = parse_hhmm(a.until or cfg.get("no_entries_after") or "15:30", "--until")
    data = failed = None
    explicit_day = None
    offline_syms = None
    if a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
        if not a.now:
            days = [ts_to_eastern(s["t"][-1]).date() for s in data.values() if s["t"]]
            if days:
                explicit_day = max(days)
                if at is None:
                    raise ScanError("offline replay: give --at HH:MM or --now \"YYYY-MM-DD HH:MM\"")
    day, cutoff = orb_window(now, at, a.or_minutes, until, explicit_day)
    symbols = read_symbols(a, offline_syms)
    if market_config.current()["market"] == "IN":
        max_cost_share(market_config.current(), a.max_cost_share)    # a bad value stops before any request
    context, context_summary = load_context(a, symbols, eastern_to_utc(cutoff))
    confirm = None
    if using_broker(a):
        today = to_eastern(parse_now(None)).date()
        progress(a, "5-minute candles for %s symbols from %s (one request each)..."
                 % ("{:,}".format(len(symbols)), provider_label()))
        # Groww candles already carry real highs and lows, so stage 2 needs no second fetch.
        data, failed = fetch_broker(symbols, "%dm" % BAR_MIN, market_data.groww_days_back(day, today), a)
    elif not a.offline:
        today = to_eastern(parse_now(None)).date()
        if (today - day).days > 6:
            raise ScanError("Yahoo's free 5-minute history is short: replay %s with --offline" % day.isoformat())
        rng = "1d" if day == today else "5d"
        progress(a, "Stage 1: 5-minute closes for %s symbols (%s)..."
                 % ("{:,}".format(len(symbols)), _requests((len(symbols) + SPARK_MAX - 1) // SPARK_MAX)))
        data, failed = fetch_spark(symbols, rng, "%dm" % BAR_MIN, a.pause, a)
        done = []

        def confirm(sym):
            if a.pause:
                SLEEP(a.pause)
            done.append(sym)
            if len(done) % 50 == 0:
                progress(a, "  stage 2: %d v8 charts so far" % len(done))
            return parse_chart(yahoo_get(chart_path(sym, rng, "%dm" % BAR_MIN)), sym)
    hits, counts, failed2 = scan_orb(data, symbols, day, cutoff, a.or_minutes, a.min_price, a.min_volume, confirm,
                                     a.max_confirm, context)
    failed = dict(failed or {})
    failed.update(failed2)
    nfailed = len([s for s in symbols if s in failed])
    failures = {s: failed[s] for s in symbols if s in failed}
    cfg = market_config.current()
    india = cfg["market"] == "IN"
    left_out, cost_skipped, cost_info = [], [], None
    if india:
        limit = max_cost_share(cfg, a.max_cost_share)
        if limit > 0:
            hits, left_out, cost_skipped, cost_info = apply_cost_filter(hits, limit, cfg)
        else:
            cost_info = {"max_cost_share": 0.0, "stop_rule": "or-mid", "enabled": False}
        counts["hits"] = len(hits)
        counts["left_out_for_costs"] = len(left_out)
    breakouts = len(hits) + len(left_out)
    as_of = "%s %s %s" % (day.isoformat(), cutoff.strftime("%H:%M"), cfg["timezone_label"])
    doc = {"created_by": "trader-scanner", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": "orb",
           "as_of": as_of, "universe": len(symbols), "scanned": counts["scanned"], "failed": nfailed,
           "unconfirmed": counts["unconfirmed"], "source": market_data.selected_provider() if using_broker(a) else "yahoo",
           "or_minutes": a.or_minutes,
           "interval": "%dm" % BAR_MIN,
           "filters": {"min_price": a.min_price, "min_volume": a.min_volume}, "note": NOTE, "hits": hits}
    if india:
        doc["cost_filter"] = cost_info
        doc["left_out_for_costs"] = left_out
        if cost_skipped:
            doc["cost_check_skipped"] = [{"symbol": sym, "why": why} for sym, why in cost_skipped]
    if failures:
        doc["failures"] = failures
    if counts["unusable_on_v8"]:
        doc["unusable_on_v8"] = counts["unusable_on_v8"]
    if context_summary:
        doc["context"] = context_summary
    if a.offline:
        doc["offline"] = os.path.basename(a.offline.rstrip("/"))
    if not counts["fetched"]:
        doc["could_not_run"] = True
        if a.json:
            print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
            return 1
        return could_not_run(a, len(symbols), failures)
    if not a.no_write:
        write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts, seconds=round(time.time() - t0, 1)), indent=2))
        return 0 if hits else 1
    opening = session(day)[0]
    print("Opening-range breakout scan, %s %s %s: %d-minute range (%s to %s), 5-minute bars, %s."
          % (day_label(day), clock_label(cutoff), cfg["timezone_label"], a.or_minutes,
             clock_label(opening), clock_label(slot(day, a.or_minutes // BAR_MIN)),
             source_name(a, "Yahoo")))
    note = market_config.calendar_note(day, cfg)
    if note:
        print("Calendar note: " + note)
    expiry = market_config.calendar_expiry_note(day, cfg)
    if expiry:
        print(expiry)
    print("Fetched %s of %s charts%s; %s usable%s; %s candidates, %s confirmed with real highs and lows."
          % ("{:,}".format(counts["fetched"]), "{:,}".format(len(symbols)),
             (" (%s failed or had no data)" % "{:,}".format(nfailed)) if nfailed else "",
             "{:,}".format(counts["scanned"]),
             (" (%s under the price / volume floor)" % "{:,}".format(counts["illiquid"])) if counts["illiquid"] else "",
             "{:,}".format(counts["candidates"]), "{:,}".format(counts["confirmed"])))
    print_failures(failures)
    if counts["rechecked"]:
        print("Rechecked %s chart%s with a gap in the spark data on the v8 chart: %s still missing a bar%s."
              % ("{:,}".format(counts["rechecked"]), "" if counts["rechecked"] == 1 else "s",
                 "{:,}".format(len(counts["unusable_on_v8"])),
                 (" (%s)" % ", ".join(counts["unusable_on_v8"][:10])) if counts["unusable_on_v8"] else ""))
    if counts["not_rechecked"]:
        print("PARTIAL: %s chart%s with a gap in the spark data %s not rechecked (--max-confirm); left out."
              % ("{:,}".format(len(counts["not_rechecked"])), "" if len(counts["not_rechecked"]) == 1 else "s",
                 "was" if len(counts["not_rechecked"]) == 1 else "were"))
    skipped = counts.get("unusable_symbols") or []
    if skipped:
        print("Left out for missing 5-minute bars (gaps are never filled): %s%s."
              % (", ".join(skipped[:10]), " and %d more" % (len(skipped) - 10) if len(skipped) > 10 else ""))
    if counts["unconfirmed"]:
        print("PARTIAL: %s more candidates were not checked (only the %s most traded are; --max-confirm 0 "
              "checks all)." % ("{:,}".format(counts["unconfirmed"]), "{:,}".format(a.max_confirm)))
    of_what = (("the %s checked" % "{:,}".format(counts["confirmed"])) if counts["unconfirmed"]
               else "{:,}".format(counts["scanned"]))
    if hits and left_out:
        print("%d of %s charts closed above their opening-range high by %s; %d %s left out for costs (below), "
              "%d kept:" % (breakouts, of_what, clock_label(cutoff), len(left_out),
                            "is" if len(left_out) == 1 else "are", len(hits)))
    elif left_out:
        print("%d of %s charts closed above their opening-range high by %s, but %s left out for costs (below)."
              % (breakouts, of_what, clock_label(cutoff),
                 "it is" if len(left_out) == 1 else "all %d are" % len(left_out)))
    if hits:
        if not left_out:
            print("%d of %s charts closed above their opening-range high by %s:"
                  % (len(hits), of_what, clock_label(cutoff)))
        if context_summary:
            print(context_summary_line(context_summary))
        if india and cost_info and cost_info.get("enabled"):
            budget = cfg.get("budget")
            print("TRADEABLE%s: costs under %s of the risk at the opening-range-midpoint stop (%d). "
                  "Minimum stop width shown as (min X%%)." % (
                      (" at " + money(budget)) if isinstance(budget, (int, float)) and budget > 0 else "",
                      _pct(cost_info["max_cost_share"]).replace(".0%", "%"), len(hits)))
        sw, pw = _widths(hits[:a.show])
        for h in hits[:a.show]:
            print("  %8s  %-*s %*s  range %s to %s  %+.2f%% over  score %.1f" % (
                h["at"], sw, h["symbol"], pw, money(h["price"]), _p(h["or_low"]), _p(h["or_high"]),
                h["pct_over"], h["score"]) + (
                "  costs %s of risk" % _pct(h["cost_check"]["cost_share"]) if "cost_check" in h else "") + (
                "  stop %.2f%% (min %.2f%%)" % (h["cost_check"]["stop_pct"], h["cost_check"]["min_stop_pct"])
                if h.get("cost_check", {}).get("min_stop_pct") is not None else ""))
            if context_note(h):
                print("            " + context_note(h))
        if len(hits) > a.show:
            print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    elif not left_out:
        print("No chart closed above its opening-range high by %s." % clock_label(cutoff))
    if left_out:
        # each left-out name is listed once: a COST-DOMINATED one on its own line below, the rest here
        plain = [h for h in left_out if not h["cost_check"].get("cost_dominated")]
        print("Left out for costs (estimated costs >= %s of the risk at the opening-range-midpoint stop)%s"
              % (_pct(cost_info["max_cost_share"]).replace(".0%", "%"),
                 (": " + ", ".join("%s %s" % (h["symbol"], _pct(h["cost_check"]["cost_share"]))
                                   for h in plain) + ".") if plain else ":"))
        for h in left_out:
            ck = h["cost_check"]
            if ck.get("cost_dominated"):
                floor = ck.get("floor_stop_pct")
                print("  COST-DOMINATED: skip  %-12s stop %.2f%% of price < %s cost floor; costs %s of the risk"
                      % (h["symbol"], ck["stop_pct"], ("%.2f%%" % floor) if floor is not None else "20%+",
                         _pct(ck["cost_share"])))
        print("  (round trip at the or-mid stop, sized to your max loss per trade; --max-cost-share 0 turns "
              "this off; they are in the watchlist under left_out_for_costs)")
    if india and cost_info and cost_info.get("enabled") and not cost_info.get("max_loss_per_trade"):
        print("Cost check sized at 1 share each: no max_loss_per_trade_inr in the config.")
    if india and cost_info and cost_info.get("skipped"):
        print("Cost check skipped: %s." % cost_info["skipped"])
    if cost_skipped:
        print("Cost check skipped (kept, not checked): %s."
              % "; ".join("%s: %s" % (sym, why) for sym, why in cost_skipped[:10]))
    if not a.no_write:
        print("Wrote %s (mode orb, %d hit%s%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s",
                                                   ", %d left out for costs" % len(left_out) if left_out else ""))
    print(NOTE + (" Next: pick one chart, then /trader-news TICKER and /trader-entry TICKER." if hits else ""))
    return 0 if hits else 1


def _p(x):
    return "{:,.2f}".format(x)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Chart Scanner (trader-scanner): daily setups and opening-range breakouts.")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("universe", help="load the configured market universe")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--input", help="CSV file to load instead of the configured source")
    p.add_argument("--out", help="write a text copy of the loaded universe")
    p.add_argument("--offline", metavar="DIR", help="a folder with nasdaqlisted.txt and otherlisted.txt")
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--pause", type=float, default=PAUSE)
    p.add_argument("--json", action="store_true")
    def common(p, min_price, min_volume):
        g = p.add_mutually_exclusive_group()
        g.add_argument("--symbols", help="comma-separated tickers instead of the universe")
        g.add_argument("--watchlist", metavar="FILE", help="a watchlist.json (hits) or a text file of tickers")
        p.add_argument("--universe", help="symbol list, one SYMBOL|Name a line (default %s)" % DEFAULT_UNIVERSE)
        p.add_argument("--limit", type=int, help="scan only the first N symbols")
        p.add_argument("--min-price", type=float, default=min_price)
        p.add_argument("--min-volume", type=int, default=min_volume)
        p.add_argument("--offline", metavar="PATH", help="fixture folder or file instead of the network")
        p.add_argument("--now", help='pretend it is this market-local time ("2026-10-19 10:15", or ...Z)')
        p.add_argument("--out", default="trader/watchlist.json")
        p.add_argument("--no-write", action="store_true")
        p.add_argument("--pause", type=float, default=PAUSE, help="seconds between requests (%.1f)" % PAUSE)
        p.add_argument("--show", type=int, default=50, help="hits to print (all are written)")
        p.add_argument("--quiet", action="store_true")
        p.add_argument("--json", action="store_true")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--sectors", metavar="FILE",
                       help="swing --sector-rotation JSON: adds industry breadth to the score")
        p.add_argument("--news", metavar="FILE",
                       help="news.py --json --all output: adds news/event risk to the score")

    p = sub.add_parser("daily", help="pre-market setups from daily closes")
    common(p, 5.0, 1000000)
    p = sub.add_parser("orb", help="opening-range breakouts so far today")
    common(p, 5.0, 0)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--max-confirm", type=int, default=MAX_CONFIRM,
                   help="v8 charts to fetch in stage 2, most traded first (%d; 0 = all)" % MAX_CONFIRM)
    p.add_argument("--at", help="cut the clock at this market-local time, HH:MM")
    p.add_argument("--until", help="no new entries after HH:MM (default: config no_entries_after, 15:30)")
    p.add_argument("--max-cost-share", type=float, default=None, metavar="X",
                   help="India: leave out hits whose estimated round-trip costs are >= X of the risk at the "
                        "opening-range-midpoint stop (default: config max_cost_share, 0.10; 0 = off)")
    market_data.add_provider_argument(ap)
    a = ap.parse_args(argv)
    market_data.start_run(a)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        read_config(getattr(a, "config", "trader/config.json"))
        if a.cmd != "universe":
            market_data.selected_provider()   # --provider groww/angelone in a US run stops here
        return {"universe": cmd_universe, "daily": cmd_daily, "orb": cmd_orb}[a.cmd](a)
    except (ScanError, market_data.ProviderError) as e:
        print("scan.py: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("scan.py: stopped", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
