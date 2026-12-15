import datetime
import unittest

import market_config
from _load import load

timemachine = load("trader-timemachine", "timemachine")
news = load("trader-news", "news")
alerts = load("trader-alerts", "alerts")


class MarketProfiles(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_india_profile_and_weekday_fallback(self):
        cfg = market_config.configure({"market": "IN"})
        self.assertEqual((cfg["timezone"], cfg["open_time"], cfg["close_time"]),
                         ("Asia/Kolkata", "09:15", "15:30"))
        self.assertEqual(cfg["history_close_time"], "15:15")
        self.assertEqual((cfg["currency"], cfg["symbol_suffix"]), ("INR", ".NS"))
        self.assertEqual(market_config.base_symbol("RELIANCE.NS", cfg), "RELIANCE")
        with self.assertRaises(market_config.MarketConfigError):
            market_config.base_symbol("", cfg)
        self.assertEqual(cfg["flat_by"], "15:15")
        self.assertIsNone(market_config.session(datetime.date(2026, 12, 19), cfg))
        ok, reason = market_config.trading_day(datetime.date(2026, 12, 15), cfg)
        self.assertTrue(ok)
        self.assertIn("using weekdays only", reason)

    def test_switching_an_existing_us_example_config_uses_india_defaults(self):
        cfg = market_config.configure({
            "market": "IN",
            "no_entries_before": "09:45",
            "no_entries_after": "15:30",
            "flat_by": "15:55",
            "broker": "alpaca",
        })
        self.assertEqual((cfg["no_entries_before"], cfg["no_entries_after"], cfg["flat_by"]),
                         ("09:30", "15:00", "15:15"))
        self.assertEqual(cfg["broker"], "ticket_only")

    def test_us_profile_keeps_dst_and_calendar(self):
        cfg = market_config.configure({"market": "US"})
        before = datetime.datetime(2026, 3, 8, 6, 59)
        after = datetime.datetime(2026, 3, 8, 7, 0)
        self.assertEqual(market_config.utc_offset_hours(before, cfg), -5)
        self.assertEqual(market_config.utc_offset_hours(after, cfg), -4)
        self.assertEqual(market_config.session(datetime.date(2026, 10, 19), cfg),
                         (datetime.time(9, 30), datetime.time(16, 0)))

    def test_india_timezone_conversion(self):
        cfg = market_config.configure({"market": "IN"})
        utc = datetime.datetime(2026, 12, 15, 3, 45)
        local = market_config.to_local(utc, cfg)
        self.assertEqual(local, datetime.datetime(2026, 12, 15, 9, 15))
        self.assertEqual(market_config.to_utc(local, cfg), utc)

    def test_indian_session_is_used_by_time_machine_and_yahoo_symbols(self):
        try:
            cfg = timemachine.configure_market({"market": "IN"})
            self.assertEqual((timemachine.OPEN_MIN, timemachine.CLOSE_MIN,
                              timemachine.HISTORY_CLOSE_MIN, timemachine.SESSION_BARS),
                             (555, 930, 915, 72))
            self.assertEqual(timemachine._until12({}), "3:15 PM")
            self.assertEqual(timemachine.parse_now("2026-10-19 09:15"),
                             datetime.datetime(2026, 10, 19, 3, 45))
            self.assertEqual(timemachine.chart_url("reliance"),
                             "https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS"
                             "?range=60d&interval=5m")
            self.assertTrue(timemachine.chart_symbol_matches("RELIANCE", "RELIANCE.NS"))
            self.assertEqual(news.yahoo_symbol("RELIANCE"), "RELIANCE.NS")
            self.assertEqual(cfg["flat_by"], "15:15")
        finally:
            timemachine.configure_market({"market": "US"})

    def test_time_machine_trims_unavailable_nse_close_bars(self):
        try:
            timemachine.configure_market({"market": "IN"})
            start = datetime.datetime(2026, 10, 19, 9, 15)
            timestamps = []
            for slot in range(75):
                local = start + datetime.timedelta(minutes=5 * slot)
                utc = market_config.to_utc(local)
                timestamps.append(int((utc - datetime.datetime(1970, 1, 1)).total_seconds()))
            series = {"meta": {"dataGranularity": "5m"},
                      "timestamp": timestamps,
                      "indicators": {"quote": [{"open": [100.0] * 75, "high": [101.0] * 75,
                                                "low": [99.0] * 75, "close": [100.0] * 75,
                                                "volume": [1] * 75}]}}
            now = datetime.datetime(2026, 10, 19, 10, 0)
            _, bars, dropped = timemachine.parse_bars(series, now)
            self.assertEqual(len(bars), 72)
            self.assertEqual(bars[-1]["start"], "15:10")
            self.assertEqual(dropped["outside_hours"], 3)
        finally:
            timemachine.configure_market({"market": "US"})

    def test_indian_session_edges_and_weekend(self):
        cfg = market_config.configure({"market": "IN"})
        before = datetime.datetime(2026, 10, 19, 9, 14)
        after = datetime.datetime(2026, 10, 19, 15, 30)
        weekend = datetime.datetime(2026, 10, 24, 10, 0)
        self.assertEqual(alerts.market_status(market_config.to_utc(before, cfg))["reason"],
                         "before the open")
        self.assertEqual(alerts.market_status(market_config.to_utc(after, cfg))["reason"],
                         "after the close")
        self.assertEqual(alerts.market_status(market_config.to_utc(weekend, cfg))["reason"],
                         "weekend")

    def test_configurable_flatten_offset_and_currency_format(self):
        cfg = market_config.configure({
            "market": "IN",
            "flatten_minutes_before_close": 10,
        })
        self.assertEqual(cfg["flat_by"], "15:20")
        self.assertEqual(market_config.format_money(123456.78, cfg), "INR 1,23,456.78")
        self.assertEqual(market_config.format_money(123456.78, cfg, decimals=0), "INR 1,23,457")
        try:
            timemachine.configure_market(dict(cfg))
            self.assertEqual(timemachine._until12({}), "3:15 PM")
        finally:
            timemachine.configure_market({"market": "US"})

    def test_invalid_market_and_clock_are_rejected(self):
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "UK"})
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "IN", "open_time": "9:15"})


if __name__ == "__main__":
    unittest.main()
