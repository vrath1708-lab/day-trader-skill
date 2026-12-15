import csv
import datetime
import contextlib
import io
import json
import os
import tempfile
import unittest

from _load import load

import market_config

swing = load("trader-swing", "swing")


class SwingTest(unittest.TestCase):
    def setUp(self):
        self.old = market_config.current()
        self.config = market_config.configure({
            "market": "IN",
            "swing": {"min_history_bars": 200, "relative_strength_bars": 63},
        })
        self.now_local = datetime.datetime(2026, 12, 15, 17, 0)
        self.now_utc = market_config.to_utc(self.now_local, self.config)

    def tearDown(self):
        market_config.configure(self.old)

    def dates(self, count):
        out = []
        current = datetime.date(2026, 1, 1)
        while len(out) < count:
            if current.weekday() < 5:
                out.append(current)
            current += datetime.timedelta(days=1)
        return out

    def daily_series(self, count=240, slope=0.2, start=100):
        timestamps, opens, highs, lows, closes, volumes = [], [], [], [], [], []
        for index, day in enumerate(self.dates(count)):
            local = datetime.datetime.combine(day, datetime.time(9, 15))
            utc = market_config.to_utc(local, self.config)
            timestamps.append(int((utc - swing.EPOCH).total_seconds()))
            close = start + index * slope + (index % 7) * 0.05
            opens.append(close - 0.1)
            highs.append(close + 1)
            lows.append(close - 1)
            closes.append(close)
            volumes.append(1000 + index * 10)
        return {"t": timestamps, "o": opens, "h": highs, "l": lows, "c": closes, "v": volumes}

    def bars(self, series, timeframe="daily"):
        return swing.normalize_bars(series, "TEST", self.config, self.now_utc,
                                    self.now_local, timeframe)

    def test_india_benchmark_defaults_and_nested_config_overrides(self):
        self.assertEqual(self.config["swing"]["benchmark"], "^NSEI")
        bse = market_config.configure({"market": "IN", "exchange": "BSE",
                                       "swing": {"min_history_bars": 10}})
        self.assertEqual(bse["swing"]["benchmark"], "^BSESN")
        self.assertEqual(market_config.yahoo_symbol("INFY", bse), "INFY.BO")
        self.assertEqual(market_config.base_symbol("INFY.NS", bse), "INFY")
        self.assertEqual(bse["swing"]["min_history_bars"], 10)
        self.assertEqual(bse["swing"]["relative_strength_bars"], 63)
        custom = market_config.configure({"market": "IN", "swing": {
            "score_weights": {"trend": 0.4},
            "indicator_periods": {"rsi": 10},
        }})
        self.assertEqual(custom["swing"]["score_weights"]["trend"], 0.4)
        self.assertEqual(custom["swing"]["score_weights"]["momentum"], 0.2)
        self.assertEqual(custom["swing"]["indicator_periods"]["rsi"], 10)

    def test_daily_normalization_drops_incomplete_current_day_and_rejects_bad_ohlc(self):
        series = self.daily_series()
        last_day = self.now_local.date()
        utc = market_config.to_utc(datetime.datetime.combine(last_day, datetime.time(9, 15)),
                                   self.config)
        series["t"].append(int((utc - swing.EPOCH).total_seconds()))
        for field, value in (("o", 200), ("h", 201), ("l", 199), ("c", 200), ("v", 1000)):
            series[field].append(value)
        before_close = datetime.datetime(2026, 12, 15, 10, 0)
        self.assertEqual(len(swing.normalize_bars(
            series, "TEST", self.config, market_config.to_utc(before_close, self.config),
            before_close, "daily")), 240)
        series["l"][0] = series["h"][0] + 1
        with self.assertRaises(swing.SwingError):
            self.bars(series)

    def test_hourly_normalization_keeps_only_full_regular_session_bars(self):
        day = datetime.date(2026, 12, 14)
        starts = [datetime.time(9, 15), datetime.time(10, 15), datetime.time(11, 15),
                  datetime.time(12, 15), datetime.time(13, 15), datetime.time(14, 15),
                  datetime.time(15, 15)]
        series = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        for index, start in enumerate(starts):
            utc = market_config.to_utc(datetime.datetime.combine(day, start), self.config)
            series["t"].append(int((utc - swing.EPOCH).total_seconds()))
            series["o"].append(100 + index)
            series["h"].append(102 + index)
            series["l"].append(99 + index)
            series["c"].append(101 + index)
            series["v"].append(1000)
        self.assertEqual(len(self.bars(series, "1h")), 6)
        cutoff = datetime.datetime(2026, 12, 14, 10, 15)
        before_close = datetime.datetime(2026, 12, 14, 10, 14)
        self.assertEqual(len(swing.normalize_bars(
            series, "TEST", self.config, market_config.to_utc(cutoff, self.config),
            cutoff, "1h")), 1)
        self.assertEqual(len(swing.normalize_bars(
            series, "TEST", self.config, market_config.to_utc(before_close, self.config),
            before_close, "1h")), 0)
        series["t"][1] += 60
        with self.assertRaises(swing.SwingError):
            self.bars(series, "1h")

    def test_weekly_aggregation_excludes_an_open_week(self):
        as_of = datetime.datetime(2026, 12, 19, 12, 0)
        bars = swing.normalize_bars(
            self.daily_series(252), "TEST", self.config,
            market_config.to_utc(as_of, self.config), as_of, "daily")
        partial = swing.aggregate_weekly(
            bars, datetime.datetime(2026, 12, 16, 16, 0), self.config)
        complete = swing.aggregate_weekly(bars, as_of, self.config)
        self.assertLess(len(partial), len(complete))
        self.assertEqual(complete[-1]["date"].isocalendar()[1],
                         bars[-1]["date"].isocalendar()[1])

    def test_relative_strength_aligns_both_series_and_requires_history(self):
        stock = self.bars(self.daily_series(100, slope=0.5))
        benchmark = self.bars(self.daily_series(100, slope=0.2))
        self.assertGreater(swing.relative_strength(stock, benchmark, 63), 0)
        self.assertIsNone(swing.relative_strength(stock[:20], benchmark, 63))

    def test_score_is_transparent_and_fundamentals_are_optional(self):
        stock = self.bars(self.daily_series())
        benchmark = self.bars(self.daily_series(slope=0.1, start=200))
        settings = self.config["swing"]
        missing_fundamentals = swing.score_components(stock, benchmark, settings)
        self.assertEqual(missing_fundamentals["score_breakdown"]["fundamentals"], None)
        self.assertAlmostEqual(sum(missing_fundamentals["weights_used"].values()), 1.0)
        supplied = {"roe_pct": 20, "revenue_growth_yoy_pct": 10,
                    "debt_equity": 0.5, "pe_ratio": 20}
        with_fundamentals = swing.score_components(stock, benchmark, settings, supplied)
        self.assertEqual(with_fundamentals["score_breakdown"]["fundamentals"], 100.0)
        self.assertEqual(with_fundamentals["weights_used"]["fundamentals"], 0.1)
        loss_making = swing.score_components(
            stock, benchmark, settings, dict(supplied, pe_ratio=-5))
        self.assertEqual(loss_making["score_breakdown"]["fundamentals"], 75.0)

    def test_analysis_ranks_only_complete_stock_data_against_shared_benchmark(self):
        stocks = {"INFY": self.daily_series(), "MISSING": None}
        benchmark = {"^NSEI": self.daily_series(slope=0.1, start=200)}
        result = swing.analyze(stocks, ["INFY", "MISSING"], benchmark, self.config,
                               self.now_utc, self.now_local)
        self.assertEqual((result["universe"], result["fetched"], result["scanned"], result["failed"]),
                         (2, 1, 1, 1))
        self.assertEqual(result["candidates"][0]["symbol"], "INFY")
        self.assertEqual(result["failures"]["MISSING"], "no Yahoo chart data")
        self.assertEqual(result["candidates"][0]["fundamentals"]["status"], "unavailable")

    def test_sourced_fundamentals_are_fresh_validated_and_stale_is_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "fundamentals.csv")
            with open(path, "w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["symbol", "as_of", "source", "roe_pct", "pe_ratio"])
                writer.writerow(["INFY", "2026-10-01", "company annual report", "18.5", "24"])
                writer.writerow(["TCS", "2025-01-01", "company annual report", "20", "22"])
            values, source = swing.load_fundamentals(path, datetime.date(2026, 12, 15), 180)
            self.assertEqual(source, "fundamentals.csv")
            self.assertEqual(values["INFY"]["roe_pct"], 18.5)
            self.assertEqual(values["TCS"]["status"], "stale")

    def test_missing_benchmark_and_invalid_settings_fail_explicitly(self):
        settings = self.config["swing"]
        with self.assertRaises(swing.SwingError):
            swing.validate_swing_config(dict(self.config, swing=dict(settings, score_weights={})))
        with self.assertRaises(swing.SwingError):
            swing.analyze({}, ["INFY"], {}, self.config, self.now_utc, self.now_local)

    def test_offline_cli_runs_a_complete_research_scan_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture_dir = os.path.join(directory, "charts")
            os.makedirs(fixture_dir)
            series = self.daily_series()
            benchmark = self.daily_series(slope=0.1, start=200)
            for name, chart in (("INFY", series), ("^NSEI", benchmark)):
                response = {
                    "chart": {"result": [{
                        "meta": {"symbol": name},
                        "timestamp": chart["t"],
                        "indicators": {"quote": [{
                            "open": chart["o"], "high": chart["h"], "low": chart["l"],
                            "close": chart["c"], "volume": chart["v"],
                        }]},
                    }], "error": None},
                }
                with open(os.path.join(fixture_dir, name + ".json"), "w", encoding="utf-8") as stream:
                    json.dump(response, stream)
            config_path = os.path.join(directory, "config.json")
            with open(config_path, "w", encoding="utf-8") as stream:
                json.dump({"market": "IN", "swing": {"min_history_bars": 200}}, stream)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = swing.main([
                    "--config", config_path, "--symbols", "INFY", "--offline", fixture_dir,
                    "--as-of", "2026-12-15 17:00", "--no-write", "--json",
                ])
            self.assertEqual(result, 0)
            document = json.loads(output.getvalue())
            self.assertEqual(document["candidates"][0]["symbol"], "INFY")
            self.assertEqual(document["source"], "Yahoo Finance")
            self.assertIsNone(document["candidates"][0]["fundamentals"]["values"])
            sector_output = io.StringIO()
            with contextlib.redirect_stdout(sector_output):
                self.assertEqual(swing.main([
                    "--config", config_path, "--symbols", "INFY", "--offline", fixture_dir,
                    "--as-of", "2026-12-15 17:00", "--no-write", "--json", "--sector-rotation",
                ]), 0)
            sector_document = json.loads(sector_output.getvalue())
            sectors = sector_document["sector_rotation"]["sectors"]
            self.assertTrue(all(sector["status"] == "unavailable" for sector in sectors))
            self.assertTrue(all("offline data does not include" in sector["error"] for sector in sectors))

    def test_benchmark_chart_path_preserves_index_ticker_without_equity_suffix(self):
        path = swing.yahoo_chart_path("^NSEI", "1d", "2y", self.config)
        self.assertIn("%5ENSEI", path)
        self.assertNotIn(".NS", path)


if __name__ == "__main__":
    unittest.main()
