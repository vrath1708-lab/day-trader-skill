"""Static guard: no code path in the tools can send an order.

The suite never places orders: India is ticket-only and the US broker step hands an order to
Claude's own connector card (which the user must approve). This test fails if code gains a way
to reach a trading endpoint by itself: an unknown network host, an order-looking URL, a request
with a body or a non-GET method, a broker SDK import, or an order-placing call.
"""

import os
import re
import unittest

from _load import ROOT

CODE_DIRS_SKIP = {".git", "__pycache__", "tests", "OVERNIGHT", "trader"}

# read-only data and documentation hosts the tools use today; a new host must be reviewed here
ALLOWED_HOSTS = {
    "query1.finance.yahoo.com", "query2.finance.yahoo.com", "feeds.finance.yahoo.com",   # charts, headlines
    "stooq.com",                                                                       # alerts quote fallback
    "api.groww.in",                                                                    # historical candles only
    "apiconnect.angelone.in",                                                          # Angel One candles only
    "margincalculator.angelone.in",                                                    # Angel One scrip master
    "www.sec.gov", "data.sec.gov",                                                     # filings, XBRL facts
    "nsearchives.nseindia.com", "nsearchives.nseindia.in", "www.nseindia.com",         # announcements, circulars
    "www.bseindia.com",                                                                # announcements RSS
    "disclosures-clerk.house.gov",                                                     # PTR filings
    "www.nasdaqtrader.com", "www.nyse.com",                                            # symbol lists, calendars
    "github.com",                                                                      # links in help text
}
GROWW_PATHS = {"/v1/historical/candles"}
# the only Angel One paths a tool may name: the candle endpoint and the public instrument list
ANGELONE_PATHS = {
    "apiconnect.angelone.in": {"/rest/secure/angelbroking/historical/v1/getCandleData"},
    "margincalculator.angelone.in": {"/OpenAPI_File/files/OpenAPIScripMaster.json"},
}
# SmartAPI's candle endpoint is a POST with a JSON body: the one reviewed exception to "GET only"
POST_ALLOWED = {("market_angelone.py", "CANDLE_URL")}
# SmartAPI order, GTT, position, e-DIS, margin, login and logout routes and SDK names (from the
# official SDK's route table, smartConnect.py, read 17 Dec 2026): none may appear in tool code
SMARTAPI_FORBIDDEN = re.compile(
    r"placeOrder|modifyOrder|cancelOrder|convertPosition|createRule|modifyRule|cancelRule|"
    r"gttCreateRule|gttModifyRule|gttCancelRule|gtt-service|/gtt/v1/|estimateCharges|verifyDis|"
    r"generateTPIN|/edis/|margin/v1/batch|loginByPassword|generateTokens|/user/v1/logout|"
    r"terminateSession|SmartConnect|smartConnect|/order/v1/", re.I)
BROKER_SDKS = ("alpaca", "alpaca_trade_api", "kiteconnect", "growwapi", "ib_insync", "ibapi", "smartapi",
               "fyers_apiv3", "upstox_client", "dhanhq", "breeze_connect", "requests")
ORDER_CALLS = re.compile(r"\b(place_order|placeOrder|placeOrderFullResponse|submit_order|create_order|"
                         r"modify_order|modifyOrder|cancel_order|cancelOrder|convertPosition|gttCreateRule|"
                         r"gttModifyRule|gttCancelRule|gtt_create_rule|gtt_modify_rule|gtt_cancel_rule)\s*\(")
URL = re.compile(r"https?://([A-Za-z0-9.-]+)(/[^\s\"'<>)]*)?")
# the connector tool's name appears only as text for Claude (the order shape and the ticket wording)
CONNECTOR_TEXT_FILES = {"trader-broker/ticket.py", "trader-budget/size.py", "trader-risk/check.py"}


def code_files():
    for base, dirs, files in os.walk(ROOT):
        rel_base = os.path.relpath(base, ROOT)
        dirs[:] = [d for d in dirs if d not in CODE_DIRS_SKIP and not (rel_base == "." and d.startswith("."))]
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(base, f)
                with open(path, encoding="utf-8", errors="replace") as fh:
                    yield os.path.relpath(path, ROOT).replace(os.sep, "/"), fh.read()


