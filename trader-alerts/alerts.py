#!/usr/bin/env python3
"""Price alerts and the NYSE clock for trader-alerts. Standard library only.

    python3 alerts.py clock                          # is the NYSE open? next open / close
    python3 alerts.py quote TSLA --write             # quotes -> trader/prices.json
    python3 alerts.py quote --holdings --write       # every ticker in your portfolio and plan
    python3 alerts.py add --from-plan                # stop, target and flat-by-close from trader/plan.json
    python3 alerts.py add --symbol TSLA --stop 358.32
    python3 alerts.py add --symbol TSLA --target 370.04
    python3 alerts.py add --at 15:55 --label "flat by close" --before-close
    python3 alerts.py add --symbol KO --pct 3
    python3 alerts.py add --opening-bell
    python3 alerts.py check                          # rings what hit, once; exit 1 if nothing rang
    python3 alerts.py check --now "2026-10-19 15:55" --offline tests/fixtures/trader-alerts
    python3 alerts.py list
    python3 alerts.py reset tsla-plan-stop

Rule types:
  above / target  the price is at or above "price"
  below / stop    the price is at or below "price"
  pct_move        the price moved "pct" percent or more from the previous close
                  (or from "ref" if you give one); "direction": "up" or "down"
  opening_bell    the NYSE opened today (rings once per trading day)
  time            the New York clock passed "at" (HH:MM) on a trading day
                  (rings once per trading day); "before_close": true moves it
                  3 hours earlier on a 1:00 p.m. early close, so a 15:55
                  "flat by close" rings at 12:55 on those days

A rule with "date" is only watched on that New York date (rules from a plan
are for the plan's day only). An above / below alert rings ONCE and then stays
quiet until you reset it, unless the rule has "rearm": true (it re-arms when
the price crosses back). A pct_move alert rings at most once per day.

Quotes (free, delayed, unofficial; for alerts only, never for timing an order):
  yahoo   https://query2.finance.yahoo.com/v8/finance/chart/TSLA (falls back to
          query1 on a 429 or a 5xx; one retry with a pause on a 429; one
          request per ticker, half a second apart; the default)
  stooq   https://stooq.com/q/l/?s=tsla.us&f=sd2t2ohlcv&h&e=csv (Stooq's free
          CSV; it answered 404 on 2026-10-13, kept for when it is back)
  --offline DIR reads DIR/<source>-<TICKER>.json|csv (or .json.gz) instead.

NYSE calendar: the 2026-2028 holidays and 1:00 p.m. early closes as
published at https://www.nyse.com/markets/hours-calendars (read 2026-12-15).
Outside those years the clock says the holiday list is unknown.
"""

import argparse
import csv
import datetime
import gzip
import io
import json
import math
import os
import re
import sys
import time
import http.client
import urllib.error
import urllib.request

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config
import market_cache

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
PAUSE = 0.5    # seconds between requests: be polite to free endpoints
BACKOFF = 2.0  # seconds to wait before the one retry after a 429
CACHE_DIR = market_cache.CACHE_DIR
YAHOO_HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

NYSE_HOLIDAYS = market_config.US_HOLIDAYS
NYSE_EARLY_CLOSE = market_config.US_EARLY_CLOSES
CALENDAR_YEARS = market_config.PROFILES["US"]["calendar_years"]
OPEN = datetime.time(9, 30)
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)


class AlertError(Exception):
    pass


class _YahooResponseError(Exception):
    def __init__(self, code, body):
        self.code = code
        self.body = body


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
        raise AlertError("--now wants a market-local time like \"2026-10-19 10:15\" or ...Z (UTC)")
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def trading_day(d):
    return market_config.trading_day(d)


def session(d):
    return market_config.session(d)


def market_status(now_utc):
    local = to_eastern(now_utc)
    d = local.date()
    ok, reason = trading_day(d)
    cfg = market_config.current()
    st = {"now_new_york": local.strftime("%Y-%m-%d %H:%M"), "date": d.isoformat(),
          "weekday": local.strftime("%A"), "calendar_known": market_config.calendar_known(d),
          "calendar_note": market_config.calendar_note(d), "open": False, "reason": reason,
          "calendar_expiry": market_config.calendar_expiry_note(d),
          "early_close": market_config.early_close(d),
          "special_session": market_config.special_session(d)}
    s = session(d)
    if st["special_session"] and not s:
        st["reason"] = "%s (special session is not regular hours)" % reason
    if s:
        o, c = s
        st["opens"], st["closes"] = o.strftime("%H:%M"), c.strftime("%H:%M")
        if o <= local.time() < c:
            st["open"] = True
            st["reason"] = "regular session"
        elif local.time() < o:
            st["reason"] = "before the open"
        else:
            st["reason"] = "after the close"
    # next open
    nd = d if (s and local.time() < s[0]) else d + datetime.timedelta(days=1)
    for _ in range(15):
        if session(nd):
            st["next_open"] = "%s %s" % (nd.isoformat(), cfg["open_time"])
            break
        nd += datetime.timedelta(days=1)
    return st


