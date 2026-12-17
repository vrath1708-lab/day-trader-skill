import copy
import unittest

import market_config
import market_costs


def no_slip():
    """The default model with slippage 0, to check the exchange and tax arithmetic alone."""
    model = copy.deepcopy(market_costs.DEFAULT_INDIA_COST_MODEL)
    model["rates"]["slippage_bps"] = 0.0
    return model


class IndiaCosts(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_round_trip_includes_each_configured_intraday_charge(self):
        costs = market_costs.round_trip(100.0, 101.0, 100, no_slip())
        self.assertEqual(costs, {
            "brokerage": 6.03,
            "stt": 2.53,
            "exchange_transaction": 0.62,
            "gst": 1.2,
            "sebi": 0.02,
            "stamp_duty": 0.3,
            "slippage": 0.0,
            "total": 10.7,
            "entry_cost": 4.22,
            "exit_cost": 6.48,
            "buy_value": 10000.0,
            "sell_value": 10100.0,
        })

    def test_hand_computed_round_trip(self):
        # buy 100 @ 500 (value 50,000), sell 100 @ 505 (value 50,500), slippage 0, by hand:
        #   brokerage   min(0.03% x value, 20): 15.00 + 15.15 = 30.15
        #   STT         0.025% of the sell:     12.625 -> 12.63
        #   exchange    Rs 306.99 a crore:      1.53495 -> 1.53  +  1.55030 -> 1.55  = 3.08
        #   SEBI        Rs 10 a crore:          0.05 + 0.05 = 0.10
        #   GST         18% of (brokerage + exchange + SEBI): 2.9853 -> 2.99 + 3.0151 -> 3.02 = 6.01
        #   stamp duty  0.003% of the buy:      1.50
        #   total                               53.47 (21.07 entry + 32.40 exit)
        c = market_costs.round_trip(500, 505, 100, no_slip())
        self.assertEqual((c["brokerage"], c["stt"], c["exchange_transaction"], c["sebi"], c["gst"],
                          c["stamp_duty"], c["total"], c["entry_cost"], c["exit_cost"]),
                         (30.15, 12.63, 3.08, 0.1, 6.01, 1.5, 53.47, 21.07, 32.4))

    def test_hand_computed_round_trip_with_default_slippage(self):
        # the same trade with the default 7 bps a side:
        #   slippage    0.07% of 50,000 = 35.00  +  0.07% of 50,500 = 35.35  = 70.35
        #   total       53.47 + 70.35 = 123.82 (56.07 entry + 67.75 exit)
        c = market_costs.round_trip(500, 505, 100, market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual((c["slippage"], c["total"], c["entry_cost"], c["exit_cost"]),
                         (70.35, 123.82, 56.07, 67.75))

    def test_small_trade_by_hand(self):
        # buy 10 @ 2,000 (20,000), sell 10 @ 1,980 (19,800): a stopped-out ₹50,000-account trade
        #   brokerage   6.00 + 5.94 = 11.94
        #   STT         0.025% of 19,800 = 4.95
        #   exchange    0.61398 -> 0.61  +  0.60784 -> 0.61  = 1.22
        #   SEBI        0.02 + 0.0198 -> 0.02  = 0.04
        #   GST         18% of (6 + 0.61398 + 0.02) = 1.1941 -> 1.19; of (5.94 + 0.60784 + 0.0198) = 1.1822 -> 1.18
        #   stamp duty  0.60
        #   slippage    14.00 + 13.86 = 27.86
        #   total       48.98: 21.12 of fees and taxes plus 27.86 of slippage
        c = market_costs.round_trip(2000, 1980, 10, market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual((c["brokerage"], c["stt"], c["exchange_transaction"], c["sebi"],
                          c["gst"], c["stamp_duty"], c["slippage"]),
                         (11.94, 4.95, 1.22, 0.04, 2.37, 0.6, 27.86))
        self.assertEqual(c["total"], 48.98)

    def test_brokerage_cap_per_order(self):
        # 1,000 x 1,000 = 10 lakh: 0.03% would be 300, capped at 20
        c = market_costs.order_cost(1000, 1000, "buy", market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual(c["brokerage"], 20.0)

    def test_slippage_per_side(self):
        # 5 bps a side on the same trade: 25.00 on the buy + 25.25 on the sell = 50.25 more
        model = no_slip()
        model["rates"]["slippage_bps"] = 5
        c = market_costs.round_trip(500, 505, 100, model)
        self.assertEqual((c["slippage"], c["total"]), (50.25, 103.72))

    def test_default_slippage_is_7_bps(self):
        # changed from 0 (perfect fills) on 17 Dec 2026; see OVERNIGHT2/DECISIONS.md
        self.assertEqual(market_costs.DEFAULT_INDIA_COST_MODEL["rates"]["slippage_bps"], 7.0)

    def test_exchange_charge_is_306_99_per_crore(self):
        # one crore of turnover (10,000 x 1,000) pays Rs 306.99 exchange charge
        c = market_costs.order_cost(1000, 10000, "buy", market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual(c["exchange_transaction"], 306.99)

    def test_check_rates_is_quiet_on_the_defaults(self):
        self.assertEqual(market_costs.check_rates(market_costs.DEFAULT_INDIA_COST_MODEL), [])

    def test_check_rates_flags_a_stale_exchange_rate_and_zero_slippage(self):
        model = no_slip()
        model["rates"]["exchange_transaction_rate"] = 0.0000345   # an older Rs 345 a crore
        notes = market_costs.check_rates(model)
        self.assertEqual(len(notes), 2)
        self.assertIn("Rs 345.00 per crore", notes[0])
        self.assertIn("likely understated", notes[1])
        self.assertEqual(model["rates"]["exchange_transaction_rate"], 0.0000345)  # never corrected

    def test_check_rates_allows_rounding_of_the_reference(self):
        model = copy.deepcopy(market_costs.DEFAULT_INDIA_COST_MODEL)
        model["rates"]["exchange_transaction_rate"] = 0.0000307   # Rs 307, within 5 %
        self.assertEqual(market_costs.check_rates(model), [])

    def test_check_rates_ignores_the_us_model(self):
        self.assertEqual(market_costs.check_rates({"name": "none", "rates": {}}), [])

    def test_market_config_merges_individual_rate_overrides(self):
        cfg = market_config.configure({
            "market": "IN",
            "cost_model": {"rates": {"slippage_bps": 12.5}},
        })
        self.assertEqual(cfg["cost_model"]["rates"]["slippage_bps"], 12.5)
        self.assertEqual(cfg["cost_model"]["rates"]["stt_sell_rate"],
                         market_costs.DEFAULT_INDIA_COST_MODEL["rates"]["stt_sell_rate"])

    def test_invalid_rate_is_rejected(self):
        model = copy.deepcopy(market_costs.DEFAULT_INDIA_COST_MODEL)
        model["rates"]["gst_rate"] = -0.18
        with self.assertRaises(market_costs.CostModelError):
            market_costs.round_trip(100, 101, 1, model)


class CostDominated(unittest.TestCase):
    def test_the_16_dec_eternal_trade_is_cost_dominated(self):
        d = market_costs.cost_dominated(413.30, 410.35, 9, market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual((d["stop_pct"], d["floor_stop_pct"], d["costs"], d["risk"]), (0.71, 2.45, 9.11, 26.55))
        self.assertAlmostEqual(d["cost_share"], 0.3431, places=4)
        self.assertTrue(d["label"].startswith("COST-DOMINATED: skip. Stop 0.71% of the price is below the "
                                              "2.45% cost floor"))
        self.assertNotIn("\u2014", d["label"])

    def test_a_wide_stop_is_not_labelled(self):
        self.assertIsNone(market_costs.cost_dominated(1000, 950, 10, market_costs.DEFAULT_INDIA_COST_MODEL))

    def test_the_floor_is_where_the_share_drops_under_the_limit(self):
        model = market_costs.DEFAULT_INDIA_COST_MODEL
        floor = market_costs.cost_floor_pct(400, 51, model)
        self.assertEqual(floor, 2.45)                        # the cost_floor report's 7 bps row
        below = market_costs.cost_dominated(400, 400 * (1 - (floor - 0.05) / 100), 51, model)
        at = market_costs.cost_dominated(400, 400 * (1 - floor / 100), 51, model)
        self.assertIsNotNone(below)
        self.assertIsNone(at)

    def test_us_model_and_off_switch_give_no_label(self):
        self.assertIsNone(market_costs.cost_dominated(100, 99, 10, {"name": "none", "rates": {}}))
        self.assertIsNone(market_costs.cost_dominated(413.30, 410.35, 9, market_costs.DEFAULT_INDIA_COST_MODEL, 0))

    def test_short_side_floor(self):
        d = market_costs.cost_dominated(410.35, 413.30, 9, market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertIsNotNone(d)
        self.assertIsNotNone(d["floor_stop_pct"])


if __name__ == "__main__":
    unittest.main()
