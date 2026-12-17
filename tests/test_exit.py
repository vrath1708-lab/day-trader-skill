"""trader-exit tests. Bars for the ATR stop reuse tests/fixtures/trader-entry/
(TSLA's real Oct 19 2026 five-minute bars, see test_entry.py)."""

import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal

from _load import load, FIX, ROOT
import market_data

exitp = load("trader-exit", "exit")
entry = load("trader-entry", "entry")

TSLA = os.path.join(FIX, "trader-entry", "TSLA-2026-10-19-5m.json")

# trader/plan.json for the reel, exactly as the contract writes it
REEL_PLAN = {"created_by": "trader-exit", "symbol": "TSLA", "side": "buy", "date": "2026-10-19", "setup": "orb",
             "entry": 364.18, "entry_time": "10:15 AM", "entry_bar": 8, "interval": "5m",
             "opening_range": {"high": 362.18, "low": 354.47, "minutes": 15},
             "stop": 358.32, "stop_rule": "or_mid", "stop_label": "opening-range midpoint",
             "target": 370.04, "target_r": 1.0, "target_label": "1R (one times the risk)",
             "risk_per_share": 5.86, "reward_risk": 1.0, "flat_by": "15:55"}
REEL_ENTRY = {"created_by": "trader-entry", "symbol": "TSLA", "setup": "orb", "side": "buy", "date": "2026-10-19",
              "status": "triggered", "time": "10:15 AM", "bar_start": "10:10", "bar_index": 8, "price": 364.18,
              "level": 362.18, "interval": "5m", "opening_range": {"high": 362.18, "low": 354.47, "minutes": 15},
              "source": "yahoo", "checked_at": "2026-10-19T14:15:00Z"}


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue(), err.getvalue()


def c(entry_px, stop, target="2R", oh=362.18, ol=354.47, atr=None, n=None):
    sr, sp = exitp.parse_stop(stop)
    tr, tp = exitp.parse_target(target)
    return exitp.compute(entry_px, sr, sp, tr, tp, oh, ol, atr, n)


