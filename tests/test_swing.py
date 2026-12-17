import csv
import datetime
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from _load import load

import market_config
import market_data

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
        # off the 60-minute grid (like Yahoo's live tick): skipped as the SKILL says, never a candle
        rows = self.bars(series, "1h")
        self.assertEqual(len(rows), 5)
        self.assertNotIn(series["t"][1], [row["timestamp"] for row in rows])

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

    def test_groww_provider_feeds_the_scan_and_yahoo_is_not_called(self):
        charts = {"INFY": self.daily_series(), "^NSEI": self.daily_series(slope=0.1, start=200)}
        built = []

        class FakeGroww:
            def __init__(self, interval, days, config):
                built.append((interval, days, config.get("data_provider")))

            def fetch(self, symbol):
                if symbol not in charts:
                    raise market_data.ProviderError("no documented Groww symbol for index %s" % symbol)
                chart = charts[symbol]
                text = json.dumps({"chart": {"result": [{
                    "meta": {"symbol": symbol}, "timestamp": chart["t"],
                    "indicators": {"quote": [{"open": chart["o"], "high": chart["h"], "low": chart["l"],
                                              "close": chart["c"], "volume": chart["v"]}]},
                }], "error": None}})
                return market_data.ProviderResult("groww", text, {"provider": "groww"})

        def no_yahoo(*_args, **_kwargs):
            raise AssertionError("Yahoo must not be called when Groww is configured")

        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.json")
            with open(config_path, "w", encoding="utf-8") as stream:
                json.dump({"market": "IN", "data_provider": "groww",
                           "swing": {"min_history_bars": 200}}, stream)
            output = io.StringIO()
            with mock.patch.object(market_data, "GrowwProvider", FakeGroww), \
                    mock.patch.object(swing._SCANNER, "yahoo_get", no_yahoo), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                result = swing.main([
                    "--config", config_path, "--symbols", "INFY", "--as-of", "2026-12-15 17:00",
                    "--no-write", "--json", "--sector-rotation",
                ])
            self.assertEqual(result, 0)
            document = json.loads(output.getvalue())
            self.assertEqual(document["source"], "Groww Trade API")
            self.assertIn("Groww", document["notes"][0])
            self.assertEqual(document["candidates"][0]["symbol"], "INFY")
            self.assertIn(("1d", 732, "groww"), built)
            sectors = document["sector_rotation"]["sectors"]
            self.assertTrue(all(sector["status"] == "unavailable" for sector in sectors))
            self.assertTrue(all("no documented Groww symbol" in sector["error"] for sector in sectors))

    def test_groww_errors_become_swing_errors(self):
        class Down:
            def __init__(self, *_args):
                pass

            def fetch(self, _symbol):
                raise market_data.ProviderError("Groww rejected the access token (HTTP 401)")

        config = market_config.configure({"market": "IN", "data_provider": "groww"})
        with mock.patch.object(market_data, "GrowwProvider", Down):
            with self.assertRaisesRegex(swing.SwingError, "HTTP 401"):
                swing.fetch_chart("INFY", "60m", "6mo", config)

    HOURLY_STARTS = [datetime.time(9, 15), datetime.time(10, 15), datetime.time(11, 15),
                     datetime.time(12, 15), datetime.time(13, 15), datetime.time(14, 15),
                     datetime.time(15, 15)]

    def session_days(self, count, last=datetime.date(2026, 12, 14)):
        days, day = [], last
        while len(days) < count:
            if market_config.session(day, self.config):
                days.append(day)
            day -= datetime.timedelta(days=1)
        return list(reversed(days))

    def hourly_series(self, days, slope=0.05, start=100.0, skip=()):
        series = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        price = start
        for day in days:
            for slot, begin in enumerate(self.HOURLY_STARTS):
                if (day, slot) in skip:
                    continue
                utc = market_config.to_utc(datetime.datetime.combine(day, begin), self.config)
                series["t"].append(int((utc - swing.EPOCH).total_seconds()))
                series["o"].append(price)
                series["h"].append(price + 1)
                series["l"].append(price - 1)
                price += slope
                series["c"].append(price)
                series["v"].append(100 + slot)
        return series

    def test_new_timeframes_have_config_periods(self):
        self.assertEqual(self.config["swing"]["weekly_period"], "5y")
        self.assertEqual(self.config["swing"]["four_hour_period"], "6mo")
        self.assertEqual(swing.TIMEFRAMES["weekly"], ("1d", "weekly_period"))
        self.assertEqual(swing.TIMEFRAMES["4h"], ("60m", "four_hour_period"))
        with self.assertRaises(swing.SwingError):
            swing.validate_swing_config(dict(self.config, swing=dict(
                self.config["swing"], four_hour_period="")))

    def test_four_hour_input_keeps_the_short_closing_candle_only_after_the_close(self):
        day = datetime.date(2026, 12, 14)
        series = self.hourly_series([day])
        after = datetime.datetime(2026, 12, 14, 15, 30)
        before = datetime.datetime(2026, 12, 14, 15, 29)
        rows = swing.normalize_bars(series, "TEST", self.config,
                                    market_config.to_utc(after, self.config), after, "4h")
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[-1]["end_local"], after)
        rows = swing.normalize_bars(series, "TEST", self.config,
                                    market_config.to_utc(before, self.config), before, "4h")
        self.assertEqual(len(rows), 6)
        self.assertEqual(len(self.bars(series, "1h")), 6)

    def test_four_hour_blocks_are_session_anchored(self):
        day = datetime.date(2026, 12, 14)
        series = self.hourly_series([day])
        hourly = self.bars(series, "4h")
        blocks, skipped = swing.aggregate_four_hour(hourly, self.config, self.now_local)
        self.assertEqual(skipped, [])
        self.assertEqual(len(blocks), 2)
        first, second = blocks
        self.assertEqual(first["local_time"].time(), datetime.time(9, 15))
        self.assertEqual(first["end_local"].time(), datetime.time(13, 15))
        self.assertEqual(first["o"], hourly[0]["o"])
        self.assertEqual(first["c"], hourly[3]["c"])
        self.assertEqual(first["h"], max(bar["h"] for bar in hourly[:4]))
        self.assertEqual(first["l"], min(bar["l"] for bar in hourly[:4]))
        self.assertEqual(first["v"], sum(bar["v"] for bar in hourly[:4]))
        self.assertEqual((first["hours"], second["hours"]), (4, 3))
        self.assertEqual(second["end_local"].time(), datetime.time(15, 30))
        self.assertEqual(second["c"], hourly[-1]["c"])

    def test_four_hour_skips_a_past_session_with_a_missing_hour(self):
        days = self.session_days(2)
        series = self.hourly_series(days, skip={(days[0], 5)})
        blocks, skipped = swing.aggregate_four_hour(
            self.bars(series, "4h"), self.config, self.now_local)
        self.assertEqual(skipped, [days[0].isoformat()])
        self.assertEqual({bar["date"] for bar in blocks}, {days[1]})

    def test_four_hour_in_progress_session_keeps_only_finished_blocks(self):
        day = datetime.date(2026, 12, 14)
        series = self.hourly_series([day])
        as_of = datetime.datetime(2026, 12, 14, 14, 30)
        hourly = swing.normalize_bars(series, "TEST", self.config,
                                      market_config.to_utc(as_of, self.config), as_of, "4h")
        blocks, skipped = swing.aggregate_four_hour(hourly, self.config, as_of)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["end_local"].time(), datetime.time(13, 15))
        self.assertEqual(skipped, [])

    def test_weekly_and_four_hour_analysis_score_their_own_bars(self):
        config = market_config.configure({"market": "IN", "swing": {
            "min_history_bars": 30, "relative_strength_bars": 10,
            "indicator_periods": {"ema_fast": 5, "ema_mid": 10, "ema_slow": 20,
                                  "macd_fast": 5, "macd_slow": 10, "macd_signal": 3}}})
        weekly = swing.analyze(
            {"INFY": self.daily_series(240, slope=0.4)}, ["INFY"],
            {"^NSEI": self.daily_series(240, slope=0.1)},
            config, self.now_utc, self.now_local, "weekly")
        self.assertEqual(weekly["failures"], {})
        candidate = weekly["candidates"][0]
        self.assertEqual(candidate["timeframe"], "weekly")
        self.assertEqual(candidate["history_bars"], 49)
        self.assertIsNone(candidate["weekly_trend"])          # 49 weeks: one short of the 50-week average
        self.assertGreater(candidate["relative_strength_pct"], 0)
        longer = swing.analyze(
            {"INFY": self.daily_series(330, slope=0.4)}, ["INFY"],
            {"^NSEI": self.daily_series(330, slope=0.1)},
            config, self.now_utc, self.now_local, "weekly")
        self.assertEqual(longer["candidates"][0]["weekly_trend"], "up")  # from the weekly bars themselves
        days = self.session_days(20)
        four = swing.analyze(
            {"INFY": self.hourly_series(days, slope=0.08)}, ["INFY"],
            {"^NSEI": self.hourly_series(days, slope=0.02)},
            config, self.now_utc, self.now_local, "4h")
        self.assertEqual(four["failures"], {})
        candidate = four["candidates"][0]
        self.assertEqual(candidate["timeframe"], "4h")
        self.assertEqual(candidate["history_bars"], 40)
        self.assertEqual(candidate["skipped_incomplete_sessions"], [])
        self.assertIn("session-anchored", " ".join(four["notes"]))

    def test_zero_volume_on_a_moving_hourly_candle_is_missing_not_zero(self):
        day = datetime.date(2026, 12, 14)
        series = self.hourly_series([day])
        series["v"][0] = 0                       # 09:15 candle moved but reports no volume
        series["v"][1] = 0                       # 10:15 candle: zero volume and no range
        series["h"][1] = series["l"][1] = series["o"][1] = series["c"][1] = series["c"][0]
        as_of = datetime.datetime(2026, 12, 14, 17, 0)
        as_of_utc = market_config.to_utc(as_of, self.config)
        hourly = swing.normalize_bars(series, "INFY", self.config, as_of_utc, as_of, "1h")
        self.assertIsNone(hourly[0]["v"])
        self.assertEqual(hourly[1]["v"], 0)
        blocks, _ = swing.prepare_bars(series, "INFY", self.config, as_of_utc, as_of, "4h")
        self.assertIsNone(blocks[0]["v"])
        self.assertEqual(blocks[1]["v"], sum(series["v"][4:]))
        daily = self.daily_series(30)
        daily["v"][0] = 0
        bars = swing.normalize_bars(daily, "INFY", self.config, self.now_utc, self.now_local, "daily")
        self.assertEqual(bars[0]["v"], 0)

    def test_missing_opening_volume_leaves_volume_out_of_the_score(self):
        config = market_config.configure({"market": "IN", "swing": {
            "min_history_bars": 30, "relative_strength_bars": 10,
            "indicator_periods": {"ema_fast": 5, "ema_mid": 10, "ema_slow": 20,
                                  "macd_fast": 5, "macd_slow": 10, "macd_signal": 3}}})
        days = self.session_days(20)
        series = self.hourly_series(days, slope=0.08)
        for index in range(0, len(series["v"]), len(self.HOURLY_STARTS)):
            series["v"][index] = 0
        result = swing.analyze(
            {"INFY": series}, ["INFY"], {"^NSEI": self.hourly_series(days, slope=0.02)},
            config, self.now_utc, self.now_local, "4h")
        self.assertEqual(result["failures"], {})
        candidate = result["candidates"][0]
        self.assertEqual(candidate["bars_without_volume"], 20)
        self.assertIsNone(candidate["score_breakdown"]["volume"])
        self.assertNotIn("volume", candidate["weights_used"])
        self.assertIn("treated as missing volume", " ".join(result["notes"]))
        clean = swing.analyze(
            {"INFY": self.hourly_series(days, slope=0.08)}, ["INFY"],
            {"^NSEI": self.hourly_series(days, slope=0.02)},
            config, self.now_utc, self.now_local, "4h")
        self.assertEqual(clean["candidates"][0]["bars_without_volume"], 0)
        self.assertIsNotNone(clean["candidates"][0]["score_breakdown"]["volume"])

    def test_benchmark_chart_path_preserves_index_ticker_without_equity_suffix(self):
        path = swing.yahoo_chart_path("^NSEI", "1d", "2y", self.config)
        self.assertIn("%5ENSEI", path)
        self.assertNotIn(".NS", path)


if __name__ == "__main__":
    unittest.main()
