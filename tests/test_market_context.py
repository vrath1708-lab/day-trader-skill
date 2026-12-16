import datetime
import json
import os
import tempfile
import unittest

import market_config
import market_context

DT = datetime.datetime


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = market_config.current()
        self.config = market_config.configure({"market": "IN"})
        self.settings = self.config["trade_scoring"]["context"]
        self.now = DT(2026, 12, 15, 6, 0)            # 11:30 IST

    def tearDown(self):
        market_config.configure(self.old)

    def write(self, name, doc):
        path = os.path.join(self.d, name)
        with open(path, "w", encoding="utf-8") as stream:
            if isinstance(doc, str):
                stream.write(doc)
            else:
                json.dump(doc, stream)
        return path

    def sectors(self, end="2026-12-12", observed=4, pct=75.0):
        return self.write("swing.json", {"sector_rotation": {
            "observation_end": end,
            "industry_breadth": [{"industry": "Information Technology", "observed": observed,
                                  "above_ema_pct": pct, "members_in_selected_universe": 5,
                                  "above_ema_period": 20}]}})

    def news(self, items=(), checked="2026-12-15T05:00:00+00:00", tickers=("INFY", "TCS"), seen=True,
             name="news.json"):
        doc = {"checked": checked, "hours": 48, "include_seen": seen, "items": list(items)}
        if tickers is not None:
            doc["tickers"] = list(tickers)
        return self.write(name, doc)


class Industry(ContextTest):
    def test_industry_map_reads_symbol_and_industry_columns(self):
        path = self.write("u.csv", "Company Name,Industry,Symbol\nInfosys,Information Technology,INFY\n"
                                   "TCS,Information Technology,TCS.NS\nNo Industry,,NOPE\n")
        self.assertEqual(market_context.industry_map(path, self.config),
                         {"INFY": "Information Technology", "TCS": "Information Technology"})
        self.assertEqual(market_context.industry_map(path, self.config, ["INFY"]),
                         {"INFY": "Information Technology"})
        self.assertEqual(market_context.industry_map(self.write("plain.csv", "Symbol\nINFY\n")), {})
        conflict = self.write("c.csv", "Industry,Symbol\nIT,INFY\nBanks,INFY\n")
        with self.assertRaisesRegex(market_context.ContextError, "conflicts"):
            market_context.industry_map(conflict, self.config)

    def test_breadth_component_and_its_reasons_for_leaving_out(self):
        industries = {"INFY": "Information Technology", "HDFCBANK": "Financial Services"}
        sectors = market_context.load_sectors(self.sectors(), datetime.date(2026, 12, 15), self.settings)
        value, detail = market_context.industry_component("INFY", industries, sectors, self.settings)
        self.assertEqual((value, detail["status"], detail["observed"]), (75.0, "ok", 4))
        self.assertEqual(market_context.industry_component("HDFCBANK", industries, sectors, self.settings)[1]
                         ["status"], "industry_not_in_file")
        self.assertEqual(market_context.industry_component("SBIN", industries, sectors, self.settings)[1]
                         ["status"], "no_industry")
        thin = market_context.load_sectors(self.sectors(observed=2), datetime.date(2026, 12, 15), self.settings)
        self.assertEqual(market_context.industry_component("INFY", industries, thin, self.settings),
                         (None, market_context.industry_component("INFY", industries, thin, self.settings)[1]))
        self.assertEqual(market_context.industry_component("INFY", industries, thin, self.settings)[1]["status"],
                         "too_few_observed")
        stale = market_context.load_sectors(self.sectors(end="2026-12-01"), datetime.date(2026, 12, 15),
                                            self.settings)
        self.assertTrue(stale["stale"])
        self.assertEqual(market_context.industry_component("INFY", industries, stale, self.settings)[0], None)
        self.assertEqual(market_context.industry_component("INFY", industries, None, self.settings), (None, None))

    def test_sector_file_after_the_scan_date_or_without_breadth_is_refused(self):
        with self.assertRaisesRegex(market_context.ContextError, "look ahead"):
            market_context.load_sectors(self.sectors(end="2026-12-16"), datetime.date(2026, 12, 15),
                                        self.settings)
        with self.assertRaisesRegex(market_context.ContextError, "sector-rotation"):
            market_context.load_sectors(self.write("x.json", {"candidates": []}),
                                        datetime.date(2026, 12, 15), self.settings)


