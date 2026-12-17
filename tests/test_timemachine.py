import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import random
import shutil
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX
import market_data

tm = load("trader-timemachine", "timemachine")

DIR = os.path.join(FIX, "trader-timemachine")
TSLA = os.path.join(DIR, "TSLA-60d5m.json.gz")   # Yahoo v8 chart, range=60d interval=5m, fetched 2026-10-19 10:49 ET
with gzip.open(TSLA, "rt", encoding="utf-8") as _fh:
    TEXT = _fh.read()
NOW = "2026-10-19 10:50"
NOW_UTC = tm.parse_now(NOW)

# the reel's plan, as trader-exit writes it (CONTRACT.md)
PLAN = {"created_by": "trader-exit", "symbol": "TSLA", "side": "buy", "date": "2026-10-19", "setup": "orb",
        "entry": 364.18, "entry_time": "10:15 AM", "entry_bar": 8, "interval": "5m",
        "opening_range": {"high": 362.18, "low": 354.47, "minutes": 15},
        "stop": 358.32, "stop_rule": "or_mid", "stop_label": "opening-range midpoint",
        "target": 370.04, "target_r": 1.0, "target_label": "1R (one times the risk)",
        "risk_per_share": 5.86, "reward_risk": 1.0, "flat_by": "15:55"}

# fingerprints of the reel's refs/sim-out.json (sim.py mid 1, seed 19): proves bit-for-bit equality
SIM_BANDS = "b9b7c006a733c68b"
SIM_PATHS = "90f313ef40c576a0"
SIM_TRADES = "0058bef72b0dcdee"
SIM_HIST = {"lo": 351.75, "hi": 377.39,
            "bins": [107, 109, 128, 199, 252, 331, 465, 571, 689, 694, 757, 811, 761, 732, 686, 558, 503, 452,
                     327, 244, 160, 125, 102, 78]}


def sha(x):
    return hashlib.sha256(json.dumps(x).encode("utf-8")).hexdigest()[:16]


def plan(**kw):
    raw = dict(PLAN)
    raw.update(kw)
    return tm.normalize_plan(raw)


def machine(p=None, text=TEXT, now=NOW_UTC, **kw):
    return tm.time_machine(text, p or plan(), now, **kw)


def edited(fn):
    """The fixture's chart JSON, changed by fn(result), back as text."""
    doc = json.loads(TEXT)
    fn(doc["chart"]["result"][0])
    return json.dumps(doc)


def keep_bars(result, keep):
    """Keep only the bars where keep(ts) is true."""
    q = result["indicators"]["quote"][0]
    idx = [i for i, ts in enumerate(result["timestamp"]) if keep(ts)]
    result["timestamp"] = [result["timestamp"][i] for i in idx]
    for k in q:
        q[k] = [q[k][i] for i in idx]


def et(ts):
    return tm.to_eastern(tm.utc_of(ts))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = tm.main(argv)
    return code, out.getvalue(), err.getvalue()


class Reel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = machine()

    def test_the_reel_odds(self):
        m = self.doc["mc"]
        self.assertEqual((m["replays"], m["seed"], m["window"], m["until"]), (10000, 19, 2, "16:00"))
        self.assertEqual(m["pool_sessions"], 59)
        self.assertEqual(m["bars_left"], 69)
        self.assertEqual((m["pool_from"], m["pool_to"]), ("2026-07-27", "2026-10-16"))
        self.assertEqual(m["p_target"], 0.2938)
        self.assertEqual(m["p_stop"], 0.2548)
        self.assertEqual(m["p_neither"], 0.4514)
        self.assertEqual(m["p_green"], 0.5168)
        self.assertEqual(m["median_close"], 364.36)
        self.assertEqual(m["p5_close"], 355.54)
        self.assertEqual(m["p95_close"], 373.54)
        self.assertEqual(m["avg_R"], 0.034)
        self.assertEqual(m["r_at_target"], 1.0)

    def test_bit_for_bit_with_the_reel_sim(self):
        m = self.doc["mc"]
        self.assertEqual(sha(m["bands"]), SIM_BANDS)
        self.assertEqual(len(m["sample_paths"]), 160)
        self.assertEqual(sha(m["sample_paths"]), SIM_PATHS)
        self.assertEqual(m["hist"], SIM_HIST)
        self.assertEqual(m["bands"][-1], [355.42, 360.91, 364.46, 368.12, 373.65])

    def test_the_history_replay(self):
        h = self.doc["history"]
        self.assertEqual((h["sessions"], h["triggered"]), (59, 33))
        self.assertEqual((h["target"], h["stop"], h["close"], h["green"]), (13, 15, 5, 15))
        self.assertEqual(h["avg_R"], -0.062)
        self.assertEqual(h["rule"], {"setup": "orb", "or_minutes": 15, "stop_rule": "or_mid", "target_r": 1.0})
        slim = [{"date": t["date"], "entry": t["entry"], "outcome": t["outcome"], "R": t["R"]} for t in h["trades"]]
        self.assertEqual(sha(slim), SIM_TRADES)
        first = h["trades"][0]
        self.assertEqual((first["date"], first["entry"], first["stop"], first["target"], first["outcome"]),
                         ("2026-07-28", 307.97, 304.89, 311.05, "target"))
        self.assertTrue(0 <= first["score"] <= 100)
        self.assertIn("market_structure", first["score_breakdown"])
        self.assertEqual(h["walk_forward"]["score_validation"]["method"],
                         "fixed_score_bands_out_of_sample_only")
        self.assertTrue(all(band["status"] == "insufficient_sample"
                            for band in h["walk_forward"]["score_validation"]["bands"]))

    def test_the_verdict_says_coin_flip(self):
        self.assertEqual(self.doc["verdict"], "Close to a coin flip: target first 29.4 % vs stop first 25.5 %.")
        # 1R breaks even at 50 % of the replays that hit one side; the reel's target got 53.6 %
        gap, share, even = tm.lean(self.doc["mc"])
        self.assertEqual((round(share, 3), even), (0.536, 0.5))
        self.assertEqual(self.doc["verdict_notes"],
                         ["45.1 % of the replays hit neither by 4:00 PM; the price at 4:00 PM decides those."])

    def test_bands_start_at_the_entry(self):
        m = self.doc["mc"]
        self.assertEqual(m["bands"][0], [364.18] * 5)
        self.assertEqual(len(m["bands"]), 70)
        self.assertEqual((m["band_times"][0], m["band_times"][-1], len(m["band_times"])), ("10:15", "16:00", 70))
        self.assertTrue(all(p[0] == 364.18 and len(p) == 70 for p in m["sample_paths"]))

    def test_the_plan_is_carried_through(self):
        p = self.doc["plan"]
        self.assertEqual((p["symbol"], p["entry"], p["stop"], p["target"], p["entry_bar"], p["entry_time"]),
                         ("TSLA", 364.18, 358.32, 370.04, 8, "10:15 AM"))
        self.assertEqual((p["risk_per_share"], p["target_r"], p["flat_by"]), (5.86, 1.0, "15:55"))
        self.assertEqual(self.doc["warnings"], [
            "The provider did not report exchangeDataDelayedBy; data-delay status is unknown."])

    def test_the_text_report(self):
        text = "\n".join(tm.report(self.doc))
        for line in ("TSLA buy, Monday 2026-10-19: entry 364.18 at 10:15 AM (bar 8), stop 358.32, target 370.04",
                     "10,000 replays", "69 five-minute bars", "seed 19", "59 full sessions",
                     "target first   29.4 %", "stop first     25.5 %", "neither        45.1 %   still open at 4:00 PM",
                     "green          51.7 %", "median 364.36, 90 % of replays between 355.54 and 373.54",
                     "Average R: +0.034", "fired 33 times: 13 target, 15 stop, 5 neither. Average R -0.062",
                     "Chronological holdout (fixed rule; no parameter fitting)",
                     "Wilson interval", "Prior-session trend regimes",
                     "Close to a coin flip: target first 29.4 % vs stop first 25.5 %.\n45.1 % of the replays "
                     "hit neither by 4:00 PM; the price at 4:00 PM decides those.", "not a prediction", "--seed 19"):
            self.assertIn(line, text)
        for word in ("profit", "P&L", "guarantee", "real time", "tick by tick"):
            self.assertNotIn(word, text)