class Math(unittest.TestCase):
    def test_the_reel_or_mid_1r(self):
        p = c(364.18, "or-mid", "1R")
        self.assertEqual(p["stop"], Decimal("358.32"))           # floor(358.325)
        self.assertEqual(p["risk"], Decimal("5.86"))
        self.assertEqual(p["target"], Decimal("370.04"))
        self.assertEqual(p["reward_risk"], Decimal("1.00"))
        self.assertEqual(p["target_label"], "1R (one times the risk)")
        self.assertIn("rounded down", p["stop_detail"])

    def test_the_default_2r(self):
        p = c(364.18, "or-mid")
        self.assertEqual(p["target"], Decimal("375.90"))
        self.assertEqual(p["target_label"], "2R (two times the risk)")

    def test_raw_yahoo_floats_give_the_same_cents(self):
        p = c(364.1759948730469, "or-mid", "1R", 362.17999267578125, 354.4700012207031)
        self.assertEqual((p["entry"], p["stop"], p["target"]), (Decimal("364.18"), Decimal("358.32"), Decimal("370.04")))

    def test_other_stops(self):
        p = c(364.18, "or-low")
        self.assertEqual((p["stop"], p["risk"], p["target"]), (Decimal("354.47"), Decimal("9.71"), Decimal("383.60")))
        p = c(364.18, "price:358.329")
        self.assertEqual(p["stop"], Decimal("358.32"))              # rounds away from the entry
        p = c(364.18, "pct:1")
        self.assertEqual((p["stop"], p["risk"], p["target"]), (Decimal("360.53"), Decimal("3.65"), Decimal("371.48")))
        p = c(364.18, "atr:1.5", atr=3.2181, n=9)
        self.assertEqual(p["stop"], Decimal("359.35"))              # 364.18 - 4.82715 = 359.35285
        self.assertEqual(p["stop_label"], "1.5 x ATR(9) under the entry")

    def test_target_rounds_half_up_and_price_targets(self):
        p = c(100, "price:99.01", "1.5R", None, None)
        self.assertEqual(p["target"], Decimal("101.49"))            # 100 + 1.485
        self.assertEqual(p["target_label"], "1.5R (1.5 times the risk)")
        p = c(364.18, "or-mid", "price:372")
        self.assertEqual(p["reward_risk"], Decimal("1.33"))
        self.assertEqual(p["target_label"], "your price (1.33R)")
        self.assertEqual(p["target_r"], Decimal("1.33"))

    def test_refusals_say_why(self):
        cases = [("price:364.18", "2R", "at or above the entry"),
                 ("price:365", "2R", "at or above the entry"),
                 ("or-mid", "price:364", "at or below the entry"),
                 ("price:364.01", "2R", "too tight to survive the spread"),
                 ("pct:0.04", "2R", "too tight to survive the spread")]
        for stop, target, why in cases:
            with self.assertRaises(exitp.PlanError) as cm:
                c(364.18, stop, target)
            self.assertIn(why, str(cm.exception), stop)
        # 0.05% of 364.18 is 0.182: a $0.19 risk is allowed, $0.18 is not
        self.assertEqual(c(364.18, "price:363.99")["risk"], Decimal("0.19"))
        with self.assertRaises(exitp.PlanError):
            c(364.18, "price:364.00")
        with self.assertRaises(exitp.PlanError):
            c(358.00, "or-mid")                                     # the midpoint is above this entry
        for bad in ("mid-ish", "pct:100", "price:0", "atr:-1"):
            with self.assertRaises(exitp.PlanError):
                exitp.parse_stop(bad)
        for bad in ("0R", "R", "lots", "price:x"):
            with self.assertRaises(exitp.PlanError):
                exitp.parse_target(bad)
        with self.assertRaises(exitp.PlanError):
            c(364.18, "or-mid", oh=None, ol=None)
        with self.assertRaises(exitp.PlanError):
            c(364.18, "or-mid", oh=354.47, ol=362.18)

    def test_atr_on_the_session_bars(self):
        ch = exitp.load_chart("TSLA", "5m", None, TSLA)
        day = exitp.datetime.date(2026, 10, 19)
        bars = exitp.session_bars(ch, day, "5m", upto_slot=8)
        self.assertEqual(len(bars), 9)                              # 9:30 ... the 10:10 entry bar
        # by hand: the true range of each bar, the first one without the overnight gap
        trs, prev = [], None
        for b in bars:
            r = b["h"] - b["l"]
            if prev is not None:
                r = max(r, abs(b["h"] - prev), abs(b["l"] - prev))
            trs.append(r)
            prev = b["c"]
        self.assertAlmostEqual(trs[0], 362.18 - 354.47, places=4)
        atr, n = exitp.atr_of(bars)
        self.assertEqual(n, 9)
        self.assertAlmostEqual(atr, sum(trs) / 9, places=9)
        self.assertAlmostEqual(atr, 3.2182, places=4)
        # later in the day it uses the last 14 bars; the file's in-progress 10:45 bar and tick never count
        all_bars = exitp.session_bars(ch, day, "5m")
        self.assertEqual(len(all_bars), 15)
        self.assertEqual(exitp.atr_of(all_bars)[1], 14)


