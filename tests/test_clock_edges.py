"""Entry window, session edges and the flat-by alert at the minute boundaries, in IST.

Clocks are pinned (no real time is read), and one test reruns the session logic
under several machine timezones to show nothing depends on the computer's own zone.
"""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest

from _load import FIX, ROOT, load

import market_config  # noqa: E402

risk = load("trader-risk", "check")
alerts = load("trader-alerts", "alerts")
CHART = os.path.join(FIX, "trader-india", "INFY.NS-60d5m.json.gz")
DAY = datetime.date(2026, 12, 15)   # a Tuesday with a cached INFY chart
WINDOW = {"no_entries_before": "09:30", "no_entries_after": "15:00"}


def at(hhmm, day=DAY):
    h, m = map(int, hhmm.split(":"))
    return datetime.datetime.combine(day, datetime.time(h, m))


def utc_at(hhmm, day=DAY):
    return at(hhmm, day) - datetime.timedelta(hours=5, minutes=30)


class IndiaClock(unittest.TestCase):
    def setUp(self):
        self.saved = market_config.current()
        market_config.configure({"market": "IN"})

    def tearDown(self):
        market_config.configure(self.saved)


class SessionEdges(IndiaClock):
    def test_open_and_close_minutes(self):
        expected = {"09:14": False, "09:15": True, "09:16": True, "15:29": True, "15:30": False}
        for hhmm, is_open in expected.items():
            with self.subTest(time=hhmm):
                self.assertEqual(alerts.market_status(utc_at(hhmm))["open"], is_open)

    def test_risk_window_at_the_edges(self):
        def blocked(hhmm, window=WINDOW):
            return risk.window_check(at(hhmm), window)[0]
        self.assertIn("market is closed", blocked("09:14")[0])
        self.assertIn("no new entries before 09:30", blocked("09:15")[0])
        self.assertIn("no new entries before 09:30", blocked("09:16")[0])
        self.assertIn("no new entries before 09:30", blocked("09:29")[0])
        self.assertEqual(blocked("09:30"), [])
        self.assertEqual(blocked("14:59"), [])
        self.assertEqual(blocked("15:00"), [], "the cut-off minute itself is still inside the window")
        self.assertIn("no new entries after 15:00", blocked("15:01")[0])
        self.assertIn("market is closed", blocked("15:30")[0])
        # with the window opened to the bell, 09:15 and 15:29 are allowed and the bell minutes are not
        wide = {"no_entries_before": "09:15", "no_entries_after": "15:30"}
        self.assertEqual(blocked("09:15", wide), [])
        self.assertEqual(blocked("15:29", wide), [])
        self.assertIn("market is closed", blocked("09:14", wide)[0])
        self.assertIn("market is closed", blocked("15:30", wide)[0])

    def test_holiday_and_christmas_eve(self):
        self.assertIn("closed today", risk.window_check(at("10:00", datetime.date(2026, 12, 25)), WINDOW)[0][0])
        self.assertEqual(risk.window_check(at("10:00", datetime.date(2026, 12, 24)), WINDOW)[0], [])


class FlatByAlert(IndiaClock):
    def ring(self, hhmm):
        rules = alerts.rules_from_plan({"symbol": "INFY", "stop": 1170.0, "target": 1200.0,
                                        "date": DAY.isoformat()}, "15:15", DAY)
        now = utc_at(hhmm).replace(tzinfo=None)
        status = alerts.market_status(now)
        rings, _ = alerts.evaluate([r for r in rules if r["type"] == "time"], {}, status, {}, now)
        return rings

    def test_rings_at_flat_by_not_a_minute_before(self):
        self.assertEqual(self.ring("15:14"), [])
        rings = self.ring("15:15")
        self.assertEqual(len(rings), 1)
        self.assertIn("Flat by close: it is 15:15 India Standard Time", rings[0]["message"])
        self.assertIn("builds the sell ticket", rings[0]["message"])

    def test_alerts_are_display_only(self):
        source = open(os.path.join(ROOT, "trader-alerts", "alerts.py"), encoding="utf-8").read()
        for word in ("trader-broker/ticket", "import ticket", "placeOrder", "place_order", "POST"):
            self.assertNotIn(word, source)


