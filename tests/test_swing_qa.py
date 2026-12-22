"""Regression tests for the swing QA fixes (live tick in hourly data, future --as-of,
lagging symbols and failures in text output, empty --symbols)."""

import contextlib
import datetime
import io
import json
import os
import tempfile
import unittest

from _load import load

import market_config
import market_data

swing = load("trader-swing", "swing")

HOURLY_STARTS = [datetime.time(9, 15), datetime.time(10, 15), datetime.time(11, 15), datetime.time(12, 15),
                 datetime.time(13, 15), datetime.time(14, 15), datetime.time(15, 15)]


class Base(unittest.TestCase):
    def setUp(self):
        self.old = market_config.current()
        self.config = market_config.configure({"market": "IN",
                                               "swing": {"min_history_bars": 200, "relative_strength_bars": 63}})

    def tearDown(self):
        market_config.configure(self.old)
        market_data.start_run(None)

    def stamp(self, local):
        return int((market_config.to_utc(local, self.config) - swing.EPOCH).total_seconds())

    def hourly_series(self, day):
        series = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        price = 100.0
        for begin in HOURLY_STARTS:
            series["t"].append(self.stamp(datetime.datetime.combine(day, begin)))
            for key, value in (("o", price), ("h", price + 1), ("l", price - 1), ("c", price + 0.05), ("v", 100)):
                series[key].append(value)
            price += 0.05
        return series

    def daily_series(self, count=240, slope=0.2, start=100):
        out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        day = datetime.date(2026, 1, 1)
        index = 0
        while index < count:
            if day.weekday() < 5:
                close = start + index * slope + (index % 7) * 0.05
                out["t"].append(self.stamp(datetime.datetime.combine(day, datetime.time(9, 15))))
                out["o"].append(close - 0.1)
                out["h"].append(close + 1)
                out["l"].append(close - 1)
                out["c"].append(close)
                out["v"].append(1000 + index * 10)
                index += 1
            day += datetime.timedelta(days=1)
        return out


class LiveTickIsSkipped(Base):
    """Bug 10: Yahoo's live tick (sub-minute, off the hourly grid) is skipped, not fatal."""

    def test_hourly_and_four_hour_skip_the_live_tick(self):
        day = datetime.date(2026, 12, 14)
        series = self.hourly_series(day)
        for local in (datetime.datetime(2026, 12, 14, 13, 38, 31), datetime.datetime(2026, 12, 14, 13, 38)):
            series["t"].insert(5, self.stamp(local))
            for key, value in (("o", 101), ("h", 102), ("l", 100), ("c", 101.5), ("v", 5)):
                series[key].insert(5, value)
        as_of = datetime.datetime(2026, 12, 14, 13, 40)
        as_of_utc = market_config.to_utc(as_of, self.config)
        for timeframe in ("1h", "4h"):
            rows = swing.normalize_bars(series, "^NSEI", self.config, as_of_utc, as_of, timeframe)
            starts = [row["local_time"].time() for row in rows]
            self.assertEqual(starts, HOURLY_STARTS[:4], timeframe)    # 13:15 is still in progress
            self.assertTrue(all(row["local_time"].second == 0 and row["local_time"].minute == 15 for row in rows))


