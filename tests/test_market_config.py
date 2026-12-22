import datetime
import io
import unittest
from contextlib import redirect_stderr

import market_config
from _load import load

timemachine = load("trader-timemachine", "timemachine")
news = load("trader-news", "news")
alerts = load("trader-alerts", "alerts")


class MarketProfiles(unittest.TestCase):
    def tearDown(self):
        market_config.configure({"market": "US"})

    def test_india_profile_and_published_calendar(self):
        cfg = market_config.configure({"market": "IN"})
        self.assertEqual((cfg["timezone"], cfg["open_time"], cfg["close_time"]),
                         ("Asia/Kolkata", "09:15", "15:30"))
        self.assertEqual(cfg["exchange"], "NSE")
        self.assertEqual(cfg["history_close_time"], "15:30")
        self.assertEqual((cfg["currency"], cfg["symbol_suffix"]), ("INR", ".NS"))
        self.assertEqual(market_config.base_symbol("RELIANCE.NS", cfg), "RELIANCE")
        with self.assertRaises(market_config.MarketConfigError):
            market_config.base_symbol("", cfg)
        self.assertEqual(cfg["flat_by"], "15:15")
        self.assertIsNone(market_config.session(datetime.date(2026, 12, 19), cfg))
        self.assertFalse(market_config.trading_day(datetime.date(2026, 1, 15), cfg)[0])
        ok, reason = market_config.trading_day(datetime.date(2026, 12, 15), cfg)
        self.assertTrue(ok)
        self.assertEqual(reason, "")

    def test_exchange_specific_settlement_and_special_session_calendars(self):
        expected_trading_days = {
            "2026-01-15", "2026-01-26", "2026-03-03", "2026-03-26",
            "2026-03-31", "2026-04-03", "2026-04-14", "2026-05-01",
            "2026-05-28", "2026-06-26", "2026-09-14", "2026-10-02",
            "2026-10-20", "2026-11-10", "2026-11-24", "2026-12-25",
        }
        expected_settlement_only_dates = {
            "2026-02-15", "2026-02-19", "2026-03-19", "2026-03-21",
            "2026-04-01", "2026-08-15", "2026-08-26", "2026-11-08",
        }
        settlement_only_days = (
            datetime.date(2026, 2, 19),
            datetime.date(2026, 3, 19),
            datetime.date(2026, 4, 1),
            datetime.date(2026, 8, 26),
        )
        special_day = datetime.date(2026, 11, 8)
        for exchange in ("NSE", "BSE"):
            cfg = market_config.configure({"market": "IN", "exchange": exchange})
            self.assertEqual(cfg["exchange_name"], exchange)
            self.assertEqual({d for d in cfg["holidays"] if d.startswith("2026")}, expected_trading_days)
            self.assertEqual(set(cfg["settlement_holidays"]) - expected_trading_days,
                             expected_settlement_only_dates)
            self.assertFalse(market_config.trading_day(datetime.date(2026, 1, 15), cfg)[0])
            for settlement_only in settlement_only_days:
                self.assertTrue(market_config.trading_day(settlement_only, cfg)[0])
                self.assertTrue(market_config.settlement_holiday(settlement_only, cfg))
                self.assertEqual(market_config.settlement_only_holiday(settlement_only, cfg),
                                 market_config.settlement_holiday(settlement_only, cfg))
            self.assertFalse(market_config.trading_day(special_day, cfg)[0])
            self.assertIsNone(market_config.session(special_day, cfg))
            self.assertEqual(market_config.special_session(special_day, cfg)["name"],
                             "Diwali Muhurat Trading")
        nse = market_config.configure({"market": "IN", "exchange": "NSE"})
        bse = market_config.configure({"market": "IN", "exchange": "BSE"})
        self.assertEqual(market_config.special_session(special_day, nse)["trading_open"], "14:20")
        self.assertEqual(market_config.special_session(special_day, bse)["trading_close"], "15:30")

    def test_unknown_indian_calendar_year_fails_closed(self):
        cfg = market_config.configure({"market": "IN"})
        day = datetime.date(2028, 1, 3)
        self.assertFalse(market_config.calendar_known(day, cfg))
        ok, reason = market_config.trading_day(day, cfg)
        self.assertFalse(ok)
        self.assertIn("refusing to assume a trading day", reason)
        self.assertIsNone(market_config.session(day, cfg))
        status = alerts.market_status(market_config.to_utc(
            datetime.datetime(2028, 1, 3, 10, 0), cfg))
        self.assertFalse(status["open"])
        self.assertIn("refusing to assume a trading day", status["calendar_note"])

    def test_unknown_year_refusal_names_the_fix(self):
        cfg = market_config.configure({"market": "IN"})
        note = market_config.calendar_note(datetime.date(2028, 1, 3), cfg)
        self.assertIn("not verified", note)
        self.assertIn("market_calendar_data.py", note)
        self.assertFalse(note.endswith("."), "tools append their own punctuation")

    def test_calendar_expiry_warns_in_the_last_month_only(self):
        cfg = market_config.configure({"market": "IN"})
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2026, 11, 20), cfg), "")
        # 2027 is verified (NSE/CMTR/78111), so December 2026 is quiet and December 2027 warns
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2026, 12, 17), cfg), "")
        warn = market_config.calendar_expiry_note(datetime.date(2027, 12, 17), cfg)
        self.assertTrue(warn.startswith("WARNING"))
        self.assertIn("1 Jan 2028", warn)
        # an unknown current year is already refused by calendar_note; no second message
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2028, 12, 20), cfg), "")
        # US falls back to weekdays rather than refusing, so it gets no expiry warning
        us = market_config.configure({"market": "US"})
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2026, 12, 17), us), "")

    def test_calendar_expiry_silent_when_next_year_is_verified(self):
        cfg = market_config.configure({"market": "IN", "holidays": {"2026-12-25": "Christmas",
                                                                    "2027-01-26": "Republic Day"}})
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2026, 12, 17), cfg), "")

    def test_india_intraday_tools_refuse_an_unverified_year(self):
        cfg = market_config.configure({"market": "IN"})
        status = alerts.market_status(market_config.to_utc(datetime.datetime(2028, 1, 3, 10, 0), cfg))
        self.assertFalse(status["open"])
        self.assertIn("not verified", status["reason"])
        dec = alerts.market_status(market_config.to_utc(datetime.datetime(2027, 12, 17, 10, 0), cfg))
        self.assertTrue(dec["calendar_expiry"].startswith("WARNING"), dec)

    def test_switching_an_existing_us_example_config_uses_india_defaults(self):
        market_config._NOTES_SHOWN.clear()
        err = io.StringIO()
        with redirect_stderr(err):
            cfg = market_config.configure({
                "market": "IN",
                "no_entries_before": "09:45",
                "no_entries_after": "15:30",
                "flat_by": "15:55",
                "broker": "alpaca",
            })
        # 09:45 is a valid India entry time and is kept; the values at or after the India close
        # and the US broker are replaced, each with a visible note
        self.assertEqual((cfg["no_entries_before"], cfg["no_entries_after"], cfg["flat_by"]),
                         ("09:45", "15:00", "15:15"))
        self.assertEqual(cfg["broker"], "ticket_only")
        notes = err.getvalue()
        self.assertNotIn("no_entries_before", notes)
        self.assertIn("no_entries_after 15:30", notes)
        self.assertIn("using 15:00", notes)
        self.assertIn("flat_by 15:55", notes)
        self.assertIn("using 15:15", notes)
        self.assertIn("broker 'alpaca'", notes)
        self.assertIn("using 'ticket_only'", notes)
        self.assertEqual(len(notes.strip().splitlines()), 3)

    def test_india_config_note_is_shown_once_per_process(self):
        market_config._NOTES_SHOWN.clear()
        err = io.StringIO()
        with redirect_stderr(err):
            market_config.configure({"market": "IN", "flat_by": "15:55"})
            market_config.configure({"market": "IN", "flat_by": "15:55"})
        self.assertEqual(err.getvalue().count("flat_by 15:55"), 1)

    def test_explicit_india_entry_time_is_honoured_silently(self):
        market_config._NOTES_SHOWN.clear()
        err = io.StringIO()
        with redirect_stderr(err):
            cfg = market_config.configure({"market": "IN", "no_entries_before": "09:45"})
        self.assertEqual(cfg["no_entries_before"], "09:45")
        self.assertEqual(err.getvalue(), "")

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
                             (555, 930, 930, 75))
            self.assertEqual(timemachine._until12({}), "15:15")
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

    def test_time_machine_accepts_available_nse_close_bars(self):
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
            self.assertEqual(len(bars), 75)
            self.assertEqual(bars[-1]["start"], "15:25")
            self.assertEqual(dropped["outside_hours"], 0)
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

    def test_alert_clock_marks_special_session_as_non_regular(self):
        cfg = market_config.configure({"market": "IN"})
        local = datetime.datetime(2026, 11, 8, 14, 30)
        status = alerts.market_status(market_config.to_utc(local, cfg))
        self.assertFalse(status["open"])
        self.assertIn("special session is not regular hours", status["reason"])
        self.assertEqual(status["special_session"]["name"], "Diwali Muhurat Trading")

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
            self.assertEqual(timemachine._until12({}), "15:20")
        finally:
            timemachine.configure_market({"market": "US"})

    def test_selectable_user_defined_risk_profiles_override_base_limits(self):
        cfg = market_config.configure({
            "market": "US",
            "max_daily_loss_usd": 150,
            "max_weekly_loss_usd": 0,
            "max_position_pct": 75,
            "risk_profile": "conservative",
            "risk_profiles": {
                "conservative": {"max_daily_loss_usd": 50, "max_position_pct": 25},
                "active": {"max_daily_loss_usd": 100},
            },
        })
        self.assertEqual(cfg["max_daily_loss_usd"], 50)
        self.assertEqual(cfg["max_position_pct"], 25)
        self.assertEqual(cfg["max_weekly_loss_usd"], 0)
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"risk_profile": "missing", "risk_profiles": {}})
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"risk_profile": "bad", "risk_profiles": {"bad": {"broker": "live"}}})

    def test_invalid_market_and_clock_are_rejected(self):
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "UK"})
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "IN", "open_time": "9:15"})
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "IN", "exchange": "MCX"})
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "IN", "exchange": []})