class Seeds(unittest.TestCase):
    def test_same_seed_same_numbers(self):
        a = machine(replays=2000, seed=5)["mc"]
        b = machine(replays=2000, seed=5)["mc"]
        self.assertEqual(a, b)

    def test_another_seed_gives_other_numbers(self):
        m = machine(seed=7)["mc"]
        self.assertNotEqual((m["p_target"], m["p_stop"], m["median_close"]), (0.2938, 0.2548, 364.36))
        self.assertAlmostEqual(m["p_target"] + m["p_stop"] + m["p_neither"], 1.0, places=6)
        self.assertNotEqual(sha(m["bands"]), SIM_BANDS)

    def test_the_draws_are_stable_across_pythons(self):
        # random.Random(seed), randint and choice are stable since Python 3.2; the reel numbers above
        # are the real proof, this pins the first draws so a failure points at the RNG
        r = random.Random(19)
        self.assertEqual([r.randint(-2, 2) for _ in range(8)], [-2, 2, -2, 2, -1, 1, 0, 2])
        self.assertEqual(r.choice(range(59)), 18)

    def test_window_and_replays(self):
        a = machine(replays=500, window=0)["mc"]
        self.assertEqual((a["replays"], a["window"]), (500, 0))
        self.assertNotEqual(a["bands"], machine(replays=500)["mc"]["bands"])
        with self.assertRaises(tm.TMError):
            machine(replays=0)
        with self.assertRaises(tm.TMError):
            machine(window=11)


class StatisticalValidation(unittest.TestCase):
    def test_wilson_interval_and_break_even_assessment(self):
        self.assertEqual(tm.wilson_interval(5, 10, 0.95), [0.2366, 0.7634])
        self.assertIsNone(tm.wilson_interval(0, 0, 0.95))
        trades = ([{"outcome": "target"}] * 9 + [{"outcome": "stop"}] +
                  [{"outcome": "close"}] * 3)
        validation = tm.outcome_validation(trades, 1.0, 0.95)
        self.assertEqual(validation["decisive_trades"], 10)
        self.assertEqual(validation["target_share"], 0.9)
        self.assertEqual(validation["assessment"], "above_break_even")
        self.assertEqual(validation["gross_break_even_target_share"], 0.5)

    def test_regime_uses_only_preceding_complete_sessions(self):
        sessions = []
        for index in range(22):
            close = 200.0 if index == 20 else 100.0
            sessions.append(("2026-01-%02d" % (index + 1), {0: {"c": close}}))
        regimes = tm._session_regimes(sessions, 20, 2.0)
        self.assertEqual(regimes["2026-01-20"], "insufficient_history")
        self.assertEqual(regimes["2026-01-21"], "sideways")
        self.assertEqual(regimes["2026-01-22"], "uptrend")

    def test_chronological_holdout_keeps_later_sessions_out_of_earlier_summary(self):
        sessions = [("2026-01-%02d" % (index + 1), {}) for index in range(10)]
        trades = [
            {"date": day, "outcome": "target" if index == 9 else "stop", "R": 1.0}
            for index, (day, _) in enumerate(sessions)
        ]
        result = tm._walk_forward_summary(sessions, trades, 0.3, 1.0, 0.95)
        self.assertEqual(result["earlier"]["sessions"], 7)
        self.assertEqual(result["earlier"]["triggered"], 7)
        self.assertEqual(result["earlier"]["validation"]["target_share"], 0.0)
        self.assertEqual(result["holdout"]["sessions"], 3)
        self.assertEqual(result["holdout"]["triggered"], 3)
        self.assertAlmostEqual(result["holdout"]["validation"]["target_share"], 1.0 / 3.0, places=3)
        self.assertEqual(len(result["folds"]), 3)
        self.assertEqual([(fold["from"], fold["to"]) for fold in result["folds"]],
                         [("2026-01-08", "2026-01-08"), ("2026-01-09", "2026-01-09"),
                          ("2026-01-10", "2026-01-10")])
        self.assertIn("no parameters are fitted", result["method"])

    def test_validation_configuration_merges_and_rejects_bad_values(self):
        old = tm.market_config.current()
        try:
            profile = tm.market_config.configure({
                "market": "US", "timemachine_validation": {"lookback_sessions": 12}})
            self.assertEqual(profile["timemachine_validation"]["lookback_sessions"], 12)
            self.assertEqual(profile["timemachine_validation"]["holdout_fraction"], 0.30)
            self.assertEqual(profile["timemachine_validation"]["forward_folds"], 3)
            with self.assertRaises(tm.market_config.MarketConfigError):
                tm.market_config.configure({
                    "market": "US", "timemachine_validation": {"confidence_level": 1.0}})
        finally:
            tm.market_config.configure(old)


class PerformanceMetrics(unittest.TestCase):
    def trades(self, rs, net=None):
        rows = [{"date": "2026-01-%02d" % (index + 1), "R": r} for index, r in enumerate(rs)]
        if net is not None:
            for row, value in zip(rows, net):
                row["net_pnl"] = value
        return rows

    def test_r_metrics_follow_the_trade_sequence(self):
        result = tm.performance_metrics(self.trades([1.0, -1.0, -1.0, 2.0, -0.5]))
        self.assertEqual(result["trades"], 5)
        self.assertEqual((result["wins"], result["losses"], result["flat"]), (2, 3, 0))
        self.assertEqual(result["win_rate"], 0.4)
        self.assertEqual(result["expectancy_r"], 0.1)
        self.assertEqual(result["profit_factor_r"], 1.2)
        self.assertEqual(result["total_r"], 0.5)
        self.assertEqual(result["max_drawdown_r"], 2.0)
        self.assertEqual(result["max_drawdown_from"], "2026-01-01")
        self.assertEqual(result["max_drawdown_to"], "2026-01-03")
        self.assertEqual(result["longest_losing_streak"], 2)
        stdev = (sum((r - 0.1) ** 2 for r in (1.0, -1.0, -1.0, 2.0, -0.5)) / 4.0) ** 0.5
        self.assertAlmostEqual(result["sharpe_per_trade"], round(0.1 / stdev, 3), places=6)
        self.assertAlmostEqual(result["sortino_per_trade"], round(0.1 / (2.25 / 5.0) ** 0.5, 3), places=6)
        self.assertIn("not annualized", " ".join(result["assumptions"]))

    def test_a_loss_first_counts_against_the_starting_equity(self):
        result = tm.performance_metrics(self.trades([-1.0, 1.0]))
        self.assertEqual(result["max_drawdown_r"], 1.0)
        self.assertIsNone(result["max_drawdown_from"])
        self.assertEqual(result["max_drawdown_to"], "2026-01-01")

    def test_undefined_ratios_are_none_not_infinite(self):
        empty = tm.performance_metrics([])
        self.assertEqual(empty["trades"], 0)
        for key in ("win_rate", "expectancy_r", "profit_factor_r", "sharpe_per_trade",
                    "sortino_per_trade", "max_drawdown_r"):
            self.assertIsNone(empty[key])
        winners = tm.performance_metrics(self.trades([1.0, 1.0]))
        self.assertIsNone(winners["profit_factor_r"])
        self.assertIsNone(winners["sortino_per_trade"])
        self.assertIsNone(winners["sharpe_per_trade"])
        self.assertEqual(winners["max_drawdown_r"], 0.0)
        single = tm.performance_metrics(self.trades([-1.0]))
        self.assertIsNone(single["sharpe_per_trade"])

    def test_net_money_metrics_only_when_costs_are_present(self):
        self.assertNotIn("net_pnl", tm.performance_metrics(self.trades([1.0, -1.0])))
        result = tm.performance_metrics(self.trades([1.0, -1.0, 1.0], net=[90.0, -110.0, 40.0]))
        self.assertEqual(result["net_pnl"]["total"], 20.0)
        self.assertEqual(result["net_pnl"]["max_drawdown"], 110.0)
        self.assertEqual(result["net_pnl"]["profit_factor"], round(130.0 / 110.0, 3))

    def test_holdout_metrics_use_only_holdout_trades(self):
        sessions = [("2026-01-%02d" % (index + 1), {}) for index in range(10)]
        trades = [{"date": day, "outcome": "stop" if index < 7 else "target",
                   "R": -1.0 if index < 7 else 1.0}
                  for index, (day, _) in enumerate(sessions)]
        result = tm._walk_forward_summary(sessions, trades, 0.3, 1.0, 0.95)
        self.assertEqual(result["earlier"]["metrics"]["trades"], 7)
        self.assertEqual(result["earlier"]["metrics"]["max_drawdown_r"], 7.0)
        self.assertEqual(result["holdout"]["metrics"]["trades"], 3)
        self.assertEqual(result["holdout"]["metrics"]["max_drawdown_r"], 0.0)
        self.assertEqual(result["folds"][0]["metrics"]["trades"], 1)

    def test_the_reel_history_reports_metrics(self):
        doc = machine()
        metrics = doc["history"]["metrics"]
        self.assertEqual(metrics["trades"], 33)
        self.assertEqual(metrics["expectancy_r"], doc["history"]["avg_R"])
        self.assertGreater(metrics["max_drawdown_r"], 0)
        self.assertNotIn("net_pnl", metrics)
        text = "\n".join(tm.report(doc))
        self.assertIn("Trade metrics (per trade, R units, not annualized)", text)
        self.assertIn("max drawdown", text)
        self.assertIn("Sharpe", text)


