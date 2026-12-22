import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX, ROOT
import market_data

scan = load("trader-scanner", "scan")

SDIR = os.path.join(FIX, "trader-scanner")
WALL = os.path.join(SDIR, "wall5m-2026-10-19.json.gz")       # 234 real 5-min charts, Oct 19 2026
DAILY = os.path.join(SDIR, "daily-spark-2026-10-19.json")    # 19 real daily charts as one spark answer
LIVE = os.path.join(SDIR, "spark-3mo-live-2026-10-20.json")  # a real 20-symbol spark answer
NSE_CHART = os.path.join(FIX, "trader-india", "INFY.NS-60d5m.json.gz")
SYMDIR = os.path.join(SDIR, "symdir")                        # trimmed Nasdaq Trader files of Oct 19
SPARK5 = os.path.join(SDIR, "spark-5m-live-2026-10-20-1001.json")  # real, fetched 10:01:47 AM ET Oct 20
TSLA5 = os.path.join(SDIR, "TSLA-5m-live-2026-10-20-1001.json")    # real v8, fetched with it
DT = datetime.datetime
D = datetime.date


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


def ts(et_text):
    """New York wall-clock text -> unix seconds (through the tool's own DST rule)."""
    utc = scan.eastern_to_utc(DT.strptime(et_text, "%Y-%m-%d %H:%M:%S" if et_text.count(":") == 2
                                          else "%Y-%m-%d %H:%M"))
    return int((utc - DT(1970, 1, 1)).total_seconds())


