"""Real-data regression: the 16 Dec 2026 ETERNAL opening-range breakout, replayed end to end offline.

The bars are Yahoo's real 5-minute ETERNAL.NS bars for 2026-12-16 (time = when each bar closed,
IST), saved during the day replay. The figures below are what the tools reported that day; this
test keeps them from drifting.
"""

import copy
import os
import shutil
import tempfile
import unittest

from _load import load, FIX

paper = load("trader-paper", "paper")
exitp = load("trader-exit", "exit")
import market_config  # noqa: E402
import market_costs  # noqa: E402

BARS = os.path.join(FIX, "trader-paper", "ETERNAL-2026-12-16-5m.csv")
ENTRY, STOP, TARGET, QTY = 413.30, 410.35, 419.20, 9


class EternalReplay(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.india = market_config.configure({"market": "IN"})
        self.root = tempfile.mkdtemp()
        paper.initialize(50000, self.india, "2026-12-16T09:00:00", project_root=self.root)

    def tearDown(self):
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def test_the_fixture_is_the_real_day(self):
        with open(BARS, encoding="utf-8") as fh:
            rows = fh.read().splitlines()
        self.assertEqual(rows[0], "time,open,high,low,close")
        self.assertEqual(len(rows) - 1, 76)
        self.assertTrue(rows[1].startswith("2026-12-16T09:20,"))

    def test_the_plan_stops_out_for_the_planned_loss(self):
        paper.open_trade("ETERNAL", QTY, ENTRY, STOP, TARGET, "market", self.india, "2026-12-16T09:35:00",
                         project_root=self.root)
        paper.replay_bars("ETERNAL", BARS, self.india, project_root=self.root)
        state = paper._read_state(self.india, self.root)[1]
        trade = state["closed_trades"][0]
        self.assertEqual((trade["exit_reason"], trade["exit_price"]), ("stop", STOP))
        self.assertEqual(trade["closed_at"][:16], "2026-12-16T09:55")        # the 09:50-09:55 bar
        # costs with the default 7 bps slippage: 3.92 of fees + 2.60 + 2.59 of slippage = 9.11
        self.assertEqual((trade["gross_pnl"], trade["total_costs"], trade["net_pnl"]), (-26.55, 9.11, -35.66))

    def test_a_wide_stop_is_closed_at_the_flat_by_time(self):
        paper.open_trade("ETERNAL", QTY, ENTRY, 395.00, 440.00, "market", self.india, "2026-12-16T09:35:00",
                         project_root=self.root)
        paper.replay_bars("ETERNAL", BARS, self.india, flat_by="15:15", project_root=self.root)
        trade = paper._read_state(self.india, self.root)[1]["closed_trades"][0]
        self.assertEqual((trade["exit_reason"], trade["exit_price"]), ("flat_by", 406.85))   # the 15:15 bar's close

    def test_costs_are_about_15_percent_of_the_risk_before_slippage(self):
        model = copy.deepcopy(self.india["cost_model"])
        model["rates"]["slippage_bps"] = 0
        cost = market_costs.round_trip(ENTRY, STOP, QTY, model)["total"]
        self.assertEqual(cost, 3.92)
        self.assertAlmostEqual(cost / ((ENTRY - STOP) * QTY), 0.148, places=3)

    def test_costs_are_about_a_third_of_the_risk_with_default_slippage(self):
        cost = market_costs.round_trip(ENTRY, STOP, QTY, self.india["cost_model"])["total"]
        self.assertEqual(cost, 9.11)
        self.assertAlmostEqual(cost / ((ENTRY - STOP) * QTY), 0.343, places=3)

    def test_the_10_15_entry_was_late(self):
        """At 10:15 the last close 410.65 sat 0.30 above the stop: the exit planner's LATE warning."""
        c = {"entry": exitp.cents(ENTRY), "stop": exitp.cents(STOP), "target": exitp.cents(TARGET),
             "risk": exitp.cents(ENTRY) - exitp.cents(STOP)}
        late = exitp.late_entry_check({"close": 410.65, "bar_start": "10:10"}, c)
        self.assertEqual(late["check"]["status"], "inside_noise")
        self.assertTrue(any("LATE" in w for w in late["warnings"]))


if __name__ == "__main__":
    unittest.main()
