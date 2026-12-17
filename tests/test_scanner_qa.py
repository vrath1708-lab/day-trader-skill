"""Regression tests for the scanner QA fixes (spark gaps, future --now, lagging closes,
in-session volume, broker failures, symbol suffixes, early validation)."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX
import market_data
import market_angelone

scan = load("trader-scanner", "scan")

SDIR = os.path.join(FIX, "trader-scanner")
WALL = os.path.join(SDIR, "wall5m-2026-10-19.json.gz")
DAILY = os.path.join(SDIR, "daily-spark-2026-10-19.json")
DT = datetime.datetime
D = datetime.date


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


def ts(et_text):
    utc = scan.eastern_to_utc(DT.strptime(et_text, "%Y-%m-%d %H:%M"))
    return int((utc - DT(1970, 1, 1)).total_seconds())


def bars_series(day, closes, highs=None, lows=None, start="09:30"):
    t0 = DT.strptime(day + " " + start, "%Y-%m-%d %H:%M")
    t = [ts((t0 + datetime.timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M")) for i in range(len(closes))]
    return {"t": t, "c": list(closes),
            "h": list(highs or [c + 0.1 if c is not None else None for c in closes]),
            "l": list(lows or [c - 0.1 if c is not None else None for c in closes]), "o": None,
            "v": [1000] * len(closes), "meta": {}}


def daily_chart(end, n=40, last_none=False, start_price=100.0):
    """A v8 daily chart of n weekdays ending on `end` (a date), closes rising by 1 a day."""
    stamps, day = [], end
    while len(stamps) < n:
        if day.weekday() < 5:
            stamps.append(int((DT.combine(day, datetime.time(14, 30)) - DT(1970, 1, 1)).total_seconds()))
        day -= datetime.timedelta(days=1)
    stamps.reverse()
    closes = [start_price + i for i in range(n)]
    if last_none:
        closes[-1] = None
    return {"chart": {"result": [{
        "meta": {"regularMarketPrice": closes[-2] if last_none else closes[-1],
                 "regularMarketVolume": 5000000},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": closes, "high": closes, "low": closes, "close": closes,
                                  "volume": [5000000] * n}]}}], "error": None}}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old_cfg = scan.market_config.current()
        self.old_get, self.old_sleep = scan.yahoo_get, scan.SLEEP
        scan.SLEEP = lambda s: None

    def tearDown(self):
        scan.yahoo_get, scan.SLEEP = self.old_get, self.old_sleep
        scan.market_config.configure(self.old_cfg)
        market_data.start_run(None)
        shutil.rmtree(self.d, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.d, name)

    def write(self, name, doc):
        with open(self.path(name), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return self.path(name)

    def no_network(self):
        def no_yahoo(_path):
            raise AssertionError("the network must not be called")
        scan.yahoo_get = no_yahoo


class SparkGapGoesToStageTwo(Base):
    """Bug 4: a gap in the spark data alone no longer drops a chart; the v8 chart decides."""

    def test_spark_gap_is_rechecked_on_the_v8_chart(self):
        day, cut = D(2026, 10, 20), DT(2026, 10, 20, 10, 15)
        full = [10, 10.1, 10.2, 10.3, 10.5, 10.6, 10.7, 10.8, 10.9]
        gapped = [10, 10.1, 10.2, None, 10.5, 10.6, 10.7, 10.8, 10.9]
        v8 = {"GAP": bars_series("2026-10-20", full), "BOTH": bars_series("2026-10-20", gapped)}
        spark = {k: dict(bars_series("2026-10-20", gapped), h=None, l=None) for k in ("GAP", "BOTH")}
        spark["NOBARS"] = {"t": [], "c": [], "h": None, "l": None, "o": None, "v": None, "meta": {}}
        asked = []

        def confirm(sym):
            asked.append(sym)
            return v8[sym]
        hits, counts, failed = scan.scan_orb(spark, ["GAP", "BOTH", "NOBARS"], day, cut, 15, 0, 0, confirm)
        self.assertEqual(sorted(asked), ["BOTH", "GAP"])
        self.assertEqual([h["symbol"] for h in hits], ["GAP"])
        self.assertEqual(counts["rechecked"], 2)
        self.assertEqual(counts["scanned"], 1)
        self.assertEqual(sorted(counts["unusable_symbols"]), ["BOTH", "NOBARS"])
        self.assertIn("BOTH", counts["unusable_on_v8"])

    def test_offline_v8_gaps_are_still_dropped(self):
        day, cut = D(2026, 10, 20), DT(2026, 10, 20, 10, 15)
        gapped = [10, 10.1, 10.2, None, 10.5, 10.6, 10.7, 10.8, 10.9]
        hits, counts, _ = scan.scan_orb({"X": bars_series("2026-10-20", gapped)}, ["X"], day, cut, 15)
        self.assertEqual((hits, counts["unusable_symbols"]), ([], ["X"]))

    def test_the_reel_count_still_reproduces(self):
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:15", "--min-price", "0",
                             "--no-write"])
        self.assertEqual(code, 0)
        self.assertIn("42 of 231 charts closed above their opening-range high by 10:15 AM", text)


class FutureNowIsRefused(Base):
    """Bug 5: a --now later than the real clock would read a bar in progress as a finished close."""

    def test_daily_refuses_a_future_now(self):
        code, text, err = run(["daily", "--offline", DAILY, "--now", "2099-01-05 16:00", "--no-write"])
        self.assertEqual(code, 1)
        self.assertIn("later than the real clock", err)

    def test_orb_refuses_a_future_now(self):
        code, text, err = run(["orb", "--offline", WALL, "--now", "2099-01-05 10:15", "--no-write"])
        self.assertEqual(code, 1)
        self.assertIn("later than the real clock", err)

    def test_a_past_now_still_works(self):
        code, _, err = run(["daily", "--offline", DAILY, "--now", "2026-10-19 09:00", "--no-write",
                            "--min-volume", "0"])
        self.assertEqual(code, 0, err)


class LaggingCloseIsFlagged(Base):
    """Bug 6: a symbol whose latest close is older than the scan's is flagged, never filled."""

    def bundle(self):
        return self.write("daily.json", {"A": daily_chart(D(2026, 12, 11)),
                                         "B": daily_chart(D(2026, 12, 11), last_none=True)})

    def test_scan_daily_flags_the_lagging_symbol(self):
        data, _ = scan.load_offline(self.bundle())
        hits, counts, last = scan.scan_daily(data, ["A", "B"], scan.parse_now("2026-12-14 08:00"), 0, 0)
        self.assertEqual(last, D(2026, 12, 11))
        b = [h for h in hits if h["symbol"] == "B"][0]
        self.assertEqual(b["close_date"], "2026-12-10")
        self.assertIn("2026-12-10", b["behind"])
        self.assertNotIn("behind", [h for h in hits if h["symbol"] == "A"][0])
        self.assertEqual(counts["behind"], {"B": "2026-12-10"})

    def test_text_and_json_say_so(self):
        path = self.bundle()
        code, text, _ = run(["daily", "--offline", path, "--now", "2026-12-14 08:00", "--no-write",
                             "--min-volume", "0"])
        self.assertIn("BEHIND", text)
        self.assertIn("B close is from 2026-12-10", text)
        code, text, _ = run(["daily", "--offline", path, "--now", "2026-12-14 08:00", "--no-write",
                             "--min-volume", "0", "--json"])
        doc = json.loads(text)
        self.assertEqual(doc["behind"], {"B": "2026-12-10"})


