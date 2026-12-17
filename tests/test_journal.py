import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX
import market_config
import trade_setup

journal = load("trader-journal", "journal")
paper = load("trader-paper", "paper")
ticket = load("trader-broker", "ticket")
check = load("trader-risk", "check")

CFG_PATH = os.path.join(ROOT, "trader-budget", "config.example.json")
ORDERS_PATH = os.path.join(FIX, "trader-risk", "orders-tsla.json")


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = journal.main(argv)
    return code, out.getvalue(), err.getvalue()


class Confidence(unittest.TestCase):
    def test_bands(self):
        f = journal.confidence_label
        self.assertEqual(f(29), "under 30 trades = noise")
        self.assertEqual(f(30), "weak (30 to 99 trades)")
        self.assertEqual(f(99), "weak (30 to 99 trades)")
        self.assertTrue(f(100).startswith("usable (100+ trades"))

    def test_streaks_with_breakeven(self):
        self.assertEqual(journal.streaks([1, 1, 0, -1]),
                         {"longest_win": 2, "longest_loss": 1, "current": {"kind": "loss", "length": 1}})
        self.assertEqual(journal.streaks([1, 0])["current"], {"kind": None, "length": 0})
        self.assertEqual(journal.streaks([])["longest_win"], 0)


class ProviderRecorded(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        self.india = market_config.configure({"market": "IN"})
        paper.initialize(50000, self.india, "2026-12-16T09:00:00", project_root=self.root)

    def tearDown(self):
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def test_paper_trade_keeps_the_provider_from_the_plan(self):
        plan = {"symbol": "INFY", "setup": "orb", "interval": "5m", "data_provider": "angelone"}
        tag = trade_setup.from_plan(plan)
        self.assertEqual(tag["data_provider"], "angelone")
        paper.open_trade("INFY", 5, 1500, 1480, 1540, "market", self.india, "2026-12-16T09:40:00",
                         project_root=self.root, setup=tag)
        paper.close_trade("INFY", 1490, self.india, "2026-12-16T10:40:00", project_root=self.root)
        s, e = journal.resolve_period(date_from="2026-12-16", date_to="2026-12-16")
        rep = journal.build(self.india, "paper", s, e, os.path.join(self.root, "trader", "paper", "state.json"))
        self.assertEqual(rep["trades"][0]["data_provider"], "angelone")
        self.assertEqual(rep["metrics"]["by_data_provider"][0]["name"], "angelone")
        self.assertEqual(rep["metrics"]["by_time_of_day"][0]["name"], "open (first hour)")   # 09:40 IST
        self.assertIn("; data angelone", journal.render(rep, self.india))

    def test_unknown_provider_names_are_not_trusted(self):
        self.assertIsNone(trade_setup.provider({"data_provider": "zerodha"}))
        self.assertNotIn("data_provider", trade_setup.from_plan({"setup": "orb", "data_provider": "zerodha"}))


class _Temp(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        self.paper_path = os.path.join(self.root, "trader", "paper", "state.json")
        self.broker_path = os.path.join(self.root, "trader", "state", "broker.json")

    def tearDown(self):
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def report(self, profile, source="all", start="2026-10-01", end="2026-10-31"):
        s, e = journal.resolve_period(date_from=start, date_to=end)
        return journal.build(profile, source, s, e, self.paper_path, self.broker_path)


class PaperMetrics(_Temp):
    """Five paper trades built with trader-paper's own functions, so the ledger format is real."""

    def setUp(self):
        super().setUp()
        self.us = market_config.configure({"market": "US"})   # US default cost model: zero costs
        paper.initialize(100000, self.us, "2026-10-12T09:00:00", project_root=self.root)
        self.trade("TSLA", 10, 100, 95, 110, "2026-10-12T10:01:00", bar=(100, 101, 94, 95), at="2026-10-12T10:05:00")
        self.trade("AAPL", 5, 200, 196, 208, "2026-10-13T10:30:00", bar=(201, 209, 200, 208), at="2026-10-13T10:35:00")
        self.trade("MSFT", 4, 50, 48, 56, "2026-10-14T11:00:00", close=51, at="2026-10-14T11:30:00")
        self.trade("TSLA", 10, 100, 98, 104, "2026-10-15T09:45:00", bar=(99, 100, 97, 98), at="2026-10-15T09:50:00")
        self.trade("NVDA", 1, 100, 90, 120, "2026-10-16T14:00:00", bar=(95, 96, 89, 90), at="2026-10-16T14:05:00")
        # net P&L in close order: -50, +40, +4, -20, -10;  R: -1, +2, +0.5, -1, -1

    def trade(self, symbol, qty, entry, stop, target, opened, bar=None, close=None, at=None):
        paper.open_trade(symbol, qty, entry, stop, target, "market", self.us, opened, project_root=self.root)
        if bar:
            paper.update_bar(symbol, bar[0], bar[1], bar[2], bar[3], self.us, at, project_root=self.root)
        else:
            paper.close_trade(symbol, close, self.us, at, project_root=self.root)

    def test_streaks_drawdown_in_r_and_confidence(self):
        m = self.report(self.us, "paper")["metrics"]
        # L W W L L
        self.assertEqual(m["streaks"], {"longest_win": 2, "longest_loss": 2,
                                        "current": {"kind": "loss", "length": 2}})
        self.assertEqual(m["max_drawdown_r"], 2.0)           # R curve -1, +1, +1.5, +0.5, -0.5
        self.assertEqual(m["confidence"], "under 30 trades = noise")

    def test_time_of_day_in_r(self):
        m = self.report(self.us, "paper")["metrics"]
        rows = {r["name"]: r for r in m["by_time_of_day"]}
        # US session 09:30 to 16:00: open is before 10:30, last 90 minutes from 14:30
        self.assertEqual(rows["open (first hour)"]["trades"], 2)       # 10:01 and 09:45, both -1R
        self.assertAlmostEqual(rows["open (first hour)"]["avg_r"], -1.0)
        self.assertEqual(rows["open (first hour)"]["max_drawdown_r"], 2.0)
        self.assertEqual(rows["midday"]["trades"], 3)                  # 10:30, 11:00, 14:00
        self.assertAlmostEqual(rows["midday"]["avg_r"], 0.5)
        self.assertEqual([r["name"] for r in m["by_time_of_day"]], ["open (first hour)", "midday"])

    def test_old_records_have_no_provider_and_still_load(self):
        m = self.report(self.us, "paper")["metrics"]
        self.assertEqual([(r["name"], r["trades"]) for r in m["by_data_provider"]], [("not recorded", 5)])

    def test_text_shows_streaks_confidence_and_new_groups(self):
        code, out, _ = run_main(["--paper-state", self.paper_path, "--broker-state", self.broker_path,
                                 "--from", "2026-10-01", "--to", "2026-10-31", "--source", "paper"])
        self.assertIn("Streaks: longest 2 wins, longest 2 losses; ends on 2 losses in a row", out)
        self.assertIn("Confidence: under 30 trades = noise (5 trades)", out)
        self.assertIn("By time of day:", out)
        self.assertIn("By data provider:", out)
        self.assertIn("max DD 2.00R", out)

    def test_the_numbers(self):
        r = self.report(self.us, "paper")
        m = r["metrics"]
        self.assertEqual((m["trades"], m["wins"], m["losses"], m["breakeven"]), (5, 2, 3, 0))
        self.assertEqual(m["pnl_basis"], "net")
        self.assertAlmostEqual(m["win_rate"], 0.4)
        self.assertEqual((m["gross_pnl"], m["costs"], m["net_pnl"]), (-36.0, 0.0, -36.0))
        self.assertEqual(m["expectancy"], -7.2)
        self.assertEqual((m["avg_win"], m["avg_loss"]), (22.0, -26.67))
        self.assertAlmostEqual(m["avg_r_before_costs"], -0.1)
        self.assertAlmostEqual(m["avg_r_after_costs"], -0.1)
        self.assertAlmostEqual(m["expectancy_r"], -0.1)
        self.assertEqual((m["r_trades"], m["r_unavailable_trades"]), (5, 0))
        self.assertEqual(m["largest_win"]["symbol"], "AAPL")
        self.assertEqual(m["largest_win"]["pnl"], 40.0)
        self.assertEqual(m["largest_loss"]["pnl"], -50.0)
        # equity -50, -10, -6, -26, -36 from 0: the worst fall is 50 from the starting peak
        self.assertEqual(m["max_drawdown"], 50.0)
        # R curve -1, 1, 1.5, 0.5, -0.5: the worst fall is 2R from the 1.5R peak
        self.assertAlmostEqual(m["max_drawdown_r"], 2.0)
        self.assertEqual(m["longest_losing_streak"], 2)
        self.assertEqual(m["gross_losses"], 80.0)

    def test_breakdowns(self):
        m = self.report(self.us, "paper")["metrics"]
        exits = {row["name"]: row["trades"] for row in m["by_exit_reason"]}
        self.assertEqual(exits, {"stop": 3, "target": 1, "manual": 1})
        symbols = {row["name"]: row["pnl"] for row in m["by_symbol"]}
        self.assertEqual(symbols, {"TSLA": -70.0, "AAPL": 40.0, "MSFT": 4.0, "NVDA": -10.0})
        tsla = [row for row in m["by_symbol"] if row["name"] == "TSLA"][0]
        self.assertEqual((tsla["trades"], tsla["avg_r"]), (2, -1.0))
        hours = [(row["name"], row["trades"]) for row in m["by_entry_hour"]]
        self.assertEqual(hours, [("09:00-09:59", 1), ("10:00-10:59", 2), ("11:00-11:59", 1), ("14:00-14:59", 1)])
        self.assertEqual([row["name"] for row in m["by_setup"]], ["not recorded"])

    def test_findings_are_descriptive_with_a_small_sample_caveat(self):
        r = self.report(self.us, "paper")
        text = " ".join(r["findings"])
        self.assertIn("the stop on 3 of 5 trades", text)
        self.assertIn("Average R was -0.10 before costs", text)
        self.assertIn("Small sample: 5 trades", text)
        self.assertIn("No setup is recorded", text)
        low = text.lower()
        for word in ("edge", "buy ", "sell ", "should", "will "):
            self.assertNotIn(word, low, word)

    def test_period_filtering_uses_market_local_close_dates(self):
        m = self.report(self.us, "paper", "2026-10-13", "2026-10-14")["metrics"]
        self.assertEqual((m["trades"], m["net_pnl"]), (2, 44.0))
        s, e = journal.resolve_period(days=3, today="2026-10-16")
        self.assertEqual((s.isoformat(), e.isoformat()), ("2026-10-14", "2026-10-16"))
        m = journal.build(self.us, "paper", s, e, self.paper_path, self.broker_path)["metrics"]
        self.assertEqual(m["trades"], 3)
        s, e = journal.resolve_period(today="2026-10-20")      # default: the last 7 days
        self.assertEqual(s.isoformat(), "2026-10-14")
        with self.assertRaises(journal.JournalError):
            journal.resolve_period(days=3, date_from="2026-10-01")
        with self.assertRaises(journal.JournalError):
            journal.resolve_period(date_from="2026-10-20", date_to="2026-10-01")
        with self.assertRaises(journal.JournalError):
            journal.resolve_period(days=0)

    def test_cli_json_and_text(self):
        args = ["--from", "2026-10-01", "--to", "2026-10-31", "--source", "paper", "--config",
                os.path.join(self.root, "none.json"), "--paper-state", self.paper_path,
                "--broker-state", self.broker_path]
        code, out, _ = run_main(args + ["--json"])
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["metrics"]["trades"], 5)
        self.assertEqual(doc["trades"][0]["trade_id"], "P1")
        self.assertIn("not financial advice", doc["safety"])
        code, out, _ = run_main(args)
        self.assertEqual(code, 0)
        self.assertIn("Net P&L was $-36.00", out)
        self.assertIn("By exit reason:", out)
        code, _, err = run_main(args + ["--days", "3"])
        self.assertEqual(code, 2)
        self.assertIn("not both", err)

    def test_the_journal_never_writes(self):
        with open(self.paper_path, "rb") as fh:
            before = fh.read()
        self.report(self.us)
        with open(self.paper_path, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertFalse(os.path.exists(self.broker_path))


class BrokerRecords(_Temp):
    """A real trader-broker log: risk PASS, the user's yes, the placed entry with its fill, then the sells."""

    def setUp(self):
        super().setUp()
        self.d = os.path.join(self.root, "trader")
        os.makedirs(os.path.join(self.d, "state"))
        self.orders = os.path.join(self.d, "orders.json")
        shutil.copy(ORDERS_PATH, self.orders)
        self.cfg = os.path.join(self.d, "config.json")
        shutil.copy(CFG_PATH, self.cfg)
        self.risk = os.path.join(self.d, "state", "risk.json")
        self.pf = os.path.join(self.d, "portfolio.json")
        common = ["--orders", self.orders, "--config", self.cfg, "--risk", self.risk, "--state", self.broker_path]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf,
                                         "--prices", os.path.join(self.d, "none"), "--state", self.broker_path,
                                         "--now", "2026-10-19 10:15", "--out", self.risk]), 0)
            self.assertEqual(ticket.main(["approve", "--index", "1", "--reply", "yes"] + common
                                         + ["--now", "2026-10-19 10:15"]), 0)
            self.assertEqual(ticket.main(["result", "--index", "1", "--status", "placed", "--filled-qty", "8",
                                          "--filled-price", "364.20", "--portfolio", self.pf] + common
                                         + ["--now", "2026-10-19 10:16"]), 0)
            self.fill("TSLA", "sell", 8, 370.04, "2026-10-19 11:02")
            # a trade with no approval on the log: no stop, so no R
            self.fill("KO", "buy", 3, 60.00, "2026-10-20 10:00")
            self.fill("KO", "sell", 3, 59.00, "2026-10-20 13:40")
            self.fill("AMD", "buy", 2, 150.00, "2026-10-21 10:00")   # still open
        self.us = market_config.load_config(self.cfg)

    def fill(self, symbol, side, qty, price, now):
        self.assertEqual(ticket.main(["fill", "--symbol", symbol, "--side", side, "--qty", str(qty),
                                      "--price", str(price), "--now", now, "--portfolio", self.pf,
                                      "--config", self.cfg, "--state", self.broker_path]), 0)

    def test_the_approval_records_the_setup_and_the_journal_reads_it(self):
        with open(self.broker_path, encoding="utf-8") as fh:
            approved = [r for r in json.load(fh)["orders"] if r.get("status") == "approved"][0]
        self.assertEqual((approved["setup"], approved["setup_version"]), ("orb", 1))
        trades, _ = journal.broker_trades(self.broker_path)
        by_symbol = {t["symbol"]: t["setup"] for t in trades}
        self.assertEqual(by_symbol["TSLA"], "orb v1")
        self.assertIsNone(by_symbol["KO"], "a fill with no approval has no setup")

    def test_an_old_broker_log_without_setups_still_loads(self):
        with open(self.broker_path, encoding="utf-8") as fh:
            state = json.load(fh)
        for rec in state["orders"]:
            for key in ("setup", "setup_params", "setup_version"):
                rec.pop(key, None)
        with open(self.broker_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        trades, _ = journal.broker_trades(self.broker_path)
        self.assertEqual(sorted(t["symbol"] for t in trades), ["KO", "TSLA"])
        self.assertTrue(all(t["setup"] is None for t in trades))

    def test_round_trips_from_fills_with_the_logged_stop(self):
        trades, notes = journal.broker_trades(self.broker_path)
        self.assertEqual([t["symbol"] for t in trades], ["TSLA", "KO"])
        tsla, ko = trades
        self.assertEqual((tsla["entry_price"], tsla["exit_price"], tsla["quantity"]), (364.2, 370.04, 8.0))
        self.assertEqual((tsla["stop"], tsla["planned_max_loss"]), (358.32, 46.88))
        self.assertEqual(tsla["initial_risk"], 47.04)            # (364.20 - 358.32) x 8, from the actual fill
        self.assertEqual(tsla["gross_pnl"], 46.72)
        self.assertAlmostEqual(tsla["r_gross"], 46.72 / 47.04, places=4)
        self.assertIsNone(tsla["costs"])
        self.assertIsNone(tsla["net_pnl"])
        self.assertIsNone(tsla["r_net"])
        self.assertEqual(tsla["exit_reason"], "not recorded")
        self.assertEqual(tsla["entry_hour"], 10)
        self.assertEqual(tsla["close_date"], "2026-10-19")
        self.assertIsNone(ko["stop"])
        self.assertIsNone(ko["initial_risk"])
        self.assertEqual(ko["r_unavailable_reason"], "no stop on the record")
        self.assertIn("1 buy fill", " ".join(notes))
        self.assertIn("no commissions or fees", " ".join(notes))

    def test_r_unavailable_and_missing_costs_are_reported_not_filled(self):
        r = self.report(self.us, "broker")
        m = r["metrics"]
        self.assertEqual(m["pnl_basis"], "gross")
        self.assertIsNone(m["costs"])
        self.assertIsNone(m["net_pnl"])
        self.assertEqual(m["gross_pnl"], 43.72)
        self.assertEqual((m["r_trades"], m["r_unavailable_trades"]), (1, 1))
        self.assertIsNone(m["max_drawdown_r"])
        self.assertIsNone(m["expectancy_r"])
        self.assertIsNone(m["avg_r_after_costs"])
        self.assertEqual(m["max_drawdown"], 3.0)
        text = " ".join(r["findings"])
        self.assertIn("R is unavailable for 1 of 2 trades", text)
        self.assertIn("Costs are not recorded for 2 of 2 trades", text)
        self.assertNotIn("after costs", text)
        out = journal.render(r, self.us)
        self.assertIn("costs n/a   net P&L n/a", out)

    def test_all_sources_mix_on_gross_when_any_cost_is_missing(self):
        paper.initialize(10000, self.us, "2026-10-19T09:00:00", project_root=self.root)
        paper.open_trade("IBM", 2, 100, 95, 110, "market", self.us, "2026-10-19T09:40:00", project_root=self.root)
        paper.close_trade("IBM", 101, self.us, "2026-10-19T09:50:00", project_root=self.root)
        m = self.report(self.us, "all")["metrics"]
        self.assertEqual(m["trades"], 3)
        self.assertEqual(m["pnl_basis"], "gross")
        self.assertEqual(m["costs_recorded_trades"], 1)
        self.assertEqual(m["gross_pnl"], 45.72)


class EmptyAndIndia(_Temp):
    def test_empty_journal(self):
        profile = market_config.configure({"market": "US"})
        r = self.report(profile)
        self.assertEqual(r["metrics"]["trades"], 0)
        self.assertEqual(r["findings"], ["No closed trades between 2026-10-01 and 2026-10-31 in the selected records."])
        self.assertEqual(len(r["notes"]), 2)
        code, out, _ = run_main(["--today", "2026-10-31", "--config", os.path.join(self.root, "none.json"),
                                 "--paper-state", self.paper_path, "--broker-state", self.broker_path])
        self.assertEqual(code, 0)
        self.assertIn("No closed trades", out)
        self.assertIn("not financial advice", out)

    def test_now_works_like_today(self):
        # every other tool pins the clock with --now; the journal takes it too (the date part)
        base = ["--config", os.path.join(self.root, "none.json"), "--paper-state", self.paper_path,
                "--broker-state", self.broker_path, "--json"]
        _, with_today, _ = run_main(["--today", "2026-10-31"] + base)
        code, with_now, _ = run_main(["--now", "2026-10-31 16:00"] + base)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(with_now)["period"], json.loads(with_today)["period"])
        code, _, err = run_main(["--now", "2026-10-30 16:00", "--today", "2026-10-31"] + base)
        self.assertNotEqual(code, 0)
        self.assertIn("disagree", err)

    def test_india_costs_and_inr_formatting(self):
        india = market_config.configure({"market": "IN"})
        paper.initialize(2000000, india, "2026-10-19T09:15:00", project_root=self.root)
        paper.open_trade("INFY", 1000, 1500, 1470, 1620, "market", india, "2026-10-19T09:30:00",
                         project_root=self.root)
        paper.close_trade("INFY", 1610, india, "2026-10-19T14:00:00", project_root=self.root)
        r = self.report(india, "paper")
        m = r["metrics"]
        trade = r["trades"][0]
        self.assertEqual(m["gross_pnl"], 110000.0)
        self.assertGreater(m["costs"], 0)
        self.assertEqual(m["net_pnl"], round(110000.0 - m["costs"], 2))
        self.assertEqual(trade["initial_risk"], 30000.0)
        self.assertAlmostEqual(m["avg_r_before_costs"], 110000.0 / 30000.0, places=4)
        self.assertLess(m["avg_r_after_costs"], m["avg_r_before_costs"])
        self.assertAlmostEqual(m["costs_pct_of_risk"], m["costs"] / 30000.0, places=4)
        self.assertIsNone(m["costs_pct_of_gross_losses"])       # no losing trade
        out = journal.render(r, india)
        self.assertIn("Gross P&L INR 1,10,000.00", out)
        self.assertNotIn("$", out)
        self.assertIn("09:00-09:59", out)

    def test_a_ledger_for_another_market_is_skipped(self):
        us = market_config.configure({"market": "US"})
        paper.initialize(10000, us, "2026-10-19T09:00:00", project_root=self.root)
        india = market_config.configure({"market": "IN"})
        trades, notes = journal.paper_trades(self.paper_path, india)
        self.assertEqual(trades, [])
        self.assertIn("skipped", notes[0])