def bars_series(day, closes, highs=None, lows=None, start="09:30", extra=None):
    """A v8-like series of 5-min bars from `start` on `day` (YYYY-MM-DD)."""
    t0 = DT.strptime(day + " " + start, "%Y-%m-%d %H:%M")
    t = [ts((t0 + datetime.timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M")) for i in range(len(closes))]
    s = {"t": t, "c": list(closes), "h": list(highs or [c + 0.1 if c is not None else None for c in closes]),
         "l": list(lows or [c - 0.1 if c is not None else None for c in closes]), "o": None,
         "v": [1000] * len(closes), "meta": {}}
    for when, c in (extra or []):
        s["t"].append(ts(when))
        for k in ("c", "h", "l"):
            s[k].append(c)
        s["v"].append(10)
    return s


class Universe(unittest.TestCase):
    def setUp(self):
        texts = {}
        for f in scan.NASDAQ_FILES:
            with open(os.path.join(SYMDIR, f), encoding="utf-8") as fh:
                texts[f] = fh.read()
        self.kept, self.counts, self.created = scan.build_universe(texts)
        self.rows = {}
        for f in scan.NASDAQ_FILES:
            rows, _ = scan.parse_symdir(texts[f])
            for r in rows:
                self.rows[(r.get("Symbol") or r.get("ACT Symbol"))] = r

    def why(self, sym):
        return scan.classify(self.rows[sym])

    def test_the_kept_list(self):
        self.assertEqual([s for s, _ in self.kept],
                         ["A", "AACG", "AACI", "AAPL", "AME", "AMX", "ARLP", "BEP", "BF.B", "BRK.B", "IRS",
                          "KO", "OBAI", "ORGO", "PFBC", "PRT", "TSLA"])
        self.assertEqual(self.counts["rows"], 36)
        self.assertEqual(self.created, "2026-10-19 10:01")
        self.assertEqual(dict(self.kept)["TSLA"], "Tesla, Inc. - Common Stock")

    def test_nse_constituent_csvs_load_with_the_indian_profile(self):
        old = scan.market_config.current()
        try:
            path50 = os.path.join(ROOT, "trader-scanner", "nse_nifty50.csv")
            path200 = os.path.join(ROOT, "trader-scanner", "nse_nifty200.csv")
            cfg = scan.market_config.configure({"market": "IN", "universe_file": path50})
            args = type("Args", (), {"symbols": None, "watchlist": None, "universe": None, "limit": None})()
            self.assertEqual(len(scan.read_symbols(args)), 50)
            self.assertEqual(scan.to_yahoo("RELIANCE"), "RELIANCE.NS")
            scan.market_config.configure(dict(cfg, universe_file=path200))
            self.assertEqual(len(scan.read_symbols(args)), 200)
        finally:
            scan.market_config.configure(old)

    def test_universe_command_uses_the_configured_indian_csv(self):
        old = scan.market_config.current()
        try:
            with tempfile.TemporaryDirectory() as directory:
                config = os.path.join(directory, "config.json")
                with open(config, "w", encoding="utf-8") as fh:
                    json.dump({"market": "IN", "universe_file": os.path.join(
                        ROOT, "trader-scanner", "nse_nifty50.csv")}, fh)
                code, text, error = run(["universe", "--config", config, "--json"])
            self.assertEqual(code, 0, error)
            self.assertEqual(json.loads(text)["count"], 50)
        finally:
            scan.market_config.configure(old)

    def test_one_case_per_rule(self):
        cases = {
            "ZAZZT": "test issue", "ZZZTX": "test issue",           # 1. test issues
            "AAAP": "ETF", "SPY": "ETF",                            # 1. ETFs
            "ABR$D": "not a plain ticker",                          # 2. $ preferred
            "AAC.U": "unit / warrant / right suffix",               # 2. .U unit
            "AAC.W": "unit / warrant / right suffix",               # 2. .W warrant
            "AACIW": "warrant",                                     # 3. warrants
            "HAVAR": "unit or right",                               # 3. SPAC rights "Rights that convert..."
            "ATMP": "note",                                         # 3. an ETN with the ETF flag at N
            "GJH": "coupon", "EAI": "coupon",                       # 3. a % coupon (bonds too)
            "CDZIP": "depositary",                                  # 3. depositary shares that carry a preferred
            "AACIU": "unit", "ARCIU": "unit",                       # 5. "- Units", "- Unit"
            "AACPR": "right", "GENVR": "right",                     # 5. rights, contingent value rights
            "BHK": "bond",                                          # 5. a bond fund with no share wording
            "CHTRP": "preferred",                                   # 5. preferred stock
            "AAPL": "keep", "AACI": "keep", "AACG": "keep",         # 4. common, ordinary, ADS
            "PFBC": "keep", "OBAI": "keep",                         # 4. "Preferred Bank", "Our Bond": common stock
            "AMX": "keep", "IRS": "keep",                           # 4. ADS "the right to receive", Global depositary
            "ARLP": "keep", "BEP": "keep", "PRT": "keep",           # 4. partnership and trust units
            "BRK.B": "keep", "BF.B": "keep",                        # 2. one class letter after a dot
            "AME": "keep", "ORGO": "keep",                          # 6. plain names
        }
        for sym, want in cases.items():
            self.assertEqual(self.why(sym), want, sym)

    def test_nextshares_rule(self):
        row = {"Symbol": "ZXYZ", "Security Name": "Some Fund - NextShares", "Test Issue": "N",
               "ETF": "N", "NextShares": "Y"}
        self.assertEqual(scan.classify(row), "NextShares")

    def test_not_a_symbol_file(self):
        with self.assertRaises(scan.ScanError):
            scan.parse_symdir("<html>maintenance</html>")


class Time(unittest.TestCase):
    def test_dst_and_clock(self):
        self.assertEqual(scan.eastern_offset(DT(2026, 3, 8, 6, 59)), -5)
        self.assertEqual(scan.eastern_offset(DT(2026, 3, 8, 7, 0)), -4)
        self.assertEqual(scan.eastern_offset(DT(2026, 11, 1, 5, 59)), -4)
        self.assertEqual(scan.eastern_offset(DT(2026, 11, 1, 6, 0)), -5)
        self.assertEqual(scan.ts_to_eastern(1792416600), DT(2026, 10, 19, 9, 30))   # TSLA's first bar
        self.assertEqual(scan.ts_to_eastern(ts("2026-12-01 09:30")), DT(2026, 12, 1, 9, 30))
        self.assertEqual(scan.parse_now("2026-10-19 10:15"), DT(2026, 10, 19, 14, 15))
        self.assertEqual(scan.parse_now("2026-12-01 10:15"), DT(2026, 12, 1, 15, 15))
        self.assertEqual(scan.parse_now("2026-10-19T14:15:00Z"), DT(2026, 10, 19, 14, 15))
        self.assertEqual(scan.clock_label(DT(2026, 10, 19, 10, 15)), "10:15 AM")
        self.assertEqual(scan.clock_label(datetime.time(12, 5)), "12:05 PM")
        with self.assertRaises(scan.ScanError):
            scan.parse_now("tomorrow")
        with self.assertRaises(scan.ScanError):
            scan.parse_hhmm("25:00")


class Spark(unittest.TestCase):
    def test_a_real_spark_answer(self):
        with open(LIVE, encoding="utf-8") as fh:
            text = fh.read()
        wanted = {scan.to_yahoo(s): s for s in ["AAPL", "TSLA", "BRK.B", "ZZZZQX"]}
        data = scan.parse_spark(text, wanted)
        self.assertEqual(len(data), 19)            # 20 asked; Yahoo silently drops the made-up ZZZZQX
        self.assertNotIn("ZZZZQX", data)
        self.assertIn("BRK.B", data)               # BRK-B comes back as ours
        t = data["TSLA"]
        self.assertEqual(len(t["t"]), 65)
        self.assertIsNone(t["h"])                  # spark is closes only
        self.assertEqual(t["c"][-1], 368.06)
        self.assertEqual(t["meta"]["regularMarketVolume"], 38651173)
        self.assertEqual(data["AMC"]["meta"]["regularMarketPrice"], 2.98)
        closes = scan.daily_closes(t, scan.parse_now("2026-10-20 09:14"))
        self.assertEqual(closes[-1], (D(2026, 10, 19), 368.06))
        # the same answer read during Monday's session: Monday's bar is still in progress
        closes = scan.daily_closes(t, scan.parse_now("2026-10-19 12:00"))
        self.assertEqual(closes[-1][0], D(2026, 10, 16))

    def test_spark_errors(self):
        too_many = '{"spark":{"result":null,"error":{"code":"Bad Request",' \
                   '"description":"Number of symbols needs to be less than or equal to 20"}}}'
        with self.assertRaises(scan.ScanError) as cm:
            scan.parse_spark(too_many)
        self.assertIn("less than or equal to 20", str(cm.exception))
        self.assertEqual(scan.parse_spark('{"spark":{"result":[],"error":null}}'), {})
        with self.assertRaises(scan.ScanError):
            scan.parse_spark('{"chart":{}}')

    def test_urls(self):
        self.assertEqual(scan.spark_path(["BRK.B", "tsla"], "3mo", "1d"),
                         "/v7/finance/spark?symbols=BRK-B,TSLA&range=3mo&interval=1d")
        self.assertEqual(scan.chart_path("TSLA", "1d", "5m"), "/v8/finance/chart/TSLA?range=1d&interval=5m")

    def test_india_symbols_with_ampersands_are_encoded(self):
        old = scan.market_config.current()
        scan.market_config.configure({"market": "IN"})
        try:
            path = scan.spark_path(["M&M", "INFY"], "3mo", "1d")
            self.assertEqual(path, "/v7/finance/spark?symbols=M%26M.NS,INFY.NS&range=3mo&interval=1d")
            self.assertEqual(scan.chart_path("M&M", "1d", "5m"), "/v8/finance/chart/M%26M.NS?range=1d&interval=5m")
            self.assertEqual(scan.market_config.yahoo_url_symbol("^NSEI"), "^NSEI")
        finally:
            scan.market_config.configure(old)


class Network(unittest.TestCase):
    """429s and 5xx without the network."""

    def setUp(self):
        self.calls, self.sleeps = [], []
        self._get, self._sleep, self._cache = scan.http_get, scan.SLEEP, scan.CACHE_DIR
        self.cache = tempfile.TemporaryDirectory()
        scan.CACHE_DIR = self.cache.name
        scan.SLEEP = self.sleeps.append
        with open(LIVE, encoding="utf-8") as fh:
            self.body = fh.read()

    def tearDown(self):
        scan.http_get, scan.SLEEP, scan.CACHE_DIR = self._get, self._sleep, self._cache
        self.cache.cleanup()

    def answers(self, codes):
        codes = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url.split("/v")[0])
            code = codes.pop(0) if codes else 200
            if code != 200:
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))
            return self.body
        scan.http_get = fake

    def test_429_falls_back_then_waits_once(self):
        self.answers([429, 429, 200])
        text = scan.yahoo_get("/v7/finance/spark?symbols=TSLA&range=3mo&interval=1d")
        self.assertEqual(text, self.body)
        self.assertEqual(self.calls, ["https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com",
                                      "https://query2.finance.yahoo.com"])
        self.assertEqual(self.sleeps, [scan.BACKOFF])

    def test_5xx_goes_to_query1_without_waiting(self):
        self.answers([503, 200])
        scan.yahoo_get("/v8/finance/chart/TSLA?range=1d&interval=5m")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.sleeps, [])

    def test_429_for_good_is_reported_as_partial(self):
        self.answers([200] + [429] * 10)
        syms = ["AAPL", "TSLA", "NVDA", "BRK.B", "AMC", "ZZZZQX", "MSFT", "AMZN", "META", "GOOGL", "PLTR", "AMD",
                "INTC", "F", "BAC", "KO", "PLUG", "SOFI", "RIVN", "LCID"] + ["X%02d" % i for i in range(20)]
        data, failed = scan.fetch_spark(syms, "3mo", "1d", 0.3)
        self.assertEqual(len(data), 19)
        self.assertEqual(failed["ZZZZQX"], "no data from Yahoo")
        self.assertEqual(len(failed), 21)
        self.assertIn("HTTP 429", failed["X00"])
        self.assertEqual(self.sleeps, [0.3, scan.BACKOFF])  # a pause between batches, one backoff
        hits, counts, _ = scan.scan_daily(data, syms, scan.parse_now("2026-10-20 09:14"), 5, 1000000)
        self.assertEqual(counts["requested"], 40)
        self.assertEqual(counts["fetched"], 19)

    def test_a_404_is_final(self):
        self.answers([404])
        with self.assertRaises(scan.ScanError):
            scan.yahoo_get("/v8/finance/chart/NOPE?range=1d&interval=5m")
        self.assertEqual(len(self.calls), 1)


