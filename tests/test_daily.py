"""scripts/daily.py: the morning check and the evening wrap-up, on temp folders and fake charts."""

import datetime
import io
import json
import os
import runpy
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import ROOT, load

paper = load("trader-paper", "paper")
daily = runpy.run_path(os.path.join(ROOT, "scripts", "daily.py"))

import market_config  # noqa: E402
import market_data  # noqa: E402


def chart(days, close=100.0):
    """A Yahoo-shaped daily chart with one bar per date (09:15 IST stamps)."""
    stamps = []
    for d in days:
        local = datetime.datetime.combine(d, datetime.time(9, 15))
        utc = local - datetime.timedelta(hours=5, minutes=30)
        stamps.append(int(utc.replace(tzinfo=datetime.timezone.utc).timestamp()))
    n = len(stamps)
    return json.dumps({"chart": {"result": [{"meta": {"symbol": "INFY.NS"}, "timestamp": stamps,
                                             "indicators": {"quote": [{"open": [close] * n, "high": [close] * n,
                                                                       "low": [close] * n, "close": [close] * n,
                                                                       "volume": [1000] * n}]}}],
                                 "error": None}})


D = datetime.date
STATE = os.path.join("trader", "paper", "state.json")


class Daily(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "trader"))
        with open(os.path.join(self.root, "trader", "config.json"), "w") as fh:
            json.dump({"market": "IN"}, fh)
        self.india = market_config.configure({"market": "IN"})
        paper.initialize(50000, self.india, "2026-12-15T09:00:00", project_root=self.root)

    def tearDown(self):
        market_config.configure(self.saved)
        market_data.start_run(None)
        shutil.rmtree(self.root)

    def run_daily(self, argv, yahoo=None, one_day=None, environ=None):
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        os.chdir(self.root)
        one_day = one_day or (lambda: chart([]))   # Yahoo's 1-day chart has nothing either: never the network
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = daily["main"](argv + ["--root", self.root], yahoo=yahoo, one_day=one_day,
                                     environ={} if environ is None else environ)   # never the real token
        finally:
            os.chdir(cwd)
        return code, out.getvalue(), err.getvalue()

    def morning(self, now, yahoo, *extra, one_day=None, environ=None):
        return self.run_daily(["morning", "--now", now] + list(extra), yahoo=yahoo, one_day=one_day,
                              environ=environ)

    # ---- morning
    def test_healthy_morning(self):
        code, out, err = self.morning("2026-12-17 08:30", lambda: chart([D(2026, 12, 15), D(2026, 12, 16)]))
        self.assertEqual(code, 0, out + err)
        self.assertIn("2026-12-17 is a trading day (09:15 to 15:30 IST)", out)
        self.assertIn("healthy: INFY closes through 2026-12-16", out)
        self.assertIn("no open paper positions", out)
        self.assertIn("No proven edge: paper trade first.", out)

    def test_stale_close_fails_loudly(self):
        # the 16 Dec night: Yahoo had no close for the session that had just ended
        code, out, _ = self.morning("2026-12-17 08:30", lambda: chart([D(2026, 12, 14), D(2026, 12, 15)]))
        self.assertEqual(code, 1)
        self.assertIn("FAIL  STALE: yahoo (Yahoo, free, can lag)'s last INFY close is 2026-12-15, but the "
                      "2026-12-16 session has closed", out)

    def test_missing_close_is_found_on_the_one_day_chart(self):
        # 17 Dec 2026 night: the 10-day series had no 17 Dec close, the 1-day chart had it
        code, out, _ = self.morning("2026-12-18 00:14", lambda: chart([D(2026, 12, 15), D(2026, 12, 16)]),
                                    one_day=lambda: chart([D(2026, 12, 17)], close=1095.2))
        self.assertEqual(code, 0, out)
        self.assertIn("healthy: INFY closes through 2026-12-17 (the 2026-12-17 close from Yahoo's 1-day chart", out)
        self.assertNotIn("STALE", out)

    def test_a_one_day_bar_from_another_day_is_still_stale(self):
        code, out, _ = self.morning("2026-12-18 00:14", lambda: chart([D(2026, 12, 15), D(2026, 12, 16)]),
                                    one_day=lambda: chart([D(2026, 12, 16)]))
        self.assertEqual(code, 1)
        self.assertIn("STALE", out)

    def test_after_the_close_today_is_expected(self):
        code, out, _ = self.morning("2026-12-16 16:00", lambda: chart([D(2026, 12, 15)]))
        self.assertEqual(code, 1)
        self.assertIn("the 2026-12-16 session has closed", out)

    def test_during_the_session_todays_bar_is_expected(self):
        # 23 Dec 2026 12:26: Yahoo's daily series ends with today's forming bar; that is not a warning
        code, out, _ = self.morning("2026-12-23 12:26", lambda: chart([D(2026, 12, 21), D(2026, 12, 22),
                                                                       D(2026, 12, 23)]))
        self.assertEqual(code, 0, out)
        self.assertIn("healthy: INFY closes through 2026-12-22, and today's session is in progress", out)
        self.assertNotIn("a session still in progress (expected", out)

    def test_during_the_session_a_missing_previous_close_is_stale(self):
        code, out, _ = self.morning("2026-12-23 12:26", lambda: chart([D(2026, 12, 21), D(2026, 12, 23)]))
        self.assertEqual(code, 1)
        self.assertIn("STALE: yahoo (Yahoo, free, can lag) has today's INFY bar but no close for the 2026-12-22", out)

    def test_research_path_has_no_placeholder(self):
        code, out, _ = self.morning("2026-12-17 08:30", lambda: chart([D(2026, 12, 15), D(2026, 12, 16)]))
        self.assertNotIn("X%", out)
        self.assertIn("the \"min\" width the scanner prints on each row", out)

    def test_provider_failure_fails_loudly(self):
        def broken():
            raise market_data.ProviderError("Yahoo is down")
        code, out, _ = self.morning("2026-12-17 08:30", broken)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  data provider yahoo: Yahoo is down", out)

    def test_angelone_without_credentials_fails_loudly(self):
        env = {k: os.environ.pop(k) for k in ("ANGELONE_API_KEY", "ANGELONE_JWT_TOKEN") if k in os.environ}
        self.addCleanup(os.environ.update, env)
        code, out, _ = self.morning("2026-12-17 08:30", lambda: self.fail("Yahoo must not be called"),
                                    "--provider", "angelone")
        self.assertEqual(code, 1)
        self.assertIn("FAIL  data provider angelone: Angel One provider not configured", out)

    def test_unverified_year_fails(self):
        code, out, _ = self.morning("2028-01-03 08:30", lambda: chart([D(2027, 12, 31)]), "--offline")
        self.assertEqual(code, 1)
        self.assertIn("FAIL  holiday calendar:", out)
        self.assertIn("2028 is not verified", out)

    def test_december_warns_about_the_calendar_end(self):
        _, out, _ = self.morning("2027-12-17 08:30", None, "--offline")
        self.assertIn("WARN  the verified NSE holiday calendar ends on 31 Dec 2027", out)
        self.assertNotIn("WARNING: the verified", out)

    def test_christmas_eve_warns_reduced_liquidity(self):
        code, out, _ = self.morning("2026-12-24 08:30", None, "--offline")
        self.assertEqual(code, 0)
        self.assertIn("WARN  REDUCED-LIQUIDITY DAY: the last session before a 3-day closure", out)
        _, out, _ = self.morning("2026-12-23 08:30", None, "--offline")
        self.assertNotIn("REDUCED-LIQUIDITY", out)

    def test_holiday_is_reported_not_failed(self):
        code, out, _ = self.morning("2026-12-25 08:30", None, "--offline")
        self.assertEqual(code, 0)
        self.assertIn("market closed (NSE holiday: Christmas)", out)

    def test_open_position_overnight_is_a_warning(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        _, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertIn("WARN  OPEN overnight: INFY 5 shares", out)

    def test_stale_watchlist_is_a_warning(self):
        with open(os.path.join(self.root, "trader", "watchlist.json"), "w") as fh:
            json.dump({"as_of": "2026-12-15 close", "hits": [{"symbol": "INFY"}]}, fh)
        _, out, _ = self.morning("2026-12-17 08:30", None, "--offline", "--watchlist",
                                 os.path.join(self.root, "trader", "watchlist.json"))
        self.assertIn("is built on 2026-12-15 data (2026-12-15 close); the 2026-12-16 close is due", out)

    def test_yesterdays_journal_with_confidence(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        paper.close_trade("INFY", 1490, self.india, "2026-12-16T11:00:00", project_root=self.root)
        _, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertIn("Journal, last session (2026-12-16):", out)
        self.assertIn("1 trade, net P&L", out)
        self.assertIn("confidence: noise (under 30 trades)", out)

    # ---- evening
    def test_evening_before_the_close_fails(self):
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-16 14:00"])
        self.assertEqual(code, 1)
        self.assertIn("still open until 15:30", out)

    def test_evening_with_a_position_still_open_fails_and_closes_nothing(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-16 16:00"])
        self.assertEqual(code, 1)
        self.assertIn("STILL OPEN after the close: INFY 5 shares", out)
        _, state = paper._read_state(self.india, self.root)
        self.assertEqual(len(state["positions"]), 1)           # nothing was closed for you

    def test_evening_writes_a_snapshot_and_never_overwrites_one(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        paper.close_trade("INFY", 1490, self.india, "2026-12-16T11:00:00", project_root=self.root)
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-16 16:00"])
        self.assertEqual(code, 0, out)
        self.assertIn("INFY x 5: manual at 1490", out)
        first = os.path.join(self.root, "trader", "journal", "2026-12-16.json")
        with open(first) as fh:
            self.assertEqual(json.load(fh)["today"]["metrics"]["trades"], 1)
        self.run_daily(["evening", "--now", "2026-12-16 16:30"])
        self.assertTrue(os.path.exists(os.path.join(self.root, "trader", "journal", "2026-12-16-2.json")))
        with open(first) as fh:
            self.assertIn("16:00", json.load(fh)["written_at"])

    def test_evening_after_midnight_wraps_the_last_session(self):
        # Fri 00:14: the Friday session has not started, so Thursday is wrapped up
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-17T10:00:00",
                         project_root=self.root)
        paper.close_trade("INFY", 1490, self.india, "2026-12-17T11:00:00", project_root=self.root)
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-18 00:14"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("still open until", out)
        self.assertIn("Wrapping up the last session, 2026-12-17 (the 2026-12-18 session has not started)", out)
        self.assertIn("Paper trades on 2026-12-17:", out)
        self.assertIn("INFY x 5: manual at 1490", out)
        self.assertTrue(os.path.exists(os.path.join(self.root, "trader", "journal", "2026-12-17.json")))

    def test_evening_on_a_weekend_wraps_friday(self):
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-19 11:00", "--no-write"])
        self.assertEqual(code, 0, out)
        self.assertIn("Wrapping up the last session, 2026-12-18 (2026-12-19 is not a trading day)", out)

    def test_evening_no_write(self):
        self.run_daily(["evening", "--now", "2026-12-16 16:00", "--no-write"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "trader", "journal")))

    # ---- corrupt records are failures, not info lines
    def corrupt(self, *parts):
        path = os.path.join(self.root, "trader", *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        return path

    def test_corrupt_paper_state_fails_the_morning(self):
        self.corrupt("paper", "state.json")
        code, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  paper account: %s is not valid JSON" % STATE, out)
        self.assertNotIn("No failures", out)

    def test_corrupt_paper_state_fails_the_evening(self):
        self.corrupt("paper", "state.json")
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-16 16:00", "--no-write"])
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  paper account: %s is not valid JSON" % STATE, out)

    def test_corrupt_broker_log_fails_morning_and_evening(self):
        self.corrupt("state", "broker.json")
        code, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  journal:", out)
        self.assertIn("broker.json is not valid JSON", out)
        code, out, _ = self.run_daily(["evening", "--now", "2026-12-16 16:00", "--no-write"])
        self.assertEqual(code, 1, out)
        self.assertIn("broker.json is not valid JSON", out)

    def test_no_paper_account_yet_is_not_a_failure(self):
        os.remove(os.path.join(self.root, "trader", "paper", "state.json"))
        code, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertEqual(code, 0, out)
        self.assertIn("no isolated paper account", out)

    def test_overnight_position_shows_its_stop(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        _, out, _ = self.morning("2026-12-17 08:30", None, "--offline")
        self.assertIn("stop 1480", out)
        self.assertNotIn("stop None", out)

    def test_evening_before_the_close_prints_the_fail_once(self):
        _, out, _ = self.run_daily(["evening", "--now", "2026-12-16 14:00"])
        self.assertEqual(out.count("still open until 15:30"), 1, out)

    def test_forced_evening_before_the_close_says_before_the_close(self):
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T10:00:00",
                         project_root=self.root)
        _, out, _ = self.run_daily(["evening", "--now", "2026-12-16 14:00", "--force", "--no-write"])
        self.assertIn("still open (before the close, --force): INFY 5 shares", out)
        self.assertNotIn("after the close", out)


class Labels(unittest.TestCase):
    def test_confidence_bands(self):
        f = daily["confidence_label"]
        self.assertEqual((f(0), f(29), f(30), f(99), f(100)),
                         ("noise (under 30 trades)", "noise (under 30 trades)", "weak (30 to 99 trades)",
                          "weak (30 to 99 trades)", "usable (100+ trades)"))


if __name__ == "__main__":
    unittest.main()


def fake_jwt(exp):
    """A JWT-shaped string with only an expiry claim; not a real credential."""
    import base64
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return "%s.%s.c2lnbmF0dXJl" % (enc({"alg": "HS512"}), enc({"exp": exp}))


def ist_epoch(y, m, d, hh, mm):
    return int((datetime.datetime(y, m, d, hh, mm) - datetime.timedelta(hours=5, minutes=30))
               .replace(tzinfo=datetime.timezone.utc).timestamp())


class GoNoGo(unittest.TestCase):
    setUp, tearDown = Daily.setUp, Daily.tearDown
    run_daily, morning = Daily.run_daily, Daily.morning

    def env(self, exp):
        return {"ANGELONE_API_KEY": "test-key", "ANGELONE_JWT_TOKEN": fake_jwt(exp)}

    def test_go_line_and_token_not_configured_is_only_info_on_yahoo(self):
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertEqual(code, 0, out)
        self.assertIn("Angel One not configured", out)
        self.assertIn("GO for a supervised PAPER session", out)

    def test_expired_token_warns_on_yahoo_and_never_prints_the_token(self):
        env = self.env(ist_epoch(2026, 12, 24, 0, 0))
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline", environ=env)
        self.assertEqual(code, 0)
        self.assertIn("WARN  Angel One token EXPIRED at Thu 24 Dec 00:00 IST", out)
        self.assertIn("refresh it before 09:15", out)
        self.assertNotIn(env["ANGELONE_JWT_TOKEN"], out)
        self.assertNotIn("test-key", out)

    def test_expired_token_is_no_go_when_angel_one_is_the_provider(self):
        env = self.env(ist_epoch(2026, 12, 24, 0, 0))
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline", "--provider", "angelone", environ=env)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  Angel One token EXPIRED", out)
        self.assertIn("NO-GO", out)

    def test_token_expiring_before_the_close_warns(self):
        env = self.env(ist_epoch(2026, 12, 24, 12, 0))
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline", environ=env)
        self.assertIn("expires at Thu 24 Dec 12:00 IST, before today's close", out)

    def test_valid_token(self):
        env = self.env(ist_epoch(2026, 12, 25, 0, 0))
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline", environ=env)
        self.assertIn("ok    Angel One token not expired (expires Fri 25 Dec 00:00 IST)", out)

    def test_unreadable_token_is_unknown_not_valid(self):
        env = {"ANGELONE_API_KEY": "k", "ANGELONE_JWT_TOKEN": "opaque-session-string"}
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline", environ=env)
        self.assertIn("expiry cannot be read", out)
        self.assertNotIn("opaque-session-string", out)

    def test_dry_run_replays_every_stage(self):
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline", "--dry-run")
        self.assertEqual(code, 0, out)
        for stage in ("scan", "news", "entry", "exit", "size", "risk", "ticket", "paper", "journal"):
            self.assertRegex(out, r"PASS  %s " % stage)
        self.assertIn("9 of 9 stages passed", out)

    def test_dry_run_failure_is_no_go(self):
        here = os.path.join(ROOT, "scripts")
        import sys
        if here not in sys.path:
            sys.path.insert(0, here)
        import dry_run
        saved = dry_run.Replay.entry
        dry_run.Replay.entry = lambda self: (_ for _ in ()).throw(RuntimeError("entry broke"))
        try:
            code, out, _ = self.morning("2026-12-24 08:45", None, "--offline", "--dry-run")
        finally:
            dry_run.Replay.entry = saved
        self.assertEqual(code, 1)
        self.assertIn("FAIL  entry   entry broke", out)
        self.assertIn("SKIP  exit", out)
        self.assertIn("NO-GO", out)


class ResearchPath(unittest.TestCase):
    setUp, tearDown = Daily.setUp, Daily.tearDown
    run_daily, morning = Daily.run_daily, Daily.morning

    def write_swing(self, **over):
        doc = {"timeframe": "daily", "last_bar_date": "2026-12-23", "scanned": 50, "universe": 50,
               "benchmark_behind": None,
               "candidates": [{"symbol": "TCS", "score": 61.2, "relative_strength_pct": 2.5},
                              {"symbol": "INFY", "score": 72.9, "relative_strength_pct": 4.1}]}
        doc.update(over)
        with open(os.path.join(self.root, "trader", "swing-watchlist.json"), "w") as fh:
            json.dump(doc, fh)

    def test_swing_is_the_default_path_and_its_research_is_listed(self):
        self.write_swing()
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertEqual(code, 0, out)
        self.assertIn("Default path at", out)
        self.assertIn("swing research (weekly, daily, 4-hour or hourly bars, relative strength vs NIFTY 50)", out)
        self.assertIn("COST-DOMINATED", out)
        self.assertIn("daily bars through 2026-12-23, 50 of 50 charts scored", out)
        self.assertIn("highest scores (research, not picks): INFY 73 (RS +4.1%), TCS 61 (RS +2.5%)", out)

    def test_stale_swing_research_and_a_behind_benchmark_warn(self):
        self.write_swing(last_bar_date="2026-12-21", benchmark_behind="BENCHMARK BEHIND: ^NSEI ...")
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertIn("WARN  swing research", out)
        self.assertIn("the 2026-12-23 close is due", out)
        self.assertIn("WARN  BENCHMARK BEHIND", out)

    def test_missing_swing_research_says_how_to_make_it(self):
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertIn("no swing research at", out)
        self.assertIn("swing.py --timeframe daily", out)

    def test_intraday_path_and_bad_value(self):
        cfgp = os.path.join(self.root, "trader", "config.json")
        with open(cfgp, "w") as fh:
            json.dump({"market": "IN", "default_path": "intraday"}, fh)
        _, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertIn("Default path: intraday", out)
        with open(cfgp, "w") as fh:
            json.dump({"market": "IN", "default_path": "scalping"}, fh)
        code, out, _ = self.morning("2026-12-24 08:45", None, "--offline")
        self.assertEqual(code, 1)
        self.assertIn("FAIL  default_path must be one of swing, intraday", out)
