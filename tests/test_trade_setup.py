import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load

journal = load("trader-journal", "journal")   # loading a tool puts the repo root on sys.path
paper = load("trader-paper", "paper")
import market_config  # noqa: E402
import trade_setup  # noqa: E402

PLAN = {"symbol": "ETERNAL", "setup": "orb", "interval": "5m", "stop_rule": "or_mid", "target_r": 2.0,
        "opening_range": {"high": 412.45, "low": 408.25, "minutes": 15}, "entry": 413.3}


class Tag(unittest.TestCase):
    def test_from_plan(self):
        tag = trade_setup.from_plan(PLAN)
        self.assertEqual(tag, {"setup": "orb", "setup_version": 1,
                               "setup_params": {"interval": "5m", "or_minutes": 15, "stop_rule": "or_mid",
                                                "target_r": 2.0}})
        self.assertEqual(trade_setup.label(tag["setup"], tag["setup_params"], tag["setup_version"]),
                         "orb 5m OR15 stop=or_mid 2R v1")

    def test_the_provider_rides_along_with_the_tag(self):
        tag = trade_setup.from_plan(dict(PLAN, data_provider="groww"))
        self.assertEqual(tag["data_provider"], "groww")
        budget = load("trader-budget", "size")
        india = market_config.configure({"market": "IN"})
        try:
            cfg = {"market": "IN", "budget": 50000, "cash_buffer_pct": 0, "max_position_pct": 100,
                   "max_order_inr": 50000, "min_order_inr": 1, "max_loss_per_trade_inr": 500,
                   "min_reward_risk": 0}
            plan = dict(PLAN, data_provider="angelone", stop=410.35, target=419.2, date="2026-12-16",
                        entry_time="09:35")
            s = budget.size_trade(plan, cfg, today="2026-12-16")
            order = budget.bracket_order(s)
            self.assertEqual(order["plan"]["data_provider"], "angelone")
            self.assertNotIn("data_provider", {k for k in order if k != "plan"})   # never sent with an order
        finally:
            market_config.configure({"market": "US"})

    def test_no_setup_no_tag(self):
        self.assertEqual(trade_setup.from_plan({"entry": 10}), {})
        self.assertEqual(trade_setup.from_plan(None), {})
        self.assertEqual(trade_setup.from_plan({"setup": "  "}), {})

    def test_old_and_malformed_records_read_as_not_recorded(self):
        self.assertEqual(trade_setup.read({}), (None, {}, None))
        self.assertEqual(trade_setup.read({"setup": None}), (None, {}, None))
        self.assertEqual(trade_setup.read("junk"), (None, {}, None))
        # an old record with a bare name keeps the name, no version is invented
        self.assertEqual(trade_setup.read({"setup": "orb"}), ("orb", {}, None))
        self.assertEqual(trade_setup.label("orb"), "orb")
        # junk params are dropped, not guessed
        name, params, version = trade_setup.read({"setup": "level", "setup_params": {"target_r": True, "x": 1,
                                                                                      "interval": "1m"},
                                                  "setup_version": "1"})
        self.assertEqual((name, params, version), ("level", {"interval": "1m"}, None))

    def test_label_tolerates_odd_values(self):
        self.assertEqual(trade_setup.label("orb", {"or_minutes": "fifteen"}), "orb ORfifteen")
        self.assertIsNone(trade_setup.label(None))