class InSessionVolumeWarning(Base):
    """Bug 7: daily during the session filters on the day's volume so far: say so."""

    def test_warning_during_the_session(self):
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-10-19 10:00", "--no-write",
                             "--min-volume", "0"])
        self.assertIn("volume is the day so far", text)
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-10-19 10:00", "--no-write",
                             "--min-volume", "0", "--json"])
        self.assertIn("volume is the day so far", json.loads(text)["partial_volume"])

    def test_no_warning_before_the_open(self):
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-10-19 09:00", "--no-write",
                             "--min-volume", "0"])
        self.assertNotIn("volume is the day so far", text)


class BrokerFailureIsShown(Base):
    """Bug 8: an unconfigured broker is named, its reason shown, and the watchlist kept."""

    def setUp(self):
        super().setUp()
        self.no_network()
        self.old_angel = market_angelone.AngelOneProvider

        class Unconfigured:
            def __init__(self, *args, **kwargs):
                pass

            def fetch(self, symbol):
                raise market_data.ProviderError("Angel One provider not configured: set the API key and token")
        market_angelone.AngelOneProvider = Unconfigured
        self.cfg = self.write("config.json", {"market": "IN", "data_provider": "angelone"})
        self.wl = self.write("watchlist.json", {"mode": "daily", "hits": [{"symbol": "OLD"}]})
        with open(self.wl, encoding="utf-8") as fh:
            self.before = fh.read()

    def tearDown(self):
        market_angelone.AngelOneProvider = self.old_angel
        super().tearDown()

    def test_daily_names_the_provider_shows_the_reason_and_keeps_the_watchlist(self):
        code, text, err = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS",
                               "--now", "2026-12-15 17:00", "--out", self.wl])
        self.assertEqual(code, 1)
        self.assertIn("Angel One SmartAPI", err)
        self.assertNotIn("from Groww", err)
        self.assertIn("not configured", text)
        self.assertIn("could not run", text.lower())
        with open(self.wl, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.before)

    def test_daily_json_lists_the_failures(self):
        code, text, _ = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS",
                             "--now", "2026-12-15 17:00", "--out", self.wl, "--json"])
        self.assertEqual(code, 1)
        doc = json.loads(text)
        self.assertIn("not configured", doc["failures"]["INFY"])
        self.assertTrue(doc["could_not_run"])
        with open(self.wl, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.before)

    def test_orb_too(self):
        code, text, err = run(["orb", "--config", self.cfg, "--symbols", "INFY",
                               "--now", "2026-12-15 11:00", "--out", self.wl])
        self.assertEqual(code, 1)
        self.assertIn("Angel One SmartAPI", err)
        self.assertIn("not configured", text)
        with open(self.wl, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.before)


