"""Read-only historical candles from Angel One SmartAPI, as Yahoo-shaped chart JSON.

What is verified, and from where (read 17 Dec 2026):
- Candle endpoint, method (POST with a JSON body), headers and body field names:
  the official Python SDK source on github.com (angel-one/smartapi-python).
- Intervals ONE_MINUTE, FIVE_MINUTE, FIFTEEN_MINUTE, ONE_HOUR, ONE_DAY; dates as
  "yyyy-MM-dd hh:mm"; candles as [timestamp, open, high, low, close, volume];
  at most 30 days a request for ONE_MINUTE, 100 for FIVE_MINUTE and 2000 for
  ONE_DAY: SmartAPI's historical-data documentation (smartapi.angelbroking.com/docs).
- 200 days for FIFTEEN_MINUTE: supplied by the user. ONE_HOUR has no limit we
  could verify, so it is requested 30 days at a time, under any documented limit.
- Scrip master URL and its fields (token, symbol "SBIN-EQ", exch_seg "NSE"):
  posts by SmartAPI staff on smartapi.angelone.in's forum.
- Not documented anywhere we could read: the candle timestamp format and
  timezone, the rate limit, and the error codes. So a timestamp without an
  explicit offset is refused, requests are paced at 1 a second by default
  (configurable), and errors are reported with Angel One's own message.

This module never logs in: it uses a JWT you obtained yourself (the SmartAPI
login needs your PIN and TOTP, which this tool never handles). It has no order
capability; the only URLs it can reach are CANDLE_URL and SCRIP_MASTER_URL.
"""

import datetime
import json
import os
import time
import urllib.error
import urllib.request

import market_config
import market_data
import market_yahoo

CANDLE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData"
SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
API_KEY_ENV = "ANGELONE_API_KEY"
JWT_ENV = "ANGELONE_JWT_TOKEN"
TOKEN_ERRORS = {"AG8001", "AG8002", "AG8003"}   # SmartAPI: invalid, expired, missing token
DEFAULT_REQUESTS_PER_SECOND = 1.0
BACKOFF = 5.0                      # seconds to wait once after an HTTP 429
RATE_LIMIT_TEXT = "exceeding access rate"   # Angel One's 403 body when rate limiting
INSTRUMENTS_MAX_AGE_DAYS = 7
DEFAULT_INSTRUMENTS_FILE = os.path.join("trader", "cache", "angelone-scrip-master.json")
DEFAULT_CACHE_DIR = os.path.join("trader", "cache", "angelone")
DATE_FORMAT = "%Y-%m-%d %H:%M"
# Yahoo-style interval -> (SmartAPI interval, bar seconds or None for daily, days a request)
INTERVALS = {
    "1m": ("ONE_MINUTE", 60, 30),
    "5m": ("FIVE_MINUTE", 300, 100),
    "15m": ("FIFTEEN_MINUTE", 900, 200),
    "60m": ("ONE_HOUR", 3600, 30),
    "1d": ("ONE_DAY", None, 2000),
}
# Segment labels: the forum reports both the old and the new spelling.
NSE_SEGMENTS = ("NSE", "nse_cm")


class NotConfigured(market_data.ProviderError):
    """Credentials are missing: a plain message, never a crash or a silent switch."""


class TokenExpired(market_data.ProviderError):
    """The saved session token's own expiry claim has passed; no request was sent."""


class RateLimiter:
    """At most `per_second` calls a second, by sleeping before a call that comes too soon."""

    def __init__(self, per_second=DEFAULT_REQUESTS_PER_SECOND, clock=None, sleep=None):
        if isinstance(per_second, bool) or not isinstance(per_second, (int, float)) or not per_second > 0:
            raise market_data.ProviderError("angelone_requests_per_second must be a positive number")
        self.gap = 1.0 / float(per_second)
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last = None

    def wait(self):
        now = self._clock()
        if self._last is not None and now - self._last < self.gap:
            self._sleep(self.gap - (now - self._last))
            now = self._clock()
        self._last = now


