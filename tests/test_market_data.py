import csv
import datetime
import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest import mock

import market_config
import market_data


class CSVProvider(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.directory.name, "bars.csv")
        self.config = market_config.configure({"market": "IN"})

    def tearDown(self):
        self.directory.cleanup()
        market_config.configure({"market": "US"})

    def write(self, rows, fields=None):
        fields = fields or ["symbol", "timestamp", "open", "high", "low", "close", "volume"]
        with open(self.path, "w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def row(self, timestamp="2026-10-19 09:15", **changes):
        row = {
            "symbol": "RELIANCE.NS",
            "timestamp": timestamp,
            "open": "100",
            "high": "102",
            "low": "99",
            "close": "101",
            "volume": "50",
        }
        row.update(changes)
        return row

    def test_loads_sorted_nse_bars_and_preserves_provider_provenance(self):
        self.write([self.row("2026-10-19 09:20"), self.row()])
        result = market_data.LocalCSVProvider(self.path, self.config).fetch("reliance")
        chart = json.loads(result.text)["chart"]["result"][0]
        self.assertEqual(result.provider, "local_csv")
        self.assertEqual(result.metadata["provider"], "local_csv")
        self.assertEqual(result.metadata["fallback_used"], False)
        self.assertEqual(chart["meta"]["symbol"], "RELIANCE.NS")
        self.assertEqual(chart["meta"]["exchangeTimezoneName"], "Asia/Kolkata")
        self.assertEqual(len(chart["timestamp"]), 2)
        self.assertLess(chart["timestamp"][0], chart["timestamp"][1])

    def test_rejects_mismatched_symbols_duplicate_times_and_bad_ohlc(self):
        cases = [
            ([self.row(symbol="INFY.NS")], "expected RELIANCE"),
            ([self.row(), self.row()], "duplicate timestamp"),
            ([self.row(high="98")], "inconsistent OHLC"),
            ([self.row(timestamp="2026-10-19 09:16")], "5-minute grid"),
        ]
        for rows, message in cases:
            with self.subTest(message=message):
                self.write(rows)
                with self.assertRaises(market_data.ProviderError) as error:
                    market_data.LocalCSVProvider(self.path, self.config).fetch("RELIANCE")
                self.assertIn(message, str(error.exception))

    def test_requires_header_and_reports_missing_file(self):
        with self.assertRaises(market_data.ProviderError) as error:
            market_data.LocalCSVProvider(os.path.join(self.directory.name, "missing.csv"),
                                         self.config).fetch("RELIANCE")
        self.assertIn("does not exist", str(error.exception))
        with open(self.path, "w", encoding="utf-8") as stream:
            stream.write("symbol,timestamp\n")
        with self.assertRaises(market_data.ProviderError) as error:
            market_data.LocalCSVProvider(self.path, self.config).fetch("RELIANCE")
        self.assertIn("missing required columns", str(error.exception))


class ProviderChainTests(unittest.TestCase):
    class FailedProvider:
        name = "yahoo"

        def fetch(self, symbol):
            raise market_data.ProviderError("rate limited")

    class WorkingProvider:
        name = "local_csv"

        def fetch(self, symbol):
            return market_data.ProviderResult("local_csv", "chart", {"file": "bars.csv"})

    def test_fallback_is_opt_in_and_keeps_failure_diagnostics(self):
        result = market_data.ProviderChain([self.FailedProvider(), self.WorkingProvider()]).fetch("INFY")
        self.assertEqual(result.provider, "local_csv")
        self.assertTrue(result.metadata["fallback_used"])
        self.assertEqual(result.metadata["fallback_attempts"], ["yahoo: rate limited"])

    def test_provider_chain_reports_all_failures(self):
        with self.assertRaises(market_data.ProviderError) as error:
            market_data.ProviderChain([self.FailedProvider()]).fetch("INFY")
        self.assertIn("yahoo: rate limited", str(error.exception))


NOW_UTC = datetime.datetime(2026, 12, 15, 12, 0)   # 17:30 IST, after the close
TOKEN = "test-token-not-real"


def groww_body(candles, status="SUCCESS"):
    if status != "SUCCESS":
        return json.dumps({"status": status, "error": {"code": "GA004", "message": "bad symbol"}})
    return json.dumps({"status": "SUCCESS", "payload": {"candles": candles}})


class FakeOpener:
    """Stands in for the network: records each request and replays canned answers."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def params(self, index=0):
        query = urllib.parse.urlsplit(self.requests[index].full_url).query
        return dict(urllib.parse.parse_qsl(query))


def http_error(code, body=b""):
    return urllib.error.HTTPError(market_data.GROWW_CANDLES_URL, code, "error", {}, io.BytesIO(body))


class GrowwProvider(unittest.TestCase):
    def setUp(self):
        self.config = market_config.configure({"market": "IN", "data_provider": "groww"})
        self.sleeps = []

    def tearDown(self):
        market_config.configure({"market": "US"})

    def provider(self, opener, interval="60m", days=10, token=TOKEN, config=None):
        return market_data.GrowwProvider(interval, days, config or self.config, token=token,
                                         opener=opener, now_utc=NOW_UTC, sleep=self.sleeps.append)

    def chart(self, result):
        return json.loads(result.text)["chart"]["result"][0]

    def test_request_uses_the_documented_endpoint_headers_and_parameters(self):
        opener = FakeOpener(groww_body([["2026-12-14T09:15:00", 1500, 1510, 1495, 1505, 12000, None]]))
        result = self.provider(opener).fetch("INFY")
        request = opener.requests[0]
        self.assertEqual(request.full_url.split("?")[0], "https://api.groww.in/v1/historical/candles")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(request.get_header("X-api-version"), "1.0")
        self.assertEqual(request.get_header("Accept"), "application/json")
        params = opener.params()
        end = int((NOW_UTC - datetime.datetime(1970, 1, 1)).total_seconds())
        self.assertEqual(params, {
            "exchange": "NSE", "segment": "CASH", "groww_symbol": "NSE-INFY",
            "start_time": str(end - 10 * 86400), "end_time": str(end), "candle_interval": "1hour",
        })
        chart = self.chart(result)
        self.assertEqual(chart["meta"]["symbol"], "INFY.NS")
        self.assertEqual(chart["meta"]["dataGranularity"], "60m")
        # 09:15 IST is 03:45 UTC.
        self.assertEqual(chart["timestamp"],
                         [int((datetime.datetime(2026, 12, 14, 3, 45) -
                               datetime.datetime(1970, 1, 1)).total_seconds())])
        self.assertEqual(chart["indicators"]["quote"][0]["volume"], [12000.0])
        self.assertEqual(result.provider, "groww")
        self.assertEqual(result.metadata["requests"], 1)
        self.assertFalse(result.metadata["fallback_used"])

    def test_long_ranges_are_split_at_the_documented_maximum(self):
        opener = FakeOpener(groww_body([]))
        with self.assertRaisesRegex(market_data.ProviderError, "no candles"):
            self.provider(opener, interval="5m", days=60).fetch("INFY")
        self.assertEqual(len(opener.requests), 2)
        first, second = opener.params(0), opener.params(1)
        self.assertEqual(int(first["end_time"]) - int(first["start_time"]), 30 * 86400)
        self.assertEqual(int(second["start_time"]), int(first["end_time"]) + 1)
        self.assertEqual(first["candle_interval"], "5minute")
        self.assertEqual(self.sleeps, [market_data.GROWW_PAUSE])

    def test_identical_overlapping_candles_merge_and_conflicts_are_refused(self):
        candle = ["2026-12-14T09:15:00", 1500, 1510, 1495, 1505, 12000, None]
        opener = FakeOpener(groww_body([candle]), groww_body([candle]))
        result = self.provider(opener, interval="1d", days=200).fetch("INFY")
        self.assertEqual(len(self.chart(result)["timestamp"]), 1)
        changed = candle[:4] + [1506] + candle[5:]
        opener = FakeOpener(groww_body([candle]), groww_body([changed]))
        with self.assertRaisesRegex(market_data.ProviderError, "conflicting"):
            self.provider(opener, interval="1d", days=200).fetch("INFY")

    def test_missing_token_stops_before_any_request(self):
        opener = FakeOpener(groww_body([]))
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(market_data.ProviderError, "GROWW_ACCESS_TOKEN"):
                self.provider(opener, token=None).fetch("INFY")
        self.assertEqual(opener.requests, [])

    def test_token_is_read_from_the_environment(self):
        opener = FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 1, None]]))
        with mock.patch.dict(os.environ, {"GROWW_ACCESS_TOKEN": " env-token "}):
            self.provider(opener, token=None).fetch("INFY")
        self.assertEqual(opener.requests[0].get_header("Authorization"), "Bearer env-token")

    def test_rejected_token_explains_the_daily_expiry_without_echoing_it(self):
        body = json.dumps({"status": "FAILURE", "error": {"code": "GA005", "message": "expired"}}).encode()
        opener = FakeOpener(http_error(401, body))
        with self.assertRaises(market_data.ProviderError) as caught:
            self.provider(opener).fetch("INFY")
        message = str(caught.exception)
        self.assertIn("6:00 AM", message)
        self.assertIn("GA005", message)
        self.assertNotIn(TOKEN, message)

    def test_forbidden_points_at_the_subscription_not_the_token(self):
        body = json.dumps({"status": "FAILURE", "error": {
            "code": "403", "message": "Access forbidden for this request."}}).encode()
        with self.assertRaises(market_data.ProviderError) as caught:
            self.provider(FakeOpener(http_error(403, body))).fetch("INFY")
        message = str(caught.exception)
        self.assertIn("subscription", message)
        self.assertIn("Access forbidden", message)
        self.assertNotIn("6:00 AM", message)
        self.assertNotIn(TOKEN, message)

    def test_failure_status_is_an_error(self):
        opener = FakeOpener(groww_body(None, status="FAILURE"))
        with self.assertRaisesRegex(market_data.ProviderError, "FAILURE for NSE-INFY: GA004"):
            self.provider(opener).fetch("INFY")

    def test_rate_limit_waits_once_then_gives_up(self):
        good = groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 1, None]])
        opener = FakeOpener(http_error(429), good)
        self.provider(opener).fetch("INFY")
        self.assertEqual(self.sleeps, [market_data.GROWW_BACKOFF])
        self.sleeps.clear()
        opener = FakeOpener(http_error(429), http_error(429))
        with self.assertRaisesRegex(market_data.ProviderError, "HTTP 429"):
            self.provider(opener).fetch("INFY")
        self.assertEqual(len(opener.requests), 2)

    def test_network_failure_is_a_provider_error(self):
        opener = FakeOpener(urllib.error.URLError("offline"))
        with self.assertRaisesRegex(market_data.ProviderError, "could not reach Groww"):
            self.provider(opener).fetch("INFY")

    def test_close_labelled_intraday_candle_is_refused_not_guessed(self):
        opener = FakeOpener(groww_body([["2026-12-14T15:30:00", 1, 1, 1, 1, 1, None]]))
        with self.assertRaisesRegex(market_data.ProviderError, "start or end"):
            self.provider(opener, interval="5m", days=5).fetch("INFY")

    def test_a_candle_from_the_future_is_refused(self):
        late = (NOW_UTC + datetime.timedelta(days=1)).strftime("%Y-%m-%dT09:15:00")
        opener = FakeOpener(groww_body([[late, 1500, 1510, 1495, 1505, 1000, None]]))
        with self.assertRaisesRegex(market_data.ProviderError, "from the future"):
            self.provider(opener).fetch("INFY")

    def test_a_candle_before_the_open_is_refused(self):
        opener = FakeOpener(groww_body([["2026-12-14T09:00:00", 1500, 1510, 1495, 1505, 1000, None]]))
        with self.assertRaisesRegex(market_data.ProviderError, "before the 09:15 session open"):
            self.provider(opener).fetch("INFY")

    def test_offset_timestamps_match_exchange_local_ones(self):
        local = FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 1, None]]))
        offset = FakeOpener(groww_body([["2026-12-14T09:15:00+05:30", 1, 1, 1, 1, 1, None]]))
        self.assertEqual(self.chart(self.provider(local).fetch("INFY"))["timestamp"],
                         self.chart(self.provider(offset).fetch("INFY"))["timestamp"])

    def test_missing_prices_stay_missing_and_bad_ones_are_refused(self):
        opener = FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, None, None, None]]))
        quote = self.chart(self.provider(opener).fetch("INFY"))["indicators"]["quote"][0]
        self.assertEqual((quote["close"], quote["volume"]), ([None], [None]))
        for bad in (["2026-12-14T09:15:00", "1", 1, 1, 1, 1],
                    ["2026-12-14T09:15:00", 1, 1, 1],
                    [1765684500, 1, 1, 1, 1, 1]):
            with self.assertRaises(market_data.ProviderError):
                self.provider(FakeOpener(groww_body([bad]))).fetch("INFY")

    def test_symbols_follow_the_configured_exchange_and_documented_indices(self):
        self.assertEqual(market_data.groww_symbol("infy.ns", self.config), "NSE-INFY")
        self.assertEqual(market_data.groww_symbol("^NSEI", self.config), "NSE-NIFTY")
        self.assertEqual(market_data.groww_symbol("^BSESN", self.config), "BSE-SENSEX")
        with self.assertRaisesRegex(market_data.ProviderError, "no documented Groww symbol"):
            market_data.groww_symbol("^CNXIT", self.config)
        bse = market_config.configure({"market": "IN", "exchange": "BSE", "data_provider": "groww"})
        self.assertEqual(market_data.groww_symbol("RELIANCE", bse), "BSE-RELIANCE")
        opener = FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 1, None]]))
        result = self.provider(opener, config=bse).fetch("RELIANCE")
        self.assertEqual(opener.params()["exchange"], "BSE")
        self.assertEqual(self.chart(result)["meta"]["symbol"], "RELIANCE.BO")
        index = self.provider(FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 0, None]])))
        self.assertEqual(self.chart(index.fetch("^NSEI"))["meta"]["symbol"], "^NSEI")

    def test_us_market_and_unsupported_intervals_are_refused(self):
        with self.assertRaisesRegex(market_data.ProviderError, "only for market 'IN'"):
            market_data.groww_symbol("AAPL", market_config.configure({"market": "US"}))
        for interval, days in (("15m", 10), ("60m", 0), ("60m", True)):
            with self.assertRaises(market_data.ProviderError):
                market_data.GrowwProvider(interval, days, self.config)

    def test_one_minute_candles_and_lookback_to_a_day(self):
        opener = FakeOpener(groww_body([["2026-12-14T09:15:00", 1, 1, 1, 1, 1, None]]))
        self.provider(opener, interval="1m", days=4).fetch("INFY")
        self.assertEqual(opener.params()["candle_interval"], "1minute")
        today = datetime.date(2026, 12, 15)
        self.assertEqual(market_data.groww_days_back(today, today), 1)
        self.assertEqual(market_data.groww_days_back(datetime.date(2026, 12, 12), today), 4)
        self.assertEqual(market_data.groww_days_back(datetime.date(2026, 12, 16), today), 1)

    def test_period_days(self):
        self.assertEqual([market_data.period_days(p) for p in ("60d", "6mo", "2y")], [60, 186, 732])
        for bad in ("", "0d", "6w", None):
            with self.assertRaises(market_data.ProviderError):
                market_data.period_days(bad)


class DataProviderConfig(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_yahoo_is_the_default(self):
        self.assertEqual(market_data.selected_provider(market_config.configure({"market": "IN"})), "yahoo")

    def test_groww_is_india_only_and_names_are_checked(self):
        self.assertEqual(market_data.selected_provider(
            market_config.configure({"market": "IN", "data_provider": "groww"})), "groww")
        with self.assertRaisesRegex(market_config.MarketConfigError, "only for market 'IN'"):
            market_config.configure({"market": "US", "data_provider": "groww"})
        with self.assertRaisesRegex(market_config.MarketConfigError, "data_provider must be one of"):
            market_config.configure({"market": "IN", "data_provider": "zerodha"})


if __name__ == "__main__":
    unittest.main()