class NoOrderPath(unittest.TestCase):
    def test_files_were_found(self):
        names = [n for n, _ in code_files()]
        self.assertIn("trader-broker/ticket.py", names)
        self.assertIn("market_data.py", names)
        self.assertGreater(len(names), 20)

    def test_every_network_host_is_a_reviewed_read_only_host(self):
        for name, text in code_files():
            for host, path in URL.findall(text):
                self.assertIn(host.lower(), ALLOWED_HOSTS, "%s: unreviewed host %s" % (name, host))
                if host.lower() == "api.groww.in":
                    self.assertIn(path.split("?")[0], GROWW_PATHS, "%s: Groww path %s is not market data"
                                  % (name, path))
                if host.lower() in ANGELONE_PATHS:
                    self.assertIn(path.split("?")[0], ANGELONE_PATHS[host.lower()],
                                  "%s: Angel One path %s is not market data" % (name, path))

    def test_templated_hosts_are_yahoo_only(self):
        # "https://%s.finance.yahoo.com" picks query1 or query2; any other templated host needs review
        for name, text in code_files():
            for tail in re.findall(r"https?://%[^\s\"']*", text):
                if name == "trader-alerts/alerts.py" and tail.startswith("https://%s/v8/finance/chart/"):
                    hosts = re.search(r"YAHOO_HOSTS\s*=\s*\(([^)]*)\)", text).group(1)
                    for host in re.findall(r"['\"]([^'\"]+)['\"]", hosts):
                        self.assertIn(host, ALLOWED_HOSTS, "alerts YAHOO_HOSTS: %s" % host)
                    continue
                self.assertRegex(tail, r"^https://%s\.finance\.yahoo\.com", "%s: templated host %s" % (name, tail))

    def test_no_order_looking_url(self):
        for name, text in code_files():
            for host, path in URL.findall(text):
                low = (path or "").lower()
                for word in ("/order", "/orders", "/trade", "/positions/close", "/basket"):
                    self.assertNotIn(word, low, "%s: %s%s looks like a trading endpoint" % (name, host, path))

    def test_requests_carry_no_body_and_use_get(self):
        req = re.compile(r"Request\((.*?)\)", re.S)
        posts = []
        for name, text in code_files():
            for args in req.findall(text):
                target = args.split(",", 1)[0].strip()
                if (name, target) in POST_ALLOWED:
                    posts.append((name, target))
                    m = re.search(r"method\s*=\s*['\"](\w+)", args)
                    self.assertEqual(m.group(1).upper() if m else None, "POST")
                    continue
                self.assertNotRegex(args, r"\bdata\s*=", "%s: a request with a body" % name)
                m = re.search(r"method\s*=\s*['\"](\w+)", args)
                if m:
                    self.assertEqual(m.group(1).upper(), "GET", "%s: %s request" % (name, m.group(1)))
            self.assertNotRegex(text, r"urlopen\([^)]*\bdata\s*=", "%s: urlopen with a body" % name)
        # exactly one reviewed POST, and its URL constant is the candle endpoint
        self.assertEqual(posts, [("market_angelone.py", "CANDLE_URL")])
        text = dict(code_files())["market_angelone.py"]
        self.assertRegex(text, r'\nCANDLE_URL = "https://apiconnect\.angelone\.in/rest/secure/angelbroking/'
                               r'historical/v1/getCandleData"\n')
        self.assertEqual(len(re.findall(r"\bCANDLE_URL\s*=", text)), 1, "CANDLE_URL is reassigned")

    def test_no_smartapi_order_route_or_sdk_name_in_tool_code(self):
        for name, text in code_files():
            hit = SMARTAPI_FORBIDDEN.search(text)
            self.assertIsNone(hit, "%s names a SmartAPI trading route or SDK call: %r"
                              % (name, hit.group(0) if hit else None))

    def test_no_broker_sdk_is_imported(self):
        for name, text in code_files():
            for sdk in BROKER_SDKS:
                self.assertNotRegex(text, r"^\s*(import|from)\s+%s\b" % re.escape(sdk),
                                    "%s imports %s" % (name, sdk))

    def test_no_order_placing_call(self):
        for name, text in code_files():
            self.assertIsNone(ORDER_CALLS.search(text), "%s calls an order function" % name)

    def test_connector_tool_named_only_as_text_in_the_order_path(self):
        for name, text in code_files():
            if "place_stock_order" in text:
                self.assertIn(name, CONNECTOR_TEXT_FILES, name)
                self.assertNotRegex(text, r"place_stock_order\s*\(", "%s calls the connector tool" % name)

    def test_the_guard_catches_a_planted_order_call(self):
        # make sure the patterns would actually fire
        self.assertIsNotNone(ORDER_CALLS.search("client.place_order(symbol='INFY')"))
        self.assertEqual(URL.findall("x = 'https://api.groww.in/v1/order/create'")[0][1], "/v1/order/create")
        self.assertRegex("urllib.request.Request(url, data=b'{}')", r"Request\(.*\bdata\s*=")
        for planted in ("smart.placeOrder(params)", "obj.gttCreateRule(rule)", "s.cancelOrder(id, v)",
                        "api.convertPosition(p)", "c.placeOrderFullResponse(o)"):
            self.assertIsNotNone(ORDER_CALLS.search(planted), planted)
        for planted in ("/rest/secure/angelbroking/order/v1/placeOrder",
                        "/gtt-service/rest/secure/angelbroking/gtt/v1/createRule",
                        "/rest/auth/angelbroking/user/v1/loginByPassword", "from SmartApi import SmartConnect"):
            self.assertIsNotNone(SMARTAPI_FORBIDDEN.search(planted), planted)
        self.assertIsNone(SMARTAPI_FORBIDDEN.search(
            "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData"))


if __name__ == "__main__":
    unittest.main()