def credentials(environ=None):
    """(api_key, jwt) from the environment; NotConfigured names only the missing variables."""
    env = os.environ if environ is None else environ
    key, jwt = (env.get(API_KEY_ENV) or "").strip(), (env.get(JWT_ENV) or "").strip()
    missing = [name for name, value in ((API_KEY_ENV, key), (JWT_ENV, jwt)) if not value]
    if missing:
        raise NotConfigured(
            "Angel One provider not configured: set %s (the SmartAPI app's API key and a JWT from "
            "your own SmartAPI login). Nothing was fetched; choose another provider with "
            "--provider or data_provider." % " and ".join(missing))
    if jwt.lower().startswith("bearer "):
        jwt = jwt[7:].strip()
    return key, jwt


REFRESH_HINT = ("refresh it before 09:15: run your Angel One login script, then restart the terminal so %s "
                "is picked up" % JWT_ENV)


def token_status(environ=None, now_utc=None, close_utc=None):
    """Whether the saved session token looks valid, from its own expiry claim; never returns the token.

    Returns {"state": "not_configured" | "valid" | "expires_today" | "expired" | "unknown",
    "expires_utc": datetime or None, "text": one plain line}. Reading the expiry claim needs no
    network request; "valid" only means the token has not expired yet, not that Angel One will
    accept it (a live request is the real test). close_utc, when given, flags a token that expires
    before the session ends.
    """
    import base64
    now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
    try:
        _, jwt = credentials(environ)
    except NotConfigured:
        return {"state": "not_configured", "expires_utc": None,
                "text": "not configured (%s and %s are not both set)" % (API_KEY_ENV, JWT_ENV)}
    parts = jwt.split(".")
    exp = None
    if len(parts) == 3:
        try:
            body = parts[1] + "=" * (-len(parts[1]) % 4)
            exp = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8")).get("exp")
        except (ValueError, UnicodeError, AttributeError, TypeError):
            exp = None
    if not isinstance(exp, (int, float)):
        return {"state": "unknown", "expires_utc": None,
                "text": "set, but its expiry cannot be read (not a standard JWT); only a live request can "
                        "tell whether it still works. If in doubt, " + REFRESH_HINT}
    expires = datetime.datetime.fromtimestamp(exp, datetime.timezone.utc)
    when = expires.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).strftime(
        "%a %d %b %H:%M IST")
    if expires <= now_utc:
        return {"state": "expired", "expires_utc": expires, "text": "EXPIRED at %s: %s" % (when, REFRESH_HINT)}
    if close_utc is not None and expires < close_utc:
        return {"state": "expires_today", "expires_utc": expires,
                "text": "expires at %s, before today's close: %s" % (when, REFRESH_HINT)}
    return {"state": "valid", "expires_utc": expires,
            "text": "not expired (expires %s); a live request is the real test" % when}


def _urlopen(request, timeout=30):
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def load_instruments(path=None, opener=None, now=None, max_age_days=INSTRUMENTS_MAX_AGE_DAYS):
    """The scrip master list, from a local cache refreshed when older than max_age_days.

    Returns (records, note). A failed refresh with an older cache still present
    uses the cache and says so in the note; with no cache at all it stops.
    """
    path = path or DEFAULT_INSTRUMENTS_FILE
    now = now or time.time()
    fresh = os.path.exists(path) and now - os.path.getmtime(path) < max_age_days * 86400
    note = None
    if not fresh:
        try:
            text = (opener or _urlopen)(urllib.request.Request(SCRIP_MASTER_URL, headers={
                "Accept": "application/json"}))
            records = json.loads(text)
            if not isinstance(records, list) or not records:
                raise ValueError("not a list of instruments")
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, path)
            return records, None
        except (OSError, ValueError, urllib.error.URLError) as exc:
            if not os.path.exists(path):
                raise market_data.ProviderError(
                    "could not download the Angel One scrip master (%s) and no cached copy exists at %s"
                    % (exc, path))
            age = (now - os.path.getmtime(path)) / 86400
            note = ("Angel One scrip master refresh failed (%s); using the cached copy from %.0f days ago"
                    % (exc, age))
    try:
        with open(path, encoding="utf-8") as fh:
            records = json.load(fh)
    except (OSError, ValueError) as exc:
        raise market_data.ProviderError("could not read the Angel One scrip master %s: %s" % (path, exc))
    if not isinstance(records, list):
        raise market_data.ProviderError("the Angel One scrip master %s is not a list" % path)
    return records, note