class Daily(unittest.TestCase):
    # Hand-checked from the closes (see the numbers in the comments): through Fri Oct 16 2026.
    EXPECT = {
        "BLK": ["breakout_20d"],    # 1134.38 > 1120.78, the best close of the 20 before
        "CI": ["breakout_20d"],     # 302.30 > 298.81
        "XOM": ["breakout_20d"],    # 178.98 > 177.01
        "HD": ["breakout_20d"],     # 309.63 > 308.24
        "KO": ["breakout_20d"],     # 93.90 > 92.00 (a closing high; its intraday high was not taken out)
        "CCL": ["bull_flag"],       # up 18.4 % over the 10 sessions, last 5 closes in a 3.2 % range
        "RCL": ["bull_flag"],       # up 16.3 %, 2.6 % range
        "F": ["reclaim_ma20"],      # 12.31 under 12.41, then 12.43 over 12.37
        "JPM": ["reclaim_ma20"],    # 335.53 under 336.15, then 339.72 over 335.65
        "GE": ["reclaim_ma20"],     # 312.00 under 312.90, then 313.83 over 312.88
        "BAC": ["oversold"],        # RSI 24.0
        "PLUG": ["oversold"],       # RSI 21.0
        "MS": ["oversold"],         # RSI 25.5
        "RIVN": ["oversold"],       # RSI 22.7
        "PNC": ["oversold_bounce"],  # RSI 27.1 on Thursday, closed up Friday (214.94 -> 217.39), RSI 34.0
    }
    # The reel's refs/scan.py tags for the same charts (it used highs and lows): all reproduced.
    REEL = {"BLK": "breakout_20d", "CI": "breakout_20d", "XOM": "breakout_20d", "HD": "breakout_20d",
            "CCL": "bull_flag", "F": "reclaim_ma20", "JPM": "reclaim_ma20", "GE": "reclaim_ma20",
            "BAC": "oversold", "PLUG": "oversold", "MS": "oversold", "RIVN": "oversold"}

    def setUp(self):
        self.data, self.errors = scan.load_offline(DAILY)
        self.syms = sorted(self.data)

    def test_setups_before_the_open(self):
        self.assertEqual(len(self.syms), 19)
        hits, counts, last = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-10-19 09:00"), 0, 0)
        self.assertEqual({h["symbol"]: h["setups"] for h in hits}, self.EXPECT)
        self.assertEqual(last, D(2026, 10, 16))
        self.assertEqual(counts, {"requested": 19, "fetched": 19, "illiquid": 0, "short": 0, "scanned": 19,
                                  "hits": 15, "behind": {}})          # every close is from Oct 16
        for sym, tag in self.REEL.items():
            self.assertIn(tag, self.EXPECT[sym], sym)
        blk = [h for h in hits if h["symbol"] == "BLK"][0]
        self.assertEqual((blk["price"], blk["rsi"], blk["close_date"]), (1134.38, 63.7, "2026-10-16"))
        self.assertTrue(0 <= blk["score"] <= 100)
        self.assertEqual(blk["score_strategy"], "intraday_daily")
        self.assertEqual(blk["score_breakdown"]["market_structure"], 100.0)
        self.assertIn("not_probability", blk["score_interpretation"])

    def test_the_in_progress_bar_is_dropped(self):
        before = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-10-19 09:00"), 0, 0)
        during = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-10-19 10:50"), 0, 0)
        self.assertEqual(before, during)
        bars = scan.daily_closes(self.data["TSLA"], scan.parse_now("2026-10-19 15:59"))
        self.assertEqual(bars[-1], (D(2026, 10, 16), 354.7200012207031))
        bars = scan.daily_closes(self.data["TSLA"], scan.parse_now("2026-10-19 16:00"))
        self.assertEqual(bars[-1], (D(2026, 10, 19), 365.7950134277344))

    def test_half_day_bar_completes_at_one(self):
        s = {"t": [ts("2026-11-25 09:30"), ts("2026-11-27 09:30")], "c": [10.0, 11.0], "meta": {}}
        self.assertEqual(len(scan.daily_closes(s, scan.parse_now("2026-11-27 12:59"))), 1)
        self.assertEqual(len(scan.daily_closes(s, scan.parse_now("2026-11-27 13:00"))), 2)

    def test_liquidity_filter(self):
        # meta is Yahoo's as of 10:50 AM Monday, so the volume is the day's so far
        hits, counts, _ = scan.scan_daily(self.data, self.syms, scan.parse_now("2026-10-19 10:50"), 5, 1000000)
        self.assertEqual(sorted(h["symbol"] for h in hits), ["BAC", "CCL", "F", "JPM", "KO", "RIVN", "XOM"])
        self.assertEqual(counts["illiquid"], 8)     # PLUG under $5; BLK, CI, HD, RCL, GE, MS, PNC under 1M so far
        self.assertEqual(counts["scanned"], 11)

    def test_short_and_empty_charts(self):
        s = {"t": [ts("2026-10-%02d 09:30" % d) for d in range(1, 11)], "c": [10.0] * 10,
             "meta": {"regularMarketPrice": 10, "regularMarketVolume": 5000000}}
        hits, counts, last = scan.scan_daily({"X": s, "E": {"t": [], "c": [], "meta": {}}}, ["X", "E", "GONE"],
                                             scan.parse_now("2026-10-20 09:00"), 5, 1000000)
        self.assertEqual(hits, [])
        self.assertEqual((counts["fetched"], counts["short"], counts["illiquid"], counts["scanned"]), (2, 1, 1, 0))
        self.assertIsNone(last)

    def test_rsi_matches_the_reel_math(self):
        self.assertIsNone(scan.rsi([1.0] * 10))
        self.assertEqual(scan.rsi([float(x) for x in range(1, 40)]), 100.0)
        closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61,
                  46.28, 46.28]
        self.assertAlmostEqual(scan.rsi(closes), 70.46, places=1)  # Wilder's textbook example
        self.assertEqual(scan.rsi([10.0] * 15), 50.0)


