import gzip
import io
import json
import os
import tempfile
import unittest
import urllib.error

from _load import load, FIX

entry = load("trader-entry", "entry")   # puts the repo root on sys.path
import market_yahoo  # noqa: E402


class Boom(Exception):
    pass


def http_error(code, body=b""):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(body))


class SharedGet(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp()
        self.calls, self.sleeps = [], []

    def get(self, answers):
        def opener(url):
            self.calls.append(url.split("/")[2].split(".")[0])
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        return market_yahoo.get("/v8/finance/chart/T", opener, self.sleeps.append, Boom, self.cache, 5)

    def test_429_retries_the_same_host_once_then_moves_on(self):
        self.assertEqual(self.get([http_error(429), http_error(429), "{}"]), "{}")
        self.assertEqual(self.calls, ["query2", "query2", "query1"])
        self.assertEqual(self.sleeps, [5])

    def test_5xx_moves_straight_to_query1(self):
        self.assertEqual(self.get([http_error(503), "ok"]), "ok")
        self.assertEqual(self.calls, ["query2", "query1"])

    def test_404_returns_yahoos_body(self):
        self.assertEqual(self.get([http_error(404, b'{"chart":{"error":{"code":"Not Found"}}}')]),
                         '{"chart":{"error":{"code":"Not Found"}}}')

    def test_other_4xx_is_final(self):
        with self.assertRaises(Boom) as ctx:
            self.get([http_error(403)])
        self.assertIn("HTTP 403", str(ctx.exception))
        self.assertEqual(self.calls, ["query2"])

    def test_nothing_answers(self):
        with self.assertRaises(Boom) as ctx:
            self.get([urllib.error.URLError("down"), urllib.error.URLError("down")])
        self.assertIn("did not answer", str(ctx.exception))

    def test_entry_still_uses_its_own_error_and_hooks(self):
        old_open, old_sleep, old_cache = entry._open_url, entry._sleep, entry.CACHE_DIR
        try:
            entry.CACHE_DIR = self.cache
            entry._sleep = self.sleeps.append
            entry._open_url = lambda url: (_ for _ in ()).throw(http_error(400))
            with self.assertRaises(entry.EntryError):
                entry.yahoo_get("/v8/finance/chart/X")
        finally:
            entry._open_url, entry._sleep, entry.CACHE_DIR = old_open, old_sleep, old_cache


def chart(ts, o, h, l, c, v, offset=19800):
    return {"chart": {"result": [{"meta": {"gmtoffset": offset}, "timestamp": ts,
                                  "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c,
                                                            "volume": v}]}}]}}


# 2025-12-16 09:15 and 09:20 IST, as UTC epoch seconds
T915, T920 = 1765856700, 1765857000


class QualityNotes(unittest.TestCase):
    def test_clean_chart_has_no_notes(self):
        self.assertEqual(market_yahoo.quality_notes(
            chart([T915, T920], [1, 2], [2, 3], [1, 2], [2, 3], [10, 20]), "09:15"), [])

    def test_zero_volume_opening_bar_with_movement_is_flagged_not_changed(self):
        data = chart([T915, T920], [1, 2], [2, 3], [1, 2], [2, 3], [0, 20])
        before = json.dumps(data)
        notes = market_yahoo.quality_notes(data, "09:15", label="INFY")
        self.assertEqual(len(notes), 1)
        self.assertIn("09:15 opening bar showed zero volume", notes[0])
        self.assertEqual(json.dumps(data), before, "never alters the data")

    def test_flat_zero_volume_bar_is_not_flagged(self):
        self.assertEqual(market_yahoo.quality_notes(
            chart([T915], [5], [5], [5], [5], [0]), "09:15"), [])

    def test_null_close_is_reported(self):
        notes = market_yahoo.quality_notes(chart([T915, T920], [1, None], [2, None], [1, None], [2, None], [5, None]))
        self.assertEqual(notes, ["1 bar had no close and was left out, not filled in."])

    def test_other_zero_volume_bars_are_counted_separately(self):
        notes = market_yahoo.quality_notes(chart([T920], [1], [2], [1], [2], [0]), "09:15")
        self.assertIn("1 other bar showed zero volume", notes[0])

    def test_garbage_gives_no_notes(self):
        self.assertEqual(market_yahoo.quality_notes({}), [])
        self.assertEqual(market_yahoo.quality_notes({"chart": {"result": []}}), [])

    def test_real_infy_chart(self):
        """Real Yahoo INFY.NS 5-minute data: the 09:15 bar reports zero volume every day."""
        with gzip.open(os.path.join(FIX, "trader-india", "INFY.NS-60d5m.json.gz"), "rt") as fh:
            notes = market_yahoo.quality_notes(json.load(fh), "09:15", label="INFY")
        self.assertEqual(len(notes), 2)
        self.assertIn("85 bars had no close", notes[0])
        self.assertIn("on 60 days", notes[1])


class EntryShowsTheNotes(unittest.TestCase):
    def test_india_entry_chart_carries_the_flags(self):
        import market_config
        saved = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            ch = entry.get_chart("INFY", "5m", offline=os.path.join(FIX, "trader-india", "INFY.NS-60d5m.json.gz"))
        finally:
            market_config.configure(saved)
        self.assertTrue(any("09:15 opening bar showed zero volume" in n for n in ch["quality"]))


if __name__ == "__main__":
    unittest.main()