class TradeBootstrap(unittest.TestCase):
    def test_same_seed_same_numbers_and_new_seed_new_draws(self):
        rs = [1.0, -1.0, -1.0, 2.0, -0.5, 1.0, -1.0, 0.5, -1.0, 2.0, -1.0, 1.0]
        first, again = tm.trade_bootstrap(rs, seed=7), tm.trade_bootstrap(rs, seed=7)
        self.assertEqual(first, again)
        # Large runs of a discrete sequence settle on the same percentiles; a small
        # run shows that the seed really drives the draws.
        self.assertNotEqual(tm.trade_bootstrap(rs, seed=7, resamples=15),
                            tm.trade_bootstrap(rs, seed=8, resamples=15))
        self.assertTrue(first["available"])
        self.assertEqual(first["block_length"], 2)       # round(12 ** (1/3)) = 2
        self.assertEqual((first["resamples"], first["trades_per_resample"]), (2000, 12))
        low, mid, high = (first["total_r"][key] for key in ("p05", "p50", "p95"))
        self.assertLessEqual(low, mid)
        self.assertLessEqual(mid, high)
        self.assertLessEqual(first["max_drawdown_r"]["p50"], first["max_drawdown_r"]["p95"])
        self.assertTrue(0 <= first["share_total_r_below_zero"] <= 1)

    def test_constant_sequences_have_no_spread(self):
        wins = tm.trade_bootstrap([1.0] * 27, seed=3)
        self.assertEqual(wins["block_length"], 3)
        self.assertEqual(wins["total_r"], {"p05": 27.0, "p50": 27.0, "p95": 27.0})
        self.assertEqual(wins["max_drawdown_r"], {"p50": 0.0, "p95": 0.0})
        self.assertEqual(wins["share_total_r_below_zero"], 0.0)
        losses = tm.trade_bootstrap([-1.0] * 10, seed=3)
        self.assertEqual(losses["max_drawdown_r"]["p95"], 10.0)
        self.assertEqual(losses["share_total_r_below_zero"], 1.0)

    def test_short_histories_are_skipped_with_a_reason(self):
        result = tm.trade_bootstrap([1.0] * 9)
        self.assertFalse(result["available"])
        self.assertIn("at least 10", result["reason"])
        self.assertEqual(tm._bootstrap_line(result), "Trade bootstrap: skipped (%s)." % result["reason"])

    def test_the_reel_reports_the_bootstrap_with_the_run_seed(self):
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW, "--json", "--seed", "11"])
        self.assertEqual(code, 0, err)
        boot = json.loads(text)["history"]["metrics"]["bootstrap"]
        self.assertTrue(boot["available"])
        self.assertEqual((boot["seed"], boot["trades_per_resample"], boot["block_length"]), (11, 33, 3))
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW])
        self.assertEqual(code, 0, err)
        self.assertIn("Trade bootstrap (2,000 resamples, blocks of 3 trades, seed 19)", text)


class IndiaCosts(unittest.TestCase):
    def test_history_cutoff_uses_the_latest_cutoff_with_twenty_complete_sessions(self):
        old = tm.market_config.current()
        try:
            profile = tm.configure_market({"market": "IN"})
            dates = []
            day = datetime.date(2026, 10, 19)
            while len(dates) < 20:
                if tm.market_config.session(day, profile):
                    dates.append(day)
                day -= datetime.timedelta(days=1)
            days = {}
            for session_day in dates:
                days[session_day.isoformat()] = {
                    slot: {"date": session_day.isoformat(), "slot": slot, "c": 100.0,
                           "o": 100.0, "h": 101.0, "l": 99.0}
                    for slot in range(75)
                }
            cutoff, sessions, _ = tm.select_history(days, "2026-10-20", 5)
            self.assertEqual((cutoff, len(sessions)), (75, 20))
            first_day = min(days)
            del days[first_day][74]
            cutoff, sessions, _ = tm.select_history(days, "2026-10-20", 5)
            self.assertEqual((cutoff, len(sessions)), (74, 20))
        finally:
            tm.configure_market(old)

    def test_simulation_reports_gross_and_net_at_configured_quantity(self):
        old = tm.market_config.current()
        try:
            profile = tm.configure_market({"market": "IN"})
            pool = [[(1.0, 1.005, 0.995, 1.0)] for _ in range(tm.SESSION_BARS)]
            result = tm.simulate(pool, 100, 90, 110, 0, 2, replays=20,
                                 cost_model=profile["cost_model"], quantity=3)
            self.assertEqual(result["quantity"], 3)
            self.assertEqual(result["avg_gross_pnl"], 0)
            self.assertGreater(result["avg_costs"], 0)
            self.assertLess(result["avg_net_pnl"], result["avg_gross_pnl"])
        finally:
            tm.configure_market(old)

    def test_plan_quantity_must_be_a_positive_whole_number(self):
        self.assertEqual(tm.normalize_plan(dict(PLAN, qty=4))["qty"], 4)
        with self.assertRaises(tm.TMError):
            tm.normalize_plan(dict(PLAN, qty=0))

    def test_indian_run_uses_flatten_cutoff_and_reports_net_pnl(self):
        old = tm.market_config.current()
        try:
            profile = tm.configure_market({"market": "IN"})
            plan_day = datetime.date(2026, 10, 19)
            stamps, opened, high, low, close, volume = [], [], [], [], [], []
            session_days = []
            day = plan_day - datetime.timedelta(days=1)
            while len(session_days) < 20:
                if tm.market_config.session(day, profile):
                    session_days.append(day)
                day -= datetime.timedelta(days=1)
            session_days.reverse()
            for day in session_days + [plan_day]:
                for slot in range(75):
                    if day in session_days[:2] and slot >= 72:
                        continue
                    local = datetime.datetime.combine(day, datetime.time(9, 15))
                    local += datetime.timedelta(minutes=5 * slot)
                    utc = tm.market_config.to_utc(local, profile)
                    stamps.append(int((utc - datetime.datetime(1970, 1, 1)).total_seconds()))
                    base = (100.0, 100.5, 99.5, 100.0) if slot < 3 else (
                        101.0, 101.5, 100.5, 101.0)
                    opened.append(base[0])
                    high.append(base[1])
                    low.append(base[2])
                    close.append(base[3])
                    volume.append(10)
            now_utc = tm.market_config.to_utc(datetime.datetime(2026, 10, 19, 9, 36), profile)
            now_ts = int((now_utc - datetime.datetime(1970, 1, 1)).total_seconds())
            result = {
                "meta": {"symbol": "RELIANCE.NS", "dataGranularity": "5m", "regularMarketTime": now_ts,
                         "exchangeTimezoneName": "Asia/Kolkata"},
                "timestamp": stamps,
                "indicators": {"quote": [{"open": opened, "high": high, "low": low,
                                          "close": close, "volume": volume}]},
            }
            text = json.dumps({"chart": {"result": [result], "error": None}})
            raw_plan = {
                "symbol": "RELIANCE", "date": plan_day.isoformat(), "setup": "orb",
                "entry": 101, "stop": 100, "target": 102, "entry_time": "9:35 AM", "qty": 2,
            }
            doc = tm.time_machine(text, tm.normalize_plan(raw_plan), now_utc, replays=20)
            self.assertEqual(doc["mc"]["until"], "15:15")
            self.assertEqual(doc["data"]["history_cutoff"], "15:15")
            self.assertEqual(doc["data"]["quality"]["summary"]["selected_cutoff_complete_sessions"], 20)
            self.assertEqual(doc["data"]["quality"]["summary"]["late_window_complete_before_plan"], 18)
            self.assertEqual(doc["data"]["quality"]["summary"]["late_window_sessions_before_plan"], 20)
            self.assertEqual(doc["mc"]["quantity"], 2)
            self.assertGreater(doc["mc"]["avg_costs"], 0)
            self.assertLess(doc["mc"]["avg_net_pnl"], doc["mc"]["avg_gross_pnl"])
            self.assertEqual(doc["history"]["triggered"], 20)
            self.assertEqual(doc["history"]["total_gross_pnl"], 0)
            self.assertLess(doc["history"]["total_net_pnl"], 0)
            report = "\n".join(tm.report(doc))
            self.assertIn("estimated costs", report)
            self.assertIn("History P&L for 2 shares", report)
            self.assertIn("net_pnl", doc["history"]["metrics"])
            self.assertIn("Net P&L metrics", report)
            self.assertTrue(any("confirm the schedule with your broker" in warning for warning in doc["warnings"]))
        finally:
            tm.configure_market(old)