class Orb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.errors = scan.load_offline(WALL)
        cls.syms = sorted(set(cls.data) | set(cls.errors))

    def scan_at(self, now, min_price=0, syms=None, or_minutes=15):
        day, cutoff = scan.orb_window(scan.parse_now(now), None, or_minutes, datetime.time(15, 30))
        return scan.scan_orb(self.data, syms or self.syms, day, cutoff, or_minutes, min_price, 0)

    def test_indian_opening_range_starts_at_0915(self):
        old = scan.market_config.current()
        try:
            scan.market_config.configure({"market": "IN"})
            day = datetime.date(2026, 12, 15)
            series = bars_series(day.isoformat(), [100, 101, 102, 105],
                                 highs=[101, 102, 103, 106], lows=[99, 100, 101, 104],
                                 start="09:15")
            bars = scan.session_bars(series, day, datetime.datetime(2026, 12, 15, 9, 35))
            hit = scan.orb_hit(bars, 3)
            self.assertEqual([bar["start"].strftime("%H:%M") for bar in bars],
                             ["09:15", "09:20", "09:25", "09:30"])
            self.assertEqual((hit["or_high"], hit["or_low"], hit["bar_index"], hit["at"]),
                             (103, 99, 3, "09:35"))
        finally:
            scan.market_config.configure(old)

    def test_real_nse_chart_fixture_uses_bare_market_symbol(self):
        old = scan.market_config.current()
        try:
            scan.market_config.configure({"market": "IN"})
            data, errors = scan.load_offline(NSE_CHART)
            now = scan.parse_now("2026-12-15 11:35")
            day, cutoff = scan.orb_window(now, None, 15, DT.strptime("15:00", "%H:%M").time())
            hits, counts, failed = scan.scan_orb(
                data, ["INFY"], day, cutoff, 15)
        finally:
            scan.market_config.configure(old)
        self.assertEqual(errors, {})
        self.assertEqual(failed, {})
        self.assertEqual(counts["scanned"], 1)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["symbol"], "INFY")
        self.assertEqual(hits[0]["at"], "11:30")

    def test_the_reel_scan_at_1015(self):
        hits, counts, failed = self.scan_at("2026-10-19 10:15")
        self.assertEqual(len(self.syms), 234)
        self.assertEqual(counts["scanned"], 231)          # usable charts
        self.assertEqual(len(hits), 42)
        self.assertEqual(self.errors, {"SQ": "no data for SQ: No data found, symbol may be delisted"})
        self.assertEqual(counts["unusable"], 2)            # WBD (no bars), PARA (missing bars)
        self.assertEqual(sorted(counts["unusable_symbols"]), ["PARA", "WBD"])
        tsla = [h for h in hits if h["symbol"] == "TSLA"][0]
        self.assertEqual({key: tsla[key] for key in ("symbol", "setups", "price", "at", "bar_start",
                                                     "bar_index", "or_high", "or_low", "pct_over")},
                         {"symbol": "TSLA", "setups": ["orb"], "price": 364.18, "at": "10:15 AM",
                          "bar_start": "10:10", "bar_index": 8, "or_high": 362.18, "or_low": 354.47,
                          "pct_over": 0.55})
        self.assertTrue(0 <= tsla["score"] <= 100)
        self.assertEqual(tsla["score_strategy"], "intraday_orb")
        self.assertEqual(tsla["score_breakdown"]["data_quality"], 100.0)
        self.assertEqual(hits[0]["symbol"], "AMC")         # sorted by time, then symbol
        self.assertEqual([h["at"] for h in hits], sorted([h["at"] for h in hits], key=lambda x: scan.parse_hhmm(
            x[:-3]).hour % 12 * 60 + int(x[-5:-3])))
        self.assertEqual(sum(1 for h in hits if h["at"] == "10:15 AM"), 11)
        lly = [h for h in hits if h["symbol"] == "LLY"][0]
        self.assertEqual((lly["price"], lly["or_high"], lly["pct_over"]), (1255.0, 1254.99, 0.0))

    def test_price_floor(self):
        hits, counts, _ = self.scan_at("2026-10-19 10:15", min_price=5)
        self.assertEqual(len(hits), 41)                    # AMC at $2.97 drops out
        self.assertEqual(counts["illiquid"], 9)
        self.assertNotIn("AMC", [h["symbol"] for h in hits])

    def test_in_progress_bar_and_no_breakout_yet(self):
        hits, _, _ = self.scan_at("2026-10-19 10:14", syms=["TSLA"])
        self.assertEqual(hits, [])                         # the 10:10 bar is not done until 10:15
        hits, _, _ = self.scan_at("2026-10-19 10:15", syms=["TSLA"])
        self.assertEqual(hits[0]["at"], "10:15 AM")

    def test_the_live_tick_is_dropped(self):
        s = self.data["TSLA"]
        self.assertEqual(scan.ts_to_eastern(s["t"][-1]), DT(2026, 10, 19, 10, 58, 7))   # off the grid
        bars = scan.session_bars(s, D(2026, 10, 19), DT(2026, 10, 19, 10, 59))
        self.assertEqual(len(bars), 17)                    # 9:30 to 10:50; 10:55 in progress, the tick dropped
        self.assertTrue(scan.usable(bars, D(2026, 10, 19), DT(2026, 10, 19, 10, 59), 3))
        hits, _, _ = self.scan_at("2026-10-19 11:00", syms=["TSLA"])
        self.assertEqual(hits[0]["price"], 364.18)         # still the first close above the range

    def test_stage_one_is_a_necessary_condition(self):
        day, cut = D(2026, 10, 19), DT(2026, 10, 19, 10, 15)
        for sym, s in self.data.items():
            bars = scan.session_bars(s, day, cut)
            if scan.usable(bars, day, cut, 3) and scan.orb_hit(bars, 3):
                self.assertTrue(scan.orb_candidate(bars, 3), sym)

    def test_confirm_uses_the_v8_highs(self):
        spark_like = {k: dict(v, h=None, l=None) for k, v in self.data.items()}  # closes only, like spark
        asked = []

        def confirm(sym):
            asked.append(sym)
            return self.data[sym]
        hits, counts, failed = scan.scan_orb(spark_like, self.syms, D(2026, 10, 19), DT(2026, 10, 19, 10, 15), 15,
                                             0, 0, confirm)
        self.assertEqual(len(hits), 42)
        # every candidate, plus each spark-gapped chart rechecked on its v8 chart (PARA: the gap is real)
        self.assertEqual(counts["candidates"] + counts["rechecked"], len(asked))
        self.assertEqual(counts["unusable_on_v8"], ["PARA"])
        self.assertLess(len(asked), 231)                   # stage 1 skipped most charts

        def broken(sym):
            raise scan.ScanError("Yahoo answered HTTP 429 for /v8/finance/chart/%s" % sym)
        hits, counts, failed = scan.scan_orb(spark_like, ["TSLA", "KO"], D(2026, 10, 19),
                                             DT(2026, 10, 19, 10, 15), 15, 0, 0, broken)
        self.assertEqual(hits, [])
        self.assertIn("429", failed["TSLA"])

    def test_a_missing_bar_makes_a_chart_unusable(self):
        s = bars_series("2026-10-20", [10, 10.2, 10.1, None, 10.5, 10.6, 10.7, 10.8, 10.9])
        bars = scan.session_bars(s, D(2026, 10, 20), DT(2026, 10, 20, 10, 15))
        self.assertFalse(scan.usable(bars, D(2026, 10, 20), DT(2026, 10, 20, 10, 15), 3))

    def test_winter_time_half_day_and_a_30_minute_range(self):
        # Fri Nov 27 2026: standard time (UTC-5) and a 1:00 PM close
        closes = [100, 101, 100.5, 100.8, 101.2, 100.9, 101.5] + [101.0] * 40
        s = bars_series("2026-11-27", closes, highs=[c + 0.2 for c in closes])
        hits, counts, _ = scan.scan_orb({"X": s}, ["X"], D(2026, 11, 27), DT(2026, 11, 27, 12, 0), 30, 0, 0)
        self.assertEqual(counts["scanned"], 1)
        self.assertEqual(hits[0]["at"], "10:05 AM")         # range 9:30 to 10:00 (high 101.4), 10:00 bar 101.5
        self.assertEqual(hits[0]["or_high"], 101.4)
        bars = scan.session_bars(s, D(2026, 11, 27), DT(2026, 11, 27, 12, 59))
        self.assertEqual(scan.ts_to_eastern(s["t"][0]), DT(2026, 11, 27, 9, 30))
        self.assertEqual(len(bars), 41)                    # 9:30 to 12:50 done at 12:59; bars after 1:00 dropped
        with self.assertRaises(scan.ScanError) as cm:
            scan.orb_window(scan.parse_now("2026-11-27 13:10"), None, 15, datetime.time(15, 30))
        self.assertIn("closed at 1:00 PM", str(cm.exception))

    def test_window_messages(self):
        until = datetime.time(15, 30)

        def msg(now, at=None, until=until):
            with self.assertRaises(scan.ScanError) as cm:
                scan.orb_window(scan.parse_now(now), at, 15, until)
            return str(cm.exception)
        self.assertIn("weekend", msg("2026-10-17 10:15"))
        self.assertIn("Thanksgiving", msg("2026-11-26 10:15"))
        self.assertIn("Run orb again after 9:50 AM", msg("2026-10-19 09:40"))
        self.assertIn("Run orb again after 9:50 AM", msg("2026-10-19 09:47"))
        self.assertIn("expired", msg("2026-10-19 15:45"))
        self.assertIn("expired", msg("2026-10-19 11:30", until=datetime.time(11, 0)))
        self.assertIn("closed at 4:00 PM", msg("2026-10-19 16:30"))
        self.assertIn("later than now", msg("2026-10-19 10:00", at=datetime.time(10, 15)))
        self.assertIn("after the 4:00 PM close", msg("2026-10-19 17:00", at=datetime.time(16, 30)))
        self.assertEqual(scan.orb_window(scan.parse_now("2026-10-19 16:30"), datetime.time(10, 15), 15, until),
                         (D(2026, 10, 19), DT(2026, 10, 19, 10, 15)))
        self.assertEqual(scan.orb_window(scan.parse_now("2026-10-19 09:50"), None, 15, until)[1],
                         DT(2026, 10, 19, 9, 50))
        with self.assertRaises(scan.ScanError):
            scan.orb_window(scan.parse_now("2026-10-19 10:15"), None, 7, until)


