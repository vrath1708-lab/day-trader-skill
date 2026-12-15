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


class RangeIndicators(unittest.TestCase):
    def test_true_range_and_wilder_atr_are_causal_and_reset_after_gaps(self):
        bars = [
            {"high": 12, "low": 10, "close": 11},
            {"high": 13, "low": 10, "close": 12},
            {"high": 12, "low": 11, "close": 11.5},
        ]
        self.assertEqual(indicators.true_ranges(bars), [2.0, 3.0, 1.0])
        self.assertEqual(indicators.atr(bars, 2), [None, 2.5, 1.75])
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

    def test_equal_extremes_missing_values_and_misaligned_inputs_do_not_create_pivots(self):
        self.assertEqual(indicators.confirmed_market_structure([1, 3, 3, 1], [0.5, 1, 1, 0.5], 1, 1), [])
        self.assertEqual(indicators.confirmed_market_structure([1, None, 2], [0.8, 0.6, 0.7], 1, 1), [])
        with self.assertRaises(indicators.IndicatorError):
            indicators.confirmed_market_structure([1, 2], [1])
        with self.assertRaises(indicators.IndicatorError):
            indicators.confirmed_market_structure([1, 2], [1, 2], left=0)


if __name__ == "__main__":
    unittest.main()