class Bars(unittest.TestCase):
    def setUp(self):
        self.result = tm.chart_result(TEXT, "TSLA")

    def test_the_in_progress_tick_is_dropped(self):
        meta, bars, dropped = tm.parse_bars(self.result, NOW_UTC)
        self.assertEqual(dropped, {"no_price": 0, "off_grid": 1, "not_complete": 1, "outside_hours": 0,
                                   "invalid_timestamp": 0, "invalid_ohlc": 0, "invalid_volume": 0,
                                   "duplicate_timestamp": 0})
        last = bars[-1]
        self.assertEqual((last["date"], last["start"], last["slot"]), ("2026-10-19", "10:40", 14))
        # with the real clock (any time later) the data's own time still marks 10:45 as in progress
        self.assertEqual(tm.parse_bars(self.result, tm.parse_now(None))[1][-1]["start"], "10:40")
        entry = [b for b in bars if b["date"] == "2026-10-19" and b["slot"] == 8][0]
        self.assertEqual((entry["start"], entry["c"]), ("10:10", 364.1759948730469))

    def test_now_pins_the_clock(self):
        bars = tm.parse_bars(self.result, tm.parse_now("2026-10-19 10:12"))[1]
        today = [b for b in bars if b["date"] == "2026-10-19"]
        self.assertEqual(len(today), 8)
        with self.assertRaises(tm.TMError) as cm:
            machine(now=tm.parse_now("2026-10-19 10:12"))
        self.assertIn("not in the data", str(cm.exception))
        self.assertIn("10:05 bar", str(cm.exception))
        self.assertEqual(machine(now=tm.parse_now("2026-10-19 10:15"), replays=200)["mc"]["pool_sessions"], 59)

    def test_daylight_saving(self):
        stamps = [1793367000,   # 2026-10-30 13:30Z = 9:30 EDT
                  1793629800,   # 2026-11-02 14:30Z = 9:30 EST
                  1793626200,   # 2026-11-02 13:30Z = 8:30 EST, before the open
                  1793649600]   # 2026-11-02 20:00Z = 15:00 EST
        res = {"meta": {"symbol": "X"}, "timestamp": stamps,
               "indicators": {"quote": [{"open": [1] * 4, "high": [1] * 4, "low": [1] * 4, "close": [1] * 4,
                                         "volume": [0] * 4}]}}
        meta, bars, dropped = tm.parse_bars(res, tm.parse_now("2026-11-03T00:00Z"))
        self.assertEqual([(b["date"], b["start"], b["slot"]) for b in bars],
                         [("2026-10-30", "09:30", 0), ("2026-11-02", "09:30", 0), ("2026-11-02", "15:00", 66)])
        self.assertEqual(dropped["outside_hours"], 1)
        self.assertEqual(tm.eastern_offset(tm.utc_of(1793367000)), -4)
        self.assertEqual(tm.eastern_offset(tm.utc_of(1793629800)), -5)

    def test_a_half_day_is_left_out(self):
        def cut(res):  # 2026-09-04 ends at 1:00 PM, like a real early close: 42 bars
            keep_bars(res, lambda ts: not (et(ts).date().isoformat() == "2026-09-04" and et(ts).hour >= 13))
        doc = machine(text=edited(cut), replays=300)
        self.assertEqual(doc["mc"]["pool_sessions"], 58)
        self.assertEqual(doc["data"]["short_sessions_left_out"], [{"date": "2026-09-04", "bars": 42}])
        self.assertEqual(doc["history"]["sessions"], 58)
        self.assertNotIn("2026-09-04", [t["date"] for t in doc["history"]["trades"]])
        self.assertIn("Left out 1 short session", "\n".join(tm.report(doc)))

    def test_today_is_not_in_the_pool(self):
        doc = machine(replays=200)
        self.assertEqual(doc["mc"]["pool_to"], "2026-10-16")
        self.assertNotIn("2026-10-19", [t["date"] for t in doc["history"]["trades"]])

    def test_a_missing_price_is_dropped(self):
        def hole(res):
            res["indicators"]["quote"][0]["close"][5] = None
        doc = machine(text=edited(hole), replays=200)
        self.assertEqual(doc["data"]["dropped"]["no_price"], 1)
        self.assertEqual(doc["mc"]["pool_sessions"], 58)   # 2026-07-27 now has a gap

    def test_invalid_ohlc_and_duplicate_timestamps_are_reported(self):
        source = self.result
        ts = source["timestamp"][:3]
        quote = source["indicators"]["quote"][0]
        values = {key: list(quote[key][:3]) for key in ("open", "high", "low", "close", "volume")}
        values["high"][1] = values["low"][1] - 1
        duplicate_ts = ts + [ts[2]]
        for key in values:
            values[key].append(values[key][2])
        result = {
            "meta": {"exchangeTimezoneName": "America/New_York"},
            "timestamp": duplicate_ts,
            "indicators": {"quote": [values]},
        }
        _, bars, dropped = tm.parse_bars(result, tm.parse_now("2026-10-19 16:00"))
        self.assertEqual(dropped["invalid_ohlc"], 1)
        self.assertEqual(dropped["duplicate_timestamp"], 1)
        duplicate = next(bar for bar in bars if bar.get("duplicate_count"))
        self.assertEqual(duplicate["duplicate_count"], 1)

    def test_mismatched_exchange_timezone_is_refused(self):
        result = {
            "meta": {"exchangeTimezoneName": "Asia/Kolkata"},
            "timestamp": [],
            "indicators": {"quote": [{}]},
        }
        with self.assertRaises(tm.TMError) as error:
            tm.parse_bars(result, NOW_UTC)
        self.assertIn("data timezone is Asia/Kolkata", str(error.exception))

    def test_empty_and_broken_data(self):
        empty = json.dumps({"chart": {"result": [{"meta": {"symbol": "TSLA"}, "timestamp": [],
                                                  "indicators": {"quote": [{}]}}], "error": None}})
        with self.assertRaises(tm.TMError) as cm:
            machine(text=empty)
        self.assertIn("no complete 5-minute bars", str(cm.exception))
        gone = json.dumps({"chart": {"result": None, "error": {"code": "Not Found",
                                                               "description": "No data found, symbol may be delisted"}}})
        with self.assertRaises(tm.TMError) as cm:
            machine(text=gone)
        self.assertIn("No data found", str(cm.exception))
        with self.assertRaises(tm.TMError):
            machine(text="<html>rate limited</html>")

    def test_fewer_than_20_sessions_is_refused(self):
        def trim(res):
            keep_bars(res, lambda ts: et(ts).date().isoformat() >= "2026-09-22")
        with self.assertRaises(tm.TMError) as cm:
            machine(text=edited(trim))
        self.assertIn("only 19 full session(s)", str(cm.exception))
        self.assertIn("at least 20", str(cm.exception))

        def twenty(res):
            keep_bars(res, lambda ts: et(ts).date().isoformat() >= "2026-09-21")
        self.assertEqual(machine(text=edited(twenty), replays=200)["mc"]["pool_sessions"], 20)

    def test_an_early_close_day_ends_the_replay_at_1_pm(self):
        # the fixture's bars moved onto the 30 trading days up to Friday 2026-11-27 (an NYSE 1:00 PM
        # close), across the Nov 1 clock change, with real New York times for every bar
        sessions = tm.full_sessions(tm.split_sessions(tm.parse_bars(tm.chart_result(TEXT, "TSLA"), NOW_UTC)[1]),
                                    "2026-10-19")[0][-30:]
        days, d = [], tm.datetime.date(2026, 11, 27)
        while len(days) < 30:
            if d.weekday() < 5 and d.isoformat() != "2026-11-26":
                days.append(d)
            d -= tm.datetime.timedelta(days=1)
        stamps, cols = [], {"open": [], "high": [], "low": [], "close": [], "volume": []}
        for day, (_, bars) in zip(sorted(days), sessions):
            for b in bars[:42] if day.isoformat() == "2026-11-27" else bars:
                local = tm.datetime.datetime.combine(day, tm.datetime.time(9, 30)) + tm.datetime.timedelta(
                    minutes=5 * b["slot"])
                stamps.append(int((tm.eastern_to_utc(local) - tm.EPOCH).total_seconds()))
                for k, f in (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c"), ("volume", "v")):
                    cols[k].append(b[f])
        text = json.dumps({"chart": {"result": [{"meta": {"symbol": "TSLA"}, "timestamp": stamps,
                                                 "indicators": {"quote": [cols]}}]}})
        last = sessions[-1][1]
        p = plan(date="2026-11-27", entry=round(last[8]["c"], 2), stop=round(last[8]["c"], 2) - 5,
                 target=round(last[8]["c"], 2) + 5, stop_rule="pct")
        later = tm.parse_now("2026-11-28 12:00")
        doc = machine(p, text=text, now=later, replays=300)
        self.assertEqual((doc["mc"]["until"], doc["mc"]["bars_left"], doc["mc"]["pool_sessions"]), ("13:00", 33, 29))
        self.assertIn("to 1:00 PM", "\n".join(tm.report(doc)))
        with self.assertRaises(tm.TMError) as cm:
            machine(p, text=text, now=later, until="15:55", replays=10)
        self.assertIn("early close", str(cm.exception))

    def test_the_data_must_be_the_plans_ticker(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(symbol="AAPL"))
        self.assertIn("data is for TSLA", str(cm.exception))


class Plans(unittest.TestCase):
    def test_an_entry_not_in_the_data_is_refused(self):
        with self.assertRaises(tm.TMError) as cm:
            machine(plan(date="2026-10-20"))
        self.assertIn("not in the data", str(cm.exception))
        self.assertIn("no bars for that day", str(cm.exception))
        with self.assertRaises(tm.TMError) as cm:      # 10:50 has not happened in this data yet
            machine(plan(entry_time="10:55 AM", entry_bar=None))
        self.assertIn("not in the data", str(cm.exception))

    def test_plan_checks(self):
        cases = [
            (dict(entry_time="10:17 AM", entry_bar=None), "5-minute grid"),
            (dict(entry_time="4:00 PM", entry_bar=None), "between 9:35 AM and 3:55 PM"),
            (dict(entry_bar=9), "disagrees with itself"),
            (dict(entry_time=None, entry_bar=None), "entry_time"),
            (dict(interval="1m"), "7 days of 1-min bars"),
            (dict(stop=365.0), "stop < entry < target"),
            (dict(side="short"), "buy or sell"),
            (dict(symbol=""), "ticker"),
            (dict(entry="abc"), "number for entry"),
            (dict(date="Oct 19"), "date like"),
            (dict(opening_range={"minutes": 7}), "multiple of 5"),
        ]
        for change, words in cases:
            with self.assertRaises(tm.TMError, msg=change) as cm:
                plan(**change)
            self.assertIn(words, str(cm.exception), change)

    def test_entry_bar_or_entry_time_alone(self):
        self.assertEqual(plan(entry_time=None)["entry_time"], "10:15 AM")
        self.assertEqual(plan(entry_bar=None)["entry_bar"], 8)
        self.assertEqual(plan(entry_time="10:15", entry_bar=None)["entry_bar"], 8)
        self.assertEqual(plan(entry_time="10:15am", entry_bar=None)["entry_bar"], 8)

    def test_until_cuts_the_replay(self):
        doc = machine(until="15:55", replays=500)
        m = doc["mc"]
        self.assertEqual((m["until"], m["bars_left"], m["band_times"][-1]), ("15:55", 68, "15:55"))
        self.assertIn("still open at 3:55 PM", "\n".join(tm.report(doc)))
        self.assertEqual(machine(until="3:55 PM", replays=500)["mc"], m)
        for bad, words in (("10:15 AM", "nothing to replay"), ("16:05", "no later than 4:00 PM"),
                           ("15:57", "5-minute grid"), ("noon", "New York time")):
            with self.assertRaises(tm.TMError) as cm:
                machine(until=bad, replays=10)
            self.assertIn(words, str(cm.exception), bad)

    def test_an_entry_outside_its_bar_is_flagged(self):
        doc = machine(plan(entry=368.0, stop=362.0, target=374.0), replays=200)
        self.assertIn("outside that bar's range", doc["warnings"][0])

    def test_stop_rounds_away_from_the_entry(self):
        self.assertEqual(tm.cents_away(358.325, True), 358.32)
        self.assertEqual(tm.cents_away(358.325, False), 358.33)
        self.assertEqual(tm.cents_away(354.4700012207031, True), 354.47)
        self.assertEqual(tm.cents_away(354.46999999999997, True), 354.47)

    def test_the_stop_rule_is_worked_out_when_not_given(self):
        rule = machine(plan(stop_rule=None), replays=100)["history"]["rule"]
        self.assertEqual(rule["stop_rule"], "or_mid")
        rule = machine(plan(stop_rule=None, stop=354.47, target=373.89), replays=100)["history"]["rule"]
        self.assertEqual((rule["stop_rule"], rule["target_r"]), ("or_low", 1.0))
        rule = machine(plan(stop_rule="atr", stop=360.0, target=372.54), replays=100)["history"]["rule"]
        self.assertEqual((rule["stop_rule"], rule["stop_pct"], rule["target_r"]), ("pct", 1.1478, 2.0))

    def test_a_setup_other_than_orb_skips_the_history(self):
        doc = machine(plan(setup="flag"), replays=200)
        self.assertIsNone(doc["history"]["rule"])
        self.assertIn("orb", doc["history"]["note"])
        self.assertEqual(doc["mc"]["pool_sessions"], 59)
        self.assertIn("History: skipped", "\n".join(tm.report(doc)))

    def test_a_sell_plan_mirrors_the_rules(self):
        doc = machine(plan(side="sell", stop=370.04, target=358.32, stop_rule="or_high"), replays=2000)
        m = doc["mc"]
        self.assertAlmostEqual(m["p_target"] + m["p_stop"] + m["p_neither"], 1.0, places=6)
        self.assertEqual(m["r_at_target"], 1.0)
        self.assertEqual(doc["history"]["rule"]["stop_rule"], "or_high")
        for t in doc["history"]["trades"]:
            self.assertTrue(t["target"] < t["entry"] < t["stop"], t)
        self.assertIn("below the entry", "\n".join(tm.report(doc)))

    def test_the_verdict_thresholds_at_1r(self):
        # 1R: the target's share of the replays that hit one side against 50 %
        self.assertTrue(tm.verdict({"p_target": 0.30, "p_stop": 0.26}).startswith("Close to a coin flip"))
        self.assertTrue(tm.verdict({"p_target": 0.40, "p_stop": 0.30}).startswith("Leans toward the target"))
        self.assertTrue(tm.verdict({"p_target": 0.20, "p_stop": 0.30}).startswith("Leans toward the stop"))
        self.assertTrue(tm.verdict({"p_target": 0.60, "p_stop": 0.30}).startswith("Strongly toward the target"))
        self.assertEqual(tm.verdict({"p_target": 0.10, "p_stop": 0.60, "r_at_target": 1.0}),
                         "Strongly toward the stop: target first 10.0 % vs stop first 60.0 %.")
        self.assertEqual(tm.verdict({"p_target": 0.0, "p_stop": 0.0, "until": "15:55"}),
                         "No replay reached the target or the stop by 3:55 PM: the price at 3:55 PM decides every one.")

    def test_a_2r_target_is_judged_against_its_break_even(self):
        # the live TSLA run of 2026-10-20 (entry 370.58, stop 367.06, 2R target 377.62): it needs 33 %, got 32 %
        mc = {"p_target": 0.241, "p_stop": 0.505, "p_neither": 0.254, "r_at_target": 2.0, "avg_R": 0.095}
        self.assertEqual(tm.verdict(mc), "Close to break-even: at 2R the target has to come first in 33 % of the "
                                         "replays that hit one side; it did in 32 % (target first 24.1 % vs stop "
                                         "first 50.5 %).")
        self.assertEqual(tm.verdict_notes(mc), [])
        lean = dict(mc, p_target=0.15, p_stop=0.55)
        self.assertTrue(tm.verdict(lean).startswith("Leans toward the stop: at 2R the target has to come first in "
                                                    "33 % of the replays that hit one side; it did in 21 %"))
        self.assertEqual(tm.verdict_notes(lean), ["Average R is +0.095 all the same: the replays that hit neither "
                                                  "pull it the other way."])
        self.assertTrue(tm.verdict(dict(mc, p_target=0.30, p_stop=0.40)).startswith("Leans toward the target"))
        self.assertTrue(tm.verdict(dict(mc, p_target=0.40, p_stop=0.40)).startswith("Strongly toward the target"))
        self.assertIn("at 1.5R the target has to come first in 40 %", tm.verdict(dict(mc, r_at_target=1.5)))

    def test_2r_on_the_fixture_near_break_even(self):
        # stop 362.00, 2R target 368.54: 33.5 % vs 62.4 % looks lopsided, but 2R only needs a third
        doc = machine(plan(stop=362.0, target=368.54, stop_rule="pct"))
        m = doc["mc"]
        self.assertEqual((m["r_at_target"], m["p_target"], m["p_stop"], m["avg_R"]), (2.0, 0.3345, 0.6238, 0.068))
        self.assertEqual(doc["verdict"], "Close to break-even: at 2R the target has to come first in 33 % of the "
                                         "replays that hit one side; it did in 35 % (target first 33.5 % vs stop "
                                         "first 62.4 %).")
        self.assertEqual(doc["verdict_notes"], [])

    def test_2r_on_the_fixture_a_clear_lean(self):
        # the reel's entry and stop with a 2R target 375.90: the target first only 4.0 % vs stop first 25.6 %
        doc = machine(plan(target=375.90))
        m = doc["mc"]
        self.assertEqual((m["r_at_target"], m["p_target"], m["p_stop"], m["p_neither"], m["avg_R"]),
                         (2.0, 0.0397, 0.2558, 0.7045, 0.042))
        self.assertEqual(doc["verdict"], "Strongly toward the stop: at 2R the target has to come first in 33 % of "
                                         "the replays that hit one side; it did in 13 % (target first 4.0 % vs stop "
                                         "first 25.6 %).")
        self.assertEqual(doc["verdict_notes"], [
            "70.5 % of the replays hit neither by 4:00 PM; the price at 4:00 PM decides those.",
            "Average R is +0.042 all the same: the replays that hit neither pull it the other way."])
        text = "\n".join(tm.report(doc))
        self.assertIn(doc["verdict"] + "\n" + doc["verdict_notes"][0] + "\n" + doc["verdict_notes"][1], text)


class Network(unittest.TestCase):
    def setUp(self):
        self.calls, self.sleeps = [], []
        self._get, self._sleep, self._cache = tm._get, tm._sleep, tm.CACHE_DIR
        self.cache = tempfile.TemporaryDirectory()
        tm.CACHE_DIR = self.cache.name
        tm._sleep = self.sleeps.append

    def tearDown(self):
        tm._get, tm._sleep, tm.CACHE_DIR = self._get, self._sleep, self._cache
        self.cache.cleanup()

    def answer(self, codes):
        codes = list(codes)

        def fake(url, timeout=20):
            self.calls.append(url.split(".finance")[0].split("//")[1])
            code = codes.pop(0)
            if code != 200:
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))
            return TEXT
        tm._get = fake

    def test_url_and_user_agent(self):
        self.assertEqual(tm.chart_url("tsla"),
                         "https://query2.finance.yahoo.com/v8/finance/chart/TSLA?range=60d&interval=5m")
        self.assertIn("/chart/BRK-B?", tm.chart_url("brk.b", "query1"))
        self.assertEqual(tm.UA, "Mozilla/5.0 (compatible; day-trader-skill/2.0; "
                                "+https://github.com/Jakeschincariol/day-trader-skill)")

    def test_429_waits_retries_then_falls_back_to_query1(self):
        self.answer([429, 429, 200])
        self.assertEqual(tm.fetch_chart("TSLA"), TEXT)
        self.assertEqual(self.calls, ["query2", "query2", "query1"])
        self.assertEqual(self.sleeps, [tm.BACKOFF, tm.PAUSE])

    def test_one_429_then_ok(self):
        self.answer([429, 200])
        self.assertEqual(tm.fetch_chart("TSLA"), TEXT)
        self.assertEqual(self.calls, ["query2", "query2"])

    def test_5xx_falls_back(self):
        self.answer([503, 200])
        self.assertEqual(tm.fetch_chart("TSLA"), TEXT)
        self.assertEqual(self.calls, ["query2", "query1"])

    def test_rate_limited_everywhere_is_one_plain_line(self):
        self.answer([429, 429, 429, 429])
        with self.assertRaises(tm.TMError) as cm:
            tm.fetch_chart("TSLA")
        self.assertIn("rate limiting", str(cm.exception))

    def test_404(self):
        self.answer([404])
        with self.assertRaises(tm.TMError) as cm:
            tm.fetch_chart("ZZZZ")
        self.assertIn("check the ticker", str(cm.exception))

    def test_run_over_the_network_path(self):
        self.answer([200])
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "plan.json")
            with open(p, "w") as fh:
                json.dump(PLAN, fh)
            code, text, _ = run(["run", "--plan", p, "--now", NOW, "--replays", "300"])
            self.assertEqual(code, 0)
            self.assertEqual(self.calls, ["query2"])
        finally:
            shutil.rmtree(d)


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.plan = os.path.join(self.d, "trader", "plan.json")
        os.makedirs(os.path.dirname(self.plan))
        with open(self.plan, "w") as fh:
            json.dump(PLAN, fh, indent=2)
        self.out = os.path.join(self.d, "trader", "timemachine.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_run_with_the_plan_end_to_end(self):
        code, text, err = run(["run", "--plan", self.plan, "--offline", TSLA, "--now", NOW, "--write", self.out])
        self.assertEqual(code, 0, err)
        self.assertIn("target first   29.4 %", text)
        self.assertIn("Close to a coin flip: target first 29.4 % vs stop first 25.5 %.", text)
        self.assertIn("Wrote %s." % self.out, text)
        self.assertIn("/trader-budget", text)
        with open(self.out) as fh:
            doc = json.load(fh)
        self.assertEqual(sorted(k for k in ("plan", "mc", "history") if k in doc), ["history", "mc", "plan"])
        self.assertEqual(doc["created_by"], "trader-timemachine")
        self.assertEqual(doc["source"], "offline")
        self.assertEqual((doc["mc"]["p_target"], doc["mc"]["avg_R"]), (0.2938, 0.034))
        self.assertEqual(sha(doc["mc"]["sample_paths"]), SIM_PATHS)
        self.assertEqual((doc["history"]["triggered"], doc["history"]["avg_R"]), (33, -0.062))
        self.assertEqual(doc["plan"]["from"], self.plan)

    def test_json_output(self):
        code, text, _ = run(["run", "--plan", self.plan, "--offline", TSLA, "--now", NOW, "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(text)
        self.assertEqual(doc["mc"]["p_stop"], 0.2548)
        self.assertNotIn("sample_paths", doc["mc"])
        self.assertEqual(doc["verdict"][:20], "Close to a coin flip")
        self.assertFalse(os.path.exists(self.out))

    def _india_fixture(self, config_values):
        """A config, plan and 21 sessions of flat NSE 5-minute bars as a local CSV."""
        profile = tm.configure_market({"market": "IN"})
        config_path = os.path.join(self.d, "config.json")
        csv_path = os.path.join(self.d, "reliance.csv")
        plan_path = os.path.join(self.d, "india-plan.json")
        plan_day = datetime.date(2026, 10, 19)
        history_days = []
        day = plan_day - datetime.timedelta(days=1)
        while len(history_days) < 20:
            if tm.market_config.session(day, profile):
                history_days.append(day)
            day -= datetime.timedelta(days=1)
        history_days.reverse()
        with open(config_path, "w", encoding="utf-8") as stream:
            json.dump(config_values, stream)
        with open(plan_path, "w", encoding="utf-8") as stream:
            json.dump({
                "symbol": "RELIANCE", "date": plan_day.isoformat(), "setup": "orb",
                "entry": 101, "stop": 100, "target": 102, "entry_time": "9:35 AM",
                "opening_range": {"minutes": 15}, "stop_rule": "pct", "qty": 2,
            }, stream)
        with open(csv_path, "w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["symbol", "timestamp", "open", "high", "low", "close", "volume"])
            for session_day in history_days + [plan_day]:
                start = datetime.datetime.combine(session_day, datetime.time(9, 15))
                for slot in range(75):
                    timestamp = start + datetime.timedelta(minutes=slot * 5)
                    writer.writerow(["RELIANCE.NS", timestamp.isoformat(), 100, 102, 99, 101, 1000])
        return config_path, plan_path, csv_path

    def test_groww_provider_feeds_the_live_run(self):
        config_path, plan_path, csv_path = self._india_fixture({"market": "IN", "data_provider": "groww"})
        built = []

        class FakeGroww:
            name = "groww"

            def __init__(self, interval, days, config=None):
                built.append((interval, days))

            def fetch(self, symbol):
                local = market_data.LocalCSVProvider(csv_path).fetch(symbol)
                return market_data.ProviderResult("groww", local.text, {
                    "provider": "groww", "groww_symbol": "NSE-RELIANCE", "fallback_used": False})

        def no_yahoo(_symbol):
            raise AssertionError("Yahoo must not be called when Groww is configured")

        original_fetch, original_groww = tm.fetch_chart, market_data.GrowwProvider
        try:
            tm.fetch_chart, market_data.GrowwProvider = no_yahoo, FakeGroww
            code, text, error = run([
                "run", "--config", config_path, "--plan", plan_path,
                "--now", "2026-10-19 15:35", "--replays", "20", "--json",
            ])
            self.assertEqual(code, 0, error)
            document = json.loads(text)
            self.assertEqual(built, [("5m", 60)])
            self.assertEqual(document["source"], "groww")
            self.assertEqual(document["data"]["provider"], "groww")
            self.assertEqual(document["data"]["provider_metadata"]["groww_symbol"], "NSE-RELIANCE")
        finally:
            tm.fetch_chart, market_data.GrowwProvider = original_fetch, original_groww
            tm.configure_market({"market": "US"})

    def test_offline_nse_csv_runs_with_provider_and_quality_metadata(self):
        config_path, plan_path, csv_path = self._india_fixture({"market": "IN"})
        original_fetch = tm.fetch_chart
        try:
            code, text, error = run([
                "run", "--config", config_path, "--plan", plan_path, "--offline", csv_path,
                "--now", "2026-10-19 15:35", "--replays", "20", "--json",
            ])
            self.assertEqual(code, 0, error)
            document = json.loads(text)
            self.assertEqual(document["source"], "offline")
            self.assertEqual(document["data"]["provider"], "local_csv")
            self.assertEqual(document["data"]["history_cutoff"], "15:30")
            self.assertEqual(document["data"]["quality"]["provider_delay"]["status"], "unknown")
            self.assertEqual(
                document["data"]["quality"]["summary"]["selected_cutoff_complete_sessions"], 20)
            self.assertEqual(document["mc"]["until"], "15:15")

            def unavailable(_symbol):
                raise tm.TMError("Yahoo rate limited")

            tm.fetch_chart = unavailable
            code, text, error = run([
                "run", "--config", config_path, "--plan", plan_path, "--fallback-csv", csv_path,
                "--now", "2026-10-19 15:35", "--replays", "20", "--json",
            ])
            self.assertEqual(code, 0, error)
            fallback = json.loads(text)
            self.assertTrue(fallback["data"]["provider_metadata"]["fallback_used"])
            self.assertEqual(fallback["data"]["provider_metadata"]["fallback_attempts"],
                             ["yahoo: Yahoo rate limited"])
            self.assertTrue(any("explicitly configured local data fallback" in warning
                                for warning in fallback["warnings"]))
        finally:
            tm.fetch_chart = original_fetch
            tm.configure_market({"market": "US"})

    def test_the_plan_as_flags_matches_the_file(self):
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW, "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(text)
        self.assertEqual((doc["mc"]["p_target"], doc["mc"]["p_green"]), (0.2938, 0.5168))
        self.assertEqual(doc["plan"]["stop_rule"], "or_mid")
        self.assertEqual((doc["history"]["target"], doc["history"]["stop"], doc["history"]["avg_R"]), (13, 15, -0.062))
        code, _, err = run(["run", "--symbol", "TSLA", "--entry", "364.18", "--offline", TSLA])
        self.assertEqual(code, 1)
        self.assertIn("--stop", err)

    def test_offline_folder_and_default_paths(self):
        shutil.copy(TSLA, self.d)
        cwd = os.getcwd()
        os.chdir(self.d)
        try:
            code, text, err = run(["run", "--offline", ".", "--now", NOW, "--replays", "500", "--write"])
            self.assertEqual(code, 0, err)
            self.assertTrue(os.path.exists(os.path.join("trader", "timemachine.json")))
            code, text, err = run(["chart", "--from"])
            self.assertEqual(code, 0, err)
            self.assertIn("* median", text)
            with open(os.path.join("trader", "timemachine.json")) as fh:
                self.assertEqual(json.load(fh)["mc"]["replays"], 500)
        finally:
            os.chdir(cwd)

    def test_errors_are_one_plain_line(self):
        for argv in (["run", "--plan", os.path.join(self.d, "nope.json")],
                     ["run", "--plan", self.plan, "--offline", os.path.join(self.d, "missing.json.gz")],
                     ["run", "--plan", self.plan, "--offline", TSLA, "--until", "9:00"],
                     ["chart", "--from", os.path.join(self.d, "nope.json")]):
            code, text, err = run(argv)
            self.assertEqual(code, 1, argv)
            self.assertEqual(len(err.strip().splitlines()), 1, err)
            self.assertTrue(err.startswith("timemachine.py: "), err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(run([])[0], 1)

    def test_chart(self):
        run(["run", "--plan", self.plan, "--offline", TSLA, "--now", NOW, "--write", self.out])
        code, text, _ = run(["chart", "--from", self.out])
        self.assertEqual(code, 0)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("STALE: the plan's entry (10:15 AM on 2026-10-19) is 35 minutes old"))
        self.assertIn("2,000 replay paths from the 10:15 AM entry (seed 19)", lines[1])
        self.assertTrue(any(l.startswith("   370.04 |") and l.endswith("  target") for l in lines))
        self.assertTrue(any(l.startswith("   358.32 |") and l.endswith("  stop") for l in lines))
        self.assertTrue(any(l.startswith("   364.18 |*") and l.endswith("  entry") for l in lines))
        self.assertIn("10:15", text)
        self.assertIn("4:00", text)
        self.assertEqual(lines[-2:], ["Close to a coin flip: target first 29.4 % vs stop first 25.5 %.",
                                      "45.1 % of the replays hit neither by 4:00 PM; the price at 4:00 PM decides those."])
        code, again, _ = run(["chart", "--plan", self.plan, "--offline", TSLA, "--now", NOW])
        self.assertEqual(again, text)


class CostAwareVerdict(unittest.TestCase):
    """A gross lean that costs erase must not read as an edge."""

    MC = {"p_target": 0.329, "p_stop": 0.514, "p_neither": 0.157, "r_at_target": 2.0,
          "avg_R": 0.222, "avg_cost_R": 0.142, "avg_net_R": 0.08}

    def test_positive_net_keeps_the_head_and_states_the_net(self):
        self.assertTrue(tm.verdict(self.MC).startswith("Leans toward the target:"))
        notes = tm.verdict_notes(self.MC)
        self.assertIn("After estimated costs (about 0.14R a trade), the replays average +0.080R, not +0.222R.",
                      notes)
        self.assertTrue(any("Costs take 14 %" in n for n in notes))

    def test_net_at_or_below_zero_says_before_costs_only(self):
        mc = dict(self.MC, avg_net_R=-0.01)
        self.assertTrue(tm.verdict(mc).startswith("Leans toward the target before costs only:"))

    def test_history_net_is_reported(self):
        notes = tm.verdict_notes(self.MC, {"triggered": 30, "avg_R": 0.089, "avg_net_R": -0.056})
        self.assertIn("The 30 real-session trades average -0.056R after costs (+0.089R before).", notes)

    def test_cheap_costs_skip_the_tight_stop_note(self):
        notes = tm.verdict_notes(dict(self.MC, avg_cost_R=0.02, avg_net_R=0.2))
        self.assertFalse(any("Costs take" in n for n in notes))

class Evidence(unittest.TestCase):
    @staticmethod
    def hist(rs, net=True):
        trades = [{"R": r, "net_R": r} if net else {"R": r} for r in rs]
        return {"trades": trades}

    @staticmethod
    def bench(random_beaten=True, hold_beaten=True):
        return {"available": True, "random_entry": {"beaten": random_beaten}, "buy_and_hold": {"beaten": hold_beaten}}

    def test_under_30_trades_is_always_inconclusive(self):
        ev = tm.evidence(self.hist([2.0] * 29), self.bench(), holdout_once=True)
        self.assertEqual(ev["verdict"], "INCONCLUSIVE")
        self.assertIn("noise", ev["why"])

    def test_a_clear_loser_is_rejected(self):
        ev = tm.evidence(self.hist([-1.0, -1.0, -0.8] * 12))
        self.assertEqual(ev["verdict"], "REJECTED")

    def test_a_positive_range_is_only_promising_without_the_proven_conditions(self):
        ev = tm.evidence(self.hist([1.0, 0.5, 2.0, -1.0] * 10), self.bench())
        self.assertEqual(ev["verdict"], "PROMISING")
        self.assertIn("needs paper evidence", ev["why"])
        self.assertIn("40 trades (needs 100)", ev["why"])
        self.assertIn("no one-time holdout declared", ev["why"])

    def test_proven_needs_everything(self):
        rs = [1.0, 0.5, 2.0, -1.0] * 25
        self.assertEqual(tm.evidence(self.hist(rs), self.bench(), holdout_once=True)["verdict"], "PROVEN")
        self.assertEqual(tm.evidence(self.hist(rs), self.bench(hold_beaten=False), holdout_once=True)["verdict"],
                         "PROMISING")
        self.assertEqual(tm.evidence(self.hist(rs, net=False), self.bench(), holdout_once=True)["verdict"],
                         "PROMISING", "gross-only results are never proven")
        self.assertEqual(tm.evidence(self.hist(rs), self.bench())["verdict"], "PROMISING")

    def test_more_variants_widen_the_range(self):
        rs = [1.0, -1.0, 0.5, -0.5, 2.0, -1.0] * 6
        one = tm.evidence(self.hist(rs), variants_tried=1)
        many = tm.evidence(self.hist(rs), variants_tried=20)
        self.assertLess(many["expectancy_range"][0], one["expectancy_range"][0])
        self.assertGreater(many["expectancy_range"][1], one["expectancy_range"][1])
        self.assertAlmostEqual(many["confidence"], 0.995)
        self.assertIn("20 variants tried", many["multiple_testing_note"])

    def test_seeded_and_repeatable(self):
        rs = [1.0, -1.0, 0.3] * 11
        self.assertEqual(tm.evidence(self.hist(rs), seed=5), tm.evidence(self.hist(rs), seed=5))

    def test_benchmarks_on_a_synthetic_session(self):
        # one session of 10 bars rising 1 a bar from 100; or_minutes 15 -> n = 3
        D = [{"o": 100 + i, "h": 100.5 + i, "l": 99.5 + i, "c": 100 + i} for i in range(10)]
        trades = [{"date": "2026-10-01", "entry": 103.0, "stop": 101.0, "R": 2.0}]
        b = tm.benchmarks([("2026-10-01", D)], {"or_minutes": 15, "target_r": 2.0}, 9, trades, "buy", seed=3)
        self.assertTrue(b["available"])
        self.assertEqual(b["rule_mean_r"], 2.0)
        self.assertEqual(b["buy_and_hold"]["mean_r"], 3.5)    # (109 - 102) / 2
        self.assertLessEqual(b["random_entry"]["median_mean_r"], 3.5)

    def test_the_reel_is_inconclusive_and_says_why(self):
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW, "--json"])
        self.assertEqual(code, 0, err)
        ev = json.loads(text)["history"]["evidence"]
        self.assertEqual((ev["trades"], ev["verdict"]), (33, "INCONCLUSIVE"))
        self.assertTrue(ev["expectancy_range"][0] < 0 < ev["expectancy_range"][1])
        self.assertFalse(ev["benchmarks"]["random_entry"]["beaten"])
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW])
        self.assertIn("Evidence verdict: INCONCLUSIVE (the range spans 0R).", text)

    def test_variants_tried_must_be_positive(self):
        code, text, err = run(["run", "--symbol", "tsla", "--date", "2026-10-19", "--entry", "364.18",
                               "--stop", "358.32", "--target", "370.04", "--entry-time", "10:15 AM",
                               "--offline", TSLA, "--now", NOW, "--variants-tried", "0"])
        self.assertNotEqual(code, 0)