def resolve_token(symbol, records, config=None):
    """The NSE cash-equity token for a bare symbol ('INFY' -> INFY-EQ on NSE).

    Refuses indices and BSE (no verified mapping), an unknown symbol, and an
    ambiguous one (two different tokens for the same NSE equity), so a wrong
    listing can never be fetched by accident.
    """
    cfg = config or market_config.current()
    if cfg.get("market") != "IN":
        raise market_data.ProviderError("Angel One data is available only for market 'IN'")
    text = str(symbol or "").strip().upper()
    if text.startswith("^"):
        raise market_data.ProviderError("no verified Angel One token for index %s; use another provider "
                                        "for index charts" % text)
    if cfg.get("exchange") != "NSE":
        raise market_data.ProviderError("Angel One mapping is verified for NSE equities only, not %s"
                                        % cfg.get("exchange"))
    try:
        base = market_config.base_symbol(text, cfg)
    except market_config.MarketConfigError as exc:
        raise market_data.ProviderError(str(exc))
    wanted = base + "-EQ"
    nse = [r for r in records if isinstance(r, dict) and r.get("exch_seg") in NSE_SEGMENTS]
    hits = [r for r in nse if str(r.get("symbol", "")).upper() == wanted]
    tokens = sorted({str(r.get("token", "")).strip() for r in hits} - {""})
    if len(tokens) > 1:
        raise market_data.ProviderError("Angel One lists %s on NSE under %d tokens (%s): ambiguous, refusing "
                                        "to pick one" % (wanted, len(tokens), ", ".join(tokens)))
    if not tokens:
        other = sorted({str(r.get("symbol")) for r in nse
                        if str(r.get("name", "")).upper() == base and r.get("symbol")})
        hint = (" (NSE lists it only as %s, not as an EQ-series equity)" % ", ".join(other[:5])) if other else ""
        raise market_data.ProviderError("Angel One has no NSE equity %s in its scrip master%s"
                                        % (wanted, hint))
    return tokens[0], wanted


