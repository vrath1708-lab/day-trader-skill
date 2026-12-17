import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from _load import load
import market_config

paper = load("trader-paper", "paper")


class PaperTrading(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.profile = market_config.configure({"market": "US"})
        self.at = "2026-10-19T10:00:00"
        paper.initialize(10000, self.profile, self.at, project_root=self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_open_mark_target_and_daily_report_are_virtual_and_deterministic(self):
        opened = paper.open_trade("TSLA", "5", 100, 95, 110, "market", self.profile,
                                  "2026-10-19T10:01:00", project_root=self.root)
        self.assertEqual(opened["status"], "paper_filled")
        self.assertIn("NOT SENT TO A BROKER", opened["safety"])

        marked = paper.update_bar("TSLA", 100, 105, 99, 104, self.profile, "2026-10-19T10:05:00",
                                  project_root=self.root)
        self.assertEqual(marked["results"][0]["status"], "open")
        self.assertEqual(marked["results"][0]["unrealized_net_pnl"], 20.0)

        closed = paper.update_bar("TSLA", 109, 112, 108, 111, self.profile, "2026-10-19T10:10:00",
                                  project_root=self.root)
        self.assertEqual(closed["results"][0]["reason"], "target")
        self.assertEqual(closed["results"][0]["net_pnl"], 50.0)
        summary = paper.report(self.profile, "2026-10-19T10:10:00", project_root=self.root)
        self.assertEqual(summary["realized_net_pnl_today"], 50.0)
        self.assertEqual(summary["equity"], 10050.0)
        self.assertEqual(summary["open_positions"], [])
        self.assertEqual(len(paper.history(self.profile, project_root=self.root)["closed_trades"]), 1)

    def test_ambiguous_bar_stops_first_and_stop_gap_fills_at_open(self):
        paper.open_trade("AAPL", 2, 100, 95, 110, "limit", self.profile,
                         "2026-10-19T10:01:00", project_root=self.root)
        both = paper.update_bar("AAPL", 100, 112, 94, 108, self.profile, "2026-10-19T10:05:00",
                                project_root=self.root)
        self.assertEqual(both["results"][0]["reason"], "stop_and_target_same_bar_stop_first")
        self.assertEqual(both["results"][0]["exit"], 95)

        paper.open_trade("MSFT", 1, 100, 95, 110, "market", self.profile,
                         "2026-10-19T10:06:00", project_root=self.root)
        gap = paper.update_bar("MSFT", 90, 99, 89, 97, self.profile, "2026-10-19T10:10:00",
                               project_root=self.root)
        self.assertEqual(gap["results"][0]["reason"], "stop_gap")
        self.assertEqual(gap["results"][0]["exit"], 90)

    def test_india_uses_market_currency_and_configured_round_trip_costs(self):
        profile = market_config.configure({"market": "IN"})
        paper.initialize(100000, profile, self.at, project_root=self.root, reset=True,
                         confirmation=paper.RESET_CONFIRMATION)
        opened = paper.open_trade("INFY", 10, 1500, 1470, 1560, "market", profile,
                                  "2026-10-19T10:01:00", project_root=self.root)
        self.assertGreater(opened["entry_cost"], 0)
        closed = paper.close_trade("INFY", 1512, profile, "2026-10-19T10:05:00", project_root=self.root)
        trade = closed["trades"][0]
        self.assertEqual(trade["gross_pnl"], 120.0)
        self.assertGreater(trade["total_costs"], 0)
        self.assertLess(trade["net_pnl"], trade["gross_pnl"])
        self.assertEqual(closed["market"], "IN")
        with self.assertRaises(paper.PaperError):
            paper.open_trade("INFY.NS", 1, 1500, 1470, 1560, "market", profile,
                             "2026-10-19T10:06:00", project_root=self.root)

    def test_validation_cash_limits_duplicate_entries_and_chronology(self):
        with self.assertRaises(paper.PaperError):
            paper.open_trade("TSLA", 101, 100, 95, 110, "market", self.profile,
                             "2026-10-19T10:01:00", project_root=self.root)
        paper.open_trade("TSLA", 5, 100, 95, 110, "market", self.profile,
                         "2026-10-19T10:01:00", project_root=self.root)
        with self.assertRaises(paper.PaperError):
            paper.open_trade("TSLA", 1, 100, 95, 110, "market", self.profile,
                             "2026-10-19T10:02:00", project_root=self.root)
        with self.assertRaises(paper.PaperError):
            paper.update_bar("TSLA", 100, 104, 96, 101, self.profile, "2026-10-19T10:01:00",
                             project_root=self.root)
        with self.assertRaises(paper.PaperError):
            paper.update_bar("TSLA", 100, 99, 96, 101, self.profile, "2026-10-19T10:05:00",
                             project_root=self.root)

    def test_reset_requires_confirmation_and_cannot_modify_real_portfolio(self):
        trader = os.path.join(self.root, "trader")
        os.makedirs(trader, exist_ok=True)
        real_portfolio = os.path.join(trader, "portfolio.json")
        with open(real_portfolio, "w", encoding="utf-8") as handle:
            handle.write('{"cash": 12345, "positions": []}')
        with self.assertRaises(paper.PaperError):
            paper.initialize(5000, self.profile, self.at, project_root=self.root, reset=True,
                             confirmation="yes")
        reset = paper.initialize(5000, self.profile, self.at, project_root=self.root, reset=True,
                                 confirmation=paper.RESET_CONFIRMATION)
        self.assertEqual(reset["status"], "reset")
        with open(real_portfolio, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["cash"], 12345)
        state = paper.history(self.profile, project_root=self.root)
        self.assertEqual(state["closed_trades"], [])
        self.assertEqual(state["open_positions"], [])

    def test_existing_account_cannot_be_overwritten_by_init_and_market_mismatch_fails(self):
        with self.assertRaises(paper.PaperError):
            paper.initialize(5000, self.profile, self.at, project_root=self.root)
        india = market_config.configure({"market": "IN"})
        with self.assertRaises(paper.PaperError):
            paper.history(india, project_root=self.root)

    def test_cli_writes_only_the_paper_state_and_labels_the_simulated_fill(self):
        os.remove(paper._safe_state_path(self.root))
        previous = os.getcwd()
        output = io.StringIO()
        try:
            os.chdir(self.root)
            with redirect_stdout(output):
                self.assertEqual(paper.main(["init", "--capital", "1000", "--now", self.at]), 0)
                self.assertEqual(paper.main(["open", "--symbol", "IBM", "--qty", "2", "--entry", "100",
                                             "--stop", "95", "--target", "110", "--now",
                                             "2026-10-19T10:01:00"]), 0)
        finally:
            os.chdir(previous)
        self.assertIn("PAPER SIMULATION ONLY - NOT SENT TO A BROKER", output.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(self.root, paper.STATE_RELATIVE_PATH)))


class PaperBarReplay(unittest.TestCase):
    """Real NSE bars from 16 Dec 2026: ETERNAL's opening-range breakout hit its stop at 09:50."""

    BARS = ("time,open,high,low,close\n"
            "2026-12-16T09:35,411.00,413.30,410.70,413.30\n"      # the trigger bar: skipped (not after entry)
            "2026-12-16T09:40,413.25,413.30,412.05,412.30\n"
            "2026-12-16T09:45,412.80,413.65,412.10,412.70\n"
            "2026-12-16T09:50,412.50,412.60,410.20,410.60\n"
            "2026-12-16T09:55,410.60,411.00,409.80,410.10\n")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.profile = market_config.configure({"market": "IN"})
        paper.initialize(5000, self.profile, "2026-12-16T09:30:00", project_root=self.root)
        self.csv = os.path.join(self.root, "bars.csv")
        with open(self.csv, "w", encoding="utf-8") as fh:
            fh.write(self.BARS)

    def tearDown(self):
        market_config.configure({"market": "US"})
        self.temp.cleanup()

    def test_replay_stops_at_the_first_bar_that_hits_the_stop(self):
        paper.open_trade("ETERNAL", 9, 413.30, 410.35, 419.20, "market", self.profile,
                         "2026-12-16T09:35:00", project_root=self.root)
        res = paper.replay_bars("ETERNAL", self.csv, self.profile, project_root=self.root)
        self.assertEqual(res["bars_processed"], 3)
        self.assertEqual(res["results"][0]["reason"], "stop")
        self.assertEqual(res["results"][0]["exit"], 410.35)
        self.assertEqual(res["results"][0]["gross_pnl"], -26.55)

    def test_flat_by_closes_at_the_bar_close(self):
        paper.open_trade("ETERNAL", 5, 413.30, 400.00, 440.00, "market", self.profile,
                         "2026-12-16T09:35:00", project_root=self.root)
        res = paper.replay_bars("ETERNAL", self.csv, self.profile, flat_by="09:45", project_root=self.root)
        self.assertEqual(res["bars_processed"], 2)
        self.assertEqual(res["trades"][0]["exit_price"], 412.70)
        self.assertEqual(res["trades"][0]["exit_reason"], "flat_by")

    def test_bad_file_is_refused(self):
        paper.open_trade("ETERNAL", 1, 413.30, 410.35, 419.20, "market", self.profile,
                         "2026-12-16T09:35:00", project_root=self.root)
        with open(self.csv, "w", encoding="utf-8") as fh:
            fh.write("when,o,h,l,c\n")
        with self.assertRaises(paper.PaperError):
            paper.replay_bars("ETERNAL", self.csv, self.profile, project_root=self.root)

    def test_flat_by_missed_stops_with_an_error_instead_of_holding_overnight(self):
        paper.open_trade("ETERNAL", 5, 413.30, 400.00, 440.00, "market", self.profile,
                         "2026-12-16T09:35:00", project_root=self.root)
        with open(self.csv, "w", encoding="utf-8") as fh:
            fh.write("time,open,high,low,close\n"
                     "2026-12-16T09:40,413.25,413.30,412.05,412.30\n"
                     "2026-12-16T09:45,412.80,413.65,412.10,412.70\n"
                     "2026-12-17T09:20,415.00,416.00,414.00,415.50\n")   # no bar at/after 15:15 on the 16th
        with self.assertRaises(paper.PaperError) as caught:
            paper.replay_bars("ETERNAL", self.csv, self.profile, flat_by="15:15", project_root=self.root)
        text = str(caught.exception)
        self.assertIn("no bar at or after the flat-by 15:15 on 2026-12-16", text)
        self.assertIn("2026-12-17T09:20", text)
        _, state = paper._read_state(self.profile, self.root)
        position = state["positions"][0]
        self.assertEqual(position["last_bar_at"], "2026-12-16T09:45:00")   # the next-day bar was not applied
        self.assertEqual(position["mark_price"], 412.70)

    def test_the_closing_bar_is_recorded_as_the_last_bar(self):
        paper.open_trade("ETERNAL", 9, 413.30, 410.35, 419.20, "market", self.profile,
                         "2026-12-16T09:35:00", project_root=self.root)
        paper.replay_bars("ETERNAL", self.csv, self.profile, project_root=self.root)
        _, state = paper._read_state(self.profile, self.root)
        self.assertEqual(state["closed_trades"][0]["last_bar_at"], "2026-12-16T09:50:00")


class PaperText(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.profile = market_config.configure({"market": "US"})
        paper.initialize(10000, self.profile, "2026-10-19T10:00:00", project_root=self.root)

    def tearDown(self):
        self.temp.cleanup()

    def emit(self, value):
        out = io.StringIO()
        with redirect_stdout(out):
            paper._emit(value, False)
        return out.getvalue()

    def test_close_line_names_the_trade_and_share_count(self):
        paper.open_trade("TSLA", "5", 100, 95, 110, "market", self.profile, "2026-10-19T10:01:00",
                         project_root=self.root)
        text = self.emit(paper.close_trade("TSLA", 104, self.profile, "2026-10-19T10:30:00",
                                           project_root=self.root))
        self.assertIn("Closed TSLA (trade 1, 5 shares) at $104.00", text)

    def test_history_is_a_readable_ledger_not_raw_json(self):
        paper.open_trade("TSLA", "5", 100, 95, 110, "market", self.profile, "2026-10-19T10:01:00",
                         project_root=self.root)
        paper.close_trade("TSLA", 104, self.profile, "2026-10-19T10:30:00", project_root=self.root)
        paper.open_trade("AAPL", "1", 200, 195, 210, "market", self.profile, "2026-10-19T11:00:00",
                         project_root=self.root)
        text = self.emit(paper.history(self.profile, project_root=self.root))
        self.assertNotIn("{", text)
        self.assertIn("Open positions: 1", text)
        self.assertIn("#2 AAPL 1 share at $200.00", text)
        self.assertIn("Closed trades: 1", text)
        self.assertIn("#1 TSLA 5 shares, $100.00 -> $104.00", text)


if __name__ == "__main__":
    unittest.main()
