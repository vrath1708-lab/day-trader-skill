"""Angel One provider and the provider switch, on mocked responses only (no network, no credentials)."""

import datetime
import io
import json
import os
import tempfile
import unittest
import urllib.error

from _load import load

entry = load("trader-entry", "entry")

import market_angelone as ao  # noqa: E402
import market_config  # noqa: E402
import market_data  # noqa: E402

ENV = {ao.API_KEY_ENV: "test-key-123", ao.JWT_ENV: "test-jwt-456"}
INSTRUMENTS = [
    {"token": "1594", "symbol": "INFY-EQ", "name": "INFY", "exch_seg": "NSE", "instrumenttype": ""},
    {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "exch_seg": "NSE", "instrumenttype": ""},
    {"token": "500325", "symbol": "RELIANCE", "name": "RELIANCE", "exch_seg": "BSE", "instrumenttype": ""},
    {"token": "99", "symbol": "ODDCO-BE", "name": "ODDCO", "exch_seg": "NSE", "instrumenttype": ""},
    {"token": "11", "symbol": "TWIN-EQ", "name": "TWIN", "exch_seg": "NSE", "instrumenttype": ""},
    {"token": "12", "symbol": "TWIN-EQ", "name": "TWIN", "exch_seg": "nse_cm", "instrumenttype": ""},
    {"token": "500", "symbol": "INFY26DECFUT", "name": "INFY", "exch_seg": "NFO", "instrumenttype": "FUTSTK"},
]
NOW = datetime.datetime(2026, 12, 16, 10, 5)          # 15:35 IST, after the close


def india():
    return market_config.configure({"market": "IN"})


def bars(day, start="09:15", count=75, step=5, volume=1000, skip=(), first_volume=None):
    """[timestamp, o, h, l, c, v] rows with explicit +05:30 offsets."""
    t = datetime.datetime.strptime(day + " " + start, "%Y-%m-%d %H:%M")
    out = []
    for i in range(count):
        stamp = t + datetime.timedelta(minutes=i * step)
        if stamp.strftime("%H:%M") in skip:
            continue
        v = first_volume if (i == 0 and first_volume is not None) else volume
        out.append([stamp.strftime("%Y-%m-%dT%H:%M:%S+05:30"), 100 + i * 0.1, 101 + i * 0.1, 99 + i * 0.1,
                    100.5 + i * 0.1, v])
    return out


class FakeNet:
    """Records each Request; answers from a list of (status, body) or a function of the body."""

    def __init__(self, answers):
        self.answers = answers if callable(answers) else list(answers)
        self.requests = []

    def __call__(self, request, timeout=30):
        self.requests.append(request)
        answer = self.answers.pop(0) if isinstance(self.answers, list) and self.answers else self.answers
        if callable(answer):
            answer = answer(json.loads(request.data.decode()))
        status, body = answer
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "err", {}, io.BytesIO(body.encode()))
        return body


def ok(rows):
    return 200, json.dumps({"status": True, "message": "SUCCESS", "errorcode": "", "data": rows})


class Base(unittest.TestCase):
    def setUp(self):
        # never let real credentials on this machine turn a test into a network call
        self._saved_env = {k: os.environ.pop(k) for k in (ao.API_KEY_ENV, ao.JWT_ENV, market_data.GROWW_TOKEN_ENV)
                           if k in os.environ}
        self.addCleanup(os.environ.update, self._saved_env)
        self.cfg = india()
        self.cache = tempfile.TemporaryDirectory()
        self.sleeps = []
        self.clock = [0.0]

    def tearDown(self):
        self.cache.cleanup()
        market_config.configure({"market": "US"})
        market_data.start_run(None)

    def provider(self, net, interval="5m", days=1, now=NOW, environ=ENV, instruments=INSTRUMENTS):
        def sleep(s):
            self.sleeps.append(round(s, 3))
            self.clock[0] += s
        return ao.AngelOneProvider(interval, days, self.cfg, environ=environ, opener=net, now_utc=now,
                                   sleep=sleep, clock=lambda: self.clock[0], instruments=instruments,
                                   cache_dir=self.cache.name)