class AngelOneProvider:
    """Read-only Angel One candles for one interval and lookback; see the module docstring."""

    name = "angelone"

    def __init__(self, interval="5m", lookback_days=60, config=None, environ=None, opener=None,
                 now_utc=None, sleep=None, clock=None, instruments=None, cache_dir=None):
        if interval not in INTERVALS:
            raise market_data.ProviderError(
                "Angel One provider does not support interval %r (supported: %s)"
                % (interval, ", ".join(sorted(INTERVALS))))
        if isinstance(lookback_days, bool) or not isinstance(lookback_days, int) or lookback_days < 1:
            raise market_data.ProviderError("Angel One lookback must be a positive number of days")
        self.interval = interval
        self.lookback_days = lookback_days
        self.config = config or market_config.current()
        self._environ = environ
        self._opener = opener or _urlopen
        self._now_utc = now_utc
        self._sleep = sleep or time.sleep
        self._limiter = RateLimiter(self.config.get("angelone_requests_per_second",
                                                    DEFAULT_REQUESTS_PER_SECOND), clock, self._sleep)
        self._instruments = instruments
        self._cache_dir = cache_dir if cache_dir is not None else self.config.get(
            "angelone_cache_dir", DEFAULT_CACHE_DIR)
        self.notes = []
        self._after_close = []

    # -- network --------------------------------------------------------------
    def _headers(self, key, jwt):
        # Header names as the official SDK sends them. The SDK also sends client IP
        # and MAC headers; whether the server needs real values is not documented,
        # so fixed placeholders are sent rather than this machine's details.
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": "Bearer " + jwt,
            "X-PrivateKey": key,
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
        }

    def _post_candles(self, body, key, jwt, label):
        data = json.dumps(body).encode("utf-8")
        for attempt in (0, 1):
            self._limiter.wait()
            request = urllib.request.Request(CANDLE_URL, data=data, method="POST",
                                             headers=self._headers(key, jwt))
            try:
                return self._opener(request)
            except urllib.error.HTTPError as exc:
                detail = _error_detail(exc)
                # Angel One signals its rate limit as HTTP 403 with this text, not 429.
                if exc.code == 429 or (exc.code == 403 and RATE_LIMIT_TEXT in detail.lower()):
                    if attempt == 0:
                        self._sleep(BACKOFF)
                        continue
                    raise market_data.ProviderError("Angel One is rate limiting (HTTP %d%s); wait a minute "
                                                    "and try again, or lower angelone_requests_per_second"
                                                    % (exc.code, detail))
                if exc.code in (401, 403):
                    raise market_data.ProviderError(
                        "Angel One refused the request for %s (HTTP %d%s): the JWT may have expired or the "
                        "API key may not match it; log in again and update %s"
                        % (label, exc.code, detail, JWT_ENV))
                raise market_data.ProviderError("Angel One answered HTTP %d for %s%s" % (exc.code, label, detail))
            except urllib.error.URLError as exc:
                raise market_data.ProviderError("could not reach Angel One: %s" % exc.reason)
            except OSError as exc:
                raise market_data.ProviderError("could not reach Angel One: %s" % exc)
        raise market_data.ProviderError("Angel One is rate limiting (HTTP 429); wait and try again")

    # -- parsing --------------------------------------------------------------
    def _parse(self, text, label):
        try:
            doc = json.loads(text)
        except ValueError:
            raise market_data.ProviderError("Angel One returned something that is not JSON for %s" % label)
        if not isinstance(doc, dict):
            raise market_data.ProviderError("Angel One returned an unexpected document for %s" % label)
        if doc.get("status") is not True:
            code = str(doc.get("errorcode") or doc.get("error_type") or "").strip()
            message = str(doc.get("message") or "").strip()
            if code in TOKEN_ERRORS or "token" in message.lower():
                # seen live on 18 Dec 2026: HTTP 200, status false, "Invalid Token", no errorcode
                raise market_data.ProviderError(
                    "Angel One rejected the session token for %s (%s): SmartAPI tokens expire every day; "
                    "log in again and update %s" % (label, " ".join(x for x in (code, message) if x) or "no detail",
                                                    JWT_ENV))
            raise market_data.ProviderError("Angel One returned an error for %s: %s" % (
                label, " ".join(x for x in (code, message) if x) or "no detail"))
        data = doc.get("data")
        if data is None:
            return []
        if not isinstance(data, list):
            raise market_data.ProviderError("Angel One response for %s has no candle list" % label)
        return data

    def _timestamp(self, value, label):
        if not isinstance(value, str) or not value.strip():
            raise market_data.ProviderError("Angel One candle for %s has a missing timestamp" % label)
        try:
            parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise market_data.ProviderError("Angel One candle for %s has an unreadable timestamp %r"
                                            % (label, value))
        if parsed.tzinfo is None:
            raise market_data.ProviderError(
                "Angel One candle for %s is stamped %r with no timezone; the format is not documented, so "
                "this tool refuses to guess it" % (label, value))
        if parsed.microsecond:
            raise market_data.ProviderError("Angel One candle for %s has a sub-second timestamp" % label)
        utc = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        local = market_config.to_local(utc, self.config)
        now = self._now()
        bar_seconds = INTERVALS[self.interval][1]
        if bar_seconds is None:
            if local.date() > market_config.to_local(now, self.config).date():
                raise market_data.ProviderError("Angel One daily candle for %s is dated %s, after today: "
                                                "refusing data from the future" % (label, local.date()))
        else:
            if utc > now:
                raise market_data.ProviderError("Angel One candle for %s is dated %s, after the request time: "
                                                "refusing data from the future" % (label, local.isoformat(sep=" ")))
            bounds = market_config.session(local.date(), self.config)
            if bounds is not None and local.time() < bounds[0]:
                raise market_data.ProviderError(
                    "Angel One candle for %s is labelled %s, before the %s session open; refusing to guess "
                    "what it covers" % (label, local.isoformat(sep=" "), bounds[0].strftime("%H:%M")))
            if bounds is not None and local.time() >= bounds[1]:
                # Candles are labelled by their start time (verified live on 17 Dec 2026: the first
                # 5-minute candle is 09:15), so one labelled 15:30 or later starts after the regular
                # session: NSE's after-close period (a 15:35 candle on 14 Dec 2026). Left out and counted.
                self._after_close.append(local)
                return None
        return int((utc.replace(tzinfo=datetime.timezone.utc) - market_data.EPOCH).total_seconds())

    @staticmethod
    def _number(value, what, label):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise market_data.ProviderError("Angel One candle for %s has an invalid %s" % (label, what))
        return float(value)

    # -- the fetch ------------------------------------------------------------
    def _now(self):
        return self._now_utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

    def _cache_path(self, token, start, end):
        return os.path.join(self._cache_dir, "%s-%s-%s-%s.json" % (
            token, INTERVALS[self.interval][0], start.strftime("%Y%m%d%H%M"), end.strftime("%Y%m%d%H%M")))

    def _window(self, token, start, end, key, jwt, label, today):
        """Candles for one request window; a window that ended before today is cached."""
        cacheable = bool(self._cache_dir) and end.date() < today
        path = self._cache_path(token, start, end) if cacheable else None
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return fh.read(), True
        text = self._post_candles({
            "exchange": "NSE",
            "symboltoken": token,
            "interval": INTERVALS[self.interval][0],
            "fromdate": start.strftime(DATE_FORMAT),
            "todate": end.strftime(DATE_FORMAT),
        }, key, jwt, label)
        self._parse(text, label)             # never cache an error
        if path:
            os.makedirs(self._cache_dir, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(path + ".tmp", path)
        return text, False

    def fetch(self, symbol):
        key, jwt = credentials(self._environ)
        status = token_status(self._environ)
        if status["state"] == "expired":
            raise TokenExpired("Angel One session token %s. Nothing was fetched; the provider was not switched "
                               "(choose another with --provider, or set a fallback list on purpose)"
                               % status["text"])
        if self._instruments is None:
            records, note = load_instruments(self.config.get("angelone_instruments_file"))
            if note:
                self.notes.append(note)
        else:
            records = self._instruments
        token, label = resolve_token(symbol, records, self.config)
        _, _, max_days = INTERVALS[self.interval]
        now_local = market_config.to_local(self._now(), self.config)
        end = now_local.replace(second=0, microsecond=0)
        start = (end - datetime.timedelta(days=self.lookback_days)).replace(hour=0, minute=0)
        rows, requests, cached = {}, 0, 0
        self._after_close = []
        window_start = start
        while window_start < end:
            window_end = min(end, window_start + datetime.timedelta(days=max_days))
            text, hit = self._window(token, window_start, window_end, key, jwt, label, now_local.date())
            requests += 0 if hit else 1
            cached += 1 if hit else 0
            for candle in self._parse(text, label):
                if not isinstance(candle, list) or len(candle) < 6:
                    raise market_data.ProviderError("Angel One candle for %s is not [timestamp, open, high, "
                                                    "low, close, volume]" % label)
                stamp = self._timestamp(candle[0], label)
                if stamp is None:
                    continue
                values = tuple(self._number(candle[i], what, label)
                               for i, what in enumerate(("open", "high", "low", "close", "volume"), 1))
                if stamp in rows and rows[stamp] != values:
                    raise market_data.ProviderError("Angel One returned conflicting candles for %s at %s"
                                                    % (label, candle[0]))
                rows[stamp] = values
            window_start = window_end + datetime.timedelta(minutes=1)
        if not rows:
            raise market_data.ProviderError("Angel One returned no candles for %s" % label)
        stamps = sorted(rows)
        result = {
            "meta": {
                "symbol": market_config.yahoo_symbol(market_config.base_symbol(symbol, self.config), self.config),
                "dataGranularity": self.interval,
                "exchangeTimezoneName": self.config["timezone"],
            },
            "timestamp": stamps,
            "indicators": {"quote": [{
                column: [rows[s][i] for s in stamps]
                for i, column in enumerate(("open", "high", "low", "close", "volume"))
            }]},
        }
        chart = {"chart": {"result": [result], "error": None}}
        notes = list(self.notes)
        if self._after_close:
            days = sorted({moment.date().isoformat() for moment in self._after_close})
            notes.append("left out %d Angel One candle%s labelled at or after the %s session close (after-close "
                         "trading, outside the regular session) on %s" % (
                             len(self._after_close), "" if len(self._after_close) == 1 else "s",
                             self.config.get("close_time", "15:30"),
                             ", ".join(days[:5]) + (" and %d more days" % (len(days) - 5) if len(days) > 5 else "")))
        if INTERVALS[self.interval][1]:
            notes += missing_bar_notes(stamps, INTERVALS[self.interval][1], self.config, label)
            notes += market_yahoo.quality_notes(chart, self.config.get("open_time"),
                                                _utc_offset_seconds(self.config), label)
        return market_data.ProviderResult(self.name, json.dumps(chart), {
            "provider": self.name,
            "angelone_symbol": label,
            "symboltoken": token,
            "interval": INTERVALS[self.interval][0],
            "requests": requests,
            "cached_windows": cached,
            "timestamp_basis": "explicit offsets only; offset-free timestamps are refused",
            "quality": notes,
            "fallback_used": False,
        })


def _utc_offset_seconds(config):
    """The market's UTC offset now, in seconds (IST is a fixed +05:30)."""
    probe = datetime.datetime(2026, 1, 1)
    return int((market_config.to_local(probe, config) - probe).total_seconds())


def missing_bar_notes(stamps, bar_seconds, config, label):
    """Count bars missing from each complete past session; never fills them."""
    by_day = {}
    for s in stamps:
        utc = datetime.datetime.fromtimestamp(s, datetime.timezone.utc).replace(tzinfo=None)
        local = market_config.to_local(utc, config)
        by_day.setdefault(local.date(), set()).add(local.replace(second=0, microsecond=0))
    notes = []
    days = sorted(by_day)
    for day in days[:-1]:                  # the last day may still be forming
        bounds = market_config.session(day, config)
        if bounds is None:
            continue
        t = datetime.datetime.combine(day, bounds[0])
        close = datetime.datetime.combine(day, bounds[1])
        missing = 0
        while t < close:
            if t not in by_day[day]:
                missing += 1
            t += datetime.timedelta(seconds=bar_seconds)
        if missing:
            notes.append("%s: %d bar%s missing on %s (not filled)" % (
                label, missing, "" if missing == 1 else "s", day.isoformat()))
    return notes


def _error_detail(exc):
    try:
        body = exc.read().decode("utf-8", "replace")
    except (OSError, AttributeError):
        return ""
    finally:
        try:
            exc.close()
        except (OSError, AttributeError):
            pass
    try:
        doc = json.loads(body)
    except ValueError:
        # Angel One answers some refusals in plain text, e.g. the rate limit's
        # "Access denied because of exceeding access rate" (seen live 2026-12-17).
        text = " ".join(body.split())[:200]
        return ": %s" % text if text else ""
    if not isinstance(doc, dict):
        return ""
    code = doc.get("errorcode") or doc.get("error_type")
    message = doc.get("message")
    return ": %s %s" % (code or "", message or "") if (code or message) else ""