# ---------------------------------------------------------------- quotes

def stooq_url(sym):
    return "https://stooq.com/q/l/?s=%s.us&f=sd2t2ohlcv&h&e=csv" % sym.lower().replace(".", "-")


def _quote_time(value):
    """'2026-12-16T10:09:11Z' -> '2026-12-16 15:39 IST' for display; anything else unchanged."""
    try:
        moment = datetime.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return value
    local = market_config.to_local(moment)
    return "%s %s" % (local.strftime("%Y-%m-%d %H:%M"), market_config.current()["timezone_label"])


def drop_future_quotes(quotes, now_utc, slack_seconds=60):
    """A quote stamped after the check's clock is left out: with --now in the past, the live quote
    is from the check's future (seen on 18 Dec 2026: a 10:16 replay rang the stop on the 15:39
    close). Only Yahoo's ...Z stamps are compared; other stamps are kept as they are.
    -> (kept quotes, error lines)."""
    kept, errors = {}, []
    for sym, q in quotes.items():
        try:
            moment = datetime.datetime.strptime(str(q.get("time") or ""), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            kept[sym] = q
            continue
        if (moment - now_utc).total_seconds() > slack_seconds:
            errors.append("%s: the quote is from %s, after the check time %s; a check at a past time cannot "
                          "use a later quote, so it was not used" % (sym, _quote_time(q["time"]), "%s %s" % (
                              market_config.to_local(now_utc).strftime("%Y-%m-%d %H:%M"),
                              market_config.current()["timezone_label"])))
            continue
        kept[sym] = q
    return kept, errors


STALE_QUOTE_MINUTES = 20   # Yahoo's NSE quotes run up to about 15 minutes behind; older than this is stale


def stale_quote_warnings(quotes, now_utc, status, minutes=STALE_QUOTE_MINUTES):
    """During the session, a quote much older than the clock is said out loud: "Nothing hit" on a stale
    price is not reassurance. The quote is still used (it was a real price), never replaced.
    -> warning lines."""
    if not status.get("open"):
        return []
    out = []
    for sym, q in sorted(quotes.items()):
        try:
            moment = datetime.datetime.strptime(str(q.get("time") or ""), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
        age = (now_utc - moment).total_seconds() / 60.0
        if age > minutes:
            out.append("STALE QUOTE: %s's quote is from %s, %d minutes before this check; an alert cannot ring on "
                       "a price the feed has not sent, so a quiet check is not reassurance" % (
                           sym, _quote_time(q["time"]), int(age)))
    return out


def yahoo_url(sym, host=YAHOO_HOSTS[0]):
    return "https://%s/v8/finance/chart/%s?range=1d&interval=1d" % (host, market_config.yahoo_url_symbol(sym))


def parse_stooq(text, sym):
    """Symbol,Date,Time,Open,High,Low,Close,Volume -> quote. N/D means no data."""
    rows = list(csv.DictReader(io.StringIO(text.strip())))
    if not rows:
        raise AlertError("Stooq returned no rows for %s" % sym)
    r = {k.strip().lower(): (v or "").strip() for k, v in rows[0].items() if k}
    close = r.get("close", "")
    if not close or close.upper() == "N/D":
        raise AlertError("Stooq has no data for %s (check the ticker)" % sym)

    def f(k):
        v = r.get(k, "")
        try:
            return float(v)
        except ValueError:
            return None
    return {"symbol": sym.upper(), "price": float(close), "open": f("open"), "high": f("high"),
            "low": f("low"), "prev_close": None, "time": ("%s %s" % (r.get("date", ""), r.get("time", ""))).strip(),
            "source": "stooq"}


def parse_yahoo(text, sym):
    try:
        data = json.loads(text)
        res = data["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        raise AlertError("Yahoo returned something unexpected for %s" % sym)
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise AlertError("Yahoo has no data for %s: %s" % (sym, err.get("description", "unknown ticker")))
    m = res[0].get("meta", {})
    price = m.get("regularMarketPrice")
    if price is None:
        raise AlertError("Yahoo has no price for %s" % sym)
    t = m.get("regularMarketTime")
    when = (datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if t else "")
    q = (res[0].get("indicators", {}).get("quote") or [{}])[0]
    opens = [x for x in (q.get("open") or []) if x is not None]
    return {"symbol": sym.upper(), "price": float(price), "open": opens[0] if opens else None,
            "high": m.get("regularMarketDayHigh"), "low": m.get("regularMarketDayLow"),
            "prev_close": m.get("previousClose") or m.get("chartPreviousClose"), "time": when,
            "currency": m.get("currency"), "source": "yahoo"}


_urlopen = urllib.request.urlopen   # tests swap these two
_sleep = time.sleep


def _get(url, timeout=20):
    """(HTTP status, body). A network failure is an AlertError."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with _urlopen(req, timeout=timeout) as r:
            return 200, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = e.read().decode("utf-8", "replace") if code == 404 else ""
        except OSError as exc:
            raise AlertError("could not read Yahoo's HTTP %d response: %s" % (code, exc))
        finally:
            try:
                e.close()
            except OSError as exc:
                raise AlertError("could not close Yahoo's HTTP %d response: %s" % (code, exc))
        return code, body
    except urllib.error.URLError as e:
        raise AlertError("could not reach %s: %s" % (url.split("/")[2], e.reason))
    except (OSError, http.client.HTTPException) as e:  # read timeouts, dropped connections
        raise AlertError("could not read from %s: %s" % (url.split("/")[2], e or type(e).__name__))


def fetch(url, timeout=20):
    code, text = _get(url, timeout)
    if code != 200:
        raise AlertError("%s answered HTTP %d" % (url.split("?")[0], code))
    return text


def fetch_yahoo(sym, timeout=20):
    """query2 first. A 429 waits BACKOFF seconds and tries once more; a 429 or a 5xx
    after that moves on to query1. A 404 comes back as Yahoo's own error JSON."""
    last = None
    for host in YAHOO_HOSTS:
        url = yahoo_url(sym, host)
        def request():
            code, text = _get(url, timeout)
            if code != 200:
                raise _YahooResponseError(code, text)
            return text
        try:
            return market_cache.cached_get(url, request, CACHE_DIR)
        except market_cache.CacheError as e:
            raise AlertError(str(e))
        except _YahooResponseError as e:
            code, text = e.code, e.body
        if code == 429:
            _sleep(BACKOFF)
            try:
                return market_cache.cached_get(url, request, CACHE_DIR)
            except market_cache.CacheError as e:
                raise AlertError(str(e))
            except _YahooResponseError as e:
                code, text = e.code, e.body
        if code == 404 and text.strip().startswith("{"):
            return text
        last = (url, code)
        if code != 429 and code < 500:
            break
    raise AlertError("%s answered HTTP %d" % (last[0].split("?")[0], last[1]))


def _offline_text(folder, source, sym):
    ext = "csv" if source == "stooq" else "json"
    base = os.path.join(folder, "%s-%s.%s" % (source, sym, ext))
    if os.path.exists(base):
        with open(base, encoding="utf-8") as fh:
            return fh.read()
    if os.path.exists(base + ".gz"):
        with gzip.open(base + ".gz", "rt", encoding="utf-8") as fh:
            return fh.read()
    raise AlertError("no offline quote file %s" % base)


def get_quotes(symbols, source="yahoo", offline=None, pause=PAUSE):
    """{SYM: quote} and [errors]. One request per ticker, with a pause between."""
    quotes, errors = {}, []
    for i, sym in enumerate(symbols):
        sym = sym.upper()
        try:
            if offline:
                text = _offline_text(offline, source, sym)
            else:
                if i and pause:
                    _sleep(pause)
                text = fetch(stooq_url(sym)) if source == "stooq" else fetch_yahoo(sym)
            quotes[sym] = parse_stooq(text, sym) if source == "stooq" else parse_yahoo(text, sym)
        except AlertError as e:
            errors.append(str(e))
    return quotes, errors


def write_prices(path, quotes, now_utc, source):
    old = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                old = json.load(fh)
        except (ValueError, OSError):
            old = {}
    prices = dict(old.get("prices", {}))
    detail = dict(old.get("detail", {}))
    stamp = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    for s, q in quotes.items():
        prices[s] = q["price"]
        detail[s] = {"prev_close": q.get("prev_close"), "time": q.get("time"), "source": q.get("source"),
                     "fetched": stamp}
    doc = {"as_of": stamp, "source": source,
           "note": ("Delayed quotes for alerts and sizing checks. Your broker's price is the one that fills. "
                    "detail.fetched is when each price was read."),
           "prices": prices, "detail": detail}
    _write(path, doc)
    return doc


def _write(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _read(path, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise AlertError("%s is not valid JSON: %s" % (path, e))


# ---------------------------------------------------------------- rules

PRICE_TYPES = {"above", "below", "stop", "target", "pct_move", "opening_bell", "time"}
NO_QUOTE = {"opening_bell", "time"}


def _hhmm(text):
    m = HHMM.match(str(text or "").strip())
    if not m:
        return None
    return datetime.time(int(m.group(1)), int(m.group(2)))


def _positive(value, what):
    """A finite number above 0, or AlertError naming `what` (no NaN, inf, 0 or negatives)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise AlertError("%s must be a finite number above 0 (got %r)" % (what, value))
    return value


def _check_symbol(symbol, what="symbol"):
    if symbol is not None and re.search(r"\s", str(symbol)):
        raise AlertError("%s %r has a space in it; give one ticker like BRK-B" % (what, symbol))


def _check_date(text, what):
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(text)):
        raise AlertError("%s: date must be YYYY-MM-DD" % what)
    try:
        return datetime.date.fromisoformat(str(text))
    except ValueError:
        raise AlertError("%s: %s is not a real date (YYYY-MM-DD)" % (what, text))


def validate(rule):
    t = rule.get("type")
    rid = rule.get("id")
    if t not in PRICE_TYPES:
        raise AlertError("rule %s: unknown type %r" % (rid, t))
    if t not in NO_QUOTE and not rule.get("symbol"):
        raise AlertError("rule %s needs a symbol" % rid)
    _check_symbol(rule.get("symbol"), "rule %s: symbol" % rid)
    if t in ("above", "below", "stop", "target"):
        if not isinstance(rule.get("price"), (int, float)):
            raise AlertError("rule %s needs a numeric price" % rid)
        _positive(rule["price"], "rule %s: price" % rid)
    if t == "pct_move":
        if not isinstance(rule.get("pct"), (int, float)):
            raise AlertError("rule %s needs a numeric pct" % rid)
        _positive(rule["pct"], "rule %s: pct" % rid)
    if t == "time" and _hhmm(rule.get("at")) is None:
        raise AlertError("rule %s needs \"at\" as a market-local time like \"15:15\"" % rid)
    if rule.get("date"):
        _check_date(rule["date"], "rule %s" % rid)
    for key in ("from", "until"):
        if rule.get(key):
            _check_date(rule[key], "rule %s: %s" % (rid, key))


def active(rule, today):
    """A rule with a "date" is watched on that market-local date only; one with "from" and "until"
    (a swing plan's alerts) from the first date through the last."""
    if rule.get("date"):
        return str(rule["date"]) == today
    if rule.get("from") and today < str(rule["from"]):
        return False
    if rule.get("until") and today > str(rule["until"]):
        return False
    return True


def _rang_today(stamp, today):
    """Did a rule that rang at this UTC stamp ring on this New York date?"""
    if not stamp:
        return False
    try:
        utc = datetime.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return stamp[:10] == today
    return to_eastern(utc).date().isoformat() == today


def ring_time(rule, status):
    """Move a before-close alert by the session's early-close offset."""
    at = _hhmm(rule.get("at"))
    if rule.get("before_close") and status.get("early_close"):
        cfg = market_config.current()
        close = market_config.parse_time(status["closes"])
        normal_close = market_config.parse_time(cfg["close_time"])
        delta = datetime.datetime.combine(datetime.date(2000, 1, 1), normal_close) \
            - datetime.datetime.combine(datetime.date(2000, 1, 1), close)
        at = (datetime.datetime.combine(datetime.date(2000, 1, 1), at) - delta).time()
    return at


def evaluate(rules, quotes, status, state, now_utc):
    """Pure function. Returns (rings, new_state). Each ring: {id, symbol, message}."""
    state = json.loads(json.dumps(state or {}))
    rung = state.setdefault("rung", {})
    today = status["date"]
    local = to_eastern(now_utc)
    cfg = market_config.current()
    stamp = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    rings = []
    for r in rules:
        validate(r)
        rid = r.get("id") or "%s-%s" % (r.get("symbol", "market"), r["type"])
        if not active(r, today):
            continue
        typ = {"stop": "below", "target": "above"}.get(r["type"], r["type"])
        if typ == "opening_bell":
            if status["open"] and not _rang_today(rung.get(rid), today):
                rings.append({"id": rid, "symbol": "", "message": "Opening bell: the %s is open (%s %s)%s."
                              % (cfg["exchange_name"], status["now_new_york"], cfg["timezone_name"],
                                 (", early close today, " + status["early_close"])
                                 if status.get("early_close") else "")})
                rung[rid] = stamp
            continue
        if typ == "time":
            at = ring_time(r, status)
            if status.get("opens") and local.time() >= at and not _rang_today(rung.get(rid), today):
                label = r.get("label") or "time alert"
                msg = "%s%s: it is %s %s (set for %s)" % (label[:1].upper(), label[1:],
                                                            local.strftime("%H:%M"), cfg["timezone_name"],
                                                            at.strftime("%H:%M"))
                msg += (", the market closes at %s." % status["closes"]) if status["open"] else \
                    ", the market has closed."
                sym = str(r.get("symbol") or "").upper()
                if sym:
                    msg += (" If %s is still open, close it: trader-broker flatten --symbol %s builds the sell "
                            "ticket, then trader-risk and your yes." % (sym, sym))
                rings.append({"id": rid, "symbol": sym, "message": msg})
                rung[rid] = stamp
            continue
        sym = r["symbol"].upper()
        q = quotes.get(sym)
        if not q:
            continue
        p = q["price"]
        if typ in ("above", "below"):
            hit = p >= r["price"] if typ == "above" else p <= r["price"]
            if hit and rid not in rung:
                word = "at or above" if typ == "above" else "at or below"
                label = {"stop": "stop", "target": "target"}.get(r["type"], "alert level")
                rings.append({"id": rid, "symbol": sym, "message": "%s %s %s: %s your %s %s%s."
                              % (sym, "is" if status["open"] else "last", market_config.format_money(p),
                                 word, label, market_config.format_money(r["price"], trim_zeros=True),
                                 (" (" + r["note"] + ")") if r.get("note") else ""),
                              "quote_time": q.get("time")})
                rung[rid] = stamp
            elif not hit and rid in rung and r.get("rearm"):
                del rung[rid]
        elif typ == "pct_move":
            ref = r.get("ref") or q.get("prev_close") or q.get("open")
            if not ref:
                continue
            move = 100.0 * (p / float(ref) - 1)
            want = r.get("direction")
            hit = abs(move) >= r["pct"] and (not want or (want == "up") == (move > 0))
            if hit and not _rang_today(rung.get(rid), today):
                rings.append({"id": rid, "symbol": sym, "message": "%s moved %+.2f%% to %s (from %s)."
                              % (sym, move, market_config.format_money(p), market_config.format_money(float(ref))),
                              "quote_time": q.get("time")})
                rung[rid] = stamp
    state["last_check"] = stamp
    return rings, state


def _n(x):
    x = float(x)
    return str(int(x)) if x == int(x) else "%.2f" % x


def rules_from_plan(plan, cfg_flat_by=None, today=None):
    """trader/plan.json -> a stop alert, a target alert and a flat-by-close time alert, for the plan's day.

    With `today` (a market-local date), a plan dated before today is refused: its rules would be
    watched on a day that has passed and could never ring."""
    if not isinstance(plan, dict) or not plan.get("symbol"):
        raise AlertError("the plan has no symbol (run trader-exit first)")
    sym = str(plan["symbol"]).upper()
    _check_symbol(sym, "the plan's symbol")
    swing = plan.get("horizon") == "swing"
    exit_by = _check_date(plan["exit_by"], "the plan's exit_by") if swing and plan.get("exit_by") else None
    if swing and exit_by is None:
        raise AlertError("the swing plan has no exit_by date (make it again with trader-exit --hold swing)")
    if swing and today is not None and exit_by < today:
        raise AlertError("the swing plan's exit date %s is before today %s: its hold is over. No rules were added"
                         % (exit_by, today))
    if plan.get("date") and not swing:
        day = _check_date(plan["date"], "the plan's date")
        if today is not None and day < today:
            raise AlertError("the plan is for %s, before today %s (market-local): its alerts would never ring. "
                             "Make today's plan with trader-exit first; no rules were added" % (day, today))
    out = []
    for key, typ, word in (("stop", "stop", "plan stop"), ("target", "target", "plan target")):
        v = plan.get(key)
        if not isinstance(v, (int, float)) or v <= 0:
            raise AlertError("the plan has no %s (run trader-exit)" % key)
        label = plan.get("%s_label" % key)
        out.append({"id": "%s-plan-%s" % (sym.lower(), key), "symbol": sym, "type": typ, "price": float(v),
                    "note": word + (": " + label if label else "")})
    if swing:
        # held overnight: no flat-by-close alert; the stop and target are watched through the exit date,
        # and a reminder rings at the flat-by time on that last day
        for r in out:
            r["from"], r["until"] = str(plan.get("date") or exit_by), str(exit_by)
        flat = cfg_flat_by or market_config.current()["flat_by"]
        out.append({"id": "%s-swing-exit" % sym.lower(), "symbol": sym, "type": "time", "at": flat,
                    "label": "swing hold ends: exit at today's close", "date": str(exit_by)})
        return out
    flat = plan.get("flat_by") or cfg_flat_by or market_config.current()["flat_by"]
    if _hhmm(flat) is None:
        raise AlertError("the plan's flat_by %r is not a time like 15:55" % flat)
    out.append({"id": "%s-flat-by" % sym.lower(), "symbol": sym, "type": "time", "at": flat,
                "label": "flat by close", "before_close": True})
    if plan.get("date"):
        for r in out:
            r["date"] = str(plan["date"])
    return out


# ---------------------------------------------------------------- commands

def holdings(a):
    syms = []
    pf = _read(a.portfolio, {})
    for p in pf.get("positions", []) if isinstance(pf, dict) else []:
        syms.append(str(p.get("ticker") or p.get("symbol") or "").upper())
    plan = _read(a.plan, {})
    if isinstance(plan, dict) and plan.get("symbol"):
        syms.append(str(plan["symbol"]).upper())
    return [s for s in syms if s]


def _dedupe(items):
    out = []
    for s in items:
        if s and s not in out:
            out.append(s)
    return out


def cmd_clock(a):
    st = market_status(parse_now(a.now))
    if a.json:
        print(json.dumps(st, indent=2))
    else:
        cfg = market_config.current()
        print("%s %s (%s): %s %s, %s." % (cfg["timezone_name"], st["now_new_york"], st["weekday"],
                                          cfg["exchange_name"], "OPEN" if st["open"] else "closed", st["reason"]))
        if st.get("opens"):
            print("Today's session: %s to %s%s." % (st["opens"], st["closes"],
                                                    (" (early close: %s)" % st["early_close"]) if st.get("early_close") else ""))
        if not st["open"] and st.get("next_open"):
            print("Next open: %s %s." % (st["next_open"], cfg["timezone_name"]))
        if st.get("calendar_note"):
            print("Calendar note: " + st["calendar_note"])
        if st.get("calendar_expiry"):
            print(st["calendar_expiry"])
        if st.get("special_session"):
            special = st["special_session"]
            print("Special session: %s (not regular hours)." % special["name"])
            if special.get("trading_open") and special.get("trading_close"):
                print("Special-session trading window: %s to %s." %
                      (special["trading_open"], special["trading_close"]))
            if special.get("note"):
                print(special["note"])
    return 0 if st["open"] else 1


def cmd_quote(a):
    syms = _dedupe([s.upper() for s in a.symbols] + (holdings(a) if a.holdings else []))
    if not syms:
        raise AlertError("which tickers? alerts.py quote TSLA KO, or --holdings")
    now = parse_now(a.now)
    quotes, errors = get_quotes(syms, a.source, a.offline)
    if a.write and quotes:
        write_prices(a.write, quotes, now, a.source)
    if a.json:
        print(json.dumps({"quotes": quotes, "errors": errors}, indent=2))
    else:
        for s in syms:
            q = quotes.get(s)
            if q:
                chg = ""
                if q.get("prev_close"):
                    chg = " (%+.2f%% vs prev close %s)" % (
                        100.0 * (q["price"] / q["prev_close"] - 1),
                        market_config.format_money(q["prev_close"]))
                print("%-6s %s%s  %s  [%s]" % (s, market_config.format_money(q["price"]), chg,
                                                _quote_time(q.get("time", "")), q["source"]))
        for e in errors:
            print("error: " + e)
        if a.write and quotes:
            print("Wrote %d price(s) to %s." % (len(quotes), a.write))
        print("Quotes are free, delayed and unofficial: for alerts only. Your broker's price is the one that fills.")
    return 0 if quotes else 1


def cmd_check(a):
    doc = _read(a.rules, None)
    if not doc or not doc.get("rules"):
        raise AlertError("no rules in %s: add some with alerts.py add --from-plan" % a.rules)
    rules = doc["rules"]
    now = parse_now(a.now)
    status = market_status(now)
    watched = [r for r in rules if active(r, status["date"])]
    syms = _dedupe([str(r.get("symbol", "")).upper() for r in watched if r.get("type") not in NO_QUOTE])
    quotes, errors = (get_quotes(syms, a.source, a.offline) if syms else ({}, []))
    quotes, future = drop_future_quotes(quotes, now)
    errors = list(errors) + future + stale_quote_warnings(quotes, now, status)
    state = _read(a.state, {})
    rings, state = evaluate(rules, quotes, status, state, now)
    if not a.no_write:
        _write(a.state, state)
        if quotes:
            write_prices(a.prices_out, quotes, now, a.source)
    if a.json:
        print(json.dumps({"market": status, "rings": rings, "errors": errors,
                          "quotes": {s: q["price"] for s, q in quotes.items()}}, indent=2))
    else:
        cfg = market_config.current()
        print("%s %s (%s %s, %s)." % (cfg["exchange_name"], "OPEN" if status["open"] else "closed",
                                      status["now_new_york"], cfg["timezone_name"], status["reason"]))
        for r in rings:
            delayed = ""
            if "quote_time" in r:
                delayed = " [quote %s (delayed)]" % (_quote_time(r["quote_time"]) if r["quote_time"]
                                                      else "time unknown")
            print("ALERT " + r["message"] + delayed)
        if not rings:
            print("Nothing hit. %d rule(s) watched today%s." % (
                len(watched), (", " + ", ".join("%s %s" % (s, market_config.format_money(quotes[s]["price"]))
                                                for s in syms if s in quotes))
                if quotes else ""))
        for e in errors:
            print("error: " + e)
        if rings and market_config.current()["market"] == "IN":
            print("An alert is information, not an order. Indian tickets are manual: no stop-loss or target "
                  "sits at your broker unless you placed it there yourself. Check your broker's positions, "
                  "record any fill (ticket.py fill), and to close a position build a ticket with "
                  "ticket.py flatten, then trader-risk and your yes.")
        elif rings:
            print("An alert is information, not an order. A bracket's stop-loss and take-profit already sit at "
                  "the broker: check get_open_position and record any fill (ticket.py fill). To close a "
                  "position yourself: ticket.py flatten, then trader-risk and your yes.")
    return 0 if rings else 1


def cmd_add(a):
    doc = _read(a.rules, {"rules": []})
    doc.setdefault("rules", [])
    if a.from_plan:
        plan = _read(a.plan, None)
        if plan is None:
            raise AlertError("no plan at %s (run trader-exit first)" % a.plan)
        cfg = _read(a.config, {}) if a.config else {}
        new = rules_from_plan(plan, (cfg or {}).get("flat_by"), to_eastern(parse_now(a.now)).date())
        for r in new:
            validate(r)
        ids = {r["id"] for r in new}
        doc["rules"] = [r for r in doc["rules"] if r.get("id") not in ids] + new
        state = _read(a.state, {})
        if state.get("rung"):
            for i in ids:
                state["rung"].pop(i, None)
            _write(a.state, state)
        _write(a.rules, doc)
        for r in new:
            print("Added %s: %s" % (r["id"], json.dumps(r)))
        print("Run alerts.py check every few minutes while the trade is open (a scheduled task or /loop). "
              + ("Free quotes are delayed, and nothing here places a stop: Indian tickets are manual, so set "
                 "the stop-loss with your broker yourself." if market_config.current()["market"] == "IN" else
                 "Free quotes are delayed; the broker's bracket orders are what actually stop you out."))
        return 0
    if a.opening_bell:
        rule = {"id": a.id or "opening-bell", "type": "opening_bell"}
    elif a.at:
        if _hhmm(a.at) is None:
            raise AlertError("--at wants a market-local time like 15:15")
        rule = {"id": a.id or ("time-%s" % a.at.replace(":", "")), "type": "time", "at": a.at,
                "label": a.label or "time alert"}
        if a.symbol:
            rule["symbol"] = a.symbol.upper()
        if a.before_close:
            rule["before_close"] = True
    else:
        if not a.symbol:
            raise AlertError("--symbol is required (or --from-plan, --at, --opening-bell)")
        _check_symbol(a.symbol, "--symbol")
        sym = a.symbol.upper()
        for flag in ("above", "below", "stop", "target", "pct"):
            if getattr(a, flag) is not None:
                _positive(getattr(a, flag), "--" + flag)
        if a.above is not None:
            rule = {"type": "above", "price": a.above}
        elif a.below is not None:
            rule = {"type": "below", "price": a.below}
        elif a.stop is not None:
            rule = {"type": "stop", "price": a.stop}
        elif a.target is not None:
            rule = {"type": "target", "price": a.target}
        elif a.pct is not None:
            rule = {"type": "pct_move", "pct": a.pct}
            if a.direction:
                rule["direction"] = a.direction
        else:
            raise AlertError("give one of --above, --below, --stop, --target or --pct")
        val = rule.get("price", rule.get("pct"))
        rule = dict({"id": a.id or ("%s-%s-%s" % (sym.lower(), rule["type"], _n(val)))}, symbol=sym, **rule)
        if a.rearm:
            rule["rearm"] = True
        if a.note:
            rule["note"] = a.note
    if a.date:
        _check_date(a.date, "--date")
        rule["date"] = a.date
    validate(rule)
    if any(r.get("id") == rule["id"] for r in doc["rules"]):
        raise AlertError("a rule with id %s already exists" % rule["id"])
    doc["rules"].append(rule)
    _write(a.rules, doc)
    print("Added %s: %s" % (rule["id"], json.dumps(rule)))
    return 0


def cmd_list(a):
    doc = _read(a.rules, {"rules": []})
    state = _read(a.state, {})
    if not doc.get("rules"):
        print("No rules yet.")
        return 1
    for r in doc["rules"]:
        rid = r.get("id")
        rung = state.get("rung", {}).get(rid)
        print("%-24s %s%s" % (rid, json.dumps({k: v for k, v in r.items() if k != "id"}),
                              ("  (rang %s)" % rung) if rung else ""))
    return 0


def cmd_reset(a):
    state = _read(a.state, {})
    if a.id not in state.get("rung", {}):
        print("%s has not rung (nothing to reset)." % a.id)
        return 1
    del state["rung"][a.id]
    _write(a.state, state)
    print("Re-armed %s." % a.id)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Price alerts and the configured market clock (trader-alerts).")
    sub = ap.add_subparsers(dest="cmd")

    def net(p):
        p.add_argument("--source", default="yahoo", choices=["yahoo", "stooq"])
        p.add_argument("--offline", metavar="DIR", help="read <source>-<TICKER>.json|csv files, no network")
        p.add_argument("--now", help="pretend it is this time (no offset = market-local time)")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("clock", help="is the configured market open?")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("quote", help="latest delayed quotes")
    net(p)
    p.add_argument("symbols", nargs="*")
    p.add_argument("--holdings", action="store_true", help="add tickers from your portfolio and plan")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--write", nargs="?", const="trader/prices.json", metavar="PATH",
                   help="save to prices.json (default trader/prices.json)")
    p = sub.add_parser("check", help="check every rule, ring what hit")
    net(p)
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--state", default="trader/state/alerts.json")
    p.add_argument("--prices-out", default="trader/prices.json")
    p.add_argument("--no-write", action="store_true")
    p = sub.add_parser("add", help="add a rule")
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--state", default="trader/state/alerts.json")
    p.add_argument("--symbol")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--above", type=float)
    g.add_argument("--below", type=float)
    g.add_argument("--stop", type=float)
    g.add_argument("--target", type=float)
    g.add_argument("--pct", type=float)
    g.add_argument("--opening-bell", action="store_true")
    g.add_argument("--at", metavar="HH:MM", help="a time alert, market-local time")
    g.add_argument("--from-plan", action="store_true", help="stop, target and flat-by-close from the plan")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--config", default="trader/config.json", help="flat_by when the plan has none")
    p.add_argument("--label", help="what a time alert says, e.g. \"flat by close\"")
    p.add_argument("--before-close", action="store_true",
                   help="a time alert that moves 3 hours earlier on a 1:00 p.m. early close")
    p.add_argument("--date", help="watch this rule on this market-local date only (YYYY-MM-DD)")
    p.add_argument("--direction", choices=["up", "down"])
    p.add_argument("--rearm", action="store_true")
    p.add_argument("--note")
    p.add_argument("--id")
    p.add_argument("--now", help="pretend it is this time; --from-plan refuses a plan dated before its day")
    p = sub.add_parser("list", help="list the rules")
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--state", default="trader/state/alerts.json")
    p = sub.add_parser("reset", help="re-arm a rule that rang")
    p.add_argument("id")
    p.add_argument("--state", default="trader/state/alerts.json")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        market_config.load_config(getattr(a, "config", "trader/config.json"))
        return {"clock": cmd_clock, "quote": cmd_quote, "check": cmd_check, "add": cmd_add,
                "list": cmd_list, "reset": cmd_reset}[a.cmd](a)
    except AlertError as e:
        print("alerts.py: %s" % e, file=sys.stderr)
        return 1
    except market_config.MarketConfigError as e:
        print("alerts.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
