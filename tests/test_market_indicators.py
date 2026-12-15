import unittest

import market_indicators as indicators


class RollingIndicators(unittest.TestCase):
    def test_sma_and_ema_are_aligned_and_seed_only_from_past_values(self):
        self.assertEqual(indicators.sma([1, 2, 3, 4], 3), [None, None, 2.0, 3.0])
        self.assertEqual(indicators.ema([1, 2, 3, 4], 3), [None, None, 2.0, 3.0])
        self.assertEqual(indicators.ema([1, 2, None, 4, 5, 6], 2),
                         [None, 1.5, None, None, 4.5, 5.5])

    def test_wilder_rsi_handles_flat_rising_falling_and_missing_series(self):
        rising = list(range(1, 16))
        falling = list(range(15, 0, -1))
        flat = [12.0] * 15
        self.assertEqual(indicators.latest_rsi(rising, 14), 100.0)
        self.assertEqual(indicators.latest_rsi(falling, 14), 0.0)
        self.assertEqual(indicators.latest_rsi(flat, 14), 50.0)
        with_gap = indicators.rsi([1, 2, None] + list(range(1, 16)), 14)
        self.assertEqual(with_gap[:17], [None] * 17)
        self.assertEqual(with_gap[17], 100.0)
        self.assertIsNone(indicators.latest_rsi([1, 2, 3], 14))

    def test_moving_indicators_reject_invalid_periods_and_non_finite_values(self):
        for period in (0, -1, True, 1.5):
            with self.subTest(period=period):
                with self.assertRaises(indicators.IndicatorError):
                    indicators.sma([1, 2], period)
        with self.assertRaises(indicators.IndicatorError):
            indicators.ema([1, float("nan")], 2)

    def test_macd_stochastic_rsi_and_rate_of_change_match_definitions(self):
        result = indicators.macd([1, 2, 3, 4, 5], fast=2, slow=3, signal=2)
        self.assertEqual(result["macd"][:2], [None, None])
        self.assertEqual(result["macd"][2:], [0.5, 0.5, 0.5])
        self.assertEqual(result["signal"][2:], [None, 0.5, 0.5])
        self.assertEqual(result["histogram"][3:], [0.0, 0.0])
        flat = indicators.stochastic_rsi([10.0] * 34, 14, 14, 3, 3)
        self.assertEqual(flat["stoch_rsi"][-1], 50.0)
        self.assertEqual(flat["k"][-1], 50.0)
        self.assertEqual(flat["d"][-1], 50.0)
        self.assertAlmostEqual(indicators.rate_of_change([100, 110, 121], 2)[-1], 21.0)
        self.assertIsNone(indicators.rate_of_change([100, None, 121], 1)[2])