class LiveFiveMinute(unittest.TestCase):
    """A real spark 5-minute answer and TSLA's v8 chart, fetched at 10:01:47 AM ET on Tue Oct 20 2026."""

    def setUp(self):
        with open(SPARK5, encoding="utf-8") as fh:
            self.spark = scan.parse_spark(fh.read())
        with open(TSLA5, encoding="utf-8") as fh:
            self.v8 = scan.parse_chart(fh.read(), "TSLA")
        self.now = scan.parse_now("2026-10-20T14:01:48Z")

    def test_in_progress_bar_and_live_tick_are_dropped(self):
        self.assertEqual(len(self.spark), 20)
        self.assertIn("BRK.B", self.spark)
        t = self.spark["TSLA"]
        self.assertEqual(len(t["t"]), 8)                   # 9:30 ... 10:00 (in progress) + the 10:01:47 tick
        self.assertEqual(scan.ts_to_eastern(t["t"][-1]), DT(2026, 10, 20, 10, 1, 47))
        day, cut = scan.orb_window(self.now, None, 15, datetime.time(15, 30))
        self.assertEqual(cut, DT(2026, 10, 20, 10, 1))
        bars = scan.session_bars(t, day, cut)
        self.assertEqual([b["start"].strftime("%H:%M") for b in bars], ["09:30", "09:35", "09:40", "09:45",
                                                                         "09:50", "09:55"])
        self.assertEqual(len(scan.session_bars(self.v8, day, cut)), 6)

    def test_tsla_broke_its_range_at_ten(self):
        day, cut = scan.orb_window(self.now, None, 15, datetime.time(15, 30))
        hits, counts, failed = scan.scan_orb(self.spark, ["TSLA", "AMC"], day, cut, 15, 5, 0, lambda s: self.v8)
        # range 9:30 to 9:45: high 370.49 (the 9:30 bar), low 363.64; the 9:55 bar closed 370.585
        expected = {"symbol": "TSLA", "setups": ["orb"], "price": 370.58, "at": "10:00 AM",
                    "bar_start": "09:55", "bar_index": 5, "or_high": 370.49, "or_low": 363.64,
                    "pct_over": 0.03}
        self.assertEqual({key: hits[0][key] for key in expected}, expected)
        self.assertGreaterEqual(hits[0]["score"], 0)
        self.assertLessEqual(hits[0]["score"], 100)
        self.assertIn("score_breakdown", hits[0])
        self.assertEqual(counts["illiquid"], 1)            # AMC under the $5 floor

    def test_stage_two_cap_takes_the_most_traded(self):
        data, _ = scan.load_offline(WALL)
        spark_like = {k: dict(v, h=None, l=None) for k, v in data.items()}
        asked = []

        def confirm(sym):
            asked.append(sym)
            return data[sym]
        day, cut = D(2026, 10, 19), DT(2026, 10, 19, 10, 15)
        hits, counts, _ = scan.scan_orb(spark_like, sorted(data), day, cut, 15, 0, 0, confirm, max_confirm=10)
        self.assertEqual((counts["confirmed"], counts["unconfirmed"]), (10, counts["candidates"] - 10))
        self.assertIn("TSLA", asked)                       # the most dollars traded by 10:15
        self.assertLessEqual(len(hits), 10)
        hits_all, _, _ = scan.scan_orb(spark_like, sorted(data), day, cut, 15, 0, 0, confirm, max_confirm=0)
        self.assertEqual(len(hits_all), 42)
        for h in hits:
            self.assertIn(h, hits_all)