class Migration(unittest.TestCase):
    """Old ledgers (no tags) and new ones (tags) load side by side; the journal compares setups."""

    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        self.us = market_config.configure({"market": "US"})
        self.path = os.path.join(self.root, "trader", "paper", "state.json")
        paper.initialize(100000, self.us, "2026-10-12T09:00:00", project_root=self.root)

    def tearDown(self):
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def trade(self, symbol, opened, bar, at, setup=None):
        paper.open_trade(symbol, 10, 100, 95, 110, "market", self.us, opened, project_root=self.root, setup=setup)
        paper.update_bar(symbol, *bar, self.us, at, project_root=self.root)

    def report(self):
        s, e = journal.resolve_period(date_from="2026-10-01", date_to="2026-10-31")
        return journal.build(self.us, "paper", s, e, self.path, os.path.join(self.root, "none.json"))

    def test_an_old_ledger_without_tags_loads_unchanged(self):
        self.trade("TSLA", "2026-10-12T10:00:00", (100, 101, 94, 95), "2026-10-12T10:05:00")
        with open(self.path, encoding="utf-8") as fh:
            before = fh.read()
        closed = json.loads(before)["closed_trades"][0]
        self.assertNotIn("setup", closed)
        r = self.report()
        self.assertEqual(r["metrics"]["by_setup"][0]["name"], journal.NOT_RECORDED)
        self.assertEqual(r["metrics"]["setup_comparison"][0]["setup"], journal.NOT_RECORDED)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before, "the journal never rewrites the ledger")

    def test_tags_flow_from_open_to_the_journal(self):
        tag = trade_setup.from_plan(PLAN)
        self.trade("TSLA", "2026-10-12T10:00:00", (100, 111, 99, 110), "2026-10-12T10:05:00", setup=tag)   # +2R
        self.trade("AAPL", "2026-10-13T10:00:00", (100, 101, 94, 95), "2026-10-13T10:05:00", setup=tag)    # -1R
        self.trade("KO", "2026-10-14T10:00:00", (100, 101, 94, 95), "2026-10-14T10:05:00")                 # old style
        with open(self.path, encoding="utf-8") as fh:
            closed = json.load(fh)["closed_trades"]
        self.assertEqual(closed[0]["setup_params"]["stop_rule"], "or_mid")
        rows = {row["setup"]: row for row in self.report()["metrics"]["setup_comparison"]}
        orb = rows["orb 5m OR15 stop=or_mid 2R v1"]
        self.assertEqual((orb["trades"], orb["win_rate"]), (2, 0.5))
        self.assertAlmostEqual(orb["avg_win_r"], 2.0)
        self.assertAlmostEqual(orb["avg_loss_r"], -1.0)
        self.assertAlmostEqual(orb["expectancy_r"], 0.5)
        self.assertEqual(orb["r_basis"], "net of costs")
        self.assertEqual(orb["confidence"], "under 30 trades = noise")
        self.assertEqual(rows[journal.NOT_RECORDED]["trades"], 1)

    def test_text_report_shows_the_comparison_with_the_noise_note(self):
        self.trade("TSLA", "2026-10-12T10:00:00", (100, 111, 99, 110), "2026-10-12T10:05:00",
                   setup=trade_setup.from_plan(PLAN))
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            journal.main(["--source", "paper", "--from", "2026-10-01", "--to", "2026-10-31",
                          "--paper-state", self.path, "--broker-state", os.path.join(self.root, "none.json"),
                          "--config", os.path.join(self.root, "nocfg.json")])
        text = out.getvalue()
        self.assertIn("Setups compared (under 30 trades = noise):", text)
        self.assertIn("orb 5m OR15 stop=or_mid 2R v1", text)


class PaperCli(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.root = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.plan = os.path.join(self.root, "plan.json")
        with open(self.plan, "w", encoding="utf-8") as fh:
            json.dump(PLAN, fh)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(paper.main(["init", "--capital", "50000", "--now", "2026-12-16T09:00"]), 0)

    def tearDown(self):
        os.chdir(self.cwd)
        market_config.configure(self.saved)
        shutil.rmtree(self.root)

    def run_open(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = paper.main(["open", "--symbol", "ETERNAL", "--qty", "9", "--entry", "413.3", "--stop", "410.35",
                               "--target", "419.2", "--now", "2026-12-16T09:35"] + list(extra))
        return code, out.getvalue() + err.getvalue()

    def state(self):
        with open(os.path.join(self.root, "trader", "paper", "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_from_plan_records_the_tag(self):
        code, _ = self.run_open("--from-plan", self.plan)
        self.assertEqual(code, 0)
        pos = self.state()["positions"][0]
        self.assertEqual((pos["setup"], pos["setup_version"]), ("orb", 1))
        self.assertEqual(pos["setup_params"]["or_minutes"], 15)

    def test_a_plan_for_another_symbol_is_refused(self):
        code, text = self.run_open("--from-plan", self.plan, "--symbol", "INFY")
        self.assertNotEqual(code, 0)

    def test_setup_flag_must_agree_with_the_plan(self):
        code, text = self.run_open("--from-plan", self.plan, "--setup", "level")
        self.assertNotEqual(code, 0)
        self.assertIn("disagrees", text)
        self.assertEqual(self.state()["positions"], [])

    def test_no_flags_keeps_the_old_shape(self):
        self.assertEqual(self.run_open()[0], 0)
        self.assertNotIn("setup", self.state()["positions"][0])


if __name__ == "__main__":
    unittest.main()