class FutureAsOfIsRefused(Base):
    """Bug 11: a future --as-of would read the live bar as a finished daily close."""

    def test_parse_as_of_refuses_the_future(self):
        with self.assertRaises(swing.SwingError) as ctx:
            swing.parse_as_of("2099-01-05 16:00", self.config)
        self.assertIn("later than the real clock", str(ctx.exception))
        utc, local = swing.parse_as_of("2026-12-15 17:00", self.config)
        self.assertEqual(local, datetime.datetime(2026, 12, 15, 17, 0))

    def test_main_says_so(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = swing.main(["--symbols", "INFY", "--as-of", "2099-01-05 16:00", "--no-write",
                               "--offline", os.path.join(tempfile.gettempdir(), "no-such-swing-charts"),
                               "--config", os.path.join(tempfile.gettempdir(), "no-such-swing-config.json")])
        self.assertEqual(code, 1)
        self.assertIn("later than the real clock", err.getvalue())


class TextOutputListsFailuresAndLag(Base):
    """Bug 12: failures and a symbol whose last bar lags the others are shown in text output."""

    def chart(self, symbol, series):
        return {"chart": {"result": [{"meta": {"symbol": symbol}, "timestamp": series["t"],
                                      "indicators": {"quote": [{"open": series["o"], "high": series["h"],
                                                                "low": series["l"], "close": series["c"],
                                                                "volume": series["v"]}]}}], "error": None}}

    def run_main(self, *extra):
        with tempfile.TemporaryDirectory() as directory:
            folder = os.path.join(directory, "charts")
            os.makedirs(folder)
            lagging = self.daily_series(239)
            for name, series in (("INFY", self.daily_series()), ("LAG", lagging),
                                 ("^NSEI", self.daily_series(slope=0.1, start=200))):
                with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(self.chart(name, series), fh)
            config = os.path.join(directory, "config.json")
            with open(config, "w", encoding="utf-8") as fh:
                json.dump({"market": "IN", "swing": {"min_history_bars": 200}}, fh)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = swing.main(["--config", config, "--symbols", "INFY,LAG,NOPE", "--offline", folder,
                                   "--as-of", "2026-12-15 17:00", "--no-write"] + list(extra))
            return code, out.getvalue()

    def test_text(self):
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Failed:", text)
        self.assertIn("NOPE: no Yahoo chart data", text)
        self.assertRegex(text, r"LAG .*\n\s+BEHIND: last bar \d{4}-\d\d-\d\d, the others' last is \d{4}-\d\d-\d\d")
        infy_line = [line for line in text.splitlines() if line.strip().startswith("INFY")][0]
        self.assertNotIn("BEHIND", infy_line)

    def test_json(self):
        code, text = self.run_main("--json")
        doc = json.loads(text)
        lag = [c for c in doc["candidates"] if c["symbol"] == "LAG"][0]
        self.assertIn("behind", lag["lag"])
        self.assertNotIn("lag", [c for c in doc["candidates"] if c["symbol"] == "INFY"][0])


class EmptySymbolsAreRefused(Base):
    """Bug 13: --symbols "" no longer scans the whole universe."""

    def test_empty_symbols(self):
        for value in ("", " , "):
            with self.assertRaises(swing.SwingError) as ctx:
                swing._read_symbols(value, self.config)
            self.assertIn("--symbols", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class LastCloseIsRecheckedForSwing(Base):
    """Seen live on 17 Dec 2026: Yahoo's long daily series had the last session's bar with no
    close after the NSE close; its 1-day chart had it. Swing asks the 1-day chart, stock and
    benchmark alike, and uses a bar only when it is dated that session."""

    def series_to(self, end, count=240, slope=0.2, start=100):
        days, day = [], end
        while len(days) < count:
            if day.weekday() < 5:
                days.append(day)
            day -= datetime.timedelta(days=1)
        days.reverse()
        out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        for index, d in enumerate(days):
            close = start + index * slope
            out["t"].append(self.stamp(datetime.datetime.combine(d, datetime.time(9, 15))))
            for key, value in (("o", close), ("h", close + 1), ("l", close - 1), ("c", close), ("v", 1000)):
                out[key].append(value)
        out["c"][-1] = None   # the bar is there, its close is not
        return out

    def chart(self, symbol, series):
        return {"meta": {"symbol": symbol}, "timestamp": series["t"],
                "indicators": {"quote": [{"open": series["o"], "high": series["h"], "low": series["l"],
                                          "close": series["c"], "volume": series["v"]}]}}

    def test_benchmark_still_behind_is_said_out_loud(self):
        # 23 Dec 2026: every stock had its 22 Dec close, ^NSEI had none on any daily endpoint
        end = datetime.date(2026, 12, 22)
        long = {"INFY.NS": self.series_to(end), "^NSEI": self.series_to(end, slope=0.1, start=200)}
        stock_day = self.stamp(datetime.datetime(2026, 12, 22, 15, 39))
        index_day = self.stamp(datetime.datetime(2026, 12, 21, 15, 30))

        def fake(path):
            sym = path.split("/v8/finance/chart/")[1].split("?")[0].replace("%5E", "^")
            if "range=1d" in path:
                stamp = index_day if sym == "^NSEI" else stock_day
                one = {"t": [stamp], "o": [150.0], "h": [152.0], "l": [149.0], "c": [151.0], "v": [5000]}
                return json.dumps({"chart": {"result": [self.chart(sym, one)], "error": None}})
            return json.dumps({"chart": {"result": [self.chart(sym, long[sym])], "error": None}})
        old_get, old_sleep = swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP
        swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP = fake, (lambda s: None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                config = os.path.join(directory, "config.json")
                with open(config, "w", encoding="utf-8") as fh:
                    json.dump({"market": "IN", "swing": {"min_history_bars": 200}}, fh)
                texts = []
                for extra in (["--json"], []):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                        swing.main(["--config", config, "--symbols", "INFY", "--as-of", "2026-12-23 01:45",
                                    "--no-write", "--pause", "0"] + extra)
                    texts.append(out.getvalue())
        finally:
            swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP = old_get, old_sleep
        doc = json.loads(texts[0])
        self.assertEqual(doc["last_close_recheck"]["still_missing"], ["^NSEI"])
        self.assertEqual(doc["benchmark_last_bar_date"], "2026-12-21")
        self.assertIn("BENCHMARK BEHIND: ^NSEI's last bar is 2026-12-21, the stocks' is 2026-12-22",
                      doc["benchmark_behind"])
        self.assertIn("BENCHMARK BEHIND", texts[1])

    def test_stock_and_benchmark_closes_come_from_the_one_day_chart(self):
        end = datetime.date(2026, 12, 17)
        long = {"INFY.NS": self.series_to(end), "^NSEI": self.series_to(end, slope=0.1, start=200)}
        one_day_stamp = self.stamp(datetime.datetime(2026, 12, 17, 15, 39))
        asked = []

        def fake(path):
            asked.append(path)
            sym = path.split("/v8/finance/chart/")[1].split("?")[0].replace("%5E", "^")
            if "range=1d" in path:
                one = {"t": [one_day_stamp], "o": [150.0], "h": [152.0], "l": [149.0], "c": [151.0], "v": [5000]}
                return json.dumps({"chart": {"result": [self.chart(sym, one)], "error": None}})
            return json.dumps({"chart": {"result": [self.chart(sym, long[sym])], "error": None}})
        old_get, old_sleep = swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP
        swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP = fake, (lambda s: None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                config = os.path.join(directory, "config.json")
                with open(config, "w", encoding="utf-8") as fh:
                    json.dump({"market": "IN", "swing": {"min_history_bars": 200}}, fh)
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    code = swing.main(["--config", config, "--symbols", "INFY", "--as-of", "2026-12-17 20:00",
                                       "--no-write", "--pause", "0", "--json"])
        finally:
            swing._SCANNER.yahoo_get, swing._SCANNER.SLEEP = old_get, old_sleep
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(sorted(doc["last_close_recheck"]["recovered"]), ["INFY", "^NSEI"])
        self.assertEqual(str(doc["last_bar_date"])[:10], "2026-12-17")
        self.assertNotIn("stale", doc)
        self.assertEqual(sum("range=1d&" in p for p in asked), 2)   # one full 1-day bar each
        infy = [c for c in doc["candidates"] if c["symbol"] == "INFY"][0]
        self.assertEqual(infy["close"], 151.0)
        self.assertEqual(infy["bar_date"][:10], "2026-12-17")