class StaleClose(unittest.TestCase):
    def setUp(self):
        self.old = market_config.current()
        market_config.configure({"market": "IN"})

    def tearDown(self):
        market_config.configure(self.old)

    def test_missing_close_after_the_session_is_flagged(self):
        # 00:12 IST Thursday 17 Dec 2026: Wednesday's session has closed.
        now = datetime.datetime(2026, 12, 16, 18, 42, tzinfo=datetime.timezone.utc)
        self.assertEqual(market_config.last_completed_session(now), datetime.date(2026, 12, 16))
        note = market_config.stale_close_note(datetime.date(2026, 12, 15), now)
        self.assertIn("STALE", note)
        self.assertIn("2026-12-16", note)
        self.assertEqual(market_config.stale_close_note(datetime.date(2026, 12, 16), now), "")

    def test_during_the_session_yesterday_is_the_latest(self):
        now = datetime.datetime(2026, 12, 16, 6, 0, tzinfo=datetime.timezone.utc)   # 11:30 IST
        self.assertEqual(market_config.last_completed_session(now), datetime.date(2026, 12, 15))
        self.assertEqual(market_config.stale_close_note(datetime.date(2026, 12, 15), now), "")

    def test_weekend_points_back_to_friday(self):
        now = datetime.datetime(2026, 12, 19, 6, 0, tzinfo=datetime.timezone.utc)   # Saturday
        self.assertEqual(market_config.last_completed_session(now), datetime.date(2026, 12, 18))

    def test_unverified_calendar_year_never_guesses(self):
        now = datetime.datetime(2028, 1, 4, 12, 0, tzinfo=datetime.timezone.utc)
        self.assertIsNone(market_config.last_completed_session(now))
        self.assertEqual(market_config.stale_close_note(datetime.date(2027, 12, 31), now), "")


