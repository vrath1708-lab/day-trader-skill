"""Historical market-data provider helpers. Standard library only."""

import csv
import datetime
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import market_config

EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
INTERVAL_SECONDS = 300


class ProviderError(ValueError):
    """A provider could not return validated historical data."""


class ProviderResult:
    def __init__(self, provider, text, metadata=None):
        self.provider = provider
        self.text = text
        self.metadata = dict(metadata or {})


class LocalCSVProvider:
    """Load exact 5-minute OHLCV rows from a user-supplied CSV file.

    Required columns are symbol, timestamp, open, high, low, close, and volume.
    Naive timestamps are interpreted in the selected market timezone; timestamps
    with an offset are converted to UTC.
    """

    name = "local_csv"

    def __init__(self, path, config=None):
        self.path = os.path.abspath(path)
        self.config = config or market_config.current()

    def fetch(self, symbol):
        if not os.path.isfile(self.path):
            raise ProviderError("local CSV file does not exist: %s" % self.path)
        wanted = market_config.base_symbol(symbol, self.config)
        expected_symbols = {
            wanted,
            market_config.yahoo_symbol(wanted, self.config).upper(),
        }
        rows = []
        seen_timestamps = set()
        try:
            with open(self.path, "r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames:
                    raise ProviderError("local CSV is empty or has no header: %s" % self.path)
                if any(not isinstance(name, str) or not name.strip() for name in reader.fieldnames):
                    raise ProviderError("local CSV has an empty column name")
                columns = [name.strip().lower() for name in reader.fieldnames]
                if len(columns) != len(set(columns)):
                    raise ProviderError("local CSV has duplicate column names")
                reader.fieldnames = columns
                required = ("symbol", "timestamp", "open", "high", "low", "close", "volume")
                missing = [name for name in required if name not in columns]
                if missing:
                    raise ProviderError("local CSV is missing required columns: %s" % ", ".join(missing))

                for line_number, row in enumerate(reader, 2):
                    row_symbol = str(row.get("symbol") or "").strip().upper()
                    if row_symbol not in expected_symbols:
                        raise ProviderError("local CSV line %d has symbol %r, expected %s"
                                            % (line_number, row_symbol, wanted))
                    timestamp = self._timestamp(row.get("timestamp"), line_number)
                    if timestamp in seen_timestamps:
                        raise ProviderError("local CSV has a duplicate timestamp on line %d" % line_number)
                    seen_timestamps.add(timestamp)
                    values = {}
                    for column in ("open", "high", "low", "close", "volume"):
                        try:
                            values[column] = float(row.get(column, ""))
                        except (TypeError, ValueError):
                            raise ProviderError("local CSV line %d has an invalid %s value"
                                                % (line_number, column))
                        if not math.isfinite(values[column]):
                            raise ProviderError("local CSV line %d has a non-finite %s value"
                                                % (line_number, column))
                    prices = [values[column] for column in ("open", "high", "low", "close")]
                    if (min(prices) <= 0 or values["low"] > min(prices) or
                            values["high"] < max(prices)):
                        raise ProviderError("local CSV line %d has inconsistent OHLC prices" % line_number)
                    if values["volume"] < 0:
                        raise ProviderError("local CSV line %d has negative volume" % line_number)
                    rows.append((timestamp, values))
        except (OSError, UnicodeError) as exc:
            raise ProviderError("could not read local CSV %s: %s" % (self.path, exc))
        except csv.Error as exc:
            raise ProviderError("could not parse local CSV %s: %s" % (self.path, exc))

        if not rows:
            raise ProviderError("local CSV contains no rows for %s" % wanted)

        rows.sort(key=lambda item: item[0])
        yahoo_symbol = market_config.yahoo_symbol(wanted, self.config)
        result = {
            "meta": {
                "symbol": yahoo_symbol,
                "dataGranularity": "5m",
                "exchangeTimezoneName": self.config["timezone"],
            },
            "timestamp": [timestamp for timestamp, _ in rows],
            "indicators": {
                "quote": [{
                    column: [values[column] for _, values in rows]
                    for column in ("open", "high", "low", "close", "volume")
                }]
            },
        }
        return ProviderResult(
            self.name,
            json.dumps({"chart": {"result": [result], "error": None}}),
            {"provider": self.name, "file": os.path.basename(self.path), "fallback_used": False},
        )

    def _timestamp(self, value, line_number):
        text = str(value or "").strip()
        if not text:
            raise ProviderError("local CSV line %d has no timestamp" % line_number)
        try:
            parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise ProviderError("local CSV line %d has an invalid ISO timestamp" % line_number)
        if parsed.microsecond:
            raise ProviderError("local CSV line %d timestamp must have whole-second precision" % line_number)
        if parsed.tzinfo is None:
            parsed = market_config.to_utc(parsed, self.config)
        else:
            parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        seconds = int((parsed.replace(tzinfo=datetime.timezone.utc) - EPOCH).total_seconds())
        if seconds % INTERVAL_SECONDS:
            raise ProviderError("local CSV line %d timestamp is not on the 5-minute grid" % line_number)
        return seconds


class ProviderChain:
    """Try providers in order and preserve failed-provider diagnostics."""

    def __init__(self, providers):
        self.providers = list(providers)
        if not self.providers:
            raise ProviderError("no historical data providers are configured")

    def fetch(self, symbol):
        failures = []
        for provider in self.providers:
            try:
                result = provider.fetch(symbol)
            except ProviderError as exc:
                failures.append("%s: %s" % (getattr(provider, "name", "provider"), exc))
                continue
            metadata = dict(result.metadata)
            metadata["provider"] = result.provider
            metadata["fallback_used"] = bool(failures)
            if failures:
                metadata["fallback_attempts"] = failures
                print("FALLBACK: %s data came from %s because %s"
                      % (symbol, result.provider, "; ".join(failures)), file=sys.stderr)
            FETCH_LOG.append((str(symbol), result.provider,
                              failures[0].split(":", 1)[0] if failures else None,
                              "; ".join(failures) or None))
            return ProviderResult(result.provider, result.text, metadata)
        raise ProviderError("no historical data provider returned data for %s (%s)"
                            % (symbol, "; ".join(failures)))


# ---------------------------------------------------------------- Groww (India, read-only candles)

GROWW_CANDLES_URL = "https://api.groww.in/v1/historical/candles"
GROWW_TOKEN_ENV = "GROWW_ACCESS_TOKEN"
GROWW_PAUSE = 0.25        # seconds between requests; Groww publishes no historical rate limit
GROWW_BACKOFF = 5.0       # seconds to wait once after an HTTP 429
# Yahoo-style interval -> (Groww candle_interval, bar seconds or None for daily,
# Groww's documented maximum days per request).
GROWW_INTERVALS = {
    "1m": ("1minute", 60, 30),
    "5m": ("5minute", 300, 30),
    "60m": ("1hour", 3600, 180),
    "1d": ("1day", None, 180),
}
# Only index symbols shown in Groww's documentation examples are mapped.
GROWW_INDEX_SYMBOLS = {"^NSEI": "NSE-NIFTY", "^BSESN": "BSE-SENSEX"}


_OVERRIDE = {"provider": None}
FETCH_LOG = []          # (symbol, provider, fallback_from or None, reason or None), one per fetch this run


def selected_provider(config=None):
    """The historical-data provider for this run: --provider if given, else data_provider (default 'yahoo').

    A --provider given to start_run is checked here against the run's market (the config is
    loaded after start_run), so an India-only provider stops a US run with ProviderError."""
    cfg = config or market_config.current()
    name = _OVERRIDE["provider"]
    if name:
        try:
            market_config.check_provider(name, cfg.get("market"), "--provider")
        except market_config.MarketConfigError as exc:
            raise ProviderError(str(exc))
        return name
    return cfg.get("data_provider", "yahoo")


def set_provider_override(name, config=None):
    """Apply a --provider value; an unknown or wrong-market name stops with ProviderError."""
    if name is None:
        _OVERRIDE["provider"] = None
        return None
    cfg = config or market_config.current()
    try:
        market_config.check_provider(name, cfg.get("market"), "--provider")
    except market_config.MarketConfigError as exc:
        raise ProviderError(str(exc))
    _OVERRIDE["provider"] = name
    return name


def add_provider_argument(parser):
    """Add --provider to a parser and to every subcommand parser it has.

    The subcommand copies default to argparse.SUPPRESS, so a --provider given before the
    subcommand is not overwritten by the subcommand's default: either placement works."""
    import argparse
    targets = [parser]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            targets.extend(action.choices.values())
    for target in targets:
        if any("--provider" in a.option_strings for a in target._actions):
            continue
        target.add_argument("--provider", choices=market_config.DATA_PROVIDERS,
                            default=None if target is parser else argparse.SUPPRESS,
                            help="data provider for this run, overriding data_provider in the config "
                                 "(%s); an India-only provider refuses other markets"
                                 % ", ".join(market_config.DATA_PROVIDERS))
    return parser


def start_run(args=None):
    """Start one tool run: apply --provider (or clear it) and empty FETCH_LOG.

    The name must be a known provider (ProviderError otherwise). Its market check runs in
    selected_provider, against the config the tool loads after this call, so an India-only
    provider in a US run stops before any request instead of being tried."""
    del FETCH_LOG[:]
    name = getattr(args, "provider", None) if args is not None else None
    if name is not None and name not in market_config.DATA_PROVIDERS:
        _OVERRIDE["provider"] = None
        raise ProviderError("--provider must be one of: %s (got %r)"
                            % (", ".join(market_config.DATA_PROVIDERS), name))
    _OVERRIDE["provider"] = name


def broker_provider(interval, lookback_days, config=None, name=None):
    """A provider object for a non-Yahoo source, or None when the source is Yahoo (each tool
    keeps its own Yahoo request code)."""
    cfg = config or market_config.current()
    name = name or selected_provider(cfg)
    if name == "groww":
        return GrowwProvider(interval, lookback_days, cfg)
    if name == "angelone":
        import market_angelone
        return market_angelone.AngelOneProvider(interval, lookback_days, cfg)
    if name == "yahoo":
        return None
    raise ProviderError("unknown data provider %r" % name)


def fetch_text(symbol, interval, lookback_days, yahoo_fetch, config=None, warn=None, yahoo_errors=()):
    """One symbol's whole chart from the selected provider, with the optional fallback chain.

    yahoo_fetch() is the calling tool's own Yahoo request (returns chart text); the
    error classes it raises go in yahoo_errors.
    The fallback order (data_fallback, empty by default) is tried only when the
    provider before it fails; each fallback is written to warn (stderr by
    default) and recorded in FETCH_LOG and in the result's metadata. One
    symbol's series always comes from exactly one provider: results are never
    spliced together.
    """
    cfg = config or market_config.current()
    chain = [selected_provider(cfg)] + [n for n in (cfg.get("data_fallback") or []) if n != selected_provider(cfg)]
    warn = warn or (lambda line: print(line, file=sys.stderr))
    errors = []
    for name in chain:
        try:
            provider = broker_provider(interval, lookback_days, cfg, name)
            if provider is None:
                result = ProviderResult("yahoo", yahoo_fetch(), {"provider": "yahoo"})
            else:
                result = provider.fetch(symbol)
        except (ProviderError,) + tuple(yahoo_errors) as exc:
            if not chain[1:] and not isinstance(exc, ProviderError):
                raise                     # no fallback configured: the tool's own error, unchanged
            errors.append((name, str(exc)))
            continue
        fallback_from = errors[0][0] if errors else None
        reason = "; ".join("%s: %s" % e for e in errors) if errors else None
        result.metadata.update({"provider": name, "fallback_used": bool(errors),
                                "fallback_from": fallback_from, "fallback_reason": reason})
        if errors:
            warn("FALLBACK: %s data came from %s because %s" % (symbol, name, reason))
        FETCH_LOG.append((str(symbol), name, fallback_from, reason))
        return result
    if len(errors) == 1:
        raise ProviderError(errors[0][1])
    raise ProviderError("every provider failed for %s: %s" % (symbol, "; ".join("%s: %s" % e for e in errors)))



PROVIDER_LABELS = {"groww": "Groww Trade API", "angelone": "Angel One SmartAPI"}


def provider_for(symbol):
    """The provider that last served `symbol` in this run (from FETCH_LOG), or None."""
    want = str(symbol or "").upper()
    for sym, name, _, _ in reversed(FETCH_LOG):
        if str(sym).upper() == want:
            return name
    return None


def source_label(yahoo_label, config=None):
    """What supplied this run's data: the providers in FETCH_LOG, else the selected one."""
    used = []
    for _, name, _, _ in FETCH_LOG:
        if name not in used:
            used.append(name)
    names = used or [selected_provider(config)]
    return " + ".join(PROVIDER_LABELS.get(n, yahoo_label) for n in names)


def provider_summary(log=None):
    """One line on which providers supplied this run's data, flagging fallbacks and a mix."""
    log = FETCH_LOG if log is None else log
    if not log:
        return None
    counts = {}
    for _, name, _, _ in log:
        counts[name] = counts.get(name, 0) + 1
    parts = ["%s %d" % (name, n) for name, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    line = "Data providers: " + ", ".join(parts) + "."
    fell = [sym for sym, _, src, _ in log if src]
    if fell:
        line += " FALLBACK used for %s." % ", ".join(fell[:10]) + (" ..." if len(fell) > 10 else "")
    if len(counts) > 1:
        line += " MIXED PROVIDERS: compare these charts with care (each chart is from one provider)."
    return line


def period_days(period):
    """A Yahoo-style range ('60d', '6mo', '2y') -> calendar days to request."""
    match = re.match(r"^\s*(\d+)\s*(d|mo|y)\s*$", str(period or ""))
    if not match or int(match.group(1)) < 1:
        raise ProviderError("cannot convert period %r to a date range (use e.g. 60d, 6mo, 2y)" % period)
    count, unit = int(match.group(1)), match.group(2)
    return count * {"d": 1, "mo": 31, "y": 366}[unit]


def groww_days_back(day, today):
    """Lookback (calendar days, at least 1) that reaches back to the session of `day`."""
    return max(1, (today - day).days + 1)


def groww_symbol(symbol, config=None):
    """Groww symbol for a stock or a documented index: NSE-INFY, BSE-RELIANCE, NSE-NIFTY."""
    cfg = config or market_config.current()
    if cfg.get("market") != "IN":
        raise ProviderError("Groww data is available only for market 'IN'")
    text = str(symbol or "").strip().upper()
    if text.startswith("^"):
        mapped = GROWW_INDEX_SYMBOLS.get(text)
        if not mapped:
            raise ProviderError("no documented Groww symbol for index %s" % text)
        return mapped
    try:
        base = market_config.base_symbol(text, cfg)
    except market_config.MarketConfigError as exc:
        raise ProviderError(str(exc))
    return "%s-%s" % (cfg["exchange"], base)


class GrowwProvider:
    """Read-only historical candles from Groww's Trade API, as Yahoo-shaped chart JSON.

    Uses GET /v1/historical/candles with an access token from the
    GROWW_ACCESS_TOKEN environment variable. Only market-data endpoints are
    called; this class has no order capability. Groww's documentation does not
    state the candle timezone or whether a candle is labelled by its start;
    timestamps without an offset are read as exchange-local (IST) candle
    starts, and a candle labelled at or after the session close is refused
    rather than guessed at.
    """

    name = "groww"

    def __init__(self, interval="5m", lookback_days=60, config=None, token=None,
                 opener=None, now_utc=None, sleep=None):
        if interval not in GROWW_INTERVALS:
            raise ProviderError("Groww provider does not support interval %r" % interval)
        if isinstance(lookback_days, bool) or not isinstance(lookback_days, int) or lookback_days < 1:
            raise ProviderError("Groww lookback must be a positive number of days")
        self.interval = interval
        self.lookback_days = lookback_days
        self.config = config or market_config.current()
        self._token = token
        self._opener = opener or self._urlopen
        self._now_utc = now_utc
        self._sleep = sleep or time.sleep

    def _access_token(self):
        token = self._token if self._token is not None else os.environ.get(GROWW_TOKEN_ENV, "")
        token = token.strip()
        if not token:
            raise ProviderError("set the %s environment variable to a Groww access token "
                                "(tokens expire daily at 6:00 AM)" % GROWW_TOKEN_ENV)
        return token

    @staticmethod
    def _urlopen(request, timeout=20):
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")

    def _request(self, params, token):
        url = GROWW_CANDLES_URL + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={
            "Accept": "application/json",
            "Authorization": "Bearer " + token,
            "X-API-VERSION": "1.0",
        })
        for attempt in (0, 1):
            try:
                return self._opener(request)
            except urllib.error.HTTPError as exc:
                detail = self._error_detail(exc)
                if exc.code == 429 and attempt == 0:
                    self._sleep(GROWW_BACKOFF)
                    continue
                if exc.code == 401:
                    raise ProviderError("Groww rejected the access token (HTTP 401%s); tokens expire "
                                        "daily at 6:00 AM" % detail)
                if exc.code == 403:
                    # Seen live with a valid token whose account could read /v1/user/detail:
                    # Groww refuses historical candles without an active Trading API subscription.
                    raise ProviderError("Groww refused historical candles for %s (HTTP 403%s); the token "
                                        "may be valid. Check that the Groww Trading API subscription "
                                        "is active" % (params["groww_symbol"], detail))
                raise ProviderError("Groww answered HTTP %d for %s%s"
                                    % (exc.code, params["groww_symbol"], detail))
            except urllib.error.URLError as exc:
                raise ProviderError("could not reach Groww: %s" % exc.reason)
            except OSError as exc:
                raise ProviderError("could not reach Groww: %s" % exc)
        raise ProviderError("Groww is rate limiting (HTTP 429); wait and try again")

    @staticmethod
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
            error = json.loads(body).get("error") or {}
        except (ValueError, AttributeError):
            return ""
        code, message = error.get("code"), error.get("message")
        return ": %s %s" % (code or "", message or "") if (code or message) else ""

    def _parse_payload(self, text, groww_name):
        try:
            document = json.loads(text)
        except ValueError:
            raise ProviderError("Groww returned something that is not JSON for %s" % groww_name)
        if not isinstance(document, dict):
            raise ProviderError("Groww returned an unexpected document for %s" % groww_name)
        if document.get("status") != "SUCCESS":
            error = document.get("error") or {}
            raise ProviderError("Groww returned %s for %s: %s %s"
                                % (document.get("status"), groww_name,
                                   error.get("code", ""), error.get("message", "")))
        candles = (document.get("payload") or {}).get("candles")
        if not isinstance(candles, list):
            raise ProviderError("Groww response for %s has no candles list" % groww_name)
        return candles

    def _timestamp(self, value, groww_name):
        if not isinstance(value, str) or not value.strip():
            raise ProviderError("Groww candle for %s has a missing or non-text timestamp" % groww_name)
        try:
            parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ProviderError("Groww candle for %s has an unreadable timestamp %r" % (groww_name, value))
        if parsed.microsecond:
            raise ProviderError("Groww candle for %s has a sub-second timestamp" % groww_name)
        if parsed.tzinfo is None:
            local = parsed
            utc = market_config.to_utc(parsed, self.config)
        else:
            utc = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            local = market_config.to_local(utc, self.config)
        now = self._now_utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if utc > now:
            raise ProviderError("Groww candle for %s is dated %s, after the request time: refusing data from "
                                "the future" % (groww_name, local.isoformat(sep=" ")))
        bar_seconds = GROWW_INTERVALS[self.interval][1]
        if bar_seconds:
            bounds = market_config.session(local.date(), self.config)
            if bounds is not None and local.time() < bounds[0]:
                raise ProviderError("Groww candle for %s is labelled %s, before the %s session open; refusing "
                                    "to guess what it covers" % (groww_name, local.isoformat(sep=" "),
                                                                 bounds[0].strftime("%H:%M")))
            if bounds is not None and local.time() >= bounds[1]:
                raise ProviderError(
                    "Groww candle for %s is labelled %s, at or after the %s session close; "
                    "refusing to guess whether candles are labelled by start or end"
                    % (groww_name, local.isoformat(sep=" "), bounds[1].strftime("%H:%M")))
        return int((utc.replace(tzinfo=datetime.timezone.utc) - EPOCH).total_seconds())

    @staticmethod
    def _price(value, label, groww_name):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ProviderError("Groww candle for %s has an invalid %s" % (groww_name, label))
        return float(value)

    def fetch(self, symbol):
        groww_name = groww_symbol(symbol, self.config)
        token = self._access_token()
        candle_interval, _, max_days = GROWW_INTERVALS[self.interval]
        now = self._now_utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        end = int((now.replace(tzinfo=datetime.timezone.utc) - EPOCH).total_seconds())
        start = end - self.lookback_days * 86400
        rows = {}
        window_start, requests = start, 0
        while window_start < end:
            window_end = min(end, window_start + max_days * 86400)
            if requests:
                self._sleep(GROWW_PAUSE)
            text = self._request({
                "exchange": groww_name.split("-", 1)[0],
                "segment": "CASH",
                "groww_symbol": groww_name,
                "start_time": str(window_start),
                "end_time": str(window_end),
                "candle_interval": candle_interval,
            }, token)
            requests += 1
            for candle in self._parse_payload(text, groww_name):
                if not isinstance(candle, list) or len(candle) < 6:
                    raise ProviderError("Groww candle for %s is not [time, open, high, low, close, "
                                        "volume, ...]" % groww_name)
                stamp = self._timestamp(candle[0], groww_name)
                values = tuple(self._price(candle[index], label, groww_name)
                               for index, label in enumerate(("open", "high", "low", "close", "volume"), 1))
                if stamp in rows and rows[stamp] != values:
                    raise ProviderError("Groww returned conflicting candles for %s at %s"
                                        % (groww_name, candle[0]))
                rows[stamp] = values
            window_start = window_end + 1
        if not rows:
            raise ProviderError("Groww returned no candles for %s" % groww_name)
        stamps = sorted(rows)
        text_symbol = (str(symbol).strip().upper() if str(symbol).strip().startswith("^")
                       else market_config.yahoo_symbol(market_config.base_symbol(symbol, self.config),
                                                       self.config))
        result = {
            "meta": {
                "symbol": text_symbol,
                "dataGranularity": self.interval,
                "exchangeTimezoneName": self.config["timezone"],
            },
            "timestamp": stamps,
            "indicators": {"quote": [{
                column: [rows[stamp][index] for stamp in stamps]
                for index, column in enumerate(("open", "high", "low", "close", "volume"))
            }]},
        }
        return ProviderResult(self.name, json.dumps({"chart": {"result": [result], "error": None}}), {
            "provider": self.name,
            "groww_symbol": groww_name,
            "interval": candle_interval,
            "requests": requests,
            "timestamp_basis": "documented timezone not stated; offset-free times read as exchange-local",
            "fallback_used": False,
        })
