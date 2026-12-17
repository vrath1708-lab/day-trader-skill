import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import FIX, load
import market_config

news = load("trader-news", "news")
DIR = os.path.join(FIX, "trader-news")
NOW = "2026-10-14T00:00:00+00:00"


def raw(name):
    with open(os.path.join(DIR, name), "rb") as fh:
        return fh.read()


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = news.main(args)
    return code, out.getvalue(), err.getvalue()


class Feeds(unittest.TestCase):
    def test_yahoo_rss(self):
        items = news.parse_rss(raw("yahoo-AAPL.xml"), "AAPL")
        self.assertEqual(len(items), 6)
        first = items[0]
        self.assertEqual(first["title"], "Apple may have a way to dominate the smart home space")
        self.assertEqual(first["time"], datetime.datetime(2026, 10, 13, 19, 46, 52,
                                                          tzinfo=datetime.timezone.utc))
        self.assertTrue(first["link"].startswith("https://finance.yahoo.com/"))
        self.assertTrue(first["id"].startswith("rss:"))

    def test_sec_atom_8k(self):
        items = news.parse_sec_atom(raw("sec-8-K-0000320193.xml"), "AAPL")
        self.assertEqual([i["form"] for i in items], ["8-K/A", "8-K", "8-K"])
        earn = items[1]
        self.assertEqual(earn["items"], ["2.02", "9.01"])
        self.assertTrue(earn["important"])
        self.assertEqual(earn["title"], "Apple Inc. filed a 8-K: earnings results")
        self.assertEqual(earn["id"], "sec:0000320193-26-000018")
        self.assertIn("000032019326000018", earn["link"])
        # 16:30:28 New York time is 20:30:28 UTC
        self.assertEqual(earn["time"].isoformat(), "2026-07-30T20:30:28+00:00")
        self.assertEqual(items[0]["title"], "Apple Inc. filed a 8-K/A: director or officer change")

    def test_times(self):
        self.assertEqual(news.parse_time("Tue, 13 Oct 2026 20:02:03 +0000").hour, 20)
        self.assertEqual(news.parse_time("2026-09-01T16:30:35-04:00").hour, 20)
        self.assertIsNone(news.parse_time("soon"))

    def test_yahoo_symbols(self):
        self.assertEqual(news.yahoo_symbol("BRK.B"), "BRK-B")

    def test_yahoo_url_uses_the_configured_market_locale(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            self.assertEqual(
                news.yahoo_url("RELIANCE"),
                "https://feeds.finance.yahoo.com/rss/2.0/headline?"
                "s=RELIANCE.NS&region=IN&lang=en-IN")
        finally:
            market_config.configure(old)

    def test_nse_announcements_are_matched_to_watched_company_names(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            errors = []
            names = news.nse_company_names({"INFY": None}, errors)
            items = news.parse_nse_announcements(
                raw("nse-announcements.xml"), {"INFY": None}, names)
        finally:
            market_config.configure(old)
        self.assertEqual(errors, [])
        self.assertEqual(names["INFY"], "Infosys Ltd.")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["ticker"], "INFY")
        self.assertEqual(item["source"], "NSE")
        self.assertEqual(item["symbol"], "INFY")
        self.assertEqual(item["company"], "Infosys Ltd.")
        self.assertEqual(item["exchange"], "NSE")
        self.assertIn("board_meeting", item["announcement_categories"])
        self.assertIn("Board Meeting", item["title"])
        self.assertEqual(item["time"].isoformat(), "2026-12-15T10:03:43+00:00")
        self.assertTrue(item["link"].startswith("https://nsearchives.nseindia.in/"))

    def test_bse_announcements_are_matched_and_normalized(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            errors = []
            names = news.nse_company_names({"RELIANCE": None}, errors)
            retrieved_at = datetime.datetime(2026, 12, 15, 20, 0,
                                             tzinfo=datetime.timezone.utc)
            items = news.parse_bse_announcements(
                raw("bse-announcements.xml"), {"RELIANCE": None}, names,
                retrieved_at=retrieved_at, errors=errors)
        finally:
            market_config.configure(old)
        self.assertEqual(errors, [])
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["ticker"], "RELIANCE")
        self.assertEqual(item["symbol"], "RELIANCE")
        self.assertEqual(item["company"], "Reliance Industries Ltd.")
        self.assertEqual(item["exchange"], "BSE")
        self.assertEqual(item["scrip_code"], "732573")
        self.assertEqual(item["published_at"].isoformat(), "2026-12-15T13:45:56+00:00")
        self.assertEqual(item["published_at_raw"], "15-Dec-2026 19:15:56")
        self.assertEqual(item["retrieved_at"], retrieved_at)
        self.assertIn("Asia/Kolkata (assumed", item["publication_timezone"])
        self.assertEqual(item["source_url"], item["link"])
        self.assertTrue(item["source_verified"])
        self.assertEqual(item["original_headline"], "Reliance Industries Ltd (732573)")
        self.assertIn("maturity proceeds", item["original_content"])
        self.assertEqual(item["announcement_category"], "other_corporate")
        serialized = news._json_ready(items)[0]
        self.assertEqual(serialized["published_at"], "2026-12-15T13:45:56+00:00")
        self.assertEqual(serialized["retrieved_at"], retrieved_at.isoformat())
        self.assertEqual(serialized["source_references"][0]["exchange"], "BSE")

    def test_bse_parser_rejects_non_exchange_attachment_links(self):
        xml = b"""<rss><channel><title>BSE - Latest Corporate Announcements</title>
        <item><title>Reliance Industries Ltd (500325)</title>
        <link>https://example.invalid/notice.pdf</link><scripcode>500325</scripcode>
        <description>Board meeting intimation</description>
        <pubDate>15-Dec-2026 19:15:56</pubDate></item></channel></rss>"""
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            errors = []
            items = news.parse_bse_announcements(
                xml, {"RELIANCE": None}, {"RELIANCE": "Reliance Industries Ltd."},
                errors=errors)
        finally:
            market_config.configure(old)
        self.assertEqual(items, [])
        self.assertTrue(any("untrusted attachment links (1)" in error for error in errors))

    def test_bse_empty_rss_channel_is_a_valid_no_announcements_result(self):
        xml = b"""<rss><channel><title>BSE - Latest Corporate Announcements</title>
        </channel></rss>"""
        errors = []
        items = news.parse_bse_announcements(
            xml, {"RELIANCE": None}, {"RELIANCE": "Reliance Industries Ltd."},
            errors=errors)
        self.assertEqual(items, [])
        self.assertEqual(errors, [])

    def test_announcement_category_labels_are_explicit_keyword_inferences(self):
        cases = {
            "results": "Unaudited financial results for the quarter",
            "board_meeting": "Meeting of the Board of Directors scheduled",
            "dividend": "Recommendation of final dividend",
            "stock_split": "Sub-division of equity shares",
            "bonus_issue": "Issue of bonus shares",
            "merger_acquisition": "Scheme of amalgamation with the subsidiary",
            "fundraising": "Qualified institutions placement",
            "insider_promoter_disclosure": "Promoter shareholding pattern disclosure",
            "material_development": "Intimation under Regulation 30",
        }
        for expected, text in cases.items():
            with self.subTest(category=expected):
                self.assertIn(expected, news.classify_announcement("", text))

    def test_india_collect_uses_the_bse_feed(self):
        class NoYahooFetcher(news.Fetcher):
            def get(self, url, name, sec=False):
                if name.startswith("yahoo-"):
                    return b"<rss><channel /></rss>"
                return super().get(url, name, sec)

        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            errors = []
            items = news.collect(NoYahooFetcher(offline=DIR), {"RELIANCE": None}, {},
                                 sec=True, errors=errors)
        finally:
            market_config.configure(old)
        self.assertTrue(any(item["source"] == "BSE" and item["ticker"] == "RELIANCE"
                            for item in items))
        self.assertFalse(any(error.startswith("BSE announcements:") for error in errors))
        self.assertTrue(any("BSE announcements are also enabled" in error for error in errors))

    def test_india_collect_uses_nse_feed_without_sec_requests(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            errors = []
            items = news.collect(news.Fetcher(offline=DIR), {"INFY": None}, {},
                                 sec=True, errors=errors)
        finally:
            market_config.configure(old)
        self.assertTrue(any(item["source"] == "NSE" and item["ticker"] == "INFY"
                            for item in items))
        self.assertTrue(any("SEC filings skipped for market=IN" in error for error in errors))
        self.assertFalse(any("SEC ticker list" in error for error in errors))


class Tagging(unittest.TestCase):
    def test_touches_and_tags(self):
        items = news.parse_rss(raw("yahoo-KO.xml"), "KO")
        watch = {"KO": "Coca-Cola", "CVX": "Chevron", "AAPL": "Apple"}
        news.tag(items, watch)
        by = {i["title"][:20]: i for i in items}
        chevron = by["Coca-Cola or Chevron"]
        self.assertEqual(chevron["touches"], ["CVX", "KO"])
        self.assertIn("capital", chevron["tags"])  # dividend
        self.assertEqual(by["Is Coca-Cola (KO) St"]["touches"], ["KO"])

    def test_earnings_filings_are_tagged(self):
        items = news.tag(news.parse_sec_atom(raw("sec-8-K-0000021344.xml"), "KO"), {"KO": None})
        self.assertEqual(items[0]["tags"][0], "earnings")
        self.assertFalse(items[1]["important"])  # 8.01 other events

    def test_dedupe_merges_the_same_story(self):
        a = news.parse_rss(raw("yahoo-AAPL.xml"), "AAPL")
        b = news.parse_rss(raw("yahoo-AAPL.xml"), "GOOGL")
        items = news.dedupe(news.tag(a + b, {"AAPL": None, "GOOGL": None}))
        self.assertEqual(len(items), 6)
        self.assertEqual(items[0]["touches"], ["AAPL", "GOOGL"])

    def test_dedupe_merges_cross_exchange_announcements_without_losing_sources(self):
        old = market_config.current()
        try:
            market_config.configure({"market": "IN"})
            bse_items = news.parse_bse_announcements(
                raw("bse-announcements.xml"), {"RELIANCE": None},
                {"RELIANCE": "Reliance Industries Ltd."})
        finally:
            market_config.configure(old)
        bse_item = bse_items[0]
        nse_item = dict(bse_item)
        nse_item.update({
            "id": "nse:duplicate-announcement",
            "source_ids": ["nse:duplicate-announcement"],
            "source": "NSE",
            "exchange": "NSE",
            "source_url": "https://nsearchives.nseindia.in/content/duplicate.xml",
            "feed_url": news.NSE_ANNOUNCEMENTS,
            "source_references": [{
                "exchange": "NSE",
                "source_url": "https://nsearchives.nseindia.in/content/duplicate.xml",
                "feed_url": news.NSE_ANNOUNCEMENTS,
            }],
            "source_exchanges": ["NSE"],
        })
        merged = news.dedupe(news.tag(
            [bse_item, nse_item], {"RELIANCE": "Reliance Industries Ltd."}))
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source_exchanges"], ["BSE", "NSE"])
        self.assertEqual(
            {ref["exchange"] for ref in merged[0]["source_references"]}, {"BSE", "NSE"})
        now = bse_item["time"] + datetime.timedelta(minutes=5)
        previously_seen = {news.fingerprint(nse_item): now.isoformat()}
        self.assertEqual(news.select(merged, {"seen": previously_seen}, now), [])
        state = {}
        news.remember(merged, state, now)
        self.assertIn(news.fingerprint(bse_item), state["seen"])
        self.assertIn(news.fingerprint(nse_item), state["seen"])


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state", "news.json")
        self.base = ["--offline", DIR, "--state", self.state, "--now", NOW,
                     "--portfolio", os.path.join(self.tmp.name, "none.json"),
                     "--watchlist", os.path.join(self.tmp.name, "none.json"),
                     "--plan", os.path.join(self.tmp.name, "none.json")]

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_items_once_newest_first(self):
        code, out, err = run(["--tickers", "AAPL", "KO", "--hours", "24", "--json"] + self.base)
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        times = [i["time"] for i in data["items"]]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertEqual(len(data["items"]), 10)  # 6 Apple + 4 Coca-Cola headlines, filings are older
        self.assertEqual((data["tickers"], data["hours"], data["include_seen"]), (["AAPL", "KO"], 24, False))
        code, out, _ = run(["--tickers", "AAPL", "KO", "--hours", "24"] + self.base)
        self.assertEqual(code, 1)
        self.assertIn("Nothing new in the last 24 hours (items shown on an earlier check are hidden; "
                      "--all includes them).", out)
        self.assertEqual(news._quiet_line(48, True), "No items in the last 48 hours.")
        self.assertEqual(news._quiet_line(1, True), "No items in the last 1 hour.")

    def test_india_keeps_yahoo_headlines_and_skips_us_filings(self):
        config = os.path.join(self.tmp.name, "config.json")
        with open(config, "w", encoding="utf-8") as fh:
            json.dump({"market": "IN"}, fh)
        args = ["--tickers", "AAPL", "--config", config, "--no-moves", "--dry-run",
                "--json"] + self.base
        old = market_config.current()
        try:
            code, out, err = run(args)
            self.assertEqual(code, 0, err)
            data = json.loads(out)
            self.assertTrue(data["items"])
            self.assertTrue(any("SEC filings skipped for market=IN" in note
                                and "NSE announcements are enabled" in note for note in data["notes"]))
        finally:
            market_config.configure(old)

    def test_filings_show_in_a_wider_window(self):
        code, out, err = run(["--tickers", "AAPL", "--hours", "2400"] + self.base)
        self.assertEqual(code, 0, err)
        self.assertIn("! 2026-07-30 16:30 ET  AAPL", out)  # 20:30 UTC, New York time
        self.assertIn("earnings results", out)
        self.assertIn("Not financial advice", out)
        self.assertNotIn(chr(0x2014), out)

    def test_items_outside_the_window_are_not_marked_seen(self):
        code, out, err = run(["--tickers", "AAPL", "--hours", "24"] + self.base)
        self.assertEqual(code, 0, err)
        self.assertNotIn("2026-07-30 16:30 ET", out)          # the filing is older than 24 hours
        code, out, err = run(["--tickers", "AAPL", "--hours", "2400"] + self.base)
        self.assertEqual(code, 0, err)
        self.assertIn("! 2026-07-30 16:30 ET  AAPL", out)     # never shown, so still new

    def test_an_empty_window_does_not_claim_hidden_items(self):
        code, out, _ = run(["--tickers", "AAPL", "--hours", "0.01", "--no-moves"] + self.base)
        self.assertEqual(code, 1)
        self.assertIn("No items in the last 0.01 hours.", out)
        self.assertNotIn("earlier check", out)
        self.assertEqual(news._quiet_line(24, False, hidden=0), "No items in the last 24 hours.")
        self.assertIn("items shown on an earlier check are hidden", news._quiet_line(24, False, hidden=2))

    def test_tickers_from_watchlist_and_plan(self):
        wl = os.path.join(self.tmp.name, "watchlist.json")
        with open(wl, "w") as fh:
            json.dump({"created_by": "trader-scanner", "hits": [{"symbol": "KO", "setups": ["orb"]}]}, fh)
        plan = os.path.join(self.tmp.name, "plan.json")
        with open(plan, "w") as fh:
            json.dump({"created_by": "trader-exit", "symbol": "AAPL"}, fh)
        self.assertEqual(sorted(news.watch_from_files("/nonexistent.json", wl, plan)), ["AAPL", "KO"])
        args = list(self.base)
        args[args.index("--watchlist") + 1] = wl
        code, out, err = run(["--json", "--dry-run", "--hours", "24"] + args)
        self.assertEqual(code, 0, err)
        tickers = {t for i in json.loads(out)["items"] for t in i["touches"]}
        self.assertEqual(tickers, {"KO"})
        self.assertFalse(os.path.exists(self.state))

    def test_no_tickers_is_an_error(self):
        code, _, err = run(self.base)
        self.assertEqual(code, 2)
        self.assertIn("no tickers", err)

    def test_sec_needs_a_user_agent(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            self.assertIsNone(news.sec_user_agent(None, "/nonexistent.json"))
            self.assertIsNone(news.sec_user_agent("Your Name you@example.com"))
            self.assertEqual(news.sec_user_agent("Ada ada@example.org"), "Ada ada@example.org")
            with self.assertRaises(news.NewsError):
                news.Fetcher(None).get("https://www.sec.gov/x", "x", sec=True)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old

    def test_the_reel_tsla_morning(self):
        # The reel's real feed: Yahoo Finance headlines for TSLA, Monday Oct 19 2026, checked at 10:15 AM ET
        code, out, err = run(["--tickers", "TSLA", "--hours", "6", "--no-sec", "--no-moves",
                              "--now", "2026-10-19T10:15:00-04:00"] + self.base[:4])
        self.assertEqual(code, 0, err)
        self.assertIn("2026-10-19 08:04 ET  TSLA", out)
        self.assertNotIn("10:32 ET", out)  # published after the pinned 10:15 clock
        self.assertIn("Tesla-SpaceX Merger Mania Strikes Wall Street Ahead of Earnings", out)
        merger = [l for l in out.splitlines() if "Merger Mania" in l]
        tags = out.splitlines()[out.splitlines().index(merger[0]) + 1]
        self.assertIn("earnings", tags)
        self.assertIn("deal", tags)
        self.assertIn("Checked 2026-10-19 10:15 ET", out)
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("  2026-10-19")]), 16)  # 18 in the feed, 2 after 10:15
        # the price line, from the chart fetched at 10:52
        code, out, err = run(["--tickers", "TSLA", "--hours", "6", "--no-sec", "--dry-run",
                              "--now", "2026-10-19T10:52:00-04:00"] + self.base[:4])
        self.assertRegex(out, r"TSLA\s+366\.4[78] \+3\.31% vs the previous close 354\.72 at 10:52 ET  MOVING")

    def test_moves(self):
        m = news.parse_chart(raw("chart-TSLA.json"), "TSLA")
        self.assertEqual(m["prev_close"], 354.72)
        self.assertEqual(m["pct"], 3.31)
        self.assertEqual(news.to_eastern(m["time"]).strftime("%H:%M"), "10:52")
        quiet = dict(m, pct=1.2)
        self.assertNotIn("MOVING", news.render_moves([quiet])[0])
        self.assertIn("MOVING", news.render_moves([quiet], move_pct=1.0)[0])
        # after midnight the price is the previous session's: its date is shown
        line = news.render_moves([quiet], now=m["time"] + news._dt.timedelta(hours=14))[0]
        self.assertIn("vs the previous close 354.72 at Mon 19 Oct 10:52 ET", line)
        with self.assertRaises(news.NewsError):
            news.parse_chart(b'{"chart": {"result": null}}', "ZZZZ")
        # no chart file offline: no move line, no error note
        code, out, _ = run(["--tickers", "KO", "--hours", "24", "--dry-run"] + self.base)
        self.assertNotIn("vs the previous close", out)
        self.assertNotIn("note:", out)

    def test_new_york_time_follows_daylight_saving(self):
        utc = datetime.datetime(2026, 1, 15, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(news.to_eastern(utc).hour, 10)  # EST, UTC-5
        utc = datetime.datetime(2026, 10, 19, 14, 15, tzinfo=datetime.timezone.utc)
        self.assertEqual(news.to_eastern(utc).hour, 10)  # EDT, UTC-4
        utc = datetime.datetime(2026, 11, 1, 6, 30)       # 1:30 EST, just after the switch back
        self.assertEqual(news.to_eastern(utc).hour, 1)

    def test_day_trading_tags(self):
        items = [{"id": "x", "source": "Yahoo Finance", "kind": "headline", "ticker": "TSLA",
                  "title": "Trading halted in XYZ after FDA approval; futures rise before CPI",
                  "summary": "", "link": "", "time": None}]
        tags = news.tag(items, {"TSLA": None})[0]["tags"]
        for t in ("halt", "regulatory", "macro"):
            self.assertIn(t, tags)

    def test_intelligence_labels_are_provenance_aware_and_heuristic(self):
        now = datetime.datetime(2026, 12, 15, 20, 0, tzinfo=datetime.timezone.utc)
        items = [
            {"id": "nse:1", "source": "NSE", "kind": "filing",
             "source_type": "official_exchange_rss", "source_verified": True,
             "title": "Company reports profit growth", "summary": "",
             "time": now - datetime.timedelta(minutes=30)},
            {"id": "rss:1", "source": "Yahoo Finance", "kind": "headline",
             "title": "Unconfirmed rumour: company warns of loss but posts growth",
             "summary": "", "time": now - datetime.timedelta(hours=3)},
            {"id": "rss:2", "source": "Yahoo Finance", "kind": "headline",
             "title": "Old story", "summary": "",
             "time": now - datetime.timedelta(hours=49)},
        ]

        news.annotate_intelligence(items, now, freshness_hours=48)

        official, rumour, stale = items
        self.assertEqual(official["information_type"], "official_exchange_filing")
        self.assertEqual(official["source_reliability"], "official_primary")
        self.assertEqual(official["sentiment"], "positive")
        self.assertEqual(official["freshness"], "fresh")
        self.assertEqual(rumour["information_type"], "reported_rumour")
        self.assertEqual(rumour["source_reliability"], "aggregated_headline_source")
        self.assertEqual(rumour["sentiment"], "mixed")
        self.assertEqual(rumour["freshness"], "fresh")
        self.assertEqual(stale["freshness"], "stale")
        for item in items:
            self.assertEqual(item["sentiment_method"], "keyword_heuristic")
            self.assertFalse(item["sentiment_is_fact"])

    def test_intelligence_marks_unknown_and_future_publication_times(self):
        now = datetime.datetime(2026, 12, 15, 20, 0, tzinfo=datetime.timezone.utc)
        items = [
            {"source": "Yahoo Finance", "title": "Story", "time": None},
            {"source": "Yahoo Finance", "title": "Story",
             "time": now + datetime.timedelta(minutes=5)},
        ]
        news.annotate_intelligence(items, now)
        self.assertEqual(items[0]["freshness"], "unknown")
        self.assertIsNone(items[0]["freshness_age_minutes"])
        self.assertEqual(items[1]["freshness"], "future_dated")

    def test_state_forgets_after_30_days(self):
        state = {"seen": {"old": "2026-08-01T00:00:00+00:00"}}
        now = news.parse_time(NOW)
        news.remember([], state, now)
        self.assertNotIn("old", state["seen"])
        self.assertEqual(state["last_check"], now.isoformat())


class NetworkFailures(unittest.TestCase):
    def test_read_timeout_becomes_a_news_error_not_a_crash(self):
        from unittest import mock

        def slow(*args, **kwargs):
            raise TimeoutError("The read operation timed out")
        with mock.patch.object(news.urllib.request, "urlopen", slow):
            with self.assertRaises(news.NewsError) as cm:
                news.Fetcher(pause=0).get("https://nsearchives.nseindia.in/x.xml", "x.xml")
        self.assertIn("timed out", str(cm.exception))

    def test_dropped_connection_becomes_a_news_error(self):
        from unittest import mock

        def dropped(*args, **kwargs):
            raise news.http.client.RemoteDisconnected("Remote end closed connection")
        with mock.patch.object(news.urllib.request, "urlopen", dropped):
            with self.assertRaises(news.NewsError):
                news.Fetcher(pause=0).get("https://www.bseindia.com/x.xml", "x.xml")


class LiveIndiaFindings(unittest.TestCase):
    """Cases taken from an 18-stock NIFTY 50 run on 2026-12-16."""

    def headline(self, title, summary=""):
        return {"id": title, "link": "https://finance.yahoo.com/x", "source": "Yahoo Finance", "kind": "headline",
                "ticker": "TCS", "title": title, "summary": summary,
                "time": datetime.datetime(2026, 12, 16, 9, 0, tzinfo=datetime.timezone.utc)}

    def test_market_research_release_is_an_industry_report_not_earnings(self):
        item = self.headline(
            "IT Services Outsourcing Market Forecast to Grow from $718.95 Billion (2026) to $1.01 Trillion by 2030",
            "The report has been added to ResearchAndMarkets.com's offering. Profiling TCS, Infosys")
        news.tag([item], {"TCS": None})
        self.assertEqual(item["tags"], ["industry_report"])
        news.annotate_intelligence([item], datetime.datetime(2026, 12, 16, 10, 0, tzinfo=datetime.timezone.utc))
        self.assertEqual(item["information_type"], "industry_report")

    def test_bare_forecast_and_offering_are_not_earnings_or_a_share_sale(self):
        item = self.headline("TCS weather forecast app joins the cloud offering")
        news.tag([item], {"TCS": None})
        self.assertNotIn("earnings", item["tags"])
        self.assertNotIn("capital", item["tags"])
        for title, label in [("TCS raises revenue forecast", "earnings"), ("TCS Q3 results", "earnings"),
                             ("Company plans a secondary offering", "capital")]:
            item = self.headline(title)
            news.tag([item], {"TCS": None})
            self.assertIn(label, item["tags"], title)

    def test_exchange_categories_become_tags(self):
        cases = {
            "Intimation of Repayment of Commercial Paper (CP) for ISIN INE296A14K63": "debt",
            "Interest Payment Disclosure SRS 79.": "debt",
            "Update on conversion of partly paid-up equity shares into fully paid-up equity shares": "capital",
            "Outcome of Board Meeting - Financial Results for the quarter": "earnings",
        }
        for text, label in cases.items():
            item = news._announcement_item("BSE", "INFY", "Infosys Ltd.", text, "Infosys Ltd (500209)", text,
                                           "https://www.bseindia.com/x.pdf",
                                           datetime.datetime(2026, 12, 16, 9, 0, tzinfo=datetime.timezone.utc),
                                           None, news.BSE_ANNOUNCEMENTS)
            news.tag([item], {"INFY": None})
            self.assertIn(label, item["tags"], text)

    def test_placeholder_description_gets_a_useful_title(self):
        item = news._announcement_item("BSE", "INFY", "Infosys Ltd.", "x", "Infosys Ltd (500209)", "Enclosed",
                                       "https://www.bseindia.com/x.pdf",
                                       datetime.datetime(2026, 12, 16, 9, 0, tzinfo=datetime.timezone.utc),
                                       None, news.BSE_ANNOUNCEMENTS, display_title="Enclosed")
        self.assertEqual(item["title"], "Infosys Ltd. filing (no description in the BSE feed; open the attachment)")

    def test_nse_and_bse_copies_of_one_notice_merge(self):
        when = datetime.datetime(2026, 12, 16, 8, 0, tzinfo=datetime.timezone.utc)
        subject = "Press Release - TCS study finds 86% of manufacturers using AI in production see margin gains"
        nse = news._announcement_item(
            "NSE", "TCS", "Tata Consultancy Services Ltd.", "nse:1", "TCS",
            "Tata Consultancy Services Limited has informed the Exchange regarding '%s'. |SUBJECT: Updates" % subject,
            "https://nsearchives.nseindia.in/x.pdf", when, None, news.NSE_ANNOUNCEMENTS)
        bse = news._announcement_item("BSE", "TCS", "Tata Consultancy Services Ltd.", "bse:1", "TCS (532540)",
                                      subject, "https://www.bseindia.com/x.pdf", when, None, news.BSE_ANNOUNCEMENTS)
        other = news._announcement_item("BSE", "TCS", "Tata Consultancy Services Ltd.", "bse:2", "TCS (532540)",
                                        "Intimation of ESG Ratings", "https://www.bseindia.com/y.pdf", when, None,
                                        news.BSE_ANNOUNCEMENTS)
        for it in (nse, bse, other):
            it["touches"] = ["TCS"]
        merged = news.dedupe([nse, bse, other])
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["source_exchanges"], ["BSE", "NSE"])

    def test_nse_host_gets_the_plain_user_agent(self):
        from unittest import mock
        seen = {}

        class Response(object):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b"<rss/>"

        def fake(request, timeout=None):
            seen[request.full_url] = request.get_header("User-agent")
            return Response()
        with mock.patch.object(news.urllib.request, "urlopen", fake):
            fetcher = news.Fetcher(pause=0)
            fetcher.get(news.NSE_ANNOUNCEMENTS, "nse.xml")
            fetcher.get(news.BSE_ANNOUNCEMENTS, "bse.xml")
        self.assertEqual(seen[news.NSE_ANNOUNCEMENTS], news.NSE_UA)
        self.assertEqual(seen[news.BSE_ANNOUNCEMENTS], news.BROWSER_UA)


if __name__ == "__main__":
    unittest.main()