class BundledPath(unittest.TestCase):
    def test_relative_bundled_file_resolves_from_another_folder(self):
        import os
        import tempfile
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as elsewhere:
            os.chdir(elsewhere)
            try:
                found = market_config.bundled_path("trader-scanner/nse_nifty50.csv")
                self.assertTrue(os.path.isabs(found) and os.path.isfile(found))
                # a file present in the working folder wins over the bundled copy
                os.makedirs("trader-scanner")
                with open(os.path.join("trader-scanner", "nse_nifty50.csv"), "w") as fh:
                    fh.write("Symbol\nTCS\n")
                self.assertEqual(market_config.bundled_path("trader-scanner/nse_nifty50.csv"),
                                 "trader-scanner/nse_nifty50.csv")
                # unknown paths and empty values are returned unchanged
                self.assertEqual(market_config.bundled_path("trader/missing.csv"), "trader/missing.csv")
                self.assertIsNone(market_config.bundled_path(None))
            finally:
                os.chdir(here)


class Clock(unittest.TestCase):
    def test_india_uses_24_hour_and_us_keeps_am_pm(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            self.assertEqual(market_config.clock(9, 35), "09:35")
            self.assertEqual(market_config.clock(15, 0), "15:00")
            market_config.configure({"market": "US"})
            self.assertEqual(market_config.clock(9, 35), "9:35 AM")
            self.assertEqual(market_config.clock(15, 0), "3:00 PM")
            self.assertEqual(market_config.clock(12, 5), "12:05 PM")
        finally:
            market_config.configure(old)

    def test_time_machine_reads_both_styles_back(self):
        tm = load("trader-timemachine", "timemachine")
        self.assertEqual(tm.parse_clock("09:35", "entry"), 9 * 60 + 35)
        self.assertEqual(tm.parse_clock("9:35 AM", "entry"), 9 * 60 + 35)
        self.assertEqual(tm.parse_clock("13:35", "entry"), 13 * 60 + 35)
        self.assertEqual(tm.parse_clock("3:55", "entry"), 15 * 60 + 55)   # bare 1-8 o'clock still means p.m.
        self.assertEqual(tm.parse_clock("08:30", "entry"), 8 * 60 + 30)   # but a zero-padded hour is literal


if __name__ == "__main__":
    unittest.main()


class Calendar2027(unittest.TestCase):
    """NSE 2027 holidays from NSE/CMTR/78111 and the 24/25 Dec 2026 sessions."""

    def setUp(self):
        self.cfg = market_config.configure({"market": "IN", "exchange": "NSE"})

    def test_republic_day_blocked_and_the_next_day_open(self):
        self.assertFalse(market_config.trading_day(datetime.date(2027, 1, 26), self.cfg)[0])
        ok, note = market_config.trading_day(datetime.date(2027, 1, 27), self.cfg)
        self.assertTrue(ok)
        self.assertEqual(note, "")
        self.assertIsNotNone(market_config.session(datetime.date(2027, 1, 27), self.cfg))

    def test_2027_no_longer_warns_or_refuses(self):
        self.assertEqual(market_config.calendar_note(datetime.date(2027, 3, 1), self.cfg), "")
        self.assertEqual(market_config.calendar_expiry_note(datetime.date(2026, 12, 23), self.cfg), "")

    def test_christmas_2026_closed_and_christmas_eve_normal(self):
        ok, reason = market_config.trading_day(datetime.date(2026, 12, 25), self.cfg)
        self.assertFalse(ok)
        self.assertIn("Christmas", reason)
        hours = market_config.session(datetime.date(2026, 12, 24), self.cfg)
        self.assertEqual((hours[0].strftime("%H:%M"), hours[1].strftime("%H:%M")), ("09:15", "15:30"))
        self.assertIsNone(market_config.early_close(datetime.date(2026, 12, 24), self.cfg))

    def test_muhurat_day_is_special_not_normal(self):
        day = datetime.date(2027, 10, 29)
        ok, reason = market_config.trading_day(day, self.cfg)
        self.assertFalse(ok)
        self.assertIsNone(market_config.session(day, self.cfg))
        self.assertIn("SPECIAL SESSION", reason)
        self.assertIn("timings TBA", reason)
        self.assertIn("not a normal trading day", reason)
