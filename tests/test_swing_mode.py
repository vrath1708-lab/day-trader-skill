"""Swing mode: a plan held overnight (trader-exit --hold swing) through sizing, risk, paper, alerts,
the Time Machine and the flatten ticket. Delivery costs are checked against hand-computed numbers."""

import datetime
import io
import json
import os
import runpy
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import load

import market_config
import market_costs

exitp = load("trader-exit", "exit")
size = load("trader-budget", "size")
check = load("trader-risk", "check")
paper = load("trader-paper", "paper")
alerts = load("trader-alerts", "alerts")
tm = load("trader-timemachine", "timemachine")
ticket = load("trader-broker", "ticket")
daily = runpy.run_path(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "scripts", "daily.py"))

CONFIG = {"market": "IN", "data_provider": "yahoo", "budget": 50000, "cash_buffer_pct": 10,
          "max_position_pct": 75, "max_open_positions": 3, "max_order_inr": 40000, "min_order_inr": 100,
          "max_loss_per_trade_inr": 500, "max_daily_loss_inr": 1500, "max_trades_per_day": 3,
          "min_reward_risk": 1.5, "require_stop": True, "no_entries_before": "09:30",
          "no_entries_after": "15:00", "flat_by": "15:15", "broker": "ticket_only", "paper": True}

# the 23 Dec 2026 daily swing research row for ETERNAL (real values from that run)
SWING_FILE = {"market": "IN", "timeframe": "daily",
              "candidates": [{"symbol": "ETERNAL", "close": 397.95, "bar_date": "2026-12-22", "atr_pct": 2.43}]}

NOW = "2026-12-23 12:35"


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue(), err.getvalue()


class Workspace(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)
        os.mkdir("trader")
        self.write("trader/config.json", CONFIG)
        self.write("trader/swing-watchlist.json", SWING_FILE)
        market_config.configure(dict(CONFIG))

    def tearDown(self):
        market_config.configure(self.saved)
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def write(self, path, doc):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def plan(self, *extra, now=NOW):
        return run(exitp, ["plan", "--symbol", "ETERNAL", "--entry", "406.45", "--setup", "level",
                           "--time", "12:30 PM", "--now", now, "--write"] + list(extra))

    def swing_plan(self, *extra, now=NOW):
        code, out, err = self.plan("--hold", "swing", "--stop", "atr:2", *extra, now=now)
        self.assertEqual(code, 0, err)
        return out