class RangeIndicators(unittest.TestCase):
    def test_true_range_and_wilder_atr_are_causal_and_reset_after_gaps(self):
        bars = [
            {"high": 12, "low": 10, "close": 11},
            {"high": 13, "low": 10, "close": 12},
            {"high": 12, "low": 11, "close": 11.5},
        ]
        self.assertEqual(indicators.true_ranges(bars), [2.0, 3.0, 1.0])
        self.assertEqual(indicators.atr(bars, 2), [None, 2.5, 1.75])
        self.assertEqual(indicators.adx(bars, 2), [None, None, None])
        with_gap = [bars[0], None, bars[1], bars[2]]
        self.assertEqual(indicators.true_ranges(with_gap), [2.0, None, 3.0, 1.0])
        self.assertEqual(indicators.atr(with_gap, 2), [None, None, None, 2.0])

    def test_vwap_resets_per_session_and_taints_missing_sessions(self):
        bars = [
            {"high": 12, "low": 8, "close": 10, "volume": 2},
            {"high": 15, "low": 9, "close": 12, "volume": 1},
            {"high": 6, "low": 4, "close": 5, "volume": 3},
        ]
        values = indicators.vwap(bars, ["day-1", "day-1", "day-2"])
        self.assertEqual(values[0], 10.0)
        self.assertAlmostEqual(values[1], 10.6666666667)
        self.assertEqual(values[2], 5.0)
        missing = indicators.vwap([bars[0], None, bars[1], bars[2]],
                                  ["day-1", "day-1", "day-1", "day-2"])
        self.assertEqual(missing, [10.0, None, None, 5.0])
        with self.assertRaises(indicators.IndicatorError):
            indicators.vwap(bars, ["day-1"])

    def test_anchored_vwap_atr_percent_and_bollinger_reference_values(self):
        bars = [
            {"high": 12, "low": 8, "close": 10, "volume": 2},
            {"high": 15, "low": 9, "close": 12, "volume": 1},
            {"high": 14, "low": 10, "close": 12, "volume": 3},
        ]
        anchored = indicators.anchored_vwap(bars, 1)
        self.assertEqual(anchored[0], None)
        self.assertEqual(anchored[1], 12.0)
        self.assertEqual(anchored[2], 12.0)
        atr_pct = indicators.atr_percent(bars, 2)
        self.assertEqual(atr_pct[0], None)
        self.assertAlmostEqual(atr_pct[1], 5.0 / 12 * 100)
        bands = indicators.bollinger_bands([1, 2, 3], 3, 2)
        self.assertEqual(bands["middle"], [None, None, 2.0])
        self.assertAlmostEqual(bands["upper"][-1], 2 + 2 * (2 / 3) ** 0.5)
        self.assertAlmostEqual(bands["lower"][-1], 2 - 2 * (2 / 3) ** 0.5)
        zero_volume = [{"high": 2, "low": 1, "close": 1.5, "volume": 0},
                       {"high": 3, "low": 2, "close": 2.5, "volume": 1}]
        self.assertEqual(indicators.anchored_vwap(zero_volume, 0), [None, 2.5])
        self.assertEqual(indicators.anchored_vwap([zero_volume[0], None, zero_volume[1]], 0),
                         [None, None, None])

    def test_adx_volatility_and_volume_calculations(self):
        bars = [
            {"high": 11 + i, "low": 9 + i, "close": 10 + i, "volume": 100 + i * 10}
            for i in range(6)
        ]
        adx = indicators.adx(bars, 2)
        self.assertEqual(adx[:3], [None, None, None])
        self.assertEqual(adx[3:], [100.0, 100.0, 100.0])
        self.assertEqual(indicators.historical_volatility([100, 110, 121], 2)[-1], 0.0)
        self.assertEqual(indicators.relative_volume([10, 20, 30], 2), [None, None, 2.0])
        self.assertEqual(indicators.volume_spikes([10, 20, 30], 2, 1.5),
                         [None, None, True])
        self.assertEqual(indicators.volume_average([10, 20, 30], 2),
                         [None, 15.0, 25.0])
        self.assertEqual(indicators.on_balance_volume([10, 11, 10, 12], [5, 3, 2, 4]),
                         [5.0, 8.0, 6.0, 10.0])
        self.assertEqual(indicators.on_balance_volume([10, None, 11], [5, 3, 2]),
                         [5.0, None, 2.0])
        self.assertEqual(indicators.delivery_percentage(250, 1000), 25.0)
        self.assertIsNone(indicators.delivery_percentage(None, 1000))
        with self.assertRaises(indicators.IndicatorError):
            indicators.delivery_percentage(1001, 1000)


