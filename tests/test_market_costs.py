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