class Credentials(Base):
    def test_missing_credentials_name_the_variables_not_values(self):
        with self.assertRaises(ao.NotConfigured) as ctx:
            ao.credentials({ao.API_KEY_ENV: "secret-value"})
        msg = str(ctx.exception)
        self.assertIn("not configured", msg)
        self.assertIn(ao.JWT_ENV, msg)
        self.assertNotIn(ao.API_KEY_ENV + " and", msg)
        self.assertNotIn("secret-value", msg)

    def test_missing_credentials_make_no_request(self):
        net = FakeNet([])
        with self.assertRaises(ao.NotConfigured):
            self.provider(net, environ={}).fetch("INFY")
        self.assertEqual(net.requests, [])

    def test_bearer_prefix_is_tolerated(self):
        self.assertEqual(ao.credentials({ao.API_KEY_ENV: "k", ao.JWT_ENV: "Bearer abc"}), ("k", "abc"))

    def test_rejected_token_message_never_contains_the_token(self):
        net = FakeNet([(401, json.dumps({"status": False, "message": "Invalid Token", "errorcode": "AG8001"}))])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net).fetch("INFY")
        self.assertIn("JWT may have expired", str(ctx.exception))
        self.assertIn("Invalid Token", str(ctx.exception))
        self.assertNotIn("test-jwt-456", str(ctx.exception))
        self.assertNotIn("test-key-123", str(ctx.exception))


def _jwt(exp):
    import base64
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return "%s.%s.c2ln" % (enc({"alg": "HS512"}), enc({"exp": exp}))


class TokenExpiry(Base):
    def test_expired_token_stops_before_any_request_and_names_the_fix(self):
        env = {ao.API_KEY_ENV: "test-key-123", ao.JWT_ENV: _jwt(1000)}
        net = FakeNet([])
        with self.assertRaises(ao.TokenExpired) as ctx:
            self.provider(net, environ=env).fetch("INFY")
        msg = str(ctx.exception)
        self.assertEqual(net.requests, [])
        self.assertIn("EXPIRED", msg)
        self.assertIn("refresh it before 09:15", msg)
        self.assertIn("the provider was not switched", msg)
        self.assertNotIn(env[ao.JWT_ENV], msg)
        self.assertNotIn("test-key-123", msg)

    def test_token_status_states(self):
        now = datetime.datetime(2026, 12, 24, 3, 0, tzinfo=datetime.timezone.utc)
        exp = int(datetime.datetime(2026, 12, 24, 18, 30, tzinfo=datetime.timezone.utc).timestamp())
        ok = ao.token_status({ao.API_KEY_ENV: "k", ao.JWT_ENV: "Bearer " + _jwt(exp)}, now)
        self.assertEqual(ok["state"], "valid")
        self.assertEqual(ao.token_status({}, now)["state"], "not_configured")
        self.assertEqual(ao.token_status({ao.API_KEY_ENV: "k", ao.JWT_ENV: "x.!!.y"}, now)["state"], "unknown")
        close = datetime.datetime(2026, 12, 24, 10, 0, tzinfo=datetime.timezone.utc)
        soon = int(datetime.datetime(2026, 12, 24, 6, 0, tzinfo=datetime.timezone.utc).timestamp())
        self.assertEqual(ao.token_status({ao.API_KEY_ENV: "k", ao.JWT_ENV: _jwt(soon)}, now, close)["state"],
                         "expires_today")

    def test_expired_token_with_a_fallback_on_purpose_is_logged_not_silent(self):
        os.environ.update({ao.API_KEY_ENV: "k", ao.JWT_ENV: _jwt(1000)})
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in (ao.API_KEY_ENV, ao.JWT_ENV)])
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone", "data_fallback": ["yahoo"]})
        market_data.start_run(None)
        lines = []
        result = market_data.fetch_text("INFY", "5m", 1, lambda: '{"chart": {}}', cfg, warn=lines.append)
        self.assertEqual(result.provider, "yahoo")
        self.assertIn("FALLBACK: INFY data came from yahoo because angelone: Angel One session token EXPIRED",
                      lines[0])


