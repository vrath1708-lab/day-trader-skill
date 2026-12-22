"""Failure-mode drills on mocked data: each must stop the tool or warn, never pass silently.

stale feed, missing close, duplicated candle, holiday, halted stock, circuit-limit
lock, gap through the stop, provider outage mid-session.
"""

import datetime
import json
import os
import runpy
import shutil
import tempfile
import unittest

from _load import ROOT, load

entry = load("trader-entry", "entry")
scan = load("trader-scanner", "scan")
paper = load("trader-paper", "paper")
size = load("trader-budget", "size")
daily = runpy.run_path(os.path.join(ROOT, "scripts", "daily.py"))

import market_config  # noqa: E402
import market_data  # noqa: E402
import market_yahoo  # noqa: E402

DAY = datetime.date(2026, 12, 16)
IST = datetime.timedelta(hours=5, minutes=30)


def utc(day, hhmm):
    local = datetime.datetime.combine(day, datetime.datetime.strptime(hhmm, "%H:%M").time())
    return local - IST


def stamp(day, hhmm):
    return int(utc(day, hhmm).replace(tzinfo=datetime.timezone.utc).timestamp())


def chart(rows, symbol="INFY.NS"):
    """rows: (hhmm, o, h, l, c, v) on DAY -> Yahoo v8 chart text."""
    q = {"open": [], "high": [], "low": [], "close": [], "volume": []}
    ts = []
    for hhmm, o, h, lo, c, v in rows:
        ts.append(stamp(DAY, hhmm))
        for k, x in zip(("open", "high", "low", "close", "volume"), (o, h, lo, c, v)):
            q[k].append(x)
    return json.dumps({"chart": {"result": [{"meta": {"symbol": symbol, "gmtoffset": 19800}, "timestamp": ts,
                                             "indicators": {"quote": [q]}}], "error": None}})


def session_rows(until="10:30", breakout_at=None, skip=()):
    """Quiet 5-minute bars from 09:15; the range high is 101. breakout_at closes at 102."""
    rows, t = [], datetime.datetime.combine(DAY, datetime.time(9, 15))
    end = datetime.datetime.combine(DAY, datetime.datetime.strptime(until, "%H:%M").time())
    while t < end:
        hhmm = t.strftime("%H:%M")
        if hhmm not in skip:
            if hhmm == breakout_at:
                rows.append((hhmm, 100.5, 102.2, 100.4, 102.0, 5000))
            else:
                rows.append((hhmm, 100.0, 101.0, 99.5, 100.4, 1000))
        t += datetime.timedelta(minutes=5)
    return rows


def evaluate(text, hhmm):
    ch = entry.parse_chart(text, "INFY")
    ch["quality"] = market_yahoo.quality_notes(json.loads(text), "09:15", label="INFY")
    return entry.evaluate(ch, utc(DAY, hhmm), setup="orb", or_minutes=15, interval="5m", cfg={"market": "IN"})


