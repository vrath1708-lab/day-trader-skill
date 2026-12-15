"""Historical market-data provider helpers. Standard library only."""

import csv
import datetime
import json
import math
import os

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
            return ProviderResult(result.provider, result.text, metadata)
        raise ProviderError("no historical data provider returned data for %s (%s)"
                            % (symbol, "; ".join(failures)))