class MarketStructure(unittest.TestCase):
    def test_pivots_are_published_only_after_the_right_hand_confirmation(self):
        highs = [1, 3, 2, 4, 1, 5, 4]
        lows = [0.8, 2.0, 1.0, 3.0, 0.5, 4.0, 3.5]
        events = indicators.confirmed_market_structure(highs, lows, left=1, right=1)
        self.assertEqual(
            [(event["type"], event["index"], event["confirmed_at"], event["relation"])
             for event in events],
            [("high", 1, 2, "initial_high"),
             ("low", 2, 3, "initial_low"),
             ("high", 3, 4, "higher_high"),
             ("low", 4, 5, "lower_low"),
             ("high", 5, 6, "higher_high")],
        )
        prefix = indicators.confirmed_market_structure(highs[:3], lows[:3], left=1, right=1)
        self.assertEqual([(event["index"], event["confirmed_at"]) for event in prefix],
                         [(1, 2)])
        levels = indicators.support_resistance(highs, lows, left=1, right=1, lookback=3)
        self.assertEqual([event["index"] for event in levels["support"]], [4])
        self.assertEqual([event["index"] for event in levels["resistance"]], [5])

    def test_equal_extremes_missing_values_and_misaligned_inputs_do_not_create_pivots(self):
        self.assertEqual(indicators.confirmed_market_structure([1, 3, 3, 1], [0.5, 1, 1, 0.5], 1, 1), [])
        self.assertEqual(indicators.confirmed_market_structure([1, None, 2], [0.8, 0.6, 0.7], 1, 1), [])
        with self.assertRaises(indicators.IndicatorError):
            indicators.confirmed_market_structure([1, 2], [1])
        with self.assertRaises(indicators.IndicatorError):
            indicators.confirmed_market_structure([1, 2], [1, 2], left=0)
        with self.assertRaises(indicators.IndicatorError):
            indicators.confirmed_market_structure([None], [-1])
        with self.assertRaises(indicators.IndicatorError):
            indicators.market_structure_events([10], [8], [11])

    def test_breaks_changes_sweeps_and_zones_are_available_only_when_causal(self):
        highs = [10, 12, 11, 13, 12, 11, 10, 9]
        lows = [8, 9, 7, 10, 9, 8, 6, 5]
        closes = [9, 11, 9, 12.5, 10, 9, 7, 6]
        events = indicators.market_structure_events(highs, lows, closes, left=1, right=1)
        self.assertTrue(any(event["event"] == "BOS" and event["side"] == "bullish"
                            and event["index"] == 3 for event in events))
        self.assertTrue(any(event["event"] == "liquidity_sweep" and event["side"] == "bullish"
                            and event["index"] == 6 for event in events))
        self.assertTrue(any(event["event"] == "CHoCH" and event["side"] == "bearish"
                            and event["index"] == 7 for event in events))
        self.assertTrue(all(event["available_at"] >= event["index"] for event in events))
        after_gap = indicators.market_structure_events(
            highs[:4] + [None] + highs[5:], lows[:4] + [None] + lows[5:],
            closes[:4] + [None] + closes[5:], left=1, right=1)
        self.assertFalse(any(event["event"] in ("BOS", "CHoCH")
                             and event["index"] == 5 for event in after_gap))

        bars = [
            {"high": 10, "low": 8, "close": 9},
            {"high": 13, "low": 9, "close": 12},
            {"high": 15, "low": 11, "close": 14},
        ]
        gaps = indicators.fair_value_gaps(bars)
        self.assertEqual(gaps, [{
            "type": "bullish_fvg", "from_index": 0, "index": 2, "available_at": 2,
            "lower": 10.0, "upper": 11.0,
        }])
        bearish_gap = indicators.fair_value_gaps([
            {"high": 12, "low": 10, "close": 11},
            {"high": 11, "low": 8, "close": 9},
            {"high": 9, "low": 7, "close": 8},
        ])
        self.assertEqual(bearish_gap[0]["type"], "bearish_fvg")
        self.assertEqual((bearish_gap[0]["lower"], bearish_gap[0]["upper"]), (9.0, 10.0))
        zones = indicators.supply_demand_zones(
            [{"high": high, "low": low, "close": (high + low) / 2}
             for high, low in zip(highs, lows)], left=1, right=1)
        self.assertTrue(any(zone["type"] == "demand" and zone["from_index"] == 2
                            and zone["available_at"] == 3 for zone in zones))

    def test_previous_day_week_and_month_levels_use_only_completed_periods(self):
        bars = [
            {"date": "2026-10-12", "high": 10, "low": 8, "close": 9},
            {"date": "2026-10-13", "high": 12, "low": 7, "close": 11},
            {"date": "2026-10-30", "high": 15, "low": 9, "close": 14},
            {"date": "2026-11-02", "high": 13, "low": 6, "close": 7},
        ]
        levels = indicators.previous_period_levels(bars)
        self.assertEqual(levels["day"]["high"], [None, 10.0, 12.0, 15.0])
        self.assertEqual(levels["day"]["low"], [None, 8.0, 7.0, 9.0])
        self.assertEqual(levels["week"]["high"], [None, None, 12.0, 15.0])
        self.assertEqual(levels["week"]["low"], [None, None, 7.0, 9.0])
        self.assertEqual(levels["month"]["high"], [None, None, None, 15.0])
        self.assertEqual(levels["month"]["low"], [None, None, None, 7.0])
        with self.assertRaises(indicators.IndicatorError):
            indicators.previous_period_levels(list(reversed(bars)))


if __name__ == "__main__":
    unittest.main()
