import unittest

import trade_scoring


class Scoring(unittest.TestCase):
    def test_available_components_are_renormalized_and_explained(self):
        result = trade_scoring.score(
            {"trend": 80, "momentum": 60, "events": None},
            {"trend": 0.5, "momentum": 0.25, "events": 0.25})
        self.assertEqual(result["score"], 73.3)
        self.assertEqual(result["weights_used"], {"trend": 0.6667, "momentum": 0.3333})
        self.assertEqual(result["unavailable_components"], ["events"])
        self.assertIn("not_probability", result["interpretation"])

    def test_unavailable_or_zero_weight_components_do_not_create_a_score(self):
        result = trade_scoring.score({"trend": None, "events": 100}, {"trend": 1, "events": 0})
        self.assertIsNone(result["score"])
        self.assertEqual(result["weights_used"], {})

    def test_invalid_weights_and_component_ranges_are_rejected(self):
        with self.assertRaises(trade_scoring.ScoringError):
            trade_scoring.score({"trend": 50}, {"trend": -1})
        with self.assertRaises(trade_scoring.ScoringError):
            trade_scoring.score({"trend": 101}, {"trend": 1})
        with self.assertRaises(trade_scoring.ScoringError):
            trade_scoring.score({"trend": 50}, {"trend": 0})

    def test_historical_bands_require_a_minimum_sample_and_report_observations(self):
        rows = [{"score": 80, "outcome_r": 1.0}, {"score": 80, "outcome_r": -1.0},
                {"score": 50, "outcome_r": 0.5}, {"score": 70, "outcome_r": -0.5}]
        summary = trade_scoring.outcome_buckets(rows, minimum_sample=2)
        self.assertEqual(summary["bands"][0]["status"], "insufficient_sample")
        self.assertEqual(summary["bands"][1]["mean_r"], 0.0)
        self.assertEqual(summary["bands"][1]["positive_outcome_share"], 0.5)
        self.assertEqual(summary["bands"][2]["mean_r"], 0.0)
        self.assertEqual(summary["bands"][2]["positive_outcome_share"], 0.5)


if __name__ == "__main__":
    unittest.main()