class Drill(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        market_config.configure({"market": "IN"})

    def tearDown(self):
        market_config.configure(self.saved)
        market_data.start_run(None)


class StaleFeed(Drill):
    def test_a_missing_session_close_fails_the_morning_check(self):
        chk = daily["Check"]()
        daily_chart = json.dumps({"chart": {"result": [{
            "timestamp": [stamp(datetime.date(2026, 12, 15), "09:15")],
            "indicators": {"quote": [{"open": [1], "high": [1], "low": [1], "close": [1], "volume": [1]}]}}]}})
        daily["provider_check"](chk, datetime.datetime(2026, 12, 17, 8, 30), market_config.current(),
                                "INFY", lambda: daily_chart)
        self.assertEqual(chk.fails, 1)
        self.assertIn("STALE", chk.lines[0])


class MissingClose(Drill):
    def test_a_null_close_is_left_out_and_said(self):
        rows = session_rows(breakout_at="09:40")
        rows[4] = (rows[4][0], 100.0, 101.0, 99.5, None, 1000)          # a null close on the 09:35 bar
        res = evaluate(chart(rows), "10:30")
        self.assertTrue(any("had no close and was left out, not filled in" in n for n in res["data_quality"]))
        self.assertTrue(any("1 bar missing" in n for n in res["data_quality"]), res["data_quality"])


class DuplicatedCandle(Drill):
    def test_an_exact_repeat_counts_once(self):
        rows = session_rows(breakout_at="09:40")
        rows.insert(1, rows[0])
        ch = entry.parse_chart(chart(rows), "INFY")
        self.assertEqual(len(ch["bars"]), len(rows) - 1)
        self.assertEqual(len(scan.parse_chart(chart(rows), "INFY")["t"]), len(rows) - 1)

    def test_a_conflicting_repeat_stops_entry_and_scan(self):
        rows = session_rows(breakout_at="09:40")
        rows.insert(1, (rows[0][0], 100.0, 109.0, 99.5, 108.0, 9000))
        with self.assertRaises(entry.EntryError) as ctx:
            entry.parse_chart(chart(rows), "INFY")
        self.assertIn("two different bars", str(ctx.exception))
        with self.assertRaises(scan.ScanError):
            scan.parse_chart(chart(rows), "INFY")

    def test_out_of_order_bars_stop(self):
        rows = session_rows()
        rows[2], rows[3] = rows[3], rows[2]
        with self.assertRaises(entry.EntryError) as ctx:
            entry.parse_chart(chart(rows), "INFY")
        self.assertIn("out of time order", str(ctx.exception))


class Holiday(Drill):
    def watch(self, when):
        lines = []
        code, _ = entry.watch_loop(lambda now: self.fail("no fetch on a closed day"), lambda: when,
                                   lambda s: None, lines.append, {"interval": "5m"})
        return code, lines

    def test_an_exchange_holiday_stops_the_watch(self):
        code, lines = self.watch(utc(datetime.date(2026, 12, 25), "10:00"))
        self.assertEqual(code, 1)
        self.assertIn("market closed today (NSE holiday: Christmas)", lines[0])

    def test_an_unverified_year_stops_the_watch(self):
        code, lines = self.watch(utc(datetime.date(2028, 1, 3), "10:00"))
        self.assertEqual(code, 1)
        self.assertIn("2028 is not verified", lines[0])


class HaltedStock(Drill):
    def test_a_missing_opening_range_bar_sets_no_level(self):
        res = evaluate(chart(session_rows(breakout_at="09:40", skip=("09:20",))), "10:30")
        self.assertEqual(res["status"], "no-data")
        self.assertIn("missing 1 of its 3 bars", res["reason"])
        self.assertNotIn("trigger", {k for k, v in res.items() if v})

    def test_a_mid_session_halt_is_noted(self):
        res = evaluate(chart(session_rows(breakout_at="10:15", skip=("09:45", "09:50", "09:55"))), "10:30")
        self.assertTrue(any("3 bars missing" in n and "halt" in n for n in res["data_quality"]),
                        res["data_quality"])

    def test_the_scanner_will_not_use_a_chart_with_a_hole(self):
        bars = [{"start": datetime.datetime.combine(DAY, datetime.time(9, 15)) + datetime.timedelta(minutes=5 * k)}
                for k in range(12) if k != 4]
        cutoff = datetime.datetime.combine(DAY, datetime.time(10, 15))
        self.assertFalse(scan.usable(bars, DAY, cutoff, 3))


class CircuitLock(Drill):
    def test_frozen_prices_are_flagged(self):
        rows = session_rows(until="10:00") + [("10:%02d" % m, 110.0, 110.0, 110.0, 110.0, 0) for m in (0, 5, 10, 15)]
        notes = market_yahoo.quality_notes(json.loads(chart(rows)), "09:15", label="INFY")
        self.assertTrue(any("price frozen" in n and "4 bars in a row" in n and "circuit lock" in n for n in notes),
                        notes)

    def test_two_flat_bars_are_not_flagged(self):
        rows = session_rows(until="10:00") + [("10:00", 110.0, 110.0, 110.0, 110.0, 50)] * 1 + \
            [("10:05", 110.0, 110.0, 110.0, 110.0, 50)]
        notes = market_yahoo.quality_notes(json.loads(chart(rows)), "09:15", label="INFY")
        self.assertFalse(any("frozen" in n for n in notes))


class GapThroughStop(Drill):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp()
        self.india = market_config.current()
        paper.initialize(50000, self.india, "2026-12-16T09:00:00", project_root=self.root)

    def tearDown(self):
        shutil.rmtree(self.root)
        super().tearDown()

    def test_a_gap_fills_at_the_open_and_loses_more_than_planned(self):
        paper.open_trade("INFY", 10, 1500, 1490, 1520, "market", self.india, "2026-12-16T09:40:00",
                         project_root=self.root)
        paper.update_bar("INFY", 1470, 1475, 1465, 1468, self.india, "2026-12-16T09:45:00", project_root=self.root)
        _, state = paper._read_state(self.india, self.root)
        trade = state["closed_trades"][0]
        self.assertEqual(trade["exit_price"], 1470)                       # the open, not the stop
        self.assertLess(trade["gross_pnl"], -(1500 - 1490) * 10)           # worse than the planned 100

    def test_sizing_can_budget_for_a_gap(self):
        cfg = {"market": "IN", "budget": 50000, "cash_buffer_pct": 0, "max_position_pct": 100,
               "max_order_inr": 50000, "min_order_inr": 1, "max_loss_per_trade_inr": 500, "min_reward_risk": 0}
        plan = {"symbol": "INFY", "side": "buy", "setup": "orb", "date": "2026-12-16", "entry": 1500.0,
                "stop": 1480.0, "target": 1540.0, "atr": 10.0, "entry_time": "09:35"}
        plain = size.size_trade(plan, cfg, today="2026-12-16")
        gapped = size.size_trade(plan, dict(cfg, gap_risk_atr_multiple=1), today="2026-12-16")
        self.assertEqual(gapped["gap_buffer_per_share"], 10.0)
        self.assertLess(gapped["qty"], plain["qty"])                       # the gap is paid for in shares
        self.assertLessEqual(gapped["max_loss"], 500)


class ProviderOutage(Drill):
    def test_repeated_failures_stop_the_watch_loudly(self):
        lines, clock = [], [utc(DAY, "10:00")]

        def provider(now):
            raise entry.EntryError("Angel One answered HTTP 503 for INFY-EQ")

        def sleep(s):
            clock[0] += datetime.timedelta(seconds=s)
        code, _ = entry.watch_loop(provider, lambda: clock[0], sleep, lines.append, {"interval": "5m"},
                                   every=30, max_errors=5)
        self.assertEqual(code, 1)
        self.assertEqual(sum("could not read bars" in l for l in lines), 5)
        self.assertIn("Stopping after 5 failed reads in a row.", lines[-1])

    def test_no_silent_switch_when_the_broker_feed_drops(self):
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone"})
        env = {k: os.environ.pop(k) for k in ("ANGELONE_API_KEY", "ANGELONE_JWT_TOKEN") if k in os.environ}
        self.addCleanup(os.environ.update, env)
        with self.assertRaises(market_data.ProviderError):
            market_data.fetch_text("INFY", "5m", 1, lambda: self.fail("Yahoo must not be called"), cfg)


if __name__ == "__main__":
    unittest.main()
