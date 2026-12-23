"""The bundled NSE/BSE holiday data passes the format checks, and a bad file fails them."""

import ast
import copy
import os
import runpy
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import market_calendar_data as data  # noqa: E402

SOURCE = os.path.join(ROOT, "market_calendar_data.py")
TEMPLATE = os.path.join(ROOT, "docs", "holidays_TEMPLATE.py")


def holiday_dicts():
    """Each _TRADING_HOLIDAYS_YYYY / _SETTLEMENT_HOLIDAYS_YYYY literal, keys in source order."""
    tree = ast.parse(open(SOURCE, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            name = node.targets[0].id
            if "HOLIDAYS_" in name:
                yield name, [k.value for k in node.value.keys]


class BundledData(unittest.TestCase):
    def test_every_exchange_calendar_is_clean(self):
        for name, cal in data.INDIA_CALENDARS.items():
            with self.subTest(exchange=name):
                self.assertEqual(data.validate_calendar(cal), [])

    def test_source_dicts_are_sorted_without_duplicates(self):
        found = list(holiday_dicts())
        self.assertTrue(found)
        for name, keys in found:
            with self.subTest(dict=name):
                self.assertEqual(len(keys), len(set(keys)), "duplicate date in %s" % name)
                self.assertEqual(keys, sorted(keys), "%s is not in date order" % name)
                year = name.rsplit("_", 1)[1]
                self.assertTrue(all(k.startswith(year + "-") for k in keys),
                                "%s holds a date from another year" % name)

    def test_2027_nse_list_matches_the_circular(self):
        # NSE/CMTR/78111 and NSE/FAOP/78112 (22 Dec 2026), checked against the PDFs on 23 Dec 2026
        expected = {"2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14",
                    "2027-04-15", "2027-04-19", "2027-05-17", "2027-06-16", "2027-10-29"}
        nse = data.INDIA_CALENDARS["NSE"]
        self.assertIn(2027, nse["calendar_years"])
        self.assertEqual({d for d in nse["holidays"] if d.startswith("2027")}, expected)
        import datetime
        for day in expected:
            self.assertLess(datetime.date.fromisoformat(day).weekday(), 5, day)
        self.assertIn("78111", " ".join(nse["calendar_sources"]["2027"]["trading"]))
        self.assertIn("78112", " ".join(nse["calendar_sources"]["2027"]["trading"]))
        self.assertNotIn("not fetched", nse["calendar_sources"]["2027"]["verified_by"])

    def test_bse_2027_stays_unclaimed_until_a_bse_source_is_added(self):
        # Only an NSE circular was supplied; BSE keeps refusing 2027 (OVERNIGHT3/DECISIONS.md)
        self.assertNotIn(2027, data.INDIA_CALENDARS["BSE"]["calendar_years"])

    def test_2028_is_not_claimed(self):
        for cal in data.INDIA_CALENDARS.values():
            self.assertNotIn(2028, cal["calendar_years"])


class Validator(unittest.TestCase):
    def cal(self):
        return copy.deepcopy(data.INDIA_CALENDARS["NSE"])

    def test_weekend_trading_holiday_is_caught(self):
        c = self.cal()
        c["holidays"]["2026-01-17"] = "Saturday by mistake"
        self.assertTrue(any("weekend" in p for p in data.validate_calendar(c)))

    def test_weekend_settlement_holiday_is_allowed(self):
        c = self.cal()
        c["settlement_holidays"]["2026-01-17"] = "Bank holiday"
        self.assertEqual(data.validate_calendar(c), [])

    def test_wrong_year_is_caught(self):
        c = self.cal()
        c["holidays"]["2028-01-26"] = "Republic Day"
        self.assertTrue(any("outside calendar_years" in p for p in data.validate_calendar(c)))

    def test_claimed_year_without_dates_or_sources_is_caught(self):
        c = self.cal()
        c["calendar_years"] = (2026, 2027, 2028)
        problems = data.validate_calendar(c)
        self.assertTrue(any("none listed for 2028" in p for p in problems))
        self.assertTrue(any("no trading-holiday source recorded for 2028" in p for p in problems))

    def test_bad_date_text_is_caught(self):
        c = self.cal()
        c["holidays"]["2026-1-27"] = "Sloppy"
        c["holidays"]["2026-02-30"] = "No such day"
        problems = data.validate_calendar(c)
        self.assertEqual(sum("not an ISO date" in p for p in problems), 2)

    def test_unnamed_holiday_is_caught(self):
        c = self.cal()
        c["holidays"]["2026-01-27"] = " "
        self.assertTrue(any("has no name" in p for p in data.validate_calendar(c)))


class Template(unittest.TestCase):
    def test_template_is_empty_and_not_imported(self):
        t = runpy.run_path(TEMPLATE)
        self.assertIsNone(t["YEAR"])
        self.assertEqual(t["TRADING_HOLIDAYS"], {})
        self.assertIn("TODO", open(TEMPLATE, encoding="utf-8").read())
        for path in (SOURCE, os.path.join(ROOT, "market_config.py")):
            self.assertNotIn("holidays_TEMPLATE", open(path, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
