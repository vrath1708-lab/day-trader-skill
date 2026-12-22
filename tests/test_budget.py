import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

size = load("trader-budget", "size")

CFG = os.path.join(ROOT, "trader-budget", "config.example.json")
PLAN = os.path.join(FIX, "trader-budget", "plan-tsla.json")
TARGETS = os.path.join(ROOT, "trader-budget", "targets.example.json")
TOP5 = os.path.join(FIX, "trader-budget", "berkshire-q2-2026-top5.json")
NOW = "2026-10-19 10:15"
TODAY = "2026-10-19"
REEL_V1 = {"AAPL": 1250, "AXP": 1119, "GOOGL": 823, "KO": 708, "BAC": 600}
PRICES = {"AAPL": 341.27, "AXP": 309.84, "GOOGL": 353.78, "KO": 90.11, "BAC": 53.96}
# the contract's v2 config, key for key
CONTRACT_CFG = {
    "market": "US", "data_provider": "yahoo",
    "budget": 5000, "cash_buffer_pct": 10, "max_position_pct": 75, "max_open_positions": 3,
    "risk_profile": None, "risk_profiles": {},
    "max_order_usd": 4000, "min_order_usd": 5,
    "max_loss_per_trade_usd": 50, "max_daily_loss_usd": 150, "max_weekly_loss_inr": 0,
    "max_weekly_loss_usd": 0,
    "max_drawdown_pct": 0, "max_portfolio_exposure_pct": 100, "max_sector_exposure_pct": 0,
    "max_correlation": 0, "correlation_history_file": "", "correlation_lookback_sessions": 60,
    "atr_stop_multiple": 0, "gap_risk_atr_multiple": 0,
    "max_trades_per_day": 3, "max_orders_per_day": 10,
    "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:45", "no_entries_after": "15:30", "flat_by": "15:55",
    "fractional": False, "broker": "alpaca", "paper": True, "blocked": [],
    "allow_options": False, "allow_margin": False, "allow_short": False, "pdt_guard": False,
    "sec_user_agent": "Your Name you@example.com",
    "swing": {
        "history_period": "2y", "intraday_period": "60d", "weekly_period": "5y",
        "four_hour_period": "6mo", "min_history_bars": 200,
        "relative_strength_bars": 63, "max_symbols": 200, "min_average_volume": 0,
        "fundamentals_file": "",
        "indicator_periods": {
            "ema_fast": 20, "ema_mid": 50, "ema_slow": 200, "rsi": 14,
            "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
            "volume": 20, "atr": 14, "weekly_fast": 20, "weekly_slow": 50,
        },
        "momentum_rsi_target": 60, "momentum_rsi_penalty_per_point": 2.5,
        "relative_strength_score_per_pct": 5, "relative_volume_score_cap": 2,
        "score_weights": {
            "trend": 0.35, "momentum": 0.2, "relative_strength": 0.25,
            "volume": 0.1, "fundamentals": 0.1,
        },
        "fundamental_max_age_days": 180,
        "fundamental_thresholds": {
            "roe_pct_min": 15, "revenue_growth_yoy_pct_min": 0,
            "debt_equity_max": 1, "pe_ratio_max": 40,
        },
    },
    "timemachine_validation": {
        "lookback_sessions": 20, "neutral_band_pct": 2.0,
        "holdout_fraction": 0.3, "forward_folds": 3, "confidence_level": 0.95,
    },
    "sector_rotation": {
        "indices": {
            "NIFTY Bank": "^NSEBANK", "NIFTY IT": "^CNXIT", "NIFTY Auto": "^CNXAUTO",
            "NIFTY Pharma": "^CNXPHARMA", "NIFTY FMCG": "^CNXFMCG",
            "NIFTY Metal": "^CNXMETAL", "NIFTY Energy": "^CNXENERGY",
            "NIFTY Realty": "^CNXREALTY", "NIFTY PSU Bank": "^CNXPSUBANK",
            "NIFTY Consumption": "^CNXCONSUM",
        },
        "periods": {"1w": 5, "1m": 21, "3m": 63},
        "ema_fast": 20, "ema_slow": 50,
    },
    "trade_scoring": {
        "daily_weights": {
            "trend_alignment": 0.3, "market_structure": 0.4, "momentum": 0.3,
            "industry_breadth": 0.15, "event_risk": 0.15,
        },
        "orb_weights": {
            "market_structure": 0.5, "momentum": 0.3, "data_quality": 0.2,
            "industry_breadth": 0.15, "event_risk": 0.15,
        },
        "orb_breakout_scale_pct": 0.5,
        "context": {
            "sector_max_age_days": 5, "min_industry_observed": 3,
            "news_max_age_hours": 24, "event_window_hours": 48,
            "event_risk_scores": {
                "halt": 0, "risk": 0, "legal": 30, "earnings": 50, "results": 50,
                "board_meeting": 60, "merger_acquisition": 60, "fundraising": 60,
            },
        },
    },
}
# v1's rules, for the weights mode tests
V1 = {"budget": 5000, "cash_buffer_pct": 10, "max_position_pct": 25, "max_order_usd": 2000, "min_order_usd": 5,
      "fractional": True, "paper": True, "blocked": []}