class IndiaSession(unittest.TestCase):
    def test_exit_uses_configured_indian_flatten_time(self):
        old = exitp.market_config.current()
        try:
            cfg = exitp.market_config.configure({"market": "IN"})
            flat_by, note = exitp.resolve_flat_by(
                datetime.date(2026, 12, 15), None, cfg, datetime.time(14, 0))
            self.assertEqual((flat_by, note), ("15:15", ""))
        finally:
            exitp.market_config.configure(old)


    def test_live_india_chart_requests_the_nse_symbol_not_the_us_adr(self):
        old, old_get = exitp.market_config.current(), exitp.yahoo_get
        seen = []
        chart = {"chart": {"result": [{"meta": {"symbol": "INFY.NS"}, "timestamp": [1765770300],
                                       "indicators": {"quote": [{"high": [1501.0], "low": [1499.0],
                                                                 "close": [1500.0]}]}}],
                           "error": None}}

        def fake(path):
            seen.append(path)
            return json.dumps(chart)
        try:
            exitp.market_config.configure({"market": "IN"})
            exitp.yahoo_get = fake
            result = exitp.load_chart("INFY", "5m", datetime.date(2026, 12, 15))
            self.assertTrue(seen[0].startswith("/v8/finance/chart/INFY.NS?"), seen)
            self.assertEqual(result["bars"][0]["c"], 1500.0)
            chart["chart"]["result"][0]["meta"]["symbol"] = "TCS.NS"
            with self.assertRaisesRegex(exitp.PlanError, "holds TCS.NS, not INFY"):
                exitp.load_chart("INFY", "5m", datetime.date(2026, 12, 15))
        finally:
            exitp.yahoo_get = old_get
            exitp.market_config.configure(old)


def groww_chart(symbol, starts_utc, step=300):
    """A Yahoo-shaped chart like the Groww provider emits."""
    stamps = [int((start - datetime.datetime(1970, 1, 1)).total_seconds()) for start in starts_utc]
    prices = [1500.0 + index for index in range(len(stamps))]
    return json.dumps({"chart": {"result": [{
        "meta": {"symbol": symbol, "dataGranularity": "%dm" % (step // 60),
                 "exchangeTimezoneName": "Asia/Kolkata"},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": prices, "high": [p + 1 for p in prices],
                                  "low": [p - 1 for p in prices], "close": prices,
                                  "volume": [1000] * len(prices)}]},
    }], "error": None}})


def fake_groww(built, text):
    class FakeGroww:
        def __init__(self, interval, days, *args, **kwargs):
            built.append((interval, days))

        def fetch(self, symbol):
            return market_data.ProviderResult("groww", text, {"provider": "groww"})
    return FakeGroww