class ExitPlanner(Workspace):
    def test_swing_plan_has_an_exit_date_and_gap_risk_not_a_flat_by(self):
        out = self.swing_plan()
        plan = self.read("trader/plan.json")
        self.assertEqual(plan["horizon"], "swing")
        self.assertEqual(plan["setup"], "swing-level")
        self.assertIsNone(plan["flat_by"])
        self.assertEqual(plan["max_hold_sessions"], 10)
        # 23, 24, 28, 29, 30, 31 Dec, 1, 4, 5, 6 Jan: Christmas and the weekends are skipped
        self.assertEqual(plan["exit_by"], "2027-01-06")
        self.assertEqual(plan["closures"], [{"from": "2026-12-25", "to": "2026-12-27", "days": 3,
                                             "why": "Christmas"}])
        self.assertEqual(plan["setup_params"], {"horizon": "swing", "max_hold_sessions": 10})
        self.assertIn("Hold          swing, up to 10 sessions: exit at the close on Wed 2027-01-06", out)
        self.assertIn("9 overnight holds, including the closure 25-27 Dec 2026 (Christmas, 3 days)", out)
        self.assertNotIn("Flat by", out)
        self.assertNotIn("/trader-timemachine replays it", out)

    def test_swing_atr_stop_uses_the_daily_research(self):
        self.swing_plan()
        plan = self.read("trader/plan.json")
        atr = 2.43 / 100 * 397.95                     # 9.670185
        self.assertEqual(plan["stop"], 387.10)        # 406.45 - 2 x 9.670185 = 387.1096, rounded down
        self.assertAlmostEqual(plan["atr"], round(atr, 4))
        self.assertEqual(plan["stop_label"], "2 x daily ATR(14) under the entry")
        self.assertIn("2026-12-22 close", plan["stop_detail"])

    def test_swing_atr_refuses_stale_same_day_missing_or_weekly_research(self):
        cases = (({"bar_date": "2026-12-10"}, "more than 7 days before"),
                 ({"bar_date": "2026-12-23"}, "entry day's own bar"))
        for change, word in cases:
            doc = json.loads(json.dumps(SWING_FILE))
            doc["candidates"][0].update(change)
            self.write("trader/swing-watchlist.json", doc)
            code, _, err = self.plan("--hold", "swing", "--stop", "atr:2")
            self.assertEqual(code, 1, change)
            self.assertIn(word, err)
        self.write("trader/swing-watchlist.json", dict(SWING_FILE, timeframe="weekly"))
        code, _, err = self.plan("--hold", "swing", "--stop", "atr:2")
        self.assertIn("needs daily bars", err)
        self.write("trader/swing-watchlist.json", dict(SWING_FILE, candidates=[]))
        code, _, err = self.plan("--hold", "swing", "--stop", "atr:2")
        self.assertIn("has no ETERNAL row", err)
        os.remove("trader/swing-watchlist.json")
        code, _, err = self.plan("--hold", "swing", "--stop", "atr:2")
        self.assertEqual(code, 1)
        self.assertIn("no swing research", err)
        self.assertFalse(os.path.exists("trader/plan.json"))

    def test_bad_swing_flags_are_refused(self):
        for extra, word in ((["--max-hold", "5"], "add --hold swing"),
                            (["--hold", "swing", "--max-hold", "1"], "2 to 60 sessions"),
                            (["--hold", "swing", "--flat-by", "15:00"], "no flat-by time")):
            code, _, err = self.plan("--stop", "price:387.10", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn(word, err)

    def test_a_hold_into_an_unverified_calendar_year_is_refused(self):
        code, _, err = self.plan("--hold", "swing", "--stop", "price:387.10", "--max-hold", "20",
                                 "--date", "2027-12-20", now="2026-12-23 12:35")
        self.assertEqual(code, 1)
        self.assertIn("runs into 2028", err)

    def test_swing_window_counts_sessions_on_the_calendar(self):
        exit_by, closures = exitp.swing_window(datetime.date(2026, 12, 24), 2)
        self.assertEqual(exit_by, datetime.date(2026, 12, 28))
        self.assertEqual(closures[0]["days"], 3)
        exit_by, closures = exitp.swing_window(datetime.date(2026, 12, 28), 5)   # Mon to Fri, no closure
        self.assertEqual((exit_by, closures), (datetime.date(2027, 1, 1), []))

    def test_an_intraday_plan_is_unchanged(self):
        code, out, err = self.plan("--stop", "price:387.10")
        self.assertEqual(code, 0, err)
        plan = self.read("trader/plan.json")
        self.assertNotIn("horizon", plan)
        self.assertEqual(plan["flat_by"], "15:15")
        self.assertIn("Flat by       15:15 IST, win or lose: no overnight hold", out)

    def test_show_reads_a_swing_plan(self):
        self.swing_plan()
        code, out, err = run(exitp, ["show", "--now", NOW])
        self.assertEqual(code, 0, err)
        self.assertIn("Hold          swing", out)


class DeliveryCosts(unittest.TestCase):
    def test_hand_computed_delivery_round_trip(self):
        model = market_costs.delivery_model(market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual(model["name"], "india_equity_delivery")
        # 10 shares at INR 1,000 = INR 10,000 a side
        # brokerage min(0.03% = 3.00, 20) = 3.00; exchange 10,000 x 306.99 / 1e7 = 0.31; SEBI 0.01
        # GST 18% of (3.00 + 0.30699 + 0.01) = 0.60; slippage 7 bps = 7.00
        # buy: STT 0.1% = 10.00, stamp 0.015% = 1.50 -> 22.42
        # sell: STT 0.1% = 10.00, DP 15.34 -> 36.26
        buy = market_costs.order_cost(1000, 10, "buy", model)
        sell = market_costs.order_cost(1000, 10, "sell", model)
        self.assertEqual((buy["stt"], buy["stamp_duty"], buy["dp_charge"], buy["total"]), (10.0, 1.5, 0, 22.42))
        self.assertEqual((sell["stt"], sell["stamp_duty"], sell["dp_charge"], sell["total"]), (10.0, 0, 15.34, 36.26))
        self.assertEqual(market_costs.round_trip(1000, 1000, 10, model)["total"], 58.68)

    def test_intraday_is_unchanged_and_has_no_dp_charge(self):
        intraday = market_costs.DEFAULT_INDIA_COST_MODEL
        sell = market_costs.order_cost(1000, 10, "sell", intraday)
        self.assertNotIn("dp_charge", sell)
        self.assertEqual(sell["stt"], 2.5)
        self.assertEqual(market_costs.order_cost(1000, 10, "buy", intraday)["stt"], 0)

    def test_overrides_and_bad_overrides(self):
        model = dict(market_costs.DEFAULT_INDIA_COST_MODEL, delivery_rates={"dp_charge_per_sell": 0})
        self.assertEqual(market_costs.order_cost(1000, 10, "sell", market_costs.delivery_model(model))["dp_charge"], 0)
        with self.assertRaisesRegex(market_costs.CostModelError, "unknown keys: dp"):
            market_costs.delivery_model(dict(model, delivery_rates={"dp": 1}))
        with self.assertRaisesRegex(market_costs.CostModelError, "must be an object"):
            market_costs.delivery_model(dict(model, delivery_rates=5))

    def test_other_models_pass_through(self):
        self.assertEqual(market_costs.delivery_model({"name": "none"}), {"name": "none"})
        self.assertIsNone(market_costs.delivery_model(None))


class SizingAndRisk(Workspace):
    def test_swing_sizing_uses_delivery_costs_and_prints_the_hold(self):
        self.swing_plan()
        code, out, err = run(size, ["--now", NOW, "--write"])
        self.assertEqual(code, 0, err)
        # intraday costs gave 24 shares; delivery (INR 54.90 round trip at 23 shares) leaves 23
        self.assertIn("Size: 23 shares of ETERNAL", out)
        self.assertIn("estimated costs: INR 54.90; net loss: INR 499.95", out)
        self.assertIn("Swing hold: up to 10 sessions, exit at the close on 2027-01-06", out)
        self.assertIn("through the closure 2026-12-25 to 2026-12-27 (Christmas)", out)
        self.assertNotIn("Flat by", out)
        order = self.read("trader/orders.json")["orders"][0]
        self.assertEqual((order["plan"]["horizon"], order["plan"]["exit_by"]), ("swing", "2027-01-06"))
        self.assertIsNone(order["plan"]["flat_by"])

    def test_a_swing_entry_after_flat_by_is_sized_a_day_trade_is_not(self):
        self.swing_plan()
        code, _, err = run(size, ["--now", "2026-12-23 15:20"])
        self.assertEqual(code, 0, err)
        self.plan("--stop", "price:387.10")
        code, _, err = run(size, ["--now", "2026-12-23 15:20"])
        self.assertEqual(code, 1)
        self.assertIn("flat-by 15:15", err)

    def test_risk_check_costs_a_swing_order_as_delivery(self):
        self.swing_plan()
        run(size, ["--now", NOW, "--write"])
        code, out, err = run(check, ["--now", NOW, "--no-write"])
        self.assertEqual(code, 0, out + err)
        self.assertIn("about INR 499.95 with estimated costs", out)


class Paper(Workspace):
    def setUp(self):
        super().setUp()
        paper.initialize(50000, market_config.current(), "2026-12-23T09:00:00", project_root=self.d)

    def open(self, *extra):
        return run(paper, ["open", "--symbol", "ETERNAL", "--qty", "23", "--entry", "406.45", "--stop", "387.10",
                           "--target", "445.15", "--now", "2026-12-23T12:36:00"] + list(extra))

    def test_a_swing_position_is_costed_as_delivery_and_gaps_fill_at_the_open(self):
        self.swing_plan()
        code, out, err = self.open("--from-plan", "trader/plan.json")
        self.assertEqual(code, 0, err)
        pos = self.read("trader/paper/state.json")["positions"][0]
        self.assertEqual((pos["horizon"], pos["setup"]), ("swing", "swing-level"))
        delivery = market_costs.delivery_model(market_config.current()["cost_model"])
        self.assertEqual(pos["entry_cost"], market_costs.order_cost(406.45, 23, "buy", delivery)["total"])
        # Monday after Christmas opens under the stop: filled at the open, a bigger loss than planned
        code, out, err = run(paper, ["bar", "--symbol", "ETERNAL", "--open", "380", "--high", "384", "--low", "376",
                                     "--close", "381", "--now", "2026-12-28T15:30:00"])
        self.assertEqual(code, 0, err)
        trade = self.read("trader/paper/state.json")["closed_trades"][-1]
        self.assertEqual((trade["exit_price"], trade["exit_reason"]), (380.0, "stop_gap"))
        exit_cost = market_costs.order_cost(380.0, 23, "sell", delivery)
        self.assertEqual(exit_cost["dp_charge"], 15.34)
        self.assertEqual(trade["total_costs"], round(pos["entry_cost"] + exit_cost["total"], 2))
        self.assertLess(trade["net_pnl"], -499.95)

    def test_hold_flag_and_a_disagreeing_flag(self):
        code, _, err = self.open("--setup", "swing-daily", "--hold", "swing")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("trader/paper/state.json")["positions"][0]["horizon"], "swing")
        self.swing_plan()
        code, out, _ = run(paper, ["open", "--symbol", "ETERNAL", "--qty", "1", "--entry", "406.45", "--stop",
                                   "387.10", "--target", "445.15", "--from-plan", "trader/plan.json", "--hold",
                                   "intraday", "--now", "2026-12-23T12:37:00"])
        self.assertEqual(code, 2)       # paper.py's error exit; it prints ERROR on stdout
        self.assertIn("disagrees with the swing plan", out)

    def test_an_old_position_without_a_horizon_keeps_intraday_costs(self):
        code, _, err = self.open("--setup", "level")
        self.assertEqual(code, 0, err)
        pos = self.read("trader/paper/state.json")["positions"][0]
        self.assertNotIn("horizon", pos)
        self.assertEqual(pos["entry_cost"],
                         market_costs.order_cost(406.45, 23, "buy", market_config.current()["cost_model"])["total"])


class Alerts(Workspace):
    def test_swing_alerts_watch_through_the_exit_date_without_a_flat_by(self):
        self.swing_plan()
        rules = alerts.rules_from_plan(self.read("trader/plan.json"), "15:15", datetime.date(2026, 12, 23))
        ids = [r["id"] for r in rules]
        self.assertEqual(ids, ["eternal-plan-stop", "eternal-plan-target", "eternal-swing-exit"])
        stop = rules[0]
        self.assertEqual((stop["from"], stop["until"]), ("2026-12-23", "2027-01-06"))
        self.assertNotIn("date", stop)
        self.assertEqual((rules[2]["date"], rules[2]["at"]), ("2027-01-06", "15:15"))
        self.assertFalse(any(r.get("label") == "flat by close" for r in rules))
        self.assertTrue(alerts.active(stop, "2026-12-30"))
        self.assertFalse(alerts.active(stop, "2027-01-07"))
        self.assertFalse(alerts.active(stop, "2026-12-22"))
        # a day later the plan is still live; after its exit date it is refused
        self.assertEqual(len(alerts.rules_from_plan(self.read("trader/plan.json"), "15:15",
                                                    datetime.date(2026, 12, 28))), 3)
        with self.assertRaisesRegex(alerts.AlertError, "hold is over"):
            alerts.rules_from_plan(self.read("trader/plan.json"), "15:15", datetime.date(2027, 1, 7))

    def test_intraday_alerts_are_unchanged(self):
        self.plan("--stop", "price:387.10")
        rules = alerts.rules_from_plan(self.read("trader/plan.json"), "15:15", datetime.date(2026, 12, 23))
        self.assertEqual(rules[-1]["label"], "flat by close")
        self.assertTrue(all(r["date"] == "2026-12-23" for r in rules))


class TimeMachineAndTicket(Workspace):
    def test_the_time_machine_refuses_a_swing_plan(self):
        self.swing_plan()
        with self.assertRaisesRegex(tm.TMError, "swing plan.*Nothing was replayed"):
            tm.normalize_plan(self.read("trader/plan.json"))

    def test_india_tickets_for_a_swing_are_delivery_cnc_not_intraday_mis(self):
        self.swing_plan()
        run(size, ["--now", NOW, "--write"])
        order = self.read("trader/orders.json")["orders"][0]
        self.assertEqual(ticket.india_order_ticket(order)["product_type"], "CNC")
        intraday = dict(order, plan=dict(order["plan"], horizon=None))
        self.assertEqual(ticket.india_order_ticket(intraday)["product_type"], "MIS")
        run(ticket, ["flatten", "--symbol", "ETERNAL", "--qty", "23", "--now", "2027-01-06 15:10"])
        sell = self.read("trader/orders.json")["orders"][0]
        self.assertEqual(ticket.india_order_ticket(sell)["product_type"], "CNC")

    def test_flatten_ticket_names_the_swing_exit(self):
        self.swing_plan()
        code, out, err = run(ticket, ["flatten", "--symbol", "ETERNAL", "--qty", "23",
                                      "--now", "2027-01-06 15:10"])
        self.assertEqual(code, 0, err)
        self.assertIn("swing exit; planned exit by the close on 2027-01-06", out)
        self.assertIn("swing exit", self.read("trader/orders.json")["orders"][0]["why"])


# ---------------------------------------------------------------- auto stop, trailing stop, evening update

def chart_json(bars):
    """A Yahoo-shaped chart from [(local IST datetime, open, high, low, close)]."""
    stamps = [int((t - datetime.timedelta(hours=5, minutes=30)).replace(tzinfo=datetime.timezone.utc).timestamp())
              for t, *_ in bars]
    cols = list(zip(*[b[1:] for b in bars])) if bars else [(), (), (), ()]
    return json.dumps({"chart": {"result": [{"meta": {"symbol": "ETERNAL.NS"}, "timestamp": stamps,
                                             "indicators": {"quote": [{"open": list(cols[0]), "high": list(cols[1]),
                                                                       "low": list(cols[2]), "close": list(cols[3]),
                                                                       "volume": [1000] * len(bars)}]}}],
                                 "error": None}})


def day_bar(iso, o, h, low, c):
    return (datetime.datetime.combine(datetime.date.fromisoformat(iso), datetime.time(9, 15)), o, h, low, c)


def entry_day_rest(last="15:25"):
    """5-minute bars on 23 Dec from 12:40 (after the 12:36 entry) to `last`, near 407."""
    out, t = [], datetime.datetime(2026, 12, 23, 12, 40)
    end = datetime.datetime.combine(t.date(), datetime.time(*map(int, last.split(":"))))
    while t <= end:
        out.append((t, 406.5, 408.0, 405.0, 407.0))
        t += datetime.timedelta(minutes=5)
    return out


DAYS = [day_bar("2026-12-23", 400, 409, 396, 407), day_bar("2026-12-24", 407, 420, 405, 418),
        day_bar("2026-12-28", 418, 430, 416, 428), day_bar("2026-12-29", 428, 429, 395, 402)]


class AutoStopAndTrail(Workspace):
    def test_auto_stop_takes_the_cost_floor_when_it_is_wider_than_two_atr(self):
        code, out, err = self.plan("--hold", "swing", "--stop", "auto", "--exit", "trail:3", "--target", "3R")
        self.assertEqual(code, 0, err)
        plan = self.read("trader/plan.json")
        # 2 x ATR is 4.76 %; the delivery cost floor for a INR 500 risk at 406.45 is 6.45 %
        self.assertEqual(plan["stop"], 380.23)
        self.assertEqual(plan["stop_rule"], "auto")
        self.assertIn("auto, the cost floor: 2 x daily ATR is 4.76%; cost floor 6.45%", plan["stop_detail"])
        self.assertEqual(plan["exit_rule"], {"type": "trail", "atr_multiple": 3.0, "atr": 9.6702})
        self.assertEqual(plan["setup_params"]["exit_rule"], "trail:3")
        self.assertIn("Trailing stop 3 x daily ATR", out)
        # sized exactly as the floor assumed: costs just under 10 % of the risk, no COST-DOMINATED label
        code, sized, err = run(size, ["--now", NOW])
        self.assertEqual(code, 0, err)
        self.assertIn("Size: 17 shares", sized)
        self.assertNotIn("COST-DOMINATED", sized)

    def test_auto_stop_takes_two_atr_when_that_is_wider(self):
        doc = json.loads(json.dumps(SWING_FILE))
        doc["candidates"][0]["atr_pct"] = 4.0               # 2 x ATR = 7.83 % of the entry, over the floor
        self.write("trader/swing-watchlist.json", doc)
        code, _, err = self.plan("--hold", "swing", "--stop", "auto")
        self.assertEqual(code, 0, err)
        self.assertIn("auto, 2 x daily ATR", self.read("trader/plan.json")["stop_detail"])

    def test_risk_floor_matches_how_the_budget_sizes(self):
        model = market_costs.delivery_model(market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual(market_costs.risk_floor_pct(406.45, 500, model), 6.45)
        self.assertEqual(market_costs.risk_floor_pct(406.45, 500, market_costs.DEFAULT_INDIA_COST_MODEL), 2.45)
        self.assertIsNone(market_costs.risk_floor_pct(50000, 500, model))   # INR 500 buys no share at a 1 % stop

    def test_bad_auto_and_trail_flags(self):
        for extra, word in ((["--stop", "auto"], "add --hold swing"),
                            (["--stop", "price:387.10", "--exit", "trail:3"], "add --hold swing"),
                            (["--hold", "swing", "--stop", "auto", "--exit", "trail:20"], "0.5 to 10"),
                            (["--hold", "swing", "--stop", "auto", "--exit", "sideways"], "target or trail:K")):
            code, _, err = self.plan(*extra)
            self.assertEqual(code, 1, extra)
            self.assertIn(word, err)
        cfg = dict(CONFIG)
        del cfg["max_loss_per_trade_inr"]
        self.write("trader/config.json", cfg)
        code, _, err = self.plan("--hold", "swing", "--stop", "auto")
        self.assertIn("needs max_loss_per_trade_inr", err)


class RaiseStop(Workspace):
    def setUp(self):
        super().setUp()
        paper.initialize(50000, market_config.current(), "2026-12-23T09:00:00", project_root=self.d)
        paper.open_trade("ETERNAL", 17, 406.45, 380.23, 485.11, "market", market_config.current(),
                         "2026-12-23T12:36:00", project_root=self.d)

    def test_a_stop_only_rises_and_stays_under_the_price(self):
        cfg = market_config.current()
        with self.assertRaisesRegex(paper.PaperError, "only ever raised"):
            paper.raise_stop("ETERNAL", 379, cfg, "2026-12-23T15:30:00", project_root=self.d)
        with self.assertRaisesRegex(paper.PaperError, "at or above the last price"):
            paper.raise_stop("ETERNAL", 406.45, cfg, "2026-12-23T15:30:00", project_root=self.d)
        paper.update_bar("ETERNAL", 407, 420, 405, 418, cfg, "2026-12-24T15:30:00", project_root=self.d)
        code, out, _ = run(paper, ["raise-stop", "--symbol", "ETERNAL", "--stop", "410", "--now",
                                   "2026-12-24T15:31:00"])
        self.assertEqual(code, 0, out)
        self.assertIn("from INR 380.23 to INR 410.00", out)
        pos = self.read("trader/paper/state.json")["positions"][0]
        self.assertEqual((pos["stop"], pos["initial_stop"]), (410.0, 380.23))   # above the entry: still valid


class EveningSwingUpdate(Workspace):
    def setUp(self):
        super().setUp()
        paper.initialize(50000, market_config.current(), "2026-12-23T09:00:00", project_root=self.d)

    def open_swing(self, *extra):
        code, _, err = self.plan("--hold", "swing", "--stop", "auto", "--exit", "trail:3", "--target", "3R", *extra)
        self.assertEqual(code, 0, err)
        plan = self.read("trader/plan.json")
        code, out, _ = run(paper, ["open", "--symbol", "ETERNAL", "--qty", "17", "--entry", "406.45", "--stop",
                                   str(plan["stop"]), "--target", str(plan["target"]), "--from-plan",
                                   "trader/plan.json", "--now", "2026-12-23T12:36:00"])
        self.assertEqual(code, 0, out)

    def evening(self, now, days=DAYS, rest=None):
        rest = entry_day_rest() if rest is None else rest
        seen = []

        def chart(sym, interval, rng):
            seen.append((sym, interval))
            return chart_json(days if interval == "1d" else rest)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = daily["main"](["evening", "--now", now, "--root", self.d], chart=chart)
        return code, out.getvalue(), seen

    def state(self):
        return self.read("trader/paper/state.json")

    def test_trailing_stop_rises_each_evening_and_cuts_the_loss(self):
        self.open_swing()
        code, out, _ = self.evening("2026-12-29 16:00")
        self.assertEqual(code, 0, out)
        raised = [e for e in self.state()["events"] if e["type"] == "stop_raised"]
        # 24 Dec: highest close 418 - 3 x 9.6702 = 388.99 -> 388.95; 28 Dec: 428 -> 398.95
        self.assertEqual([(e["from"], e["to"]) for e in raised], [(380.23, 388.95), (388.95, 398.95)])
        trade = self.state()["closed_trades"][-1]
        self.assertEqual((trade["exit_reason"], trade["exit_price"]), ("stop", 398.95))
        self.assertIn("trailing stop raised from 380.23 to 388.95", out)
        self.assertIn("closed it at 398.95 (stop)", out)
        self.assertNotIn("STILL OPEN", out)

    def test_the_stop_alert_follows_the_trailing_stop(self):
        self.open_swing()
        rules = alerts.rules_from_plan(self.read("trader/plan.json"), "15:15", datetime.date(2026, 12, 23))
        self.write("trader/alerts.json", {"rules": rules})
        code, out, _ = self.evening("2026-12-28 16:00")
        self.assertIn("the stop alert moved too", out)
        stop = [r for r in self.read("trader/alerts.json")["rules"] if r["id"] == "eternal-plan-stop"][0]
        self.assertEqual(stop["price"], 398.95)
        self.assertEqual(self.state()["positions"][0]["stop"], 398.95)

    def test_the_exit_date_closes_at_the_close(self):
        self.open_swing("--max-hold", "2")                        # 23 and 24 Dec: exit by the 24th
        code, out, _ = self.evening("2026-12-24 16:00")
        self.assertEqual(code, 0, out)
        trade = self.state()["closed_trades"][-1]
        self.assertEqual((trade["exit_reason"], trade["exit_price"]), ("time_exit", 418.0))
        self.assertIn("the hold's exit date 2026-12-24: closed at the close 418.0", out)

    def test_a_missing_session_stops_the_update_and_a_rerun_carries_on(self):
        self.open_swing()
        gap = [DAYS[0], DAYS[2]]                                  # no 24 Dec bar yet
        code, out, _ = self.evening("2026-12-28 16:00", days=gap)
        self.assertIn("no complete 2026-12-24 bar yet; stopped before it, nothing filled", out)
        pos = self.state()["positions"][0]
        self.assertEqual(pos["last_bar_at"], "2026-12-23T15:30:00")
        code, out, _ = self.evening("2026-12-28 16:00")
        pos = self.state()["positions"][0]
        self.assertEqual((pos["last_bar_at"], pos["stop"]), ("2026-12-28T15:30:00", 398.95))

    def test_a_partial_entry_day_is_not_fed(self):
        self.open_swing()
        code, out, _ = self.evening("2026-12-23 16:00", rest=entry_day_rest("13:35"))
        self.assertIn("do not reach the 15:30 close yet (last 13:35); not fed", out)
        self.assertIsNone(self.state()["positions"][0]["last_bar_at"])

    def test_during_the_session_there_is_nothing_to_feed_and_day_trades_still_fail(self):
        self.open_swing()
        paper.open_trade("TCS", 1, 3200, 3150, 3300, "market", market_config.current(), "2026-12-23T10:00:00",
                         project_root=self.d)
        code, out, seen = self.evening("2026-12-23 16:00")
        self.assertEqual(code, 1)                                 # the day trade left open is still a FAIL
        self.assertIn("STILL OPEN after the close: TCS", out)
        self.assertNotIn("STILL OPEN after the close: ETERNAL", out)


if __name__ == "__main__":
    unittest.main()