class SmallFixes(Base):
    """Bug 9."""

    def test_india_symbols_are_written_bare(self):
        scan.market_config.configure({"market": "IN"})

        class A:
            symbols, watchlist, universe, limit = "TCS.NS,infy", None, None, None
        self.assertEqual(scan.read_symbols(A()), ["TCS", "INFY"])
        scan.market_config.configure({"market": "US"})

        class B:
            symbols, watchlist, universe, limit = "BRK.B,ko", None, None, None
        self.assertEqual(scan.read_symbols(B()), ["BRK.B", "KO"])

    def test_news_and_sectors_are_checked_before_the_network(self):
        self.no_network()
        for flag in ("--news", "--sectors"):
            code, _, err = run(["daily", "--symbols", "KO", flag, self.path("missing.json"),
                                "--now", "2026-10-19 09:00", "--no-write"])
            self.assertEqual(code, 1, flag)
            self.assertIn("missing.json", err)

    def test_max_cost_share_is_checked_before_the_network(self):
        self.no_network()
        cfg = self.write("config.json", {"market": "IN"})
        code, _, err = run(["orb", "--config", cfg, "--symbols", "INFY", "--now", "2026-12-15 11:00",
                            "--max-cost-share", "-1", "--no-write"])
        self.assertEqual(code, 1)
        self.assertIn("max_cost_share wants a number from 0 to 1", err)

    def test_no_next_step_without_hits(self):
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:10", "--symbols", "TSLA",
                             "--no-write"])
        self.assertEqual(code, 1)
        self.assertNotIn("Next: pick one chart", text)
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:15", "--symbols", "TSLA",
                             "--no-write"])
        self.assertIn("Next: pick one chart", text)


if __name__ == "__main__":
    unittest.main()


def spark_doc(charts):
    """{YAHOO_SYM: v8 chart doc} -> a spark answer carrying each chart's result."""
    return {"spark": {"result": [{"symbol": sym, "response": [doc["chart"]["result"][0]]}
                                 for sym, doc in charts.items()], "error": None}}


def one_day_chart(day, close, hhmm=(10, 9)):
    """Yahoo's range=1d answer after the close: one complete bar stamped at the last trade."""
    stamp = int((DT.combine(day, datetime.time(*hhmm)) - DT(1970, 1, 1)).total_seconds())
    return {"chart": {"result": [{
        "meta": {"regularMarketPrice": close, "regularMarketVolume": 7000000},
        "timestamp": [stamp],
        "indicators": {"quote": [{"open": [close - 1], "high": [close + 2], "low": [close - 2],
                                  "close": [close], "volume": [7000000]}]}}], "error": None}}


