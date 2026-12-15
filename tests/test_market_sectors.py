import datetime
import unittest

import market_config
import market_sectors


class SectorRotationTest(unittest.TestCase):
    def setUp(self):
        self.old = market_config.current()
        self.settings = market_config.configure({"market": "IN"})["sector_rotation"]
        self.settings["indices"] = {
            "NIFTY Bank": "^NSEBANK",
            "NIFTY IT": "^CNXIT",
            "NIFTY Auto": "^CNXAUTO",
        }
        self.days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=index)
                     for index in range(70)]

    def tearDown(self):
        market_config.configure(self.old)

    def bars(self, start, step):
        output = []
        for index, day in enumerate(self.days):
            close = start + step * index
            output.append({
                "date": day, "o": close - 0.1, "h": close + 1,
                "l": close - 1, "c": close, "v": 1000,
            })
        return output

    def test_sector_returns_align_to_common_dates_and_rank_by_relative_strength(self):
        result = market_sectors.analyze(
            {"NIFTY Bank": self.bars(100, 2), "NIFTY IT": self.bars(100, 0.5)},
            self.bars(100, 1),
            {"BANK": self.bars(100, 1.5), "IT1": self.bars(100, 2),
             "IT2": self.bars(200, -0.5)},
            {"BANK": "Financial Services", "IT1": "Information Technology",
             "IT2": "Information Technology", "IT3": "Information Technology"},
            self.settings,
        )
        self.assertEqual(result["observation_start"], "2026-01-01")
        self.assertEqual(result["observation_end"], "2026-03-11")
        self.assertEqual(result["leading_sector"], "NIFTY Bank")
        self.assertEqual(result["lagging_sector"], "NIFTY IT")
        bank = result["sectors"][0]
        self.assertEqual(bank["status"], "ok")
        self.assertEqual(bank["observations"], 70)
        self.assertGreater(bank["relative_strength_pct"]["3m"], 0)
        self.assertIsNotNone(bank["weekly_momentum_change_pp"])
        self.assertEqual(bank["benchmark_performance_pct"]["3m"],
                         result["sectors"][1]["benchmark_performance_pct"]["3m"])
        breadth = {row["industry"]: row for row in result["industry_breadth"]}
        self.assertEqual(breadth["Information Technology"]["observed"], 2)
        self.assertEqual(breadth["Information Technology"]["members_in_selected_universe"], 3)
        self.assertAlmostEqual(breadth["Information Technology"]["coverage_pct"], 66.7)
        self.assertEqual(breadth["Information Technology"]["advances"], 1)
        self.assertEqual(breadth["Information Technology"]["declines"], 1)
        self.assertIn("current selected universe", result["breadth_universe"])

    def test_missing_index_history_is_reported_without_filling(self):
        short = self.bars(100, 1)[:5]
        indexes = {
            "NIFTY Bank": self.bars(100, 2),
            "NIFTY IT": short,
        }
        result = market_sectors.analyze(
            indexes, self.bars(100, 1), {}, {}, self.settings,
            index_failures={"NIFTY Auto": "fixture missing"},
        )
        status = {row["name"]: row["status"] for row in result["sectors"]}
        self.assertEqual(status["NIFTY IT"], "insufficient_history")
        self.assertEqual(status["NIFTY Auto"], "unavailable")
        missing = next(row for row in result["sectors"] if row["name"] == "NIFTY Auto")
        self.assertEqual(missing["error"], "fixture missing")
        self.assertIsNone(result["lagging_sector"])

    def test_no_shared_long_enough_history_fails_explicitly(self):
        with self.assertRaises(market_sectors.SectorDataError):
            market_sectors.analyze(
                {"NIFTY Bank": self.bars(100, 2)[:10]},
                self.bars(100, 1)[:10], {}, {}, self.settings)


if __name__ == "__main__":
    unittest.main()