def cfg(**over):
    with open(CFG) as fh:
        c = json.load(fh)
    c.update(over)
    return c


def v1(**over):
    c = dict(V1)
    c.update(over)
    return c


def plan(**over):
    with open(PLAN) as fh:
        p = json.load(fh)
    p.update(over)
    return p


def rows(path):
    with open(path) as fh:
        return size.parse_weights(json.load(fh))


def dollars(result):
    return {p["ticker"]: p["dollars"] for p in result["positions"]}


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = size.main(argv)
    return code, out.getvalue(), err.getvalue()


def prices_doc(price, quote_time="2026-10-19T14:52:13Z"):
    return {"as_of": quote_time, "source": "yahoo", "prices": {"TSLA": price},
            "detail": {"TSLA": {"prev_close": 354.72, "time": quote_time, "source": "yahoo"}}}


class TheReel(unittest.TestCase):
    """$5,000, 10% buffer, $50 max loss, TSLA risk 5.86 -> 8 shares, $2,913.44, max loss $46.88."""

    def test_config_example_is_the_contract(self):
        with open(CFG) as fh:
            self.assertEqual(json.load(fh), CONTRACT_CFG)

    def test_tsla_is_8_shares_bound_by_the_max_loss(self):
        s = size.size_trade(plan(), cfg(), today=TODAY)
        self.assertEqual(s["qty"], 8)
        self.assertEqual(s["bound_by"], "max loss")
        self.assertEqual(s["risk_per_share"], 5.86)
        self.assertEqual(s["cost"], 2913.44)
        self.assertEqual(s["max_loss"], 46.88)
        self.assertEqual(s["reward_risk"], 1.0)
        self.assertEqual(s["cash_buffer"], 500)
        self.assertEqual([(l["name"], l["shares"]) for l in s["limits"]],
                         [("max loss", 8), ("position cap", 10), ("max order", 10), ("cash", 12)])
        self.assertEqual([l["name"] for l in s["limits"] if l["binds"]], ["max loss"])
        self.assertIsNone(s["refusal"])

    def test_the_bracket_order(self):
        o = size.bracket_order(size.size_trade(plan(), cfg(), today=TODAY))
        why = o.pop("why")
        self.assertEqual(o, {
            "symbol": "TSLA", "side": "buy", "qty": "8", "type": "market", "time_in_force": "day",
            "order_class": "bracket", "take_profit_limit_price": "370.04", "stop_loss_stop_price": "358.32",
            "plan": {"entry": 364.18, "stop": 358.32, "target": 370.04, "risk_per_share": 5.86,
                     "max_loss": 46.88, "setup": "orb", "entry_time": "10:15 AM", "flat_by": "15:55",
                     "setup_params": {"interval": "5m", "or_minutes": 15, "stop_rule": "or_mid", "target_r": 1.0},
                     "setup_version": 1, "date": "2026-10-19"}})
        self.assertIn("bound by your $50 max loss", why)
        self.assertIn("$46.88", why)

    def test_the_fixture_orders_file_is_what_it_writes(self):
        with open(os.path.join(FIX, "trader-risk", "orders-tsla.json")) as fh:
            fixture = json.load(fh)["orders"][0]
        order = size.bracket_order(size.size_trade(plan(), cfg(), today=TODAY))
        # the fixture predates setup tags and is kept as an old-format record: other tests load it unchanged
        order["plan"].pop("setup_params")
        order["plan"].pop("setup_version")
        self.assertEqual(order["plan"].pop("date"), "2026-10-19")   # added later for trader-risk's stale check
        self.assertEqual(order, fixture)

    def test_a_limit_order(self):
        o = size.bracket_order(size.size_trade(plan(), cfg(), limit=364.18, today=TODAY))
        self.assertEqual((o["type"], o["limit_price"], o["qty"]), ("limit", "364.18", "8"))
        s = size.size_trade(plan(), cfg(), limit=364.00, today=TODAY)
        self.assertEqual((s["risk_per_share"], s["qty"], s["max_loss"]), (5.68, 8, 45.44))
        self.assertEqual(size.bracket_order(s)["limit_price"], "364.00")

    def test_cli_writes_one_bracket_order(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "trader", "orders.json")
            code, text, _ = run(["--plan", PLAN, "--config", CFG, "--portfolio", os.path.join(d, "none"),
                                 "--now", NOW, "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("Size: 8 shares of TSLA = $2,913.44 at 364.18", text)
            self.assertIn("8 x 5.86 = $46.88", text)
            self.assertIn("<- binds", text)
            self.assertIn("not financial advice", text)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual(doc["status"], "proposed")
            self.assertIs(doc["paper"], True)
            self.assertEqual(doc["created_at"], "2026-10-19T14:15:00Z")
            self.assertEqual(len(doc["orders"]), 1)
            self.assertEqual(doc["orders"][0]["plan"]["max_loss"], 46.88)

    def test_cli_json_and_limit(self):
        code, text, _ = run(["--plan", PLAN, "--config", CFG, "--portfolio", "/nonexistent", "--now", NOW,
                             "--limit", "--json"])
        self.assertEqual(code, 0)
        out = json.loads(text)
        self.assertEqual(out["sizing"]["qty"], 8)
        self.assertEqual(out["orders"][0]["limit_price"], "364.18")


class PlanRules(unittest.TestCase):
    def test_atr_gap_allowance_reduces_size_and_is_carried_to_the_ticket(self):
        source = plan()
        source["atr"] = 2.0
        sizing = size.size_trade(
            source, cfg(gap_risk_atr_multiple=1, min_reward_risk=0), today=TODAY)
        self.assertEqual((sizing["qty"], sizing["stop_risk_per_share"],
                          sizing["gap_buffer_per_share"], sizing["risk_per_share"]),
                         (6, 5.86, 2.0, 7.86))
        order = size.bracket_order(sizing)
        self.assertEqual(order["plan"]["atr"], 2.0)
        with self.assertRaises(size.SizeError):
            size.size_trade(source, cfg(atr_stop_multiple=4), today=TODAY)
        with self.assertRaises(size.SizeError):
            size.size_trade(plan(), cfg(gap_risk_atr_multiple=1), today=TODAY)

    def test_zero_shares_is_a_plain_refusal(self):
        s = size.size_trade(plan(stop=300.0), cfg(), today=TODAY)
        self.assertEqual(s["qty"], 0)
        self.assertIn("more than your $50 max loss per trade", s["refusal"])
        self.assertIsNone(size.bracket_order(s))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plan.json")
            with open(p, "w") as fh:
                json.dump(plan(stop=300.0), fh)
            out = os.path.join(d, "orders.json")
            code, text, _ = run(["--plan", p, "--config", CFG, "--portfolio", os.path.join(d, "none"),
                                 "--now", NOW, "--write", out])
            self.assertEqual(code, 1)
            self.assertIn("No order:", text)
            self.assertFalse(os.path.exists(out))

    def test_each_limit_can_bind(self):
        self.assertEqual(size.size_trade(plan(), cfg(max_order_usd=1000), today=TODAY)["bound_by"], "max order")
        s = size.size_trade(plan(), cfg(max_position_pct=20), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (2, "position cap"))
        s = size.size_trade(plan(), cfg(), cash=1200, today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"], s["cash_available"]), (1, "cash", 700))
        s = size.size_trade(plan(), cfg(max_loss_per_trade_usd=100), today=TODAY)
        self.assertEqual((s["qty"], s["bound_by"]), (10, "position cap"))

    def test_a_fresh_higher_price_means_a_bigger_risk(self):
        s = size.size_trade(plan(), cfg(min_reward_risk=0), price=366.475, today=TODAY)
        self.assertEqual((s["entry"], s["entry_from"], s["risk_per_share"]), (366.48, "price", 8.16))
        self.assertEqual((s["qty"], s["max_loss"], s["reward_risk"]), (6, 48.96, 0.44))
        self.assertIsNone(s["refusal"])
        s = size.size_trade(plan(), cfg(), price=366.475, today=TODAY)
        self.assertIn("reward:risk 0.44 (target 370.04, entry 366.48, stop 358.32) is under your minimum 1",
                      s["refusal"])
        self.assertIsNone(size.bracket_order(s))
        lower = size.size_trade(plan(), cfg(), price=363.00, today=TODAY)
        self.assertEqual((lower["entry"], lower["qty"]), (364.18, 8))

    def test_prices_file_is_used_only_when_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            pp = os.path.join(d, "prices.json")
            with open(pp, "w") as fh:
                json.dump(prices_doc(366.475), fh)
            base = ["--plan", PLAN, "--config", CFG, "--portfolio", os.path.join(d, "none"), "--prices", pp, "--json"]
            code, text, _ = run(base + ["--now", "2026-10-19 10:55"])
            out = json.loads(text)
            self.assertEqual((code, out["sizing"]["qty"], out["orders"]), (1, 6, []))
            self.assertIn("above the plan's entry", out["notes"][0])
            out = json.loads(run(base + ["--now", "2026-10-19 11:30"])[1])
            self.assertEqual(out["sizing"]["qty"], 8)
            self.assertIn("not used", out["notes"][0])

    def test_the_portfolio_cash_caps_the_size(self):
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "portfolio.json")
            with open(pf, "w") as fh:
                json.dump({"cash": 1200, "positions": []}, fh)
            out = json.loads(run(["--plan", PLAN, "--config", CFG, "--portfolio", pf, "--now", NOW, "--json"])[1])
            self.assertEqual((out["sizing"]["qty"], out["sizing"]["bound_by"]), (1, "cash"))

    def test_bad_plans(self):
        for p, word in ((plan(stop=365.0), "not below the entry"),
                        (plan(target=360.0), "already happened"),
                        (plan(target=None), "positive target"),
                        (plan(side="sell"), "long (buy) day trades only"),
                        (plan(symbol=""), "no symbol")):
            with self.assertRaises(size.SizeError) as e:
                size.size_trade(p, cfg(), today=TODAY)
            self.assertIn(word, str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(), price=371.00, today=TODAY)
        self.assertIn("already happened", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(blocked=["tsla"]), today=TODAY)
        self.assertIn("blocked list", str(e.exception))
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(plan(), cfg(), today="2026-10-20")
        self.assertIn("make a new plan", str(e.exception))

    def test_cli_shows_cost_model_warnings_without_changing_the_model(self):
        india = cfg(market="IN", budget=10000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=10000, min_order_inr=1, max_loss_per_trade_inr=100,
                    min_reward_risk=0, cost_model={"rates": {"slippage_bps": 0}})
        with tempfile.TemporaryDirectory() as d:
            c, pl = os.path.join(d, "config.json"), os.path.join(d, "plan.json")
            with open(c, "w") as fh:
                json.dump(india, fh)
            with open(pl, "w") as fh:
                json.dump(plan(symbol="RELIANCE", entry=1000, stop=950, target=1100, date="2026-12-16"), fh)
            code, text, err = run(["--plan", pl, "--config", c, "--portfolio", os.path.join(d, "none"),
                                   "--now", "2026-12-16 10:15", "--json"])
            self.assertEqual(code, 0, err)
            out = json.loads(text)
            self.assertTrue(any("slippage is 0 bps" in n for n in out["notes"]), out["notes"])
            self.assertEqual(out["sizing"]["estimated_cost_at_stop"],
                             size.market_costs.round_trip(1000, 950, out["sizing"]["qty"],
                                                          size.market_config.current()["cost_model"])["total"])

    def test_tight_india_stop_is_labelled_cost_dominated_without_changing_the_size(self):
        india = cfg(market="IN", budget=50000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=50000, min_order_inr=1, max_loss_per_trade_inr=500,
                    min_reward_risk=0)
        p = plan(symbol="ETERNAL", entry=413.30, stop=410.35, target=420.0)
        s = size.size_trade(p, india, today=TODAY)
        off = size.size_trade(p, dict(india, max_cost_share=0), today=TODAY)
        self.assertEqual(s["qty"], off["qty"])                       # a label, not a limit
        self.assertEqual(s["max_loss"], off["max_loss"])
        self.assertNotIn("cost_dominated", off)
        dom = s["cost_dominated"]
        self.assertEqual((dom["stop_pct"], dom["floor_stop_pct"]), (0.71, 2.45))
        text = size.plan_report(s, size.bracket_order(s))
        self.assertIn("COST-DOMINATED: skip. Stop 0.71% of the price is below the 2.45% cost floor", text)
        self.assertIn("your limits and this size are unchanged", text)

    def test_wide_india_stop_has_no_label(self):
        india = cfg(market="IN", budget=50000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=50000, min_order_inr=1, max_loss_per_trade_inr=500,
                    min_reward_risk=0)
        s = size.size_trade(plan(symbol="RELIANCE", entry=1000, stop=950, target=1100), india, today=TODAY)
        self.assertNotIn("cost_dominated", s)

    def test_under_the_minimum_order(self):
        cheap = plan(symbol="ABC", entry=4.0, stop=3.0, target=5.0)
        s = size.size_trade(cheap, cfg(max_loss_per_trade_usd=1), today=TODAY)
        self.assertEqual(s["qty"], 1)
        self.assertIn("under your $5 minimum order", s["refusal"])
        self.assertIsNone(size.bracket_order(s))

    def test_indian_max_loss_includes_estimated_round_trip_costs(self):
        india = cfg(market="IN", budget=10000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=10000, min_order_inr=1, max_loss_per_trade_inr=100,
                    min_reward_risk=0)
        p = plan(symbol="RELIANCE", entry=1000, stop=990, target=1020)
        s = size.size_trade(p, india, today=TODAY)
        # 9 shares would risk 90 + about 18 of costs (12.54 of it slippage at 7 bps): over 100
        self.assertEqual(s["qty"], 8)
        self.assertEqual(s["gross_max_loss"], 80.0)
        self.assertGreater(s["estimated_cost_at_stop"], 0)
        self.assertLessEqual(s["max_loss_net"], 100)
        self.assertEqual(s["max_loss"], s["max_loss_net"])
        order = size.bracket_order(s)
        self.assertEqual(order["plan"]["max_loss"], s["max_loss_net"])
        self.assertIn("estimated round-trip costs", order["why"])
        report = size.plan_report(s, order)
        self.assertIn("Gross loss at the stop:", report)
        self.assertIn("INR ", report)

    def test_costly_tight_stop_gets_a_cost_share_note(self):
        india = cfg(market="IN", budget=10000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=10000, min_order_inr=1, max_loss_per_trade_inr=50,
                    min_reward_risk=0)
        tight = size.size_trade(plan(symbol="ETERNAL", entry=413.30, stop=410.35, target=419.20), india,
                                today=TODAY)
        self.assertIn("Costs are", size.plan_report(tight, size.bracket_order(tight)))
        wide = size.size_trade(plan(symbol="RELIANCE", entry=1000, stop=950, target=1100), india, today=TODAY)
        self.assertNotIn("Costs are", size.plan_report(wide, size.bracket_order(wide)))

    def test_indian_entry_charges_fit_inside_the_cash_cap(self):
        india = cfg(market="IN", budget=10000, cash_buffer_pct=0, max_position_pct=100,
                    max_order_inr=10000, min_order_inr=1, max_loss_per_trade_inr=0,
                    min_reward_risk=0)
        p = plan(symbol="RELIANCE", entry=1000, stop=999, target=1002)
        s = size.size_trade(p, india, today=TODAY)
        self.assertEqual(s["qty"], 9)
        self.assertLessEqual(s["cash_debit"], 10000)

    def test_missing_plan_and_weights_only_flags(self):
        code, _, err = run(["--plan", "/nonexistent/plan.json", "--config", CFG, "--now", NOW])
        self.assertEqual(code, 1)
        self.assertIn("no plan", err)
        code, _, err = run(["--plan", PLAN, "--config", CFG, "--now", NOW, "--top", "2"])
        self.assertEqual(code, 1)
        self.assertIn("--weights", err)
        code, _, err = run(["--plan", PLAN, "--config", CFG, "--now", "tomorrow"])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


class WeightsMode(unittest.TestCase):
    """v1's split, kept behind --weights / --targets: $5,000, 10% cash, 25% cap."""

    def check_reel(self, r):
        self.assertEqual(dollars(r), REEL_V1)
        self.assertEqual(r["cash_buffer"], 500)
        self.assertEqual(r["invested"], 4500)
        self.assertEqual(r["idle"], 0)
        self.assertEqual(r["cap"], 1250)
        self.assertEqual([p["ticker"] for p in r["positions"] if p["capped"]], ["AAPL"])

    def test_from_the_raw_weights(self):
        self.check_reel(size.size(rows(TOP5), v1()))

    def test_from_the_renormalised_weights_file(self):
        self.check_reel(size.size(rows(TARGETS), v1()))

    def test_from_inline_weights(self):
        w = size.parse_weights(size.weights_from_arg("AAPL=22.04,AXP=17.14,GOOGL=12.62,KO=10.86,BAC=9.20"))
        self.check_reel(size.size(w, v1()))

    def test_renormalised_weights(self):
        r = size.size(rows(TOP5), v1())
        shown = {p["ticker"]: round(p["weight"], 1) for p in r["positions"]}
        self.assertEqual(shown, {"AAPL": 30.7, "AXP": 23.9, "GOOGL": 17.6, "KO": 15.1, "BAC": 12.8})

    def test_one_decimal_weights_stay_within_a_dollar(self):
        w = size.parse_weights({"AAPL": 30.7, "AXP": 23.9, "GOOGL": 17.6, "KO": 15.1, "BAC": 12.8})
        r = size.size(w, v1())
        self.assertEqual(r["invested"], 4500)
        self.assertEqual(dollars(r)["AAPL"], 1250)
        for t, v in dollars(r).items():
            self.assertLessEqual(abs(v - REEL_V1[t]), 1.0, t)

    def test_orders_are_place_stock_order_shaped(self):
        r = size.size(rows(TOP5), v1())
        orders = size.orders_from(r, "a 13F")
        self.assertEqual(orders[0], {"symbol": "AAPL", "side": "buy", "notional": "1250", "type": "market",
                                     "time_in_force": "day", "why": orders[0]["why"]})
        self.assertIn("capped at 25%", orders[0]["why"])
        for o in orders:
            self.assertIsInstance(o["notional"], str)
            self.assertNotIn("qty", o)
        self.assertEqual([o["notional"] for o in orders], ["1250", "1119", "823", "708", "600"])

    def test_cents_mode_keeps_the_total(self):
        r = size.size(rows(TOP5), v1(), cents=True)
        d = dollars(r)
        self.assertEqual(d["AAPL"], 1250)
        self.assertAlmostEqual(sum(d.values()), 4500, places=2)
        self.assertAlmostEqual(d["AXP"], 1118.13, places=2)
        self.assertEqual(size.orders_from(r)[1]["notional"], "1118.13")

    def test_cap_redistributes_until_nobody_is_over(self):
        w = size.parse_weights({"A": 60, "B": 30, "C": 10})
        r = size.size(w, {"budget": 1000, "cash_buffer_pct": 0, "max_position_pct": 40, "min_order_usd": 1})
        self.assertEqual(dollars(r), {"A": 400, "B": 400, "C": 200})
        self.assertEqual(sorted(p["ticker"] for p in r["positions"] if p["capped"]), ["A", "B"])

    def test_everything_capped_leaves_money_idle(self):
        w = size.parse_weights({"AAPL": 50, "KO": 50})
        r = size.size(w, v1())
        self.assertEqual(dollars(r), {"AAPL": 1250, "KO": 1250})
        self.assertEqual(r["idle"], 2000)
        self.assertIn("every stock is at its cap", size.report(r, size.orders_from(r)))

    def test_slices_under_the_minimum_are_dropped_and_shared_out(self):
        w = size.parse_weights({"A": 90, "B": 7, "C": 3})
        r = size.size(w, {"budget": 100, "cash_buffer_pct": 10, "max_position_pct": 100, "min_order_usd": 5})
        self.assertNotIn("C", dollars(r))
        self.assertEqual(sum(dollars(r).values()), 90)
        self.assertTrue(all(v >= 5 for v in dollars(r).values()))
        self.assertEqual(r["dropped"][0]["ticker"], "C")

    def test_blocked_tickers_are_dropped_first(self):
        r = size.size(rows(TOP5), v1(blocked=["ko"]))
        self.assertNotIn("KO", dollars(r))
        self.assertEqual(r["invested"], 4500)
        self.assertIn("blocked", r["dropped"][0]["reason"])

    def test_top_n(self):
        r = size.size(rows(TOP5), v1(max_position_pct=100), top=2)
        self.assertEqual(sorted(dollars(r)), ["AAPL", "AXP"])

    def test_whole_shares_need_prices(self):
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), v1(fractional=False))
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), cfg())          # the v2 example config is whole shares

    def test_whole_shares_with_prices(self):
        r = size.size(rows(TOP5), v1(fractional=False), prices=PRICES)
        self.assertTrue(r["whole_shares"])
        for p in r["positions"]:
            self.assertEqual(p["shares"], int(p["shares"]))
            self.assertAlmostEqual(p["dollars"], p["shares"] * PRICES[p["ticker"]], places=2)
            self.assertLessEqual(p["dollars"], 1250)
        self.assertAlmostEqual(r["invested"] + r["idle"], 4500, places=2)
        self.assertLess(r["idle"], min(PRICES.values()) * 2)
        orders = size.orders_from(r)
        self.assertTrue(all("qty" in o and "notional" not in o for o in orders))

    def test_no_budget_and_duplicates_are_errors(self):
        with self.assertRaises(size.SizeError):
            size.size(rows(TOP5), {"cash_buffer_pct": 10})
        with self.assertRaises(size.SizeError):
            size.size([{"ticker": "KO", "name": "", "weight": 1}, {"ticker": "KO", "name": "", "weight": 2}], v1())

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "config.json")
            with open(c, "w") as fh:
                json.dump(v1(), fh)
            out = os.path.join(d, "trader", "orders.json")
            code, text, _ = run(["--targets", TARGETS, "--config", c, "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("left idle", text)
            self.assertIn("require_stop", text)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual([o["symbol"] for o in doc["orders"]], ["AAPL", "AXP", "GOOGL", "KO", "BAC"])
            code, text, _ = run(["--targets", TARGETS, "--config", c, "--json"])
            self.assertEqual(json.loads(text)["result"]["idle"], 0)
            code, _, err = run(["--targets", "/nonexistent/targets.json", "--config", c])
            self.assertEqual(code, 1)
            self.assertIn("no weights file", err)


class LateAndClosedPlans(unittest.TestCase):
    """QA: size.py wrote orders for plans exit.py marked LATE, for plan-ahead prices, on holidays and after flat-by."""

    INDIA = dict(market="IN", budget=50000, cash_buffer_pct=0, max_position_pct=100, max_order_inr=50000,
                 min_order_inr=1, max_loss_per_trade_inr=500, min_reward_risk=0)

    def eternal(self, **over):
        p = plan(symbol="ETERNAL", date="2026-12-16", entry=413.30, stop=410.35, target=419.20,
                 entry_time="09:35", flat_by="15:15")
        p.update(over)
        return p

    def cli(self, p, now, config=None):
        with tempfile.TemporaryDirectory() as d:
            pl, c, out = os.path.join(d, "plan.json"), os.path.join(d, "config.json"), os.path.join(d, "orders.json")
            with open(pl, "w") as fh:
                json.dump(p, fh)
            with open(c, "w") as fh:
                json.dump(config or cfg(**self.INDIA), fh)
            code, text, err = run(["--plan", pl, "--config", c, "--portfolio", os.path.join(d, "none"),
                                   "--now", now, "--write", out])
            return code, text, err, os.path.exists(out)

    def test_late_check_failed_or_noise_or_spent_is_refused(self):
        for status, close, word in (("inside_noise", 410.65, "noise"), ("at_or_below_stop", 410.0, "failed"),
                                    ("at_or_past_target", 420.0, "spent"), ("below_level", 411.0, "not held")):
            p = self.eternal(late_check={"last_close": close, "bar_start": "10:10", "status": status})
            with self.assertRaises(size.SizeError) as e:
                size.size_trade(p, cfg(**self.INDIA), today="2026-12-16")
            self.assertIn(word, str(e.exception))
            code, _, err, wrote = self.cli(p, "2026-12-16 10:15")
            self.assertEqual(code, 1)
            self.assertIn("late check", err)
            self.assertFalse(wrote)

    def test_open_late_check_sizes_at_the_higher_last_close(self):
        p = self.eternal(late_check={"last_close": 414.00, "status": "open"})
        s = size.size_trade(p, cfg(**self.INDIA), today="2026-12-16")
        self.assertEqual((s["entry"], s["entry_from"], s["risk_per_share"]), (414.00, "late", 3.65))
        self.assertIn("late-check last close", size.plan_report(s, size.bracket_order(s)))
        lower = size.size_trade(self.eternal(late_check={"last_close": 412.0, "status": "open"}),
                                cfg(**self.INDIA), today="2026-12-16")
        self.assertEqual(lower["entry"], 413.30)

    def test_plan_ahead_price_gets_no_market_bracket(self):
        p = self.eternal(entry_time=None)
        with self.assertRaises(size.SizeError) as e:
            size.size_trade(p, cfg(**self.INDIA), today="2026-12-16")
        self.assertIn("after the entry triggers", str(e.exception))
        code, _, err, wrote = self.cli(p, "2026-12-16 10:15")
        self.assertEqual((code, wrote), (1, False))

    def test_no_order_on_a_closed_day_an_unverified_year_or_after_flat_by(self):
        for date, now, word in (("2026-12-19", "2026-12-19 10:15", "not a trading day"),
                                ("2028-01-03", "2028-01-03 10:15", "not verified"),
                                ("2026-12-16", "2026-12-16 15:20", "flat-by 15:15")):
            code, _, err, wrote = self.cli(self.eternal(date=date), now)
            self.assertEqual(code, 1, now)
            self.assertIn(word, err)
            self.assertFalse(wrote)
        code, _, err, wrote = self.cli(self.eternal(), "2026-12-16 10:15")
        self.assertEqual((code, wrote), (0, True), err)
        code, _, err, wrote = self.cli(plan(), "2026-10-19 16:00", cfg())     # US: at the close
        self.assertEqual((code, wrote), (1, False))
        self.assertIn("at or after", err)

    def test_cost_refusal_states_risk_plus_costs_and_says_no_order_once(self):
        india = cfg(**dict(self.INDIA, max_loss_per_trade_inr=50))
        s = size.size_trade(self.eternal(stop=364.00, target=600.0), india, today="2026-12-16")
        self.assertEqual((s["qty"], s["risk_per_share"]), (0, 49.30))
        self.assertIn("one share risks INR 49.30", s["refusal"])
        self.assertIn("estimated round-trip costs = INR ", s["refusal"])
        self.assertNotIn("No order", s["refusal"])
        report = size.plan_report(s, None)
        self.assertEqual(report.count("No order"), 1)


if __name__ == "__main__":
    unittest.main()


market_config = size.market_config


class ReducedLiquidityDay(unittest.TestCase):
    """Thu 24 Dec 2026 is the last session before Fri 25 (Christmas), Sat 26 and Sun 27."""

    def setUp(self):
        self.saved = size.market_config.current()
        self.addCleanup(size.market_config.configure, self.saved)

    def india(self, **over):
        c = cfg(market="IN", budget=50000, cash_buffer_pct=0, max_position_pct=100, max_order_inr=50000,
                min_order_inr=1, max_loss_per_trade_inr=500, min_reward_risk=0)
        c.update(over)
        return c

    def test_christmas_eve_is_flagged_and_ordinary_days_are_not(self):
        prof = market_config.configure({"market": "IN"})
        note = market_config.reduced_liquidity_day(datetime.date(2026, 12, 24), prof)
        self.assertIn("REDUCED-LIQUIDITY DAY", note)
        self.assertIn("3-day closure", note)
        self.assertIn("next session Mon 28 Dec", note)
        for plain in (datetime.date(2026, 12, 23), datetime.date(2026, 12, 18),   # a Wednesday, a plain Friday
                      datetime.date(2026, 12, 28)):
            self.assertIsNone(market_config.reduced_liquidity_day(plain, prof), plain)
        self.assertIsNone(market_config.reduced_liquidity_day(datetime.date(2026, 12, 25), prof))  # closed
        off = market_config.configure({"market": "IN", "reduced_liquidity_day": False})
        self.assertIsNone(market_config.reduced_liquidity_day(datetime.date(2026, 12, 24), off))

    def test_bad_settings_fail_loudly(self):
        for bad in ({"reduced_liquidity_day": "yes"}, {"reduced_liquidity_size_factor": 0},
                    {"reduced_liquidity_size_factor": 1.5}, {"reduced_liquidity_min_closed_days": 0}):
            prof = market_config.configure(dict(bad, market="IN"))
            with self.assertRaises(market_config.MarketConfigError):
                market_config.reduced_liquidity_day(datetime.date(2026, 12, 24), prof)

    def test_size_is_halved_on_christmas_eve_with_the_reason(self):
        p = plan(symbol="TITAN", entry=4787.20, stop=4700.00, target=4960.0, date="2026-12-24")
        s = size.size_trade(p, self.india(), today="2026-12-24")
        normal = size.size_trade(dict(p, date="2026-12-23"), self.india(), today="2026-12-23")
        self.assertEqual(s["qty"], normal["qty"] // 2)
        self.assertEqual(s["bound_by"], "thin day")
        self.assertIn("REDUCED-LIQUIDITY DAY", s["reduced_liquidity"])
        self.assertLess(s["max_loss"], normal["max_loss"])
        text = size.plan_report(s, size.bracket_order(s))
        self.assertIn("REDUCED-LIQUIDITY DAY", text)
        self.assertIn("thin day", text)
        self.assertIn("reduced-liquidity-day size cut", size.bracket_order(s)["why"])
        off = size.size_trade(p, self.india(reduced_liquidity_day=False), today="2026-12-24")
        self.assertEqual(off["qty"], normal["qty"])
        self.assertIsNone(off["reduced_liquidity"])

    def test_one_share_halved_to_zero_is_a_plain_refusal(self):
        p = plan(symbol="TITAN", entry=4787.20, stop=4700.00, target=4960.0, date="2026-12-24")
        s = size.size_trade(p, self.india(max_position_pct=12), today="2026-12-24")   # 1 share fits normally
        self.assertEqual(s["qty"], 0)
        self.assertIn("reduced-liquidity day", s["refusal"])
        self.assertIsNone(size.bracket_order(s))