class Symbols(Base):
    def test_nse_equity_token(self):
        self.assertEqual(ao.resolve_token("INFY", INSTRUMENTS, self.cfg), ("1594", "INFY-EQ"))
        self.assertEqual(ao.resolve_token("infy.ns", INSTRUMENTS, self.cfg), ("1594", "INFY-EQ"))

    def test_never_picks_the_bse_or_futures_listing(self):
        # the earlier wrong-listing bug (INFY fetched as the US ADR): only NSE EQ counts here
        self.assertEqual(ao.resolve_token("RELIANCE", INSTRUMENTS, self.cfg)[0], "2885")

    def test_unknown_symbol(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            ao.resolve_token("NOSUCH", INSTRUMENTS, self.cfg)
        self.assertIn("no NSE equity NOSUCH-EQ", str(ctx.exception))

    def test_only_another_series_is_explained(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            ao.resolve_token("ODDCO", INSTRUMENTS, self.cfg)
        self.assertIn("only as ODDCO-BE", str(ctx.exception))

    def test_ambiguous_symbol_is_refused(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            ao.resolve_token("TWIN", INSTRUMENTS, self.cfg)
        self.assertIn("ambiguous", str(ctx.exception))
        self.assertIn("11, 12", str(ctx.exception))

    def test_index_bse_and_us_are_refused(self):
        with self.assertRaises(market_data.ProviderError):
            ao.resolve_token("^NSEI", INSTRUMENTS, self.cfg)
        with self.assertRaises(market_data.ProviderError):
            ao.resolve_token("RELIANCE", INSTRUMENTS, market_config.configure({"market": "IN", "exchange": "BSE"}))
        with self.assertRaises(market_data.ProviderError):
            ao.resolve_token("AAPL", INSTRUMENTS, market_config.configure({"market": "US"}))


class Instruments(Base):
    def test_fresh_cache_is_used_without_download(self):
        path = os.path.join(self.cache.name, "master.json")
        with open(path, "w") as fh:
            json.dump(INSTRUMENTS, fh)
        records, note = ao.load_instruments(path, opener=FakeNet([]))
        self.assertEqual(len(records), len(INSTRUMENTS))
        self.assertIsNone(note)

    def test_download_writes_the_cache(self):
        path = os.path.join(self.cache.name, "sub", "master.json")
        net = FakeNet([(200, json.dumps(INSTRUMENTS))])
        records, note = ao.load_instruments(path, opener=net)
        self.assertEqual(net.requests[0].full_url, ao.SCRIP_MASTER_URL)
        self.assertEqual(net.requests[0].get_method(), "GET")
        self.assertTrue(os.path.exists(path))

    def test_stale_cache_with_failed_refresh_is_used_and_said(self):
        path = os.path.join(self.cache.name, "master.json")
        with open(path, "w") as fh:
            json.dump(INSTRUMENTS, fh)
        old = os.path.getmtime(path) - 10 * 86400
        os.utime(path, (old, old))
        records, note = ao.load_instruments(path, opener=FakeNet([(503, "down")]))
        self.assertEqual(len(records), len(INSTRUMENTS))
        self.assertIn("refresh failed", note)
        self.assertIn("10 days ago", note)

    def test_no_cache_and_no_download_stops(self):
        with self.assertRaises(market_data.ProviderError):
            ao.load_instruments(os.path.join(self.cache.name, "none.json"), opener=FakeNet([(503, "down")]))


class Requests(Base):
    def test_request_shape(self):
        net = FakeNet([ok(bars("2026-12-16"))])
        result = self.provider(net).fetch("INFY")
        req = net.requests[0]
        self.assertEqual(req.full_url, ao.CANDLE_URL)
        self.assertEqual(req.get_method(), "POST")
        body = json.loads(req.data.decode())
        self.assertEqual(set(body), {"exchange", "symboltoken", "interval", "fromdate", "todate"})
        self.assertEqual((body["exchange"], body["symboltoken"], body["interval"]), ("NSE", "1594", "FIVE_MINUTE"))
        self.assertRegex(body["fromdate"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(req.get_header("X-privatekey"), "test-key-123")
        self.assertEqual(req.get_header("Authorization"), "Bearer test-jwt-456")
        self.assertEqual(result.provider, "angelone")
        self.assertEqual(result.metadata["symboltoken"], "1594")

    def test_chart_is_yahoo_shaped_and_parses_in_entry(self):
        net = FakeNet([ok(bars("2026-12-16"))])
        text = self.provider(net).fetch("INFY").text
        doc = json.loads(text)["chart"]["result"][0]
        self.assertEqual(doc["meta"]["symbol"], "INFY.NS")
        self.assertEqual(len(doc["timestamp"]), 75)
        ch = entry.parse_chart(text, "INFY")
        self.assertEqual(len(ch["bars"]), 75)

    def test_long_lookback_is_split_by_the_interval_limit_and_rate_limited(self):
        net = FakeNet(lambda body: ok(bars("2026-12-16") if body["todate"].startswith("2026-12-16") else []))
        p = self.provider(net, interval="5m", days=250)
        p.fetch("INFY")
        self.assertEqual(len(net.requests), 3)                 # 100 + 100 + 50 days
        self.assertEqual(self.sleeps, [1.0, 1.0])              # 1 request a second by default
        days = [json.loads(r.data.decode()) for r in net.requests]
        self.assertTrue(all(d["interval"] == "FIVE_MINUTE" for d in days))

    def test_configurable_rate(self):
        self.cfg = market_config.configure({"market": "IN", "angelone_requests_per_second": 0.5})
        net = FakeNet(lambda body: ok(bars("2026-12-16") if body["todate"].startswith("2026-12-16") else []))
        self.provider(net, interval="1m", days=45).fetch("INFY")
        self.assertEqual(self.sleeps, [2.0])

    def test_429_waits_once_then_retries(self):
        net = FakeNet([(429, "{}"), ok(bars("2026-12-16"))])
        self.provider(net).fetch("INFY")
        self.assertIn(ao.BACKOFF, self.sleeps)
        self.assertEqual(len(net.requests), 2)

    def test_429_twice_is_a_plain_error(self):
        net = FakeNet([(429, "{}"), (429, "{}")])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net).fetch("INFY")
        self.assertIn("rate limiting", str(ctx.exception))

    # Regression: live on 2026-12-17 Angel One answered its rate limit with HTTP 403 and a
    # plain-text body, and the tool blamed an expired JWT.
    RATE_403 = (403, "Access denied because of exceeding access rate")

    def test_403_rate_limit_waits_once_then_retries(self):
        net = FakeNet([self.RATE_403, ok(bars("2026-12-16"))])
        self.provider(net).fetch("INFY")
        self.assertIn(ao.BACKOFF, self.sleeps)
        self.assertEqual(len(net.requests), 2)

    def test_403_rate_limit_twice_says_rate_limiting_not_jwt(self):
        net = FakeNet([self.RATE_403, self.RATE_403])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net).fetch("INFY")
        message = str(ctx.exception)
        self.assertIn("rate limiting (HTTP 403: Access denied because of exceeding access rate)", message)
        self.assertNotIn("JWT", message)

    def test_other_403_still_points_at_the_login(self):
        net = FakeNet([(403, json.dumps({"status": False, "message": "Invalid Token", "errorcode": "AG8001"}))])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net).fetch("INFY")
        self.assertIn("JWT may have expired", str(ctx.exception))
        self.assertIn("AG8001 Invalid Token", str(ctx.exception))
        self.assertEqual(len(net.requests), 1)

    def test_status_false_is_reported_with_angel_ones_message(self):
        net = FakeNet([(200, json.dumps({"status": False, "message": "Something Went Wrong",
                                         "errorcode": "AB1004", "data": None}))])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net).fetch("INFY")
        self.assertIn("AB1004 Something Went Wrong", str(ctx.exception))

    def test_unsupported_interval(self):
        with self.assertRaises(market_data.ProviderError):
            ao.AngelOneProvider("2m", 5, self.cfg)


class Candles(Base):
    def fetch_rows(self, rows, **kw):
        return self.provider(FakeNet([ok(rows)]), **kw).fetch("INFY")

    def test_timestamp_without_offset_is_refused(self):
        rows = bars("2026-12-16")
        rows[3][0] = "2026-12-16T09:30:00"
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.fetch_rows(rows)
        self.assertIn("no timezone", str(ctx.exception))

    def test_future_candle_is_refused(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.fetch_rows(bars("2026-12-16"), now=datetime.datetime(2026, 12, 16, 5, 0))   # 10:30 IST
        self.assertIn("from the future", str(ctx.exception))

    def test_pre_open_candle_is_refused(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.fetch_rows(bars("2026-12-16", start="09:10", count=2))
        self.assertIn("before the 09:15 session open", str(ctx.exception))

    def test_after_close_candles_are_left_out_and_said(self):
        # live, 14 Dec 2026: a 5-minute candle labelled 15:35, after the 15:30 close. Candles are
        # labelled by their start, so it is after-close trading: left out, counted, never merged
        rows = bars("2026-12-16") + bars("2026-12-16", start="15:35", count=1)
        result = self.fetch_rows(rows)
        chart = json.loads(result.text)["chart"]["result"][0]
        self.assertEqual(len(chart["timestamp"]), 75)            # 09:15 to 15:25, nothing after
        last = market_config.to_local(datetime.datetime.fromtimestamp(chart["timestamp"][-1],
                                      datetime.timezone.utc).replace(tzinfo=None), market_config.current())
        self.assertEqual(last.strftime("%H:%M"), "15:25")
        notes = " ".join(result.metadata["quality"])
        self.assertIn("left out 1 Angel One candle labelled at or after the 15:30 session close", notes)
        self.assertIn("2026-12-16", notes)

    def test_only_after_close_candles_is_no_data(self):
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.fetch_rows(bars("2026-12-16", start="15:30", count=1))
        self.assertIn("no candles", str(ctx.exception))

    def test_zero_volume_opening_bar_is_flagged_not_changed(self):
        result = self.fetch_rows(bars("2026-12-16", first_volume=0))
        self.assertTrue(any("09:15" in n or "opening" in n for n in result.metadata["quality"]),
                        result.metadata["quality"])
        vol = json.loads(result.text)["chart"]["result"][0]["indicators"]["quote"][0]["volume"]
        self.assertEqual(vol[0], 0.0)

    def test_missing_bars_in_a_past_session_are_counted_not_filled(self):
        rows = bars("2026-12-15", skip=("10:00", "10:05")) + bars("2026-12-16")
        result = self.fetch_rows(rows, days=3)
        self.assertIn("INFY-EQ: 2 bars missing on 2026-12-15 (not filled)", result.metadata["quality"])
        self.assertEqual(len(json.loads(result.text)["chart"]["result"][0]["timestamp"]), 148)

    def test_identical_duplicate_candle_is_kept_once(self):
        rows = bars("2026-12-16")
        rows.insert(5, list(rows[4]))
        result = self.fetch_rows(rows)
        self.assertEqual(len(json.loads(result.text)["chart"]["result"][0]["timestamp"]), 75)

    def test_conflicting_duplicate_candle_is_refused(self):
        rows = bars("2026-12-16")
        clash = list(rows[4])
        clash[4] = 999.0
        rows.insert(5, clash)
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.fetch_rows(rows)
        self.assertIn("conflicting candles", str(ctx.exception))

    def test_no_candles_is_an_error_not_an_empty_chart(self):
        with self.assertRaises(market_data.ProviderError):
            self.fetch_rows([])

    def test_daily_candles(self):
        rows = [["2026-12-%02dT00:00:00+05:30" % d, 100, 101, 99, 100.5, 5000] for d in (14, 15, 16)]
        result = self.fetch_rows(rows, interval="1d", days=10)
        self.assertEqual(len(json.loads(result.text)["chart"]["result"][0]["timestamp"]), 3)

    def test_daily_candle_after_today_is_refused(self):
        rows = [["2026-12-17T00:00:00+05:30", 100, 101, 99, 100.5, 5000]]
        with self.assertRaises(market_data.ProviderError):
            self.fetch_rows(rows, interval="1d", days=10)


class Cache(Base):
    def test_past_windows_are_cached_and_today_is_not(self):
        answer = lambda body: ok(bars("2026-12-16") if body["todate"].startswith("2026-12-16") else
                                 bars("2026-12-11"))
        net = FakeNet(answer)
        self.provider(net, interval="1m", days=40).fetch("INFY")
        first = len(net.requests)
        self.assertEqual(first, 2)
        net2 = FakeNet(answer)
        result = self.provider(net2, interval="1m", days=40).fetch("INFY")
        self.assertEqual(len(net2.requests), 1)                # only the window that reaches today
        self.assertEqual(result.metadata["cached_windows"], 1)

    def test_an_expired_token_in_a_200_answer_says_log_in_again(self):
        # live, 18 Dec 2026 after midnight: HTTP 200, status false, "Invalid Token", empty errorcode
        net = FakeNet([(200, json.dumps({"status": False, "message": "Invalid Token", "errorcode": "",
                                         "data": None}))])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net, interval="1d", days=10).fetch("INFY")
        text = str(ctx.exception)
        self.assertIn("rejected the session token", text)
        self.assertIn("expire every day", text)
        self.assertIn("ANGELONE_JWT_TOKEN", text)
        self.assertNotIn("  ", text)

    def test_another_error_in_a_200_answer_is_shown_as_it_is(self):
        net = FakeNet([(200, json.dumps({"status": False, "message": "busy", "errorcode": "X"}))])
        with self.assertRaises(market_data.ProviderError) as ctx:
            self.provider(net, interval="1d", days=10).fetch("INFY")
        self.assertIn("returned an error for INFY-EQ: X busy", str(ctx.exception))

    def test_an_error_is_never_cached(self):
        net = FakeNet([(200, json.dumps({"status": False, "message": "busy", "errorcode": "X"})),
                       ok(bars("2026-12-11")), ok(bars("2026-12-16"))])
        with self.assertRaises(market_data.ProviderError):
            self.provider(net, interval="1m", days=40).fetch("INFY")
        self.assertEqual([f for f in os.listdir(self.cache.name)], [])


class Switch(Base):
    def test_config_rejects_unknown_and_wrong_market_providers(self):
        with self.assertRaises(market_config.MarketConfigError) as ctx:
            market_config.configure({"market": "IN", "data_provider": "zerodha"})
        self.assertIn("got 'zerodha'", str(ctx.exception))
        with self.assertRaises(market_config.MarketConfigError):
            market_config.configure({"market": "US", "data_provider": "angelone"})

    def test_config_rejects_bad_fallback_lists(self):
        for bad in ("yahoo", ["yahoo", "yahoo"], ["angelone"], ["nope"], 5):
            with self.subTest(bad=bad):
                with self.assertRaises(market_config.MarketConfigError):
                    market_config.configure({"market": "IN", "data_provider": "angelone", "data_fallback": bad})
        self.assertEqual(market_config.configure({"market": "IN"})["data_fallback"], [])

    def test_rate_setting_is_checked(self):
        for bad in (0, -1, 11, "fast", True):
            with self.assertRaises(market_config.MarketConfigError):
                market_config.configure({"market": "IN", "angelone_requests_per_second": bad})

    def test_cli_override_beats_config_and_resets_per_run(self):
        class A:
            provider = "angelone"
        market_data.start_run(A())
        self.assertEqual(market_data.selected_provider(market_config.configure({"market": "IN"})), "angelone")
        market_data.start_run(None)
        self.assertEqual(market_data.selected_provider(market_config.configure({"market": "IN"})), "yahoo")

    def test_no_fallback_by_default_the_primary_error_stands(self):
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone"})
        called = []
        with self.assertRaises(market_data.ProviderError) as ctx:
            market_data.fetch_text("INFY", "5m", 1, lambda: called.append(1) or "{}", cfg)
        self.assertIn("not configured", str(ctx.exception))
        self.assertEqual(called, [])                             # Yahoo was never tried

    def test_fallback_is_logged_shown_and_labelled(self):
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone", "data_fallback": ["yahoo"]})
        market_data.start_run(None)
        lines = []
        result = market_data.fetch_text("INFY", "5m", 1, lambda: '{"chart": {}}', cfg, warn=lines.append)
        self.assertEqual(result.provider, "yahoo")
        self.assertTrue(result.metadata["fallback_used"])
        self.assertEqual(result.metadata["fallback_from"], "angelone")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("FALLBACK: INFY data came from yahoo because angelone: Angel One "
                                            "provider not configured"))
        self.assertIn("FALLBACK used for INFY", market_data.provider_summary())

    def test_mixed_providers_are_flagged(self):
        log = [("INFY", "angelone", None, None), ("TCS", "yahoo", "angelone", "down")]
        line = market_data.provider_summary(log)
        self.assertIn("angelone 1, yahoo 1", line)
        self.assertIn("MIXED PROVIDERS", line)
        self.assertNotIn("MIXED", market_data.provider_summary([("INFY", "angelone", None, None)]))

    def test_a_series_is_never_spliced(self):
        # the fallback refetches the whole series; nothing from the failed provider is kept
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone", "data_fallback": ["yahoo"]})
        result = market_data.fetch_text("INFY", "5m", 1, lambda: "YAHOO-ONLY", cfg, warn=lambda _l: None)
        self.assertEqual(result.text, "YAHOO-ONLY")

    def test_every_provider_failing_lists_each_reason(self):
        cfg = market_config.configure({"market": "IN", "data_provider": "angelone", "data_fallback": ["groww"]})
        env = dict(os.environ)
        os.environ.pop(market_data.GROWW_TOKEN_ENV, None)
        os.environ.pop(ao.API_KEY_ENV, None)
        os.environ.pop(ao.JWT_ENV, None)
        try:
            with self.assertRaises(market_data.ProviderError) as ctx:
                market_data.fetch_text("INFY", "5m", 1, lambda: "{}", cfg, warn=lambda _l: None)
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertIn("every provider failed", str(ctx.exception))
        self.assertIn("angelone:", str(ctx.exception))
        self.assertIn("groww:", str(ctx.exception))


class Cli(Base):
    def test_entry_with_angelone_and_no_credentials_is_one_plain_error(self):
        env = dict(os.environ)
        os.environ.pop(ao.API_KEY_ENV, None)
        os.environ.pop(ao.JWT_ENV, None)
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "config.json")
            with open(cfg, "w") as fh:
                json.dump({"market": "IN"}, fh)
            out, err = io.StringIO(), io.StringIO()
            from contextlib import redirect_stderr, redirect_stdout
            try:
                with redirect_stdout(out), redirect_stderr(err):
                    code = entry.main(["check", "INFY", "--config", cfg, "--now", "2026-12-16 10:15",
                                       "--provider", "angelone"])
            finally:
                os.environ.clear()
                os.environ.update(env)
        self.assertEqual(code, 1)
        self.assertIn("Angel One provider not configured", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