class LastCloseIsRecheckedOnTheOneDayChart(Base):
    """Seen live on 17 Dec 2026: after the NSE close Yahoo's 3-month daily series carried the
    17 Dec bar with no close for hours, while its 1-day chart already had the complete bar.
    The scan asks the 1-day chart for those symbols and uses that bar only when it is dated
    the missing session; it never derives or fills a close."""

    NOW = "2026-12-17 20:00"   # Thursday evening IST, after the 17 Dec close

    def setUp(self):
        super().setUp()
        self.cfg = self.write("config.json", {"market": "IN"})
        self.asked = []
        self.series = {"INFY.NS": daily_chart(D(2026, 12, 17), last_none=True),
                       "TCS.NS": daily_chart(D(2026, 12, 17), last_none=True, start_price=300.0)}

    def answer(self, one_day):
        def fake(path):
            self.asked.append(path)
            if "range=1d" in path:
                return json.dumps(spark_doc(one_day))
            return json.dumps(spark_doc(self.series))
        scan.yahoo_get = fake

    def test_the_missing_close_comes_from_the_one_day_chart(self):
        self.answer({"INFY.NS": one_day_chart(D(2026, 12, 17), 1095.2),
                     "TCS.NS": one_day_chart(D(2026, 12, 17), 2495.0)})
        code, text, err = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS", "--now", self.NOW, "--no-write",
                               "--min-volume", "0", "--json"])
        doc = json.loads(text)
        self.assertEqual(doc["as_of"], "2026-12-17 close", err)
        self.assertNotIn("stale", doc)
        self.assertEqual(doc["last_close_recheck"]["recovered"], ["INFY", "TCS"])
        self.assertEqual(doc["last_close_recheck"]["still_missing"], [])
        self.assertEqual(sum("range=1d" in p for p in self.asked), 1)   # one batch of 20

    def test_text_names_where_the_close_came_from(self):
        self.answer({"INFY.NS": one_day_chart(D(2026, 12, 17), 1095.2),
                     "TCS.NS": one_day_chart(D(2026, 12, 17), 2495.0)})
        code, text, _ = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS", "--now", self.NOW, "--no-write",
                             "--min-volume", "0"])
        self.assertIn("2 of 2", text)
        self.assertIn("1-day chart", text)
        self.assertNotIn("STALE", text)

    def test_a_one_day_bar_from_another_day_is_not_used(self):
        self.answer({"INFY.NS": one_day_chart(D(2026, 12, 16), 1127.8),
                     "TCS.NS": one_day_chart(D(2026, 12, 17), 2495.0)})
        code, text, _ = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS", "--now", self.NOW, "--no-write",
                             "--min-volume", "0", "--json"])
        doc = json.loads(text)
        self.assertEqual(doc["last_close_recheck"]["still_missing"], ["INFY"])
        self.assertEqual(doc["behind"], {"INFY": "2026-12-16"})

    def test_still_missing_everywhere_keeps_the_stale_warning(self):
        self.answer({})
        code, text, _ = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS", "--now", self.NOW, "--no-write",
                             "--min-volume", "0"])
        self.assertIn("STALE", text)
        self.assertIn("still missing", text)

    def test_no_recheck_when_the_close_is_there(self):
        self.series = {"INFY.NS": daily_chart(D(2026, 12, 17)), "TCS.NS": daily_chart(D(2026, 12, 17))}
        self.answer({})
        code, text, _ = run(["daily", "--config", self.cfg, "--symbols", "INFY,TCS", "--now", self.NOW, "--no-write",
                             "--min-volume", "0", "--json"])
        self.assertNotIn("last_close_recheck", json.loads(text))
        self.assertFalse(any("range=1d" in p for p in self.asked))

    def test_offline_never_rechecks(self):
        path = self.write("daily.json", {"INFY": daily_chart(D(2026, 12, 17), last_none=True)})
        self.no_network()
        code, text, err = run(["daily", "--config", self.cfg, "--offline", path, "--now", self.NOW, "--no-write",
                               "--min-volume", "0"])
        self.assertIn("STALE", text, err)