class QaStaleAndIndiaClock(unittest.TestCase):
    """QA: a LATE or hours-old plan replayed without a word; the India chart axis in 12-hour time."""

    def test_a_late_plan_says_so_at_the_top_and_in_the_json(self):
        doc = machine(plan(late_check={"last_close": 359.0, "bar_start": "10:40", "status": "inside_noise"}))
        self.assertTrue(doc["stale"][0].startswith("LATE: trader-exit's late check says the last close 359.00"))
        self.assertIn("inside ordinary bar-to-bar noise", doc["stale"][0])
        self.assertEqual(tm.report(doc)[0], doc["stale"][0])
        failed = machine(plan(late_check={"last_close": 358.0, "status": "at_or_below_stop"}))
        self.assertIn("Do not enter", failed["stale"][0])

    def test_an_hours_old_entry_gets_an_age_note(self):
        doc = machine(now=tm.parse_now("2026-10-19 13:45"))
        self.assertEqual(len(doc["stale"]), 1)
        self.assertIn("is 3.5 hours old", doc["stale"][0])
        self.assertTrue(tm.report(doc)[0].startswith("STALE: "))
        fresh = machine(now=tm.parse_now("2026-10-19 10:40"))
        self.assertEqual(fresh["stale"], [])
        self.assertFalse(tm.report(fresh)[0].startswith(("STALE", "LATE")))

    def test_india_chart_axis_is_24_hour(self):
        doc = machine(replays=200)
        us_axis = tm.render_chart(doc)[-2]
        self.assertIn("4:00", us_axis)
        old = tm.market_config.current()
        try:
            tm.configure_market({"market": "IN"})
            times = ["%02d:%02d" % divmod(9 * 60 + 30 + 5 * j, 60) for j in range(len(doc["mc"]["bands"]))]
            self.assertEqual(times[-1], "15:15")
            axis = tm.render_chart(dict(doc, mc=dict(doc["mc"], band_times=times)))[-2]
            self.assertIn("15:15", axis)
            self.assertIn("09:30", axis)
            self.assertNotIn("3:15", axis.replace("15:15", ""))
        finally:
            tm.configure_market(old)


if __name__ == "__main__":
    unittest.main()