class GrowwScan(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = scan.market_config.current()
        self.old_provider, self.old_sleep, self.old_get = market_data.GrowwProvider, scan.SLEEP, scan.yahoo_get
        self.sleeps, self.built = [], []
        scan.SLEEP = self.sleeps.append

        def no_yahoo(_path):
            raise AssertionError("Yahoo must not be called when Groww is configured")
        scan.yahoo_get = no_yahoo

    def tearDown(self):
        market_data.GrowwProvider, scan.SLEEP, scan.yahoo_get = self.old_provider, self.old_sleep, self.old_get
        scan.market_config.configure(self.old)
        shutil.rmtree(self.d, ignore_errors=True)

    @staticmethod
    def daily_chart(symbol, days=70, volume=2000000):
        stamps, closes = [], []
        day, price = datetime.date(2026, 12, 15), 1500.0
        while len(stamps) < days:
            if day.weekday() < 5:
                stamp = DT.combine(day, datetime.time(3, 45)) - DT(1970, 1, 1)
                stamps.append(int(stamp.total_seconds()))
            day -= datetime.timedelta(days=1)
        stamps.reverse()
        closes = [price + index for index in range(days)]
        return json.dumps({"chart": {"result": [{
            "meta": {"symbol": symbol, "dataGranularity": "1d"}, "timestamp": stamps,
            "indicators": {"quote": [{"open": closes, "high": [c + 2 for c in closes],
                                      "low": [c - 2 for c in closes], "close": closes,
                                      "volume": [volume] * days}]}}], "error": None}})

    def install(self, answers):
        built = self.built

        class FakeGroww:
            def __init__(self, interval, days, *args, **kwargs):
                built.append((interval, days))

            def fetch(self, symbol):
                answer = answers[symbol]
                if isinstance(answer, Exception):
                    raise answer
                return market_data.ProviderResult("groww", answer, {"provider": "groww"})
        market_data.GrowwProvider = FakeGroww

    def test_fetches_one_chart_per_symbol_and_keeps_going_after_one_failure(self):
        scan.market_config.configure({"market": "IN", "data_provider": "groww"})
        self.install({"INFY": self.daily_chart("INFY.NS"),
                      "NOPE": market_data.ProviderError("Groww returned FAILURE for NSE-NOPE: GA004"),
                      "TCS": self.daily_chart("TCS.NS")})
        data, failed = scan.fetch_broker(["INFY", "NOPE", "TCS"], "1d", 93)
        self.assertEqual(sorted(data), ["INFY", "TCS"])
        self.assertIn("GA004", failed["NOPE"])
        self.assertEqual(self.built, [("1d", 93)] * 3)
        self.assertEqual(self.sleeps, [market_data.GROWW_PAUSE] * 2)

    def test_a_refused_account_stops_the_run_after_one_request(self):
        scan.market_config.configure({"market": "IN", "data_provider": "groww"})
        self.install({"INFY": market_data.ProviderError("Groww refused historical candles (HTTP 403)")})
        data, failed = scan.fetch_broker(["INFY", "TCS", "SBIN"], "5m", 1)
        self.assertEqual(data, {})
        self.assertEqual(len(self.built), 1)
        self.assertTrue(failed["TCS"].startswith("not requested: "))
        self.assertIn("HTTP 403", failed["SBIN"])

    def test_daily_scan_reads_groww_and_uses_candle_volume_for_the_floor(self):
        config = os.path.join(self.d, "config.json")
        with open(config, "w", encoding="utf-8") as fh:
            json.dump({"market": "IN", "data_provider": "groww"}, fh)
        self.install({"INFY": self.daily_chart("INFY.NS"),
                      "THIN": self.daily_chart("THIN.NS", volume=1000)})
        code, text, err = run(["daily", "--config", config, "--symbols", "INFY,THIN",
                               "--now", "2026-12-15 17:00", "--json", "--no-write"])
        self.assertIn(code, (0, 1), err)
        doc = json.loads(text)
        self.assertEqual(doc["source"], "groww")
        self.assertEqual((doc["counts"]["fetched"], doc["counts"]["illiquid"], doc["counts"]["scanned"]),
                         (2, 1, 1))
        self.assertEqual(self.built, [("1d", 93), ("1d", 93)])


class ScoringContext(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.uni = os.path.join(self.d, "u.csv")
        with open(self.uni, "w", encoding="utf-8") as fh:
            fh.write("Company Name,Industry,Symbol\nCoca-Cola,Beverages,KO\nTesla,Automobiles,TSLA\n")
        self.sectors = os.path.join(self.d, "swing.json")
        with open(self.sectors, "w", encoding="utf-8") as fh:
            json.dump({"sector_rotation": {"observation_end": "2026-10-16", "industry_breadth": [
                {"industry": "Beverages", "observed": 4, "above_ema_pct": 75.0,
                 "members_in_selected_universe": 4, "above_ema_period": 20}]}}, fh)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)
        scan.market_config.configure({"market": "US"})

    def news(self, checked="2026-10-19T12:00:00+00:00"):
        path = os.path.join(self.d, "news.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"checked": checked, "tickers": ["KO", "TSLA"], "hours": 48, "include_seen": True,
                       "items": [{"symbol": "KO", "touches": ["KO"], "tags": ["earnings"],
                                  "title": "Coca-Cola to report results",
                                  "published_at": "2026-10-18T20:00:00+00:00"}]}, fh)
        return path

    def daily(self, *extra):
        code, text, err = run(["daily", "--offline", DAILY, "--symbols", "KO,TSLA", "--now", "2026-10-19 09:00",
                               "--min-volume", "0", "--no-write", "--json"] + list(extra))
        return code, text, err

    def test_context_blends_into_the_score_and_is_explained(self):
        code, text, err = self.daily()
        self.assertEqual(code, 0, err)
        base = json.loads(text)
        ko = next(h for h in base["hits"] if h["symbol"] == "KO")
        self.assertNotIn("context", base)
        self.assertNotIn("context", ko)
        self.assertIsNone(ko["score_breakdown"]["industry_breadth"])
        self.assertNotIn("event_risk", ko["weights_used"])
        code, text, err = self.daily("--universe", self.uni, "--sectors", self.sectors, "--news", self.news())
        self.assertEqual(code, 0, err)
        doc = json.loads(text)
        ko2 = next(h for h in doc["hits"] if h["symbol"] == "KO")
        self.assertEqual(ko2["score_breakdown"]["industry_breadth"], 75.0)
        self.assertEqual(ko2["score_breakdown"]["event_risk"], 50.0)
        self.assertEqual(ko2["context"]["event_risk"]["scored_labels"], {"earnings": 50})
        self.assertEqual(ko2["context"]["industry_breadth"]["industry"], "Beverages")
        components = {key: value for key, value in ko2["score_breakdown"].items() if value is not None}
        expected = scan.trade_scoring.score(components, scan.market_config.current()["trade_scoring"]
                                            ["daily_weights"])["score"]
        self.assertAlmostEqual(ko2["score"], expected, places=0)
        self.assertLess(ko2["score"], ko["score"])
        self.assertEqual(doc["context"]["sectors"]["observation_end"], "2026-10-16")
        self.assertTrue(doc["context"]["news"]["usable"])
        code, text, err = run(["daily", "--offline", DAILY, "--symbols", "KO,TSLA", "--now", "2026-10-19 09:00",
                               "--min-volume", "0", "--no-write", "--universe", self.uni,
                               "--sectors", self.sectors, "--news", self.news()])
        self.assertIn("Context: industry breadth from swing.json through 2026-10-16", text)
        self.assertIn("Beverages 75% above EMA; news risk: earnings (score 50)", text)
        self.assertIn("checked 2026-10-19 08:00 ET", text)

    def test_news_checked_after_the_scan_time_is_refused(self):
        code, _, err = self.daily("--news", self.news(checked="2026-10-19T15:00:00+00:00"))
        self.assertEqual(code, 1)
        self.assertIn("refusing to look ahead", err)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = os.path.join(self.d, "trader")
        self.wl = os.path.join(self.t, "watchlist.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def test_universe_daily_orb_end_to_end(self):
        uni = os.path.join(self.t, "universe.txt")
        code, text, _ = run(["universe", "--offline", SYMDIR, "--out", uni])
        self.assertEqual(code, 0)
        self.assertIn("Kept 17 US-listed", text)
        with open(uni, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(len(lines), 17)
        self.assertIn("BRK.B|Berkshire Hathaway Inc. New Common Stock", lines)

        # daily over that universe with the fixture charts: only KO and TSLA are in both, so partial
        code, text, _ = run(["daily", "--universe", uni, "--offline", DAILY, "--now", "2026-10-19 09:00",
                             "--out", self.wl, "--min-volume", "0"])
        self.assertEqual(code, 0)
        self.assertIn("Fetched 2 of 17 charts (15 failed or had no data)", text)
        doc = self.read(self.wl)
        self.assertEqual((doc["mode"], doc["universe"], doc["scanned"], doc["failed"]), ("daily", 17, 2, 15))
        expected = {"symbol": "KO", "setups": ["breakout_20d"], "price": 93.9,
                    "close_date": "2026-10-16", "rsi": 75.3, "volume": 3680307}
        self.assertEqual({key: doc["hits"][0][key] for key in expected}, expected)
        self.assertEqual(doc["hits"][0]["score_strategy"], "intraday_daily")
        self.assertIn("weights_used", doc["hits"][0])
        self.assertEqual(doc["as_of"], "2026-10-16 close")

        # the reel's 10:15 scan
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:15", "--min-price", "0",
                             "--out", self.wl])
        self.assertEqual(code, 0)
        self.assertIn("42 of 231 charts closed above their opening-range high by 10:15 AM", text)
        self.assertIn("10:15 AM  TSLA      $364.18  range 354.47 to 362.18  +0.55% over", text)
        self.assertIn("not a list of stocks to buy", text)
        doc = self.read(self.wl)
        self.assertEqual({k: doc[k] for k in ("created_by", "created_at", "mode", "as_of", "universe", "scanned",
                                              "source")},
                         {"created_by": "trader-scanner", "created_at": "2026-10-19T14:15:00Z", "mode": "orb",
                          "as_of": "2026-10-19 10:15 ET", "universe": 234, "scanned": 231, "source": "yahoo"})
        self.assertEqual(len(doc["hits"]), 42)
        expected = {"symbol": "TSLA", "setups": ["orb"], "price": 364.18, "at": "10:15 AM", "bar_start": "10:10",
                    "bar_index": 8, "or_high": 362.18, "or_low": 354.47, "pct_over": 0.55}
        tsla_hit = next(hit for hit in doc["hits"] if hit["symbol"] == "TSLA")
        self.assertEqual({key: tsla_hit[key] for key in expected}, expected)
        self.assertGreaterEqual(tsla_hit["score"], 0)
        self.assertLessEqual(tsla_hit["score"], 100)

        # the hits read back as a watchlist, with --at instead of --now
        code, text, _ = run(["orb", "--offline", WALL, "--at", "10:15", "--watchlist", self.wl, "--min-price", "0",
                             "--json", "--no-write"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"], len(out["hits"])), (42, 42, 42))

    def test_partial_stage_two_is_said(self):
        """The networked path with a fake Yahoo that answers from the Oct 19 bundle."""
        bundle = json.loads(scan._read_maybe_gz(WALL))
        calls = []

        def get(path):
            calls.append(path)
            if path.startswith("/v7/finance/spark"):
                res = []
                for y in path.split("symbols=")[1].split("&")[0].split(","):
                    r = ((bundle.get(y.replace("-", ".")) or {}).get("chart") or {}).get("result")
                    if r:
                        closes = r[0]["indicators"]["quote"][0].get("close", [])
                        res.append({"symbol": y, "response": [dict(r[0], indicators={"quote": [{"close": closes}]})]})
                return json.dumps({"spark": {"result": res, "error": None}})
            return json.dumps(bundle[path.split("/chart/")[1].split("?")[0].replace("-", ".")])
        old_get, old_sleep, real_now = scan.yahoo_get, scan.SLEEP, scan.parse_now
        scan.yahoo_get, scan.SLEEP = get, (lambda s: None)
        scan.parse_now = lambda text: real_now(text or "2026-10-19 10:20")  # the machine clock, pinned
        uni = os.path.join(self.d, "u.txt")
        with open(uni, "w") as fh:
            fh.write("\n".join(sorted(bundle)) + "\n")
        try:
            code, text, _ = run(["orb", "--universe", uni, "--now", "2026-10-19 10:15", "--min-price", "0",
                                 "--max-confirm", "10", "--no-write"])
        finally:
            scan.yahoo_get, scan.SLEEP, scan.parse_now = old_get, old_sleep, real_now
        self.assertEqual(code, 0)
        self.assertIn("231 usable; 95 candidates, 10 confirmed", text)
        self.assertIn("PARTIAL: 85 more candidates were not checked", text)
        self.assertIn("5 of the 10 checked charts closed above their opening-range high by 10:15 AM", text)
        # 10 confirmations plus 1 recheck: PARA's spark gap goes to its v8 chart, which has the gap too
        self.assertEqual(sum(1 for c in calls if c.startswith("/v8/")), 11)
        self.assertIn("Rechecked 1 chart with a gap in the spark data on the v8 chart: 1 still missing a bar "
                      "(PARA).", text)
        self.assertEqual(sum(1 for c in calls if c.startswith("/v7/")), 12)   # 234 symbols, 20 a request
        self.assertTrue(all("range=1d&interval=5m" in c for c in calls))

    def test_plain_messages_and_exit_codes(self):
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-10-17 10:15", "--out", self.wl])
        self.assertEqual(code, 1)
        self.assertIn("No session on Sat 2026-10-17 (weekend)", err)
        self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(self.wl))
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-10-19 09:44", "--out", self.wl])
        self.assertIn("after 9:50 AM", err)
        cfg = os.path.join(self.t, "config.json")
        os.makedirs(self.t)
        with open(cfg, "w") as fh:
            json.dump({"no_entries_after": "10:00"}, fh)
        code, _, err = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:15", "--config", cfg])
        self.assertEqual(code, 1)
        self.assertIn("expired", err)
        code, _, err = run(["orb", "--offline", WALL])
        self.assertIn("--at HH:MM", err)
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:10", "--symbols", "TSLA",
                             "--out", self.wl])
        self.assertEqual(code, 1)                          # no breakout yet, but the empty list is written
        self.assertIn("No chart closed above its opening-range high by 10:10 AM", text)
        self.assertEqual(self.read(self.wl)["hits"], [])
        code, _, err = run(["daily", "--universe", os.path.join(self.d, "nope.txt")])
        self.assertEqual(code, 1)
        self.assertIn("scan.py universe", err)
        code, _, err = run(["daily", "--offline", os.path.join(self.d, "nothing-here")])
        self.assertIn("no offline file", err)
        empty = os.path.join(self.d, "empty.json")
        with open(empty, "w") as fh:
            fh.write("{}")
        code, _, err = run(["daily", "--offline", empty])
        self.assertEqual(code, 1)
        self.assertIn("no symbols to scan", err)

    def test_offline_folder_of_v8_files(self):
        folder = os.path.join(self.d, "charts")
        os.makedirs(folder)
        data, _ = scan.load_offline(WALL)
        bundle = json.loads(scan._read_maybe_gz(WALL))
        for sym in ("TSLA", "AAPL", "KO", "SQ"):
            with open(os.path.join(folder, sym + ".json"), "w") as fh:
                json.dump(bundle[sym], fh)
        code, text, _ = run(["orb", "--offline", folder, "--now", "2026-10-19 10:15", "--no-write", "--json"])
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"], out["failed"]), (4, 3, 1))
        self.assertEqual([h["symbol"] for h in out["hits"]], ["AAPL", "TSLA"])
        self.assertEqual(code, 0)

    def test_symbol_lists(self):
        txt = os.path.join(self.d, "list.txt")
        with open(txt, "w") as fh:
            fh.write("# my list\nTSLA|Tesla, Inc. - Common Stock\nko\n\nTSLA\n")
        self.assertEqual(scan.symbols_from_file(txt), ["TSLA", "KO", "TSLA"])
        js = os.path.join(self.d, "wl.json")
        with open(js, "w") as fh:
            json.dump({"hits": [{"symbol": "tsla"}, {"symbol": "KO"}]}, fh)
        self.assertEqual(scan.symbols_from_file(js), ["TSLA", "KO"])
        code, text, _ = run(["daily", "--offline", DAILY, "--watchlist", txt, "--now", "2026-10-19 09:00",
                             "--json", "--no-write", "--min-volume", "0"])
        out = json.loads(text)
        self.assertEqual((out["universe"], out["scanned"]), (2, 2))
        code, text, _ = run(["daily", "--offline", DAILY, "--limit", "3", "--now", "2026-10-19 09:00", "--json",
                             "--no-write", "--min-volume", "0"])
        self.assertEqual(json.loads(text)["universe"], 3)

    def test_daily_json(self):
        code, text, _ = run(["daily", "--offline", DAILY, "--now", "2026-10-19 09:00", "--json", "--no-write",
                             "--min-volume", "0", "--min-price", "0"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual(len(out["hits"]), 15)
        self.assertEqual(out["note"], "A scan is a list of charts that match a rule, not a list of stocks to buy.")


class CostCheckPositionCap(unittest.TestCase):
    """Regression: the cost check sized shares by max loss alone, so a tight stop implied a position
    larger than the account, where the INR 20 brokerage cap made costs look smaller than they are."""

    def setUp(self):
        self.model = scan.market_costs.DEFAULT_INDIA_COST_MODEL
        self.hit = {"symbol": "TIGHT", "price": 401.0, "or_high": 400.5, "or_low": 399.5}   # stop 400, risk 1

    def test_uncapped_and_capped(self):
        loose, _ = scan.cost_check(dict(self.hit), self.model, 500)
        capped, _ = scan.cost_check(dict(self.hit), self.model, 500, cap=37500)
        self.assertGreater(loose["qty"] * 401.0, 50000, "max loss alone implies more than the account")
        self.assertEqual(capped["qty"], 93)               # floor(37,500 / 401)
        self.assertTrue(capped["bound_by_position_cap"])
        self.assertFalse(loose["bound_by_position_cap"])
        self.assertGreater(capped["cost_share"], loose["cost_share"])

    def test_position_cap_from_config(self):
        self.assertEqual(scan.position_cap({"market": "IN", "budget": 50000, "max_position_pct": 75}), 37500)
        self.assertEqual(scan.position_cap({"market": "IN", "budget": 50000, "max_order_inr": 20000}), 20000)
        self.assertIsNone(scan.position_cap({"market": "IN"}))
        self.assertIsNone(scan.position_cap({"market": "IN", "budget": "lots"}))


class IndiaOrbCostFilter(unittest.TestCase):
    """India orb hits whose round-trip costs are a big share of the or-mid risk are left out."""

    DAY = "2026-12-15"
    NOW = "2026-12-15 09:40"

    def setUp(self):
        self.old = scan.market_config.current()
        self.d = tempfile.mkdtemp()
        self.wl = os.path.join(self.d, "watchlist.json")
        self.cfg = os.path.join(self.d, "config.json")
        scan.market_config.configure({"market": "IN"})
        # ETERNAL: tight range 407.70-413.00, or-mid stop 410.35, breakout close 413.30 (risk 2.95)
        eternal = bars_series(self.DAY, [411.0, 411.5, 411.0, 413.30, 413.4],
                              highs=[413.0, 412.5, 412.0, 413.5, 413.6],
                              lows=[407.7, 409.0, 410.0, 412.0, 412.5], start="09:15")
        # WIDE: range 95-110, or-mid stop 102.50, breakout close 111 (risk 8.50)
        wide = bars_series(self.DAY, [100.0, 105.0, 104.0, 111.0, 111.5],
                           highs=[110.0, 106.0, 105.0, 111.2, 111.8],
                           lows=[95.0, 99.0, 103.0, 108.0, 110.5], start="09:15")
        self.bundle = os.path.join(self.d, "bundle.json")
        with open(self.bundle, "w", encoding="utf-8") as fh:
            json.dump({"ETERNAL": self.chart(eternal), "WIDE": self.chart(wide)}, fh)
        self.config({"market": "IN", "max_loss_per_trade_inr": 500})

    def tearDown(self):
        scan.market_config.configure(self.old)
        shutil.rmtree(self.d)

    @staticmethod
    def chart(series):
        return {"chart": {"result": [{"meta": {}, "timestamp": series["t"], "indicators": {"quote": [{
            "open": series["c"], "high": series["h"], "low": series["l"], "close": series["c"],
            "volume": series["v"]}]}}], "error": None}}

    def config(self, values):
        with open(self.cfg, "w", encoding="utf-8") as fh:
            json.dump(values, fh)

    def orb(self, *extra):
        code, text, err = run(["orb", "--offline", self.bundle, "--now", self.NOW, "--min-price", "0",
                               "--config", self.cfg, "--out", self.wl] + list(extra))
        with open(self.wl, encoding="utf-8") as fh:
            return code, text, err, json.load(fh)

    def test_tight_india_hit_is_left_out_with_the_right_share(self):
        code, text, err, doc = self.orb()
        self.assertEqual(code, 0, err)
        self.assertEqual([h["symbol"] for h in doc["hits"]], ["WIDE"])
        self.assertEqual([h["symbol"] for h in doc["left_out_for_costs"]], ["ETERNAL"])
        check = doc["left_out_for_costs"][0]["cost_check"]
        self.assertEqual((check["stop"], check["risk_per_share"]), (410.35, 2.95))
        model = scan.market_config.current()["cost_model"]
        # qty: the most whole shares whose 2.95 risk plus costs fits 500 (gross alone allows 169)
        qty = check["qty"]
        self.assertLess(qty, 170)
        loss = lambda q: q * 2.95 + scan.market_costs.round_trip(413.30, 410.35, q, model, "buy")["total"]
        self.assertLessEqual(round(loss(qty), 2), 500)
        self.assertGreater(round(loss(qty + 1), 2), 500)
        est = scan.market_costs.round_trip(413.30, 410.35, qty, model, "buy")["total"]
        self.assertEqual(check["est_costs"], est)
        self.assertAlmostEqual(check["cost_share"], est / (2.95 * qty), places=4)
        # about 34% with the default 7 bps slippage (about 15% of it is fees, as in the live
        # review; the other 19% is slippage on a 0.7% stop)
        self.assertTrue(0.33 < check["cost_share"] < 0.35)
        self.assertEqual(doc["cost_filter"]["max_cost_share"], 0.10)
        self.assertEqual(doc["cost_filter"]["stop_rule"], "or-mid")
        self.assertTrue(check["cost_dominated"])
        self.assertEqual((check["stop_pct"], check["floor_stop_pct"]), (0.71, 2.45))
        self.assertRegex(text, r"COST-DOMINATED: skip  ETERNAL\s+stop 0\.71% of price < 2\.45% cost floor; "
                               r"costs 3\d\.\d% of the risk")

    def test_wide_range_hit_is_kept_with_its_cost_check(self):
        _, text, _, doc = self.orb()
        wide = doc["hits"][0]
        self.assertEqual(wide["cost_check"]["stop"], 102.5)
        self.assertEqual(wide["cost_check"]["risk_per_share"], 8.5)
        self.assertLess(wide["cost_check"]["cost_share"], 0.10)
        self.assertIn("costs %.1f%% of risk" % (wide["cost_check"]["cost_share"] * 100), text)

    def test_tradeable_and_cost_dominated_are_separated_with_the_minimum_stop(self):
        _, text, _, doc = self.orb()
        wide = doc["hits"][0]["cost_check"]
        self.assertEqual(wide["stop_pct"], round((doc["hits"][0]["price"] - 102.5) / doc["hits"][0]["price"] * 100, 2))
        self.assertIsNotNone(wide["min_stop_pct"])
        self.assertLess(wide["min_stop_pct"], wide["stop_pct"])
        self.assertIn("TRADEABLE", text)
        self.assertIn("costs under 10% of the risk at the opening-range-midpoint stop (1)", text)
        self.assertIn("stop %.2f%% (min %.2f%%)" % (wide["stop_pct"], wide["min_stop_pct"]), text)
        eternal = doc["left_out_for_costs"][0]["cost_check"]
        self.assertGreater(eternal["min_stop_pct"], eternal["stop_pct"])
        self.assertLess(text.index("TRADEABLE"), text.index("COST-DOMINATED: skip"))

    def test_output_text_lists_the_left_out_symbol(self):
        _, text, _, doc = self.orb()
        share = doc["left_out_for_costs"][0]["cost_check"]["cost_share"]
        self.assertIn("2 of 2 charts closed above their opening-range high by 09:40; 1 is left out for "
                      "costs (below), 1 kept:", text)
        # a COST-DOMINATED name is listed once, on its own line, not also in the summary
        self.assertIn("Left out for costs (estimated costs >= 10% of the risk at the opening-range-midpoint "
                      "stop):\n", text)
        self.assertIn("COST-DOMINATED: skip  ETERNAL", text)
        self.assertIn("costs %.1f%% of the risk" % (share * 100), text)
        self.assertEqual(text.count("ETERNAL"), 1)
        self.assertIn("1 hit, 1 left out for costs", text)

    def test_all_left_out_is_exit_1_and_said(self):
        code, text, _, doc = self.orb("--max-cost-share", "0.01", "--symbols", "ETERNAL")
        self.assertEqual(code, 1)
        self.assertEqual(doc["hits"], [])
        self.assertIn("1 of 1 charts closed above their opening-range high by 09:40, but it is left out for "
                      "costs (below).", text)
        self.assertNotIn("No chart closed above", text)

    def test_max_cost_share_zero_disables(self):
        code, text, _, doc = self.orb("--max-cost-share", "0")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(h["symbol"] for h in doc["hits"]), ["ETERNAL", "WIDE"])
        self.assertEqual(doc["left_out_for_costs"], [])
        self.assertNotIn("Left out for costs", text)
        self.assertNotIn("cost_check", doc["hits"][0])

    def test_config_max_cost_share_and_cli_override(self):
        self.config({"market": "IN", "max_loss_per_trade_inr": 500, "max_cost_share": 0.4})
        _, _, _, doc = self.orb()
        self.assertEqual(len(doc["hits"]), 2)
        _, _, _, doc = self.orb("--max-cost-share", "0.1")
        self.assertEqual([h["symbol"] for h in doc["left_out_for_costs"]], ["ETERNAL"])
        code, _, err = run(["orb", "--offline", self.bundle, "--now", self.NOW, "--config", self.cfg,
                            "--no-write", "--max-cost-share", "-1"])
        self.assertEqual(code, 1)
        self.assertIn("max_cost_share wants a number from 0 to 1", err)

    def test_no_cost_model_or_no_risk_skips_with_a_note(self):
        saved = scan._cost_model
        scan._cost_model = lambda: None          # India with no usable cost model: never guess
        try:
            code, text, _, doc = self.orb()
        finally:
            scan._cost_model = saved
        self.assertEqual(code, 0)
        self.assertEqual(len(doc["hits"]), 2)
        self.assertEqual(doc["left_out_for_costs"], [])
        self.assertIn("Cost check skipped: no cost model is configured", text)
        self.assertFalse(any("cost_check" in h for h in doc["hits"]))
        model = scan.market_config.PROFILES["IN"]["cost_model"]
        check, why = scan.cost_check({"price": 100.0, "or_high": 100.0, "or_low": 100.0}, model, 500)
        self.assertIsNone(check)
        self.assertIn("not above 0", why)
        check, why = scan.cost_check({"price": 413.3, "or_high": 413.0, "or_low": 407.7}, None, 500)
        self.assertEqual((check, why), (None, "no cost model is configured"))

    def test_us_scan_is_untouched(self):
        scan.market_config.configure({"market": "US"})
        code, text, _ = run(["orb", "--offline", WALL, "--now", "2026-10-19 10:15", "--min-price", "0",
                             "--out", self.wl, "--config", os.path.join(self.d, "missing.json"),
                             "--max-cost-share", "0.0001"])
        self.assertEqual(code, 0)
        self.assertIn("42 of 231 charts closed above their opening-range high by 10:15 AM:", text)
        self.assertNotIn("Left out for costs", text)
        self.assertNotIn("of risk", text)
        with open(self.wl, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(len(doc["hits"]), 42)
        for key in ("cost_filter", "left_out_for_costs", "cost_check_skipped"):
            self.assertNotIn(key, doc)
        self.assertFalse(any("cost_check" in h for h in doc["hits"]))


if __name__ == "__main__":
    unittest.main()