class Events(ContextTest):
    ITEM = {"symbol": "INFY", "touches": ["INFY"], "tags": ["earnings"],
            "announcement_categories": ["board_meeting"], "title": "Board meeting to consider results",
            "published_at": "2026-12-14T09:00:00+00:00"}

    def test_lowest_configured_label_wins_inside_the_window(self):
        news = market_context.load_news(self.news([self.ITEM]), self.now, self.settings, self.config)
        value, detail = market_context.event_component("INFY", news, self.now, self.settings)
        self.assertEqual(value, 50.0)
        self.assertEqual(detail["scored_labels"], {"board_meeting": 60, "earnings": 50})
        self.assertEqual(detail["items"], 1)
        quiet = market_context.event_component("TCS", news, self.now, self.settings)
        self.assertEqual((quiet[0], quiet[1]["items"]), (100.0, 0))
        missing = market_context.event_component("SBIN", news, self.now, self.settings)
        self.assertEqual((missing[0], missing[1]["status"]), (None, "not_checked"))

    def test_old_future_undated_and_unscored_items(self):
        old = dict(self.ITEM, published_at="2026-12-10T09:00:00+00:00")
        future = dict(self.ITEM, published_at="2026-12-15T07:00:00+00:00")
        undated = dict(self.ITEM, published_at=None, time=None)
        plain = dict(self.ITEM, tags=["people"], announcement_categories=[])
        news = market_context.load_news(self.news([old, future, undated, plain]), self.now,
                                        self.settings, self.config)
        value, detail = market_context.event_component("INFY", news, self.now, self.settings)
        self.assertEqual((value, detail["items"], detail["labels"]), (100.0, 1, ["people"]))
        self.assertEqual(detail["undated_items_ignored"], 1)

    def test_unusable_news_files_are_reported_not_guessed(self):
        for path, reason in ((self.news(tickers=None, name="a.json"), "tickers it checked"),
                             (self.news(seen=False, name="b.json"), "--all"),
                             (self.news(checked="2026-12-13T05:00:00+00:00", name="c.json"), "hours ago")):
            news = market_context.load_news(path, self.now, self.settings, self.config)
            value, detail = market_context.event_component("INFY", news, self.now, self.settings)
            self.assertIsNone(value)
            self.assertEqual(detail["status"], "unusable")
            self.assertIn(reason, detail["reason"])
        with self.assertRaisesRegex(market_context.ContextError, "look ahead"):
            market_context.load_news(self.news(checked="2026-12-15T07:00:00+00:00"), self.now,
                                     self.settings, self.config)
        with self.assertRaisesRegex(market_context.ContextError, "not news.py"):
            market_context.load_news(self.write("bad.json", {"hits": []}), self.now, self.settings)


class Config(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_context_settings_merge_and_are_checked(self):
        cfg = market_config.configure({"market": "IN", "trade_scoring": {"context": {
            "news_max_age_hours": 12, "event_risk_scores": {"halt": 0}}}})
        context = cfg["trade_scoring"]["context"]
        self.assertEqual((context["news_max_age_hours"], context["event_window_hours"]), (12, 48))
        self.assertEqual(context["event_risk_scores"], {"halt": 0})
        for bad in ({"event_risk_scores": {"halt": 150}}, {"event_window_hours": 0},
                    {"event_risk_scores": []}, {"unknown": 1}):
            with self.assertRaises(market_config.MarketConfigError):
                market_config.configure({"market": "IN", "trade_scoring": {"context": bad}})


if __name__ == "__main__":
    unittest.main()
