import csv
import json
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
