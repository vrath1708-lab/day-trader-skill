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

    def test_2027_is_not_claimed(self):
        # No official 2027 list was available offline on 17 Dec 2026; the tools
        # must keep refusing 2027 until one is added from the circulars.
        for cal in data.INDIA_CALENDARS.values():
            self.assertNotIn(2027, cal["calendar_years"])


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
        c["holidays"]["2027-01-26"] = "Republic Day"
        self.assertTrue(any("outside calendar_years" in p for p in data.validate_calendar(c)))

    def test_claimed_year_without_dates_or_sources_is_caught(self):
        c = self.cal()
        c["calendar_years"] = (2026, 2027)
        problems = data.validate_calendar(c)
        self.assertTrue(any("none listed for 2027" in p for p in problems))
        self.assertTrue(any("no trading-holiday source recorded for 2027" in p for p in problems))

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