class EntryTimer(unittest.TestCase):
    """trader-entry on the cached 15 Dec chart; the trigger is the 11:25 bar, closed 11:30."""

    def entry(self, hhmm):
        with tempfile.TemporaryDirectory() as work:
            os.makedirs(os.path.join(work, "trader"))
            with open(os.path.join(work, "trader", "config.json"), "w") as fh:
                json.dump(dict(WINDOW, market="IN"), fh)
            out = subprocess.run([sys.executable, os.path.join(ROOT, "trader-entry", "entry.py"), "check", "INFY",
                                  "--offline", CHART, "--now", "%s %s" % (DAY, hhmm), "--json"],
                                 cwd=work, stdout=subprocess.PIPE, universal_newlines=True)
            text = subprocess.run([sys.executable, os.path.join(ROOT, "trader-entry", "entry.py"), "check", "INFY",
                                   "--offline", CHART, "--now", "%s %s" % (DAY, hhmm)],
                                  cwd=work, stdout=subprocess.PIPE, universal_newlines=True).stdout
        return json.loads(out.stdout), text

    def test_before_the_open_and_while_the_range_forms(self):
        self.assertIn("opens at 09:15", self.entry("09:14")[0]["reason"])
        for hhmm in ("09:15", "09:16"):
            doc = self.entry(hhmm)[0]
            self.assertEqual(doc["status"], "waiting")
            self.assertIn("the range is set at 9:30", doc["reason"])

    def test_cut_off_closes_the_window_for_a_standing_trigger(self):
        doc, text = self.entry("15:00")
        self.assertEqual(doc["status"], "triggered")
        self.assertNotIn("window_closed", doc)
        doc, text = self.entry("15:01")
        self.assertEqual(doc["window_closed"], "no new entries after 15:00")
        self.assertIn("ENTRY WINDOW CLOSED: no new entries after 15:00 IST", text)
        self.assertNotIn("Next: set the stop", text)
        doc, text = self.entry("15:30")
        self.assertEqual(doc["window_closed"], "the session closed at 15:30")


class MachineTimezone(unittest.TestCase):
    """The same pinned UTC instant gives the same IST answers whatever the computer's own zone is."""

    SCRIPT = (
        "import sys, json, datetime; sys.path.insert(0, %r); sys.path.insert(0, %r)\n"
        "import market_config; from _load import load\n"
        "market_config.configure({'market': 'IN'}); a = load('trader-alerts', 'alerts')\n"
        "r = load('trader-risk', 'check')\n"
        "out = {}\n"
        "for t in ('03:44', '03:45', '09:30', '09:59', '10:00'):\n"
        "    u = datetime.datetime(2026, 12, 15, int(t[:2]), int(t[3:]))\n"
        "    s = a.market_status(u)\n"
        "    out[t] = [s['open'], s['now_new_york'], r.window_check(r.to_eastern(u), "
        "{'no_entries_after': '15:00'})[0]]\n"
        "print(json.dumps(out, sort_keys=True))\n")

    def test_results_do_not_depend_on_the_machine_timezone(self):
        script = self.SCRIPT % (ROOT, os.path.join(ROOT, "tests"))
        outputs = set()
        for tz in ("UTC0", "EST5EDT", "PST8PDT", "JST-9", "IST-5:30"):
            env = dict(os.environ, TZ=tz)
            res = subprocess.run([sys.executable, "-c", script], env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            outputs.add(res.stdout.strip())
        self.assertEqual(len(outputs), 1, outputs)
        doc = json.loads(outputs.pop())
        self.assertEqual(doc["03:44"][:2], [False, "2026-12-15 09:14"])
        self.assertEqual(doc["03:45"][:2], [True, "2026-12-15 09:15"])
        self.assertEqual(doc["09:30"][2], [])                 # 15:00 IST, the cut-off minute
        self.assertIn("no new entries after", doc["09:59"][2][0])   # 15:29 IST
        self.assertIn("market is closed", doc["10:00"][2][0])       # 15:30 IST


if __name__ == "__main__":
    unittest.main()
