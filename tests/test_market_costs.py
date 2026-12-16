import copy
import unittest

import market_config
import market_costs


class IndiaCosts(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_round_trip_includes_each_configured_intraday_charge(self):
        costs = market_costs.round_trip(
            100.0, 101.0, 100, market_costs.DEFAULT_INDIA_COST_MODEL)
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
        # buy 100 @ 500 (value 50,000), sell 100 @ 505 (value 50,500), default rates, by hand:
        #   brokerage   min(0.03% x value, 20): 15.00 + 15.15 = 30.15
        #   STT         0.025% of the sell:     12.625 -> 12.63
        #   exchange    0.00307%:               1.535 -> 1.54  +  1.550 -> 1.55  = 3.09
        #   SEBI        Rs 10 a crore:          0.05 + 0.05 = 0.10
        #   GST         18% of (brokerage + exchange + SEBI): 2.985 -> 2.99 + 3.015 -> 3.02 = 6.01
        #   stamp duty  0.003% of the buy:      1.50
        #   total                               53.48 (21.08 entry + 32.40 exit)
        c = market_costs.round_trip(500, 505, 100, market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual((c["brokerage"], c["stt"], c["exchange_transaction"], c["sebi"], c["gst"],
                          c["stamp_duty"], c["total"], c["entry_cost"], c["exit_cost"]),
                         (30.15, 12.63, 3.09, 0.1, 6.01, 1.5, 53.48, 21.08, 32.4))

    def test_brokerage_cap_per_order(self):
        # 1,000 x 1,000 = 10 lakh: 0.03% would be 300, capped at 20
        c = market_costs.order_cost(1000, 1000, "buy", market_costs.DEFAULT_INDIA_COST_MODEL)
        self.assertEqual(c["brokerage"], 20.0)

    def test_slippage_per_side(self):
        # 5 bps a side on the same trade: 25.00 on the buy + 25.25 on the sell = 50.25 more
        model = copy.deepcopy(market_costs.DEFAULT_INDIA_COST_MODEL)
        model["rates"]["slippage_bps"] = 5
        c = market_costs.round_trip(500, 505, 100, model)
        self.assertEqual((c["slippage"], c["total"]), (50.25, 103.73))

    def test_default_slippage_is_zero_and_flagged(self):
        # an audit finding kept visible: the default assumes perfect fills
        self.assertEqual(market_costs.DEFAULT_INDIA_COST_MODEL["rates"]["slippage_bps"], 0.0)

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


if __name__ == "__main__":
    unittest.main()
