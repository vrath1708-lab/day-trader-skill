"""scripts/compare_providers.py on fixtures: missing bars, price and volume differences, a timestamp offset."""

import copy
import gzip
import io
import json
import os
import runpy
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import ROOT, FIX

cmp = runpy.run_path(os.path.join(ROOT, "scripts", "compare_providers.py"))

import market_config  # noqa: E402

INFY = os.path.join(FIX, "trader-india", "INFY.NS-60d5m.json.gz")


def infy():
    with gzip.open(INFY, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def quote(chart):
    return chart["chart"]["result"][0]["indicators"]["quote"][0]


def first_bar_with_close(chart):
    q = quote(chart)
    return next(i for i, c in enumerate(q["close"]) if c is not None)


class Compare(unittest.TestCase):
    def setUp(self):
        self.cfg = market_config.configure({"market": "IN"})

    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_identical_charts_have_no_differences(self):
        r = cmp["compare"](infy(), infy())
        self.assertEqual((r["only_a"], r["only_b"], r["price_diffs"], r["volume_diffs"]), ([], [], [], []))
        self.assertEqual(r["suggested_offset_seconds"], 0)
        self.assertEqual(r["step_seconds"], 300)
        self.assertGreater(r["common"], 4000)

    def test_missing_bars_on_each_side(self):
        a, b = infy(), infy()
        i = first_bar_with_close(a)
        quote(b)["close"][i] = None                      # b drops a bar (null close)
        ts = a["chart"]["result"][0]["timestamp"]
        del ts[-1]                                       # a loses its last bar
        for col in quote(a).values():
            del col[-1]
        r = cmp["compare"](a, b)
        self.assertEqual(len(r["only_a"]), 1)
        self.assertEqual(len(r["only_b"]), 1)

    def test_price_and_volume_differences_beyond_tolerance(self):
        a, b = infy(), infy()
        i = first_bar_with_close(a)
        quote(b)["close"][i] = quote(a)["close"][i] * 1.002       # 0.2% > 0.1% default
        quote(b)["high"][i + 1] = quote(a)["high"][i + 1] * 1.0005  # 0.05%: inside tolerance
        quote(b)["volume"][i + 2] = (quote(a)["volume"][i + 2] or 0) * 2 + 100
        r = cmp["compare"](a, b)
        self.assertEqual([d[1] for d in r["price_diffs"]], ["close"])
        self.assertEqual(len(r["volume_diffs"]), 1)

    def test_end_labelled_bars_show_as_an_offset(self):
        a, b = infy(), infy()
        b["chart"]["result"][0]["timestamp"] = [t + 300 for t in b["chart"]["result"][0]["timestamp"]]
        r = cmp["compare"](a, b)
        self.assertEqual(r["suggested_offset_seconds"], 300)
        lines = cmp["report"]("INFY", r, "yahoo", "other", self.cfg)
        self.assertTrue(any("TIMESTAMP OFFSET" in l and "-5 minutes" in l for l in lines), lines)

    def test_not_a_chart_is_an_error(self):
        with self.assertRaises(ValueError):
            cmp["compare"]({"x": 1}, infy())


class Cli(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def run_main(self, argv, fetch=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cmp["main"](argv, fetch=fetch)
        return code, out.getvalue(), err.getvalue()

    def test_file_mode_reports_and_says_report_only(self):
        with tempfile.TemporaryDirectory() as d:
            b = infy()
            quote(b)["close"][first_bar_with_close(b)] = None
            path = os.path.join(d, "other.json")
            with open(path, "w") as fh:
                json.dump(b, fh)
            code, out, err = self.run_main(["--a", INFY, "--b", path, "--symbol", "INFY",
                                            "--config", os.path.join(d, "none.json")])
        self.assertEqual(code, 0, err)
        self.assertIn("INFY: INFY.NS-60d5m.json.gz", out)
        self.assertIn("1 bars only in INFY.NS-60d5m.json.gz", out)
        self.assertIn("Report only", out)

    def test_live_mode_uses_both_named_providers(self):
        seen = []

        def fetch(name, symbol, interval, days, config):
            seen.append((name, symbol, interval, days))
            return infy()
        code, out, err = self.run_main(["--live", "--a", "yahoo", "--b", "angelone", "--symbols", "INFY",
                                        "--config", "none.json"], fetch=fetch)
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [("yahoo", "INFY", "5m", 5), ("angelone", "INFY", "5m", 5)])
        self.assertIn("No differences beyond tolerance", out)

    def test_live_mode_refuses_an_unknown_provider(self):
        code, _, err = self.run_main(["--live", "--a", "yahoo", "--b", "zerodha", "--symbols", "INFY",
                                      "--config", "none.json"], fetch=lambda *a: infy())
        self.assertEqual(code, 1)
        self.assertIn("got 'zerodha'", err)


if __name__ == "__main__":
    unittest.main()