class GrowwData(unittest.TestCase):
    def test_chart_comes_from_groww_and_the_forming_bar_is_dropped(self):
        old_config, old_provider = exitp.market_config.current(), market_data.GrowwProvider
        old_get, old_now = exitp.yahoo_get, exitp.utc_now
        built = []
        day = datetime.date(2026, 12, 15)
        starts = [datetime.datetime(2026, 12, 15, 3, 45) + datetime.timedelta(minutes=5 * n)
                  for n in range(16)]                       # 09:15 ... 10:30 IST
        try:
            exitp.market_config.configure({"market": "IN", "data_provider": "groww"})
            market_data.GrowwProvider = fake_groww(built, groww_chart("INFY.NS", starts))
            exitp.yahoo_get = lambda _path: self.fail("Yahoo must not be called")
            exitp.utc_now = lambda: datetime.datetime(2026, 12, 15, 5, 0)    # 10:30 IST
            chart = exitp.load_chart("INFY", "5m", day)
            self.assertEqual(built, [("5m", 1)])
            bars = exitp.session_bars(chart, day, "5m")
            self.assertEqual(len(bars), 15)                 # the 10:30 bar is still forming
            self.assertEqual(bars[-1]["c"], 1514.0)
        finally:
            market_data.GrowwProvider, exitp.yahoo_get, exitp.utc_now = old_provider, old_get, old_now
            exitp.market_config.configure(old_config)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def write(self, path, doc):
        with open(path, "w") as fh:
            json.dump(doc, fh)

    def plan(self, *args):
        return run(exitp, ["plan", "--now", "2026-10-19 10:16"] + list(args))

    def read_plan(self):
        with open(os.path.join("trader", "plan.json")) as fh:
            return json.load(fh)

    def test_entry_to_plan_end_to_end(self):
        code, _, _ = run(entry, ["check", "TSLA", "--offline", TSLA, "--now", "2026-10-19 10:15", "--write"])
        self.assertEqual(code, 0)
        code, text, err = self.plan("--stop", "or-mid", "--target", "1R", "--write")
        self.assertEqual(code, 0, err)
        p = self.read_plan()
        for k, v in REEL_PLAN.items():
            self.assertEqual(p[k], v, k)
        self.assertIn("Stop          $358.32  opening-range midpoint", text)
        self.assertIn("Target        $370.04  1R (one times the risk)", text)
        self.assertIn("Risk a share  $5.86 (1.61% of the entry)", text)
        self.assertIn("Reward:risk   1.0", text)
        self.assertIn("Flat by       15:55", text)
        self.assertIn("not a guarantee", text)
        self.assertIn("/trader-timemachine", text)
        self.assertNotIn("pro" + "fit", text.lower())   # never on screen
        code, text, _ = self.plan("--write")                       # the defaults: or-mid, 2R
        self.assertEqual(self.read_plan()["target"], 375.90)
        self.assertEqual(self.read_plan()["target_r"], 2.0)
        code, text, _ = run(exitp, ["show", "--now", "2026-10-19 10:20"])
        self.assertEqual(code, 0)
        self.assertIn("$375.90", text)
        self.assertNotIn("not today", text)
        code, text, _ = run(exitp, ["show", "--now", "2026-10-20 10:20"])
        self.assertIn("not today", text)

    def test_manual_flags_and_json(self):
        code, text, _ = self.plan("--symbol", "tsla", "--entry", "364.18", "--or-high", "362.18", "--or-low", "354.47",
                                  "--time", "10:15", "--entry-bar", "8", "--date", "2026-10-19", "--target", "1R",
                                  "--json")
        self.assertEqual(code, 0)
        p = json.loads(text)
        for k, v in REEL_PLAN.items():
            self.assertEqual(p[k], v, k)
        self.assertEqual(p["warnings"], [])

    def test_atr_stop_reads_bars(self):
        self.write(os.path.join("trader", "entry.json"), REEL_ENTRY)
        code, text, err = self.plan("--stop", "atr:1.5", "--offline", TSLA, "--json")
        self.assertEqual(code, 0, err)
        p = json.loads(text)
        self.assertEqual((p["stop"], p["risk_per_share"], p["target"]), (359.35, 4.83, 373.84))
        self.assertEqual((p["stop_rule"], p["atr_bars"]), ("atr", 9))
        self.assertAlmostEqual(p["atr"], 3.2182, places=4)
        code, _, err = self.plan("--stop", "atr:1.5", "--offline", TSLA, "--entry-bar", "1")
        self.assertEqual(code, 1)
        self.assertIn("at least 3 closed", err)

    def test_refusals_from_the_cli(self):
        self.write(os.path.join("trader", "entry.json"), dict(REEL_ENTRY, status="waiting", time=None, price=None,
                                                              bar_index=None, bar_start=None))
        code, _, err = self.plan()
        self.assertEqual(code, 1)
        self.assertIn("TSLA is waiting, not triggered", err)
        code, text, _ = self.plan("--entry", "362.19", "--json")    # plan ahead at the level
        self.assertEqual(code, 0)
        p = json.loads(text)
        self.assertEqual((p["entry"], p["stop"], p["entry_time"]), (362.19, 358.32, None))

        self.write(os.path.join("trader", "entry.json"), dict(REEL_ENTRY, setup="level", level=362.0))
        code, _, err = self.plan()
        self.assertIn("level setup has no opening-range stop", err)
        self.assertEqual(self.plan("--stop", "pct:1")[0], 0)

        code, _, err = self.plan("--side", "sell")
        self.assertIn("v2 plans longs only", err)
        self.write(os.path.join("trader", "entry.json"), dict(REEL_ENTRY, side="sell"))
        code, _, err = self.plan()
        self.assertIn("longs only", err)
        code, _, err = self.plan("--stop", "price:364.10")
        self.assertIn("longs only", err)
        os.remove(os.path.join("trader", "entry.json"))
        code, _, err = self.plan()
        self.assertIn("no entry", err)
        code, _, err = self.plan("--symbol", "TSLA")
        self.assertIn("needs --entry", err)
        code, _, err = self.plan("--symbol", "TSLA", "--from", "x.json", "--entry", "1")
        self.assertIn("not both", err)
        code, _, err = self.plan("--symbol", "TSLA", "--entry", "364.18", "--or-high", "362.18")
        self.assertIn("both --or-high and --or-low", err)
        self.assertNotIn("Traceback", err)

    def test_flat_by_config_half_day_and_late_entries(self):
        self.write(os.path.join("trader", "entry.json"), REEL_ENTRY)
        self.write(os.path.join("trader", "config.json"), {"flat_by": "15:45", "min_reward_risk": 1.5})
        code, text, _ = self.plan("--target", "1R", "--json")
        p = json.loads(text)
        self.assertEqual(p["flat_by"], "15:45")
        self.assertIn("under your min_reward_risk 1.5", p["warnings"][0])
        os.remove(os.path.join("trader", "config.json"))

        half = dict(REEL_ENTRY, date="2026-11-27")
        self.write(os.path.join("trader", "entry.json"), half)
        code, text, _ = run(exitp, ["plan", "--now", "2026-11-27 10:16"])
        self.assertEqual(code, 0)
        self.assertIn("Flat by       12:55 ET", text)
        self.assertIn("early close", text)
        code, _, err = run(exitp, ["plan", "--now", "2026-11-27 10:16", "--flat-by", "14:00"])
        self.assertEqual(code, 1)
        self.assertIn("after the 1:00 PM close", err)

        self.write(os.path.join("trader", "entry.json"), REEL_ENTRY)
        code, _, err = self.plan("--flat-by", "16:30")
        self.assertIn("after the 4:00 PM close", err)
        self.write(os.path.join("trader", "entry.json"), dict(REEL_ENTRY, time="3:58 PM"))
        code, _, err = self.plan()
        self.assertEqual(code, 1)
        self.assertIn("no time left to hold it", err)

    def test_show_without_a_plan(self):
        code, text, _ = run(exitp, ["show"])
        self.assertEqual(code, 1)
        self.assertIn("No plan", text)