class PartialExits(unittest.TestCase):
    """One buy closed by two sells is one trade, not a win and a loss."""

    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        self.path = os.path.join(self.root, "broker.json")
        fill = lambda side, qty, price, at: {"status": "filled", "symbol": "KO", "side": side, "qty": qty,  # noqa
                                             "price": price, "at": at, "date": at[:10]}
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"orders": [fill("buy", 10, 100.0, "2026-10-20T10:00:00"),
                                  fill("sell", 5, 110.0, "2026-10-20T11:00:00"),
                                  fill("sell", 5, 95.0, "2026-10-20T12:00:00")]}, fh)

    def tearDown(self):
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def test_two_sells_of_one_buy_are_one_trade(self):
        trades, _ = journal.broker_trades(self.path)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual((t["quantity"], t["exit_price"], t["gross_pnl"]), (10, 102.5, 25.0))
        self.assertEqual(t["closed_at"], "2026-10-20T12:00:00")
        self.assertEqual([leg["gross_pnl"] for leg in t["legs"]], [50.0, -25.0])
        m = journal.compute(trades)
        self.assertEqual((m["trades"], m["wins"], m["losses"], m["win_rate"]), (1, 1, 0, 1.0))
        us = market_config.configure({"market": "US"})
        report = journal.build(us, "broker", datetime.date(2026, 10, 20), datetime.date(2026, 10, 20), os.path.join(self.root, "none"),
                               self.path)
        self.assertEqual(report["metrics"]["trades"], 1)
        self.assertIn("leg: 5 -> $110.00", journal.render(report, us))


if __name__ == "__main__":
    unittest.main()
