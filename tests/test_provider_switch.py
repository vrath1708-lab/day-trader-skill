"""--provider works before or after the subcommand, and an India-only provider is refused in US mode."""

import argparse
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load
import market_config
import market_data

scan = load("trader-scanner", "scan")


def parser_with_subcommand():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("check").add_argument("symbol")
    sub.add_parser("watch")
    market_data.add_provider_argument(ap)
    return ap


class ProviderPlacement(unittest.TestCase):
    def tearDown(self):
        market_data.start_run(None)
        market_config.configure({"market": "US"})

    def test_provider_before_the_subcommand_is_kept(self):
        args = parser_with_subcommand().parse_args(["--provider", "angelone", "check", "INFY"])
        self.assertEqual(args.provider, "angelone")

    def test_provider_after_the_subcommand_is_kept(self):
        args = parser_with_subcommand().parse_args(["check", "INFY", "--provider", "groww"])
        self.assertEqual(args.provider, "groww")

    def test_no_provider_is_none(self):
        args = parser_with_subcommand().parse_args(["watch"])
        self.assertIsNone(args.provider)

    def test_parser_without_subcommands(self):
        ap = argparse.ArgumentParser()
        market_data.add_provider_argument(ap)
        self.assertEqual(ap.parse_args(["--provider", "groww"]).provider, "groww")
        self.assertIsNone(ap.parse_args([]).provider)

    def test_start_run_applies_a_leading_provider(self):
        args = parser_with_subcommand().parse_args(["--provider", "angelone", "watch"])
        market_data.start_run(args)
        self.assertEqual(market_data.selected_provider(market_config.configure({"market": "IN"})), "angelone")


class ProviderMarketCheck(unittest.TestCase):
    def tearDown(self):
        market_data.start_run(None)
        market_config.configure({"market": "US"})

    def test_india_only_provider_from_start_run_is_refused_in_us_mode(self):
        class A:
            provider = "groww"
        market_data.start_run(A())
        us = market_config.configure({"market": "US"})
        with self.assertRaises(market_data.ProviderError) as ctx:
            market_data.selected_provider(us)
        self.assertIn("only for market 'IN'", str(ctx.exception))
        self.assertEqual(market_data.selected_provider(market_config.configure({"market": "IN"})), "groww")

    def test_fetch_text_refuses_before_any_request(self):
        class A:
            provider = "angelone"
        market_data.start_run(A())
        called = []
        with self.assertRaises(market_data.ProviderError):
            market_data.fetch_text("AAPL", "5m", 1, lambda: called.append(1) or "{}",
                                   market_config.configure({"market": "US"}))
        self.assertEqual(called, [])


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


class ScannerProviderSwitch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old_provider, self.old_sleep, self.old_get = market_data.GrowwProvider, scan.SLEEP, scan.yahoo_get
        self.built = []
        scan.SLEEP = lambda s: None

        def no_yahoo(_path):
            raise AssertionError("Yahoo must not be called")
        scan.yahoo_get = no_yahoo
        built = self.built

        class FakeGroww:
            def __init__(self, interval, days, *args, **kwargs):
                built.append(interval)

            def fetch(self, symbol):
                raise market_data.ProviderError("Groww refused historical candles (HTTP 403)")
        market_data.GrowwProvider = FakeGroww

    def tearDown(self):
        market_data.GrowwProvider, scan.SLEEP, scan.yahoo_get = self.old_provider, self.old_sleep, self.old_get
        market_data.start_run(None)
        market_config.configure({"market": "US"})
        shutil.rmtree(self.d, ignore_errors=True)

    def config(self, values):
        path = os.path.join(self.d, "config.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(values, fh)
        return path

    def test_scan_provider_before_the_subcommand_uses_that_provider(self):
        cfg = self.config({"market": "IN"})
        code, text, err = run(["--provider", "groww", "daily", "--config", cfg, "--symbols", "INFY",
                               "--now", "2026-12-15 17:00", "--no-write"])
        self.assertEqual(self.built, ["1d"])           # Groww was asked, Yahoo never
        self.assertEqual(code, 1)

    def test_scan_india_only_provider_in_us_mode_fails_loudly(self):
        cfg = self.config({"market": "US"})
        code, text, err = run(["daily", "--config", cfg, "--symbols", "AAPL", "--provider", "groww",
                               "--now", "2026-12-15 17:00", "--no-write"])
        self.assertEqual(code, 1)
        self.assertIn("only for market 'IN'", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.built, [])


class SwingProviderSwitch(unittest.TestCase):
    def tearDown(self):
        market_data.start_run(None)
        market_config.configure({"market": "US"})

    def test_swing_india_only_provider_in_us_mode_fails_loudly(self):
        swing = load("trader-swing", "swing")
        with tempfile.TemporaryDirectory() as directory:
            cfg = os.path.join(directory, "config.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"market": "US"}, fh)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = swing.main(["--provider", "groww", "--config", cfg, "--symbols", "AAPL",
                                   "--offline", os.path.join(directory, "none"), "--no-write"])
        self.assertEqual(code, 1)
        self.assertIn("only for market 'IN'", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