class SkillDoc(unittest.TestCase):
    def test_skill_md(self):
        with open(os.path.join(ROOT, "trader-exit", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(ROOT, "trader-risk", "SKILL.md"), encoding="utf-8") as fh:
            risk = fh.read()
        self.assertTrue(text.startswith("---\nname: trader-exit\n"))
        self.assertGreater(len(text.splitlines()), 60)
        self.assertEqual(text[text.index("## Safety"):], risk[risk.index("## Safety"):])
        low = " ".join(text.lower().split())
        for must in ("before the entry", "a stop is a plan, not a guarantee", "day trading loses most people money", "/trader-timemachine", "/trader-budget", "longs only", "$358.32", "$370.04", "$5.86", "375.90", "too tight to survive the spread"):
            self.assertIn(must, low)
        for never in ("\u2014", "tick " + "by tick", "real " + "time", "pro" + "fit"):
            self.assertNotIn(never, low)


class LateEntryCheck(unittest.TestCase):
    """From a live NSE replay: ETERNAL triggered at 413.30, then sat at 410.65 by 10:15."""

    def plan(self):
        stop_rule, stop_param = exitp.parse_stop("or-mid")
        target_rule, target_param = exitp.parse_target("2R")
        return exitp.compute(413.30, stop_rule, stop_param, target_rule, target_param, 412.45, 408.25)

    def test_price_hugging_the_stop_is_flagged_as_noise(self):
        late = exitp.late_entry_check({"close": 410.65, "bar_start": "10:10"}, self.plan())
        self.assertEqual(late["check"]["status"], "inside_noise")
        text = " ".join(late["warnings"])
        self.assertIn("risk", text)
        self.assertIn("LATE: only", text)
        self.assertIn("not a better trade", text)

    def test_price_back_below_the_breakout_level_has_not_held(self):
        # TCS, 17 Dec 2026: triggered 2556.40 over the 2551.00 range high, 2539.50 by 10:15
        late = exitp.late_entry_check({"close": 411.00, "bar_start": "10:10"}, self.plan(), level=412.45)
        self.assertEqual(late["check"]["status"], "below_level")
        self.assertIn("back below the breakout level", late["warnings"][0])
        self.assertIn("has not held", late["warnings"][0])
        # above the level it is an ordinary late entry
        late = exitp.late_entry_check({"close": 412.90, "bar_start": "10:10"}, self.plan(), level=412.45)
        self.assertEqual(late["check"]["status"], "open")
        # the stop and the target are checked first
        late = exitp.late_entry_check({"close": 410.00}, self.plan(), level=412.45)
        self.assertEqual(late["check"]["status"], "at_or_below_stop")

    def test_price_at_or_below_the_stop_means_the_setup_failed(self):
        late = exitp.late_entry_check({"close": 410.00, "bar_start": "10:10"}, self.plan())
        self.assertEqual(late["check"]["status"], "at_or_below_stop")
        self.assertIn("Do not enter", late["warnings"][0])

    def test_price_past_the_target_is_spent(self):
        late = exitp.late_entry_check({"close": 420.00}, self.plan())
        self.assertEqual(late["check"]["status"], "at_or_past_target")

    def test_modest_drift_only_restates_the_numbers(self):
        late = exitp.late_entry_check({"close": 414.00, "bar_start": "09:40"}, self.plan())
        self.assertEqual(late["check"]["status"], "open")
        self.assertEqual(len(late["warnings"]), 1)
        self.assertNotIn("LATE", late["warnings"][0])

    def test_no_last_close_or_same_price_means_no_check(self):
        self.assertIsNone(exitp.late_entry_check(None, self.plan()))
        self.assertIsNone(exitp.late_entry_check({"close": 413.30}, self.plan()))

class QaRegressions(unittest.TestCase):
    """QA: plans written for closed days or after flat-by; a raw stop shown already rounded."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump({"market": "IN"}, fh)
        self.old = exitp.market_config.current()

    def tearDown(self):
        exitp.market_config.configure(self.old)
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def plan(self, now, *extra):
        return run(exitp, ["plan", "--symbol", "ETERNAL", "--entry", "413.3", "--or-high", "412.45",
                           "--or-low", "408.25", "--now", now, "--write"] + list(extra))

    def test_no_plan_on_a_closed_day_an_unverified_year_or_after_flat_by(self):
        for now, word in (("2027-01-04 10:15", "not verified"), ("2026-12-19 10:15", "not a trading day"),
                          ("2026-12-16 15:20", "at or after the flat-by 15:15")):
            code, text, err = self.plan(now)
            self.assertEqual(code, 1, now)
            self.assertIn(word, err)
            self.assertFalse(os.path.exists(os.path.join("trader", "plan.json")), now)
        code, _, err = self.plan("2026-12-16 10:15", "--date", "2026-12-15")      # yesterday's session is over
        self.assertEqual(code, 1)
        self.assertIn("flat-by", err)
        code, _, err = self.plan("2026-12-16 10:15")
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.exists(os.path.join("trader", "plan.json")))

    def test_the_raw_stop_shows_enough_decimals_to_be_rounded_down(self):
        exitp.market_config.configure({"market": "US"})
        got = c(413.30, "or-mid", oh=410.33, ol=408.00)
        self.assertEqual(got["stop"], Decimal("409.16"))
        self.assertIn("= $409.165, rounded down", got["stop_detail"])
        self.assertIn("= $358.325, rounded down", c(364.18, "or-mid")["stop_detail"])
        self.assertIn("= $409.167, rounded down", c(413.30, "pct:1")["stop_detail"])
        self.assertNotIn("rounded", c(413.30, "or-mid", oh=412.45, ol=408.25)["stop_detail"])


if __name__ == "__main__":
    unittest.main()
