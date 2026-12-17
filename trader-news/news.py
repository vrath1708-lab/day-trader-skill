#!/usr/bin/env python3
"""News monitor for trader-news. Standard library only.

Watches headlines and SEC filings for the stocks you watch or hold and
prints only what is new since the last check, newest first, with how far each
stock has moved today and a flag on anything that touches your tickers.

    python3 news.py                                  # watchlist + plan + portfolio tickers
    python3 news.py --tickers TSLA NVDA AMD
    python3 news.py --tickers TSLA --all --hours 72  # everything in the last 3 days, seen or not
    python3 news.py --no-sec                         # skip SEC filings
    python3 news.py --no-moves                       # skip the price line per ticker

Your tickers, when --tickers is not given: every hit in trader/watchlist.json
(trader-scanner), the symbol in trader/plan.json (trader-exit) and the
positions in trader/portfolio.json.

Sources:
  - Yahoo Finance headline RSS:
    https://feeds.finance.yahoo.com/rss/2.0/headline?s=<TICKER>&region=<MARKET>&lang=<LANGUAGE>
  - NSE and BSE public corporate-announcement RSS feeds in market=IN, one request
    each per run.
  - SEC EDGAR filings Atom feed for the company (8-K by default: earnings,
    executive changes, deals, restatements):
    https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=<CIK>&type=8-K&count=10&output=atom
    SEC needs a User-Agent with your name and email (sec_user_agent in
    trader/config.json or SEC_USER_AGENT). Without one the SEC part is skipped
    and the tool says so; headlines still run.

  - The move: Yahoo Finance's chart endpoint (unofficial, can lag), the last
    price against the previous close:
    https://query2.finance.yahoo.com/v8/finance/chart/<TICKER>?range=1d&interval=5m

Times print in the configured market timezone. State: trader/state/news.json remembers
what you have seen (30 days), so an item shows once. Offline: --offline DIR
reads yahoo-<TICKER>.xml, chart-<TICKER>.json, sec-<FORM>-<CIK>.xml and
company_tickers.json from DIR. The tests use it.

Headlines are leads, not facts: open the story before acting, and treat
nothing here as advice.
"""

import argparse
import csv
import datetime as _dt
import email.utils
import gzip
import hashlib
import json
import os
import re
import sys
import time
import http.client
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # realpath: works through linked installs
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from typing import Optional, Sequence

import market_config

YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline"
NSE_ANNOUNCEMENTS = "https://nsearchives.nseindia.in/content/RSS/Online_announcements.xml"
BSE_ANNOUNCEMENTS = "https://www.bseindia.com/data/xml/announcements.aspx"
CHART = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=5m"
SEC_FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=%s&type=%s"
            "&dateb=&owner=include&count=%d&output=atom")
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
PLACEHOLDER = "you@example.com"
BROWSER_UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
# NSE's archive host stalls the long "compatible; ...; +URL" form until the read times out, but
# answers this plain, still self-identifying product token at once (checked 2026-12-16).
NSE_UA = "day-trader-skill/2.0 (RSS reader)"
KEEP_DAYS = 30
MOVE_PCT = 3.0  # a stock this far from the previous close is flagged as moving
POSITIVE_SENTIMENT = re.compile(
    r"\b(?:beat|beats|growth|profit|approval|approved|award|raise|raises|raised|"
    r"upgrade|upgraded|surge|surges|gain|gains|record high|dividend|buyback)\b", re.I)
NEGATIVE_SENTIMENT = re.compile(
    r"\b(?:miss|misses|loss|losses|cut|cuts|warning|downgrade|downgraded|lawsuit|"
    r"halt|fraud|bankruptcy|breach|recall|resign|resignation|probe|decline|falls|"
    r"drops|slumps)\b", re.I)
RUMOUR_MARKERS = re.compile(
    r"\b(?:rumou?rs?|unconfirmed|alleged(?:ly)?)\b", re.I)

ITEMS_8K = {
    "1.01": "material agreement", "1.02": "agreement ended", "1.03": "bankruptcy",
    "1.05": "cybersecurity incident", "2.01": "acquisition or sale of assets",
    "2.02": "earnings results", "2.03": "new debt", "2.04": "debt acceleration",
    "2.05": "restructuring costs", "2.06": "impairment", "3.01": "delisting notice",
    "3.02": "unregistered share sale", "3.03": "shareholder rights change",
    "4.01": "auditor change", "4.02": "past financials no longer reliable",
    "5.01": "change in control", "5.02": "director or officer change",
    "5.03": "bylaws or fiscal year change", "5.07": "shareholder vote results",
    "7.01": "Regulation FD disclosure", "8.01": "other events", "9.01": "exhibits",
}
# exchange announcement categories -> the tags every item carries
CATEGORY_TAGS = {
    "results": "earnings", "board_meeting": "board", "dividend": "capital", "stock_split": "capital",
    "bonus_issue": "capital", "fundraising": "capital", "partly_paid_call": "capital",
    "merger_acquisition": "deal", "insider_promoter_disclosure": "insider",
    "material_development": "material", "debt_servicing": "debt",
}
# syndicated market-research releases that only name-drop listed companies
INDUSTRY_REPORT = re.compile(
    r"\bmarket\b.{0,80}\b(?:forecast|size|share|outlook|report)\b.{0,80}"
    r"\b(?:grow|reach|cagr|billion|million|trillion)\b", re.I)
INDUSTRY_REPORT_SOURCE = re.compile(
    r"added to (?:ResearchAndMarkets|MarketsandMarkets|Research and Markets)", re.I)
PLACEHOLDER_TEXT = {"enclosed", "attached", "please find enclosed", "please find attached",
                    "enclosed herewith", "attached herewith", "pfa", "as attached", "as enclosed"}
IMPORTANT_ITEMS = {"1.03", "1.05", "2.02", "2.04", "2.06", "3.01", "4.02", "5.01", "5.02"}
KEYWORDS = [
    ("earnings", r"\bearnings\b|\bresults\b|\bEPS\b|\bguidance\b"
                 r"|\b(?:profit|revenue|sales|earnings)\s+(?:forecast|outlook)\b"),
    ("analyst", r"\bupgrade[sd]?\b|\bdowngrade[sd]?\b|price target|\boutperform\b|\bunderperform\b"),
    ("legal", r"\blawsuit\b|\bsued\b|\bprobe\b|\binvestigation\b|\bSEC charges\b|\bantitrust\b|\bjudge\b|\bcourt\b"),
    ("deal", r"\bacqui(?:re|res|red|sition)\b|\bmerger\b|\bbuyout\b|\btakeover\b|\bdeal\b"),
    ("capital", r"\bdividend\b|\bbuyback\b|\brepurchase\b|\bstock split\b"
                r"|\b(?:public|share|stock|secondary|rights|follow-on)\s+offering\b|\boffering of (?:shares|stock)\b"),
    ("people", r"\bCEO\b|\bCFO\b|\bresign|\bsteps down\b|\bappoint"),
    ("risk", r"\brecall\b|\bbankrupt|\bdefault\b|\bdelist|\bhack|\bbreach\b|\boutage\b"),
    ("halt", r"\bhalt(?:s|ed)?\b|\btrading (?:pause|suspen)"),
    ("regulatory", r"\bFDA\b|\bapproval\b|\bapproves\b|\bclinical\b|\bFTC\b|\bDOJ\b"),
    ("macro", r"\bFed\b|\bFOMC\b|\bCPI\b|\binflation\b|\bjobs report\b|\bpayrolls\b|\btariffs?\b|\bfutures\b"),
]
ANNOUNCEMENT_CATEGORY_PATTERNS = [
    ("results", r"\b(?:audited|unaudited|financial|quarterly|annual|half-yearly|half yearly|q[1-4])\s+(?:financial\s+)?results?\b|\bfinancial results?\b|\bresults announcement\b"),
    ("board_meeting", r"\bboard of directors\b|\bboard meeting\b|\bmeeting of the board\b"),
    ("dividend", r"\bdividend\b"),
    ("stock_split", r"\bstock split\b|\bsub-division\b|\bsubdivision of shares\b"),
    ("bonus_issue", r"\bbonus issue\b|\bbonus shares?\b"),
    ("merger_acquisition", r"\bmerger\b|\bacquisition\b|\bamalgamation\b|\btakeover\b|\bscheme of arrangement\b"),
    ("fundraising", r"\bfund[ -]?rais(?:e|ing)\b|\bpreferential issue\b|\bqualified institutions placement\b|\bqip\b|\bright issue\b|\bissue of securities\b"),
    ("insider_promoter_disclosure", r"\bpromoter\b|\binsider trading\b|\bshareholding pattern\b|\bsubstantial acquisition\b|\bsast\b|\bpit regulations?\b"),
    ("debt_servicing", r"\bcommercial paper\b|\bnon[- ]convertible debentures?\b|\bNCDs?\b|\binterest payment\b"
                       r"|\bpayment of interest\b|\bdebentures?\b|\bbonds? (?:issue|allotment|redemption)\b"),
    ("partly_paid_call", r"\bpartly paid(?:-up)?\b|\bcall money\b|\bfirst and final call\b"),
    ("material_development", r"\bregulation 30\b|\bmaterial event\b|\bmaterial development\b|\bmajor order\b|\bcommencement of commercial operations\b"),
]


class NewsError(Exception):
    pass


# ---------------------------------------------------------------- time

def _nth_sunday(year, month, n):
    d = _dt.date(year, month, 1)
    d += _dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + _dt.timedelta(weeks=n - 1)


def eastern_offset(utc):
    return market_config.utc_offset_hours(utc)


def to_eastern(utc):
    """Aware or naive UTC -> naive configured market wall-clock time."""
    return market_config.to_local(utc)


# ---------------------------------------------------------------- inputs

def load_json(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def watch_from_files(portfolio="trader/portfolio.json", watchlist="trader/watchlist.json",
                     plan="trader/plan.json"):
    """{ticker: name or None}: the scanner's hits, the planned trade and your holdings."""
    out = {}
    wl = load_json(watchlist) or {}
    for h in wl.get("hits", []):
        sym = h.get("symbol") or h.get("ticker")
        if sym:
            out[sym.upper()] = h.get("name")
    pl = load_json(plan) or {}
    if pl.get("symbol"):
        out.setdefault(pl["symbol"].upper(), pl.get("name"))
    pf = load_json(portfolio) or {}
    for p in pf.get("positions", []):
        sym = p.get("ticker") or p.get("symbol")
        if sym:
            out[sym.upper()] = p.get("name") or out.get(sym.upper())
    return out


def sec_user_agent(cli=None, config="trader/config.json"):
    ua = (cli or os.environ.get("SEC_USER_AGENT") or "").strip()
    if not ua:
        cfg = load_json(config) or {}
        ua = str(cfg.get("sec_user_agent") or "").strip()
    if not ua or "@" not in ua or PLACEHOLDER in ua:
        return None
    return ua


# ---------------------------------------------------------------- fetching

class Fetcher(object):
    def __init__(self, sec_ua=None, offline=None, pause=0.15):
        self.sec_ua = sec_ua
        self.offline = offline
        self.pause = pause
        self._last = 0.0

    def get(self, url, name, sec=False):
        if self.offline:
            path = os.path.join(self.offline, name)
            if not os.path.isfile(path):
                raise NewsError("offline: no file %s" % path)
            with open(path, "rb") as fh:
                return fh.read()
        if sec and not self.sec_ua:
            raise NewsError("no SEC User-Agent set")
        gap = time.time() - self._last
        if gap < self.pause:
            time.sleep(self.pause - gap)
        self._last = time.time()
        host = urllib.parse.urlsplit(url).hostname or ""
        agent = self.sec_ua if sec else NSE_UA if host.endswith("nseindia.in") else BROWSER_UA
        headers = {"User-Agent": agent, "Accept-Encoding": "gzip"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as exc:
            raise NewsError("HTTP %s for %s" % (exc.code, url))
        except urllib.error.URLError as exc:
            raise NewsError("could not reach %s: %s" % (url, exc.reason))
        except (OSError, http.client.HTTPException) as exc:  # read timeouts, dropped connections
            raise NewsError("could not read %s: %s" % (url, exc or type(exc).__name__))


def yahoo_symbol(ticker):
    return market_config.yahoo_symbol(ticker)


def yahoo_url(ticker):
    profile = market_config.current()
    query = urllib.parse.urlencode({
        "s": yahoo_symbol(ticker),
        "region": profile["yahoo_region"],
        "lang": profile["yahoo_language"],
    })
    return "%s?%s" % (YAHOO, query)


def cik_map(fetcher, state):
    """ticker -> 10-digit CIK, from SEC's company_tickers.json (cached in state)."""
    cached = state.setdefault("ciks", {})
    if cached:
        return cached
    data = json.loads(fetcher.get(TICKERS_URL, "company_tickers.json", sec=True).decode("utf-8"))
    for v in data.values():
        cached.setdefault(v["ticker"].upper().replace("-", "."), str(v["cik_str"]).zfill(10))
    return cached


# ---------------------------------------------------------------- parsing

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _text(el, name):
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def parse_time(value):
    """Yahoo/NSE/BSE RSS or SEC Atom timestamp -> aware UTC datetime, or None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:
            d = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                local = _dt.datetime.strptime(value, "%d-%b-%Y %H:%M:%S")
            except ValueError:
                return None
            return market_config.to_utc(local).replace(tzinfo=_dt.timezone.utc)
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.astimezone(_dt.timezone.utc)


def parse_rss(data, ticker):
    """Yahoo headline RSS -> items."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("RSS for %s is not valid XML: %s" % (ticker, exc))
    out = []
    for it in root.iter("item"):
        title = _text(it, "title")
        link = _text(it, "link")
        guid = _text(it, "guid") or link
        out.append({"id": "rss:" + guid, "source": "Yahoo Finance", "kind": "headline",
                    "ticker": ticker, "title": title, "summary": _text(it, "description"),
                    "link": link, "time": parse_time(_text(it, "pubDate"))})
    return out


def _company_key(value):
    value = re.sub(r"\bltd\b\.?", "limited", str(value or "").lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value).split())


def _official_bse_url(value):
    try:
        parsed = urllib.parse.urlsplit(str(value or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if (parsed.scheme.lower() != "https"
                or host not in ("www.bseindia.com", "bseindia.com")
                or parsed.username is not None or parsed.password is not None):
            return False
        return parsed.port in (None, 443)
    except ValueError:
        return False


def _publication_timezone(value):
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed and parsed.tzinfo:
            return str(parsed.tzinfo)
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo:
            return "source UTC offset"
    except (AttributeError, TypeError, ValueError):
        pass
    return "%s (assumed; source omitted offset)" % market_config.current()["timezone"]


def _placeholder(text):
    """'Enclosed', 'Please find attached.' and similar say nothing about the filing."""
    return re.sub(r"[^a-z ]", "", (text or "").lower()).strip() in PLACEHOLDER_TEXT


def _display_title(text, company, exchange):
    if _placeholder(text):
        return "%s filing (no description in the %s feed; open the attachment)" % (company, exchange)
    return text


def classify_announcement(headline, content="", source_category=""):
    """Return heuristic topic labels for an exchange announcement."""
    searchable = " ".join((headline or "", content or "", source_category or ""))
    categories = [name for name, pattern in ANNOUNCEMENT_CATEGORY_PATTERNS
                  if re.search(pattern, searchable, re.I)]
    return categories or ["other_corporate"]


def _announcement_item(exchange, ticker, company, item_id, headline, content, link,
                       published_at, retrieved_at, feed_url, source_category=None,
                       security_code=None, publication_time_raw=None,
                       display_title=None):
    headline = (headline or "").strip()
    content = (content or "").strip()
    source_category = (source_category or "").strip() or None
    categories = classify_announcement(headline, content, source_category or "")
    if retrieved_at is None:
        retrieved_at = _dt.datetime.now(_dt.timezone.utc)
    elif retrieved_at.tzinfo is None:
        retrieved_at = retrieved_at.replace(tzinfo=_dt.timezone.utc)
    else:
        retrieved_at = retrieved_at.astimezone(_dt.timezone.utc)
    item = {
        "id": item_id,
        "source_ids": [item_id],
        "source": exchange,
        "kind": "filing",
        "ticker": ticker,
        "symbol": ticker,
        "company": company,
        "exchange": exchange,
        "announcement_category": categories[0],
        "announcement_categories": categories,
        "category_source": "keyword_inference",
        "source_category": source_category,
        "title": _display_title(display_title or content or headline, company or headline, exchange),
        "summary": content,
        "link": link,
        "time": published_at,
        "published_at": published_at,
        "published_at_raw": publication_time_raw,
        "retrieved_at": retrieved_at,
        "source_url": link,
        "original_headline": headline,
        "original_content": content or None,
        "content_source": "RSS description" if content else None,
        "publication_timezone": _publication_timezone(
            publication_time_raw or (published_at.isoformat() if published_at else "")),
        "feed_url": feed_url,
        "source_type": "official_exchange_rss",
        "source_verified": True,
        "source_references": [{
            "exchange": exchange,
            "source_url": link,
            "feed_url": feed_url,
        }],
        "source_exchanges": [exchange],
    }
    if security_code:
        item["scrip_code"] = security_code
    return item


def nse_company_names(watch, errors=None):
    """Resolve watched NSE symbols to names using the configured universe CSV."""
    errors = [] if errors is None else errors
    names = {ticker: str(name) for ticker, name in watch.items() if name}
    path = market_config.bundled_path(market_config.current().get("universe_file"))
    if not path:
        errors.append("NSE/BSE announcements need a configured universe_file with company names.")
        return names
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or not {"Symbol", "Company Name"}.issubset(reader.fieldnames):
                errors.append("NSE/BSE announcements need Symbol and Company Name columns in %s." % path)
                return names
            for row in reader:
                ticker = (row.get("Symbol") or "").strip().upper()
                company = (row.get("Company Name") or "").strip()
                if ticker in watch and company:
                    names.setdefault(ticker, company)
    except (OSError, UnicodeError, csv.Error) as exc:
        errors.append("NSE/BSE announcements cannot read company names from %s: %s" % (path, exc))
        return names
    missing = sorted(set(watch) - set(names))
    if missing:
        errors.append("NSE/BSE announcements cannot match company names for %s; add names to the "
                      "configured universe CSV or watchlist." % ", ".join(missing))
    return names


def parse_nse_announcements(data, watch, names, retrieved_at=None):
    """NSE's public announcements RSS -> items for watched companies."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("NSE announcements are not valid XML: %s" % exc)
    company_keys = [(ticker, _company_key(name)) for ticker, name in names.items()
                    if ticker in watch and _company_key(name)]
    out = []
    for entry in root.iter("item"):
        rss_title = _text(entry, "title")
        summary = _text(entry, "description")
        searchable = _company_key("%s %s" % (rss_title, summary))
        matches = [(ticker, key) for ticker, key in company_keys if key in searchable]
        if matches:
            longest = max(len(key) for _, key in matches)
            tickers = sorted({ticker for ticker, key in matches if len(key) == longest})
        else:
            tickers = []
        if not tickers:
            continue
        title = re.split(r"\s*\|SUBJECT:", summary, maxsplit=1, flags=re.I)[0].strip()
        if not title:
            title = rss_title
        link = _text(entry, "link")
        guid = _text(entry, "guid") or link
        published_at = parse_time(_text(entry, "pubDate"))
        subject_match = re.search(r"\|\s*SUBJECT:\s*(.*)$", summary, re.I)
        source_category = subject_match.group(1).strip() if subject_match else None
        for ticker in tickers:
            out.append(_announcement_item(
                "NSE", ticker, names.get(ticker) or ticker, "nse:" + guid,
                rss_title, summary, link, published_at, retrieved_at,
                NSE_ANNOUNCEMENTS, source_category,
                publication_time_raw=_text(entry, "pubDate"), display_title=title))
    return out


def parse_bse_announcements(data, watch, names, retrieved_at=None, errors=None):
    """BSE's public RSS -> verified, company-matched exchange announcements."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("BSE announcements are not valid XML: %s" % exc)
    channel_title = _text(root, "title")
    if (_local(root.tag).lower() != "rss"
            or "bse" not in channel_title.lower()
            or "announcement" not in channel_title.lower()):
        raise NewsError("BSE announcements response is not the expected corporate RSS feed")

    company_keys = [(ticker, _company_key(name)) for ticker, name in names.items()
                    if ticker in watch and _company_key(name)]
    out = []
    rejected = {"title": 0, "url": 0, "time": 0}
    for entry in root.iter():
        if _local(entry.tag) != "item":
            continue
        rss_title = _text(entry, "title")
        summary = _text(entry, "description")
        searchable = _company_key("%s %s" % (rss_title, summary))
        matches = [(ticker, key) for ticker, key in company_keys if key in searchable]
        if not matches:
            continue
        longest = max(len(key) for _, key in matches)
        tickers = sorted({ticker for ticker, key in matches if len(key) == longest})
        if not rss_title:
            rejected["title"] += 1
            continue
        link = _text(entry, "link")
        if not _official_bse_url(link):
            rejected["url"] += 1
            continue
        raw_time = _text(entry, "pubDate")
        published_at = parse_time(raw_time)
        if published_at is None:
            rejected["time"] += 1
            continue
        security_code = _text(entry, "scripcode") or None
        guid = _text(entry, "guid") or link
        source_category = _text(entry, "category") or None
        for ticker in tickers:
            item_id = "bse:%s:%s:%s" % (
                security_code or ticker, published_at.isoformat(), guid)
            out.append(_announcement_item(
                "BSE", ticker, names.get(ticker) or ticker, item_id,
                rss_title, summary, link, published_at, retrieved_at,
                BSE_ANNOUNCEMENTS, source_category, security_code,
                raw_time, summary))
    if errors is not None and any(rejected.values()):
        errors.append("BSE announcements skipped matched items with missing titles (%d), "
                      "untrusted attachment links (%d), or invalid publication times (%d)." %
                      (rejected["title"], rejected["url"], rejected["time"]))
    return out


def parse_sec_atom(data, ticker):
    """EDGAR company filings Atom -> items."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("SEC feed for %s is not valid XML: %s" % (ticker, exc))
    company = ""
    for el in root.iter():
        if _local(el.tag) == "conformed-name":
            company = (el.text or "").strip()
            break
    out = []
    for entry in root.iter():
        if _local(entry.tag) != "entry":
            continue
        form = _text(entry, "filing-type")
        acc = _text(entry, "accession-number")
        items = re.findall(r"\d+\.\d+", _text(entry, "items-desc"))
        labels = [ITEMS_8K.get(i, "item " + i) for i in items if i != "9.01"]
        link = ""
        for c in entry.iter():
            if _local(c.tag) == "link":
                link = c.get("href", "")
        title = "%s filed a %s" % (company or ticker, form)
        if labels:
            title += ": " + ", ".join(labels)
        out.append({"id": "sec:" + acc, "source": "SEC EDGAR", "kind": "filing", "form": form,
                    "ticker": ticker, "title": title, "summary": _text(entry, "form-name"),
                    "items": items, "important": bool(set(items) & IMPORTANT_ITEMS),
                    "link": link, "time": parse_time(_text(entry, "updated")),
                    "source_type": "regulatory_filing", "source_verified": True})
    return out


def parse_chart(data, ticker):
    """Yahoo chart JSON -> {"ticker", "price", "prev_close", "pct", "time"} or raise."""
    try:
        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        meta = doc["chart"]["result"][0]["meta"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise NewsError("chart for %s is not usable" % ticker)
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not price or not prev:
        raise NewsError("chart for %s has no price" % ticker)
    when = meta.get("regularMarketTime")
    return {"ticker": ticker, "price": round(float(price), 2), "prev_close": round(float(prev), 2),
            "pct": round((float(price) / float(prev) - 1) * 100, 2),
            "time": _dt.datetime.fromtimestamp(when, _dt.timezone.utc) if when else None}


def collect_moves(fetcher, watch, errors=None):
    errors = [] if errors is None else errors
    out = []
    for t in sorted(watch):
        name = "chart-%s.json" % t
        try:
            try:
                data = fetcher.get(CHART % ("query2", market_config.yahoo_url_symbol(t)), name)
            except NewsError as exc:
                if fetcher.offline or not re.search(r"HTTP (429|5\d\d)", str(exc)):
                    raise
                data = fetcher.get(CHART % ("query1", market_config.yahoo_url_symbol(t)), name)
            out.append(parse_chart(data, t))
        except NewsError as exc:
            if not (fetcher.offline and "no file" in str(exc)):
                errors.append("price for %s: %s" % (t, exc))
    return out


def mention_patterns(watch):
    pats = {}
    for t, name in watch.items():
        alts = [r"\(%s\)" % re.escape(t), r"\$%s\b" % re.escape(t),
                r"\b(?:NYSE|NASDAQ|Nasdaq)\s*:\s*%s\b" % re.escape(t)]
        if name and len(name) >= 4:
            alts.append(r"\b%s\b" % re.escape(name).replace(r"\ ", r"[\s-]"))
        pats[t] = re.compile("|".join(alts))
    return pats


def tag(items, watch):
    """Which of your tickers each item touches, and why it matters."""
    pats = mention_patterns(watch)
    for it in items:
        hay = "%s %s" % (it["title"], it.get("summary") or "")
        touches = {it["ticker"]} if it["ticker"] in watch else set()
        for t, rx in pats.items():
            if rx.search(hay):
                touches.add(t)
        it["touches"] = sorted(touches)
        it["tags"] = [label for label, rx in KEYWORDS if re.search(rx, hay, re.I)]
        if it["kind"] == "filing" and "2.02" in it.get("items", []) and "earnings" not in it["tags"]:
            it["tags"].insert(0, "earnings")
        for category in it.get("announcement_categories") or []:
            label = CATEGORY_TAGS.get(category)
            if label and label not in it["tags"]:
                it["tags"].append(label)
        if it["kind"] != "filing" and (INDUSTRY_REPORT.search(it["title"]) or INDUSTRY_REPORT_SOURCE.search(hay)):
            # a market-size release mentions the company; it is not news about the company
            it["tags"] = ["industry_report"]
            it["industry_report"] = True
    return items


def annotate_intelligence(items, now, freshness_hours=48):
    """Attach provenance and explicitly heuristic interpretation labels."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=_dt.timezone.utc)
    else:
        now = now.astimezone(_dt.timezone.utc)
    for it in items:
        source_type = it.get("source_type")
        source = it.get("source")
        if source_type == "official_exchange_rss":
            reliability = "official_primary"
            information_type = "official_exchange_filing"
        elif source_type == "regulatory_filing" or source == "SEC EDGAR":
            reliability = "regulatory_primary"
            information_type = "regulatory_filing"
        elif source == "Yahoo Finance":
            reliability = "aggregated_headline_source"
            information_type = "reported_headline"
        else:
            reliability = "unknown"
            information_type = "unverified_report"

        text = "%s %s" % (it.get("title") or "", it.get("summary") or "")
        if it.get("industry_report"):
            information_type = "industry_report"
        elif RUMOUR_MARKERS.search(text):
            information_type = "reported_rumour"
        positive = bool(POSITIVE_SENTIMENT.search(text))
        negative = bool(NEGATIVE_SENTIMENT.search(text))
        sentiment = ("mixed" if positive and negative else
                     "positive" if positive else
                     "negative" if negative else "unclassified")

        published = it.get("published_at") or it.get("time")
        age_minutes = None
        if published is None:
            freshness = "unknown"
        else:
            if published.tzinfo is None:
                published = published.replace(tzinfo=_dt.timezone.utc)
            else:
                published = published.astimezone(_dt.timezone.utc)
            age_minutes = (now - published).total_seconds() / 60.0
            if age_minutes < 0:
                freshness = "future_dated"
            elif age_minutes <= freshness_hours * 60:
                freshness = "fresh"
            else:
                freshness = "stale"

        it.update({
            "information_type": information_type,
            "source_reliability": reliability,
            "freshness": freshness,
            "freshness_age_minutes": age_minutes,
            "sentiment": sentiment,
            "sentiment_method": "keyword_heuristic",
            "sentiment_is_fact": False,
        })
    return items


NSE_SUBJECT = re.compile(
    r"informed the Exchange regarding\s+(?:a press release[^'\"]*?titled\s+)?['\"\u201c](.+?)['\"\u201d]"
    r"\.?\s*(?:\|SUBJECT:|$)", re.I)


def _nse_subject(text):
    """The quoted subject inside NSE's wrapper sentence, or '' when there is none."""
    match = NSE_SUBJECT.search(text or "")
    return match.group(1).strip() if match else ""


def dedupe(items):
    """One item per story: same id, or same link, or same title the same day."""
    seen, out = {}, []
    for it in items:
        if it.get("announcement_category"):
            keys = [it["id"]]
            content = _company_key(it.get("original_content") or it.get("title"))
            when = it.get("time")
            company = _company_key(it.get("company") or it.get("ticker"))
            if content and company and when:
                keys.append("announcement|%s|%s|%s" %
                            (company, content, when.date()))
                # NSE wraps the subject BSE gives bare: "X has informed the Exchange regarding '<subject>'"
                subject = _company_key(_nse_subject(it.get("original_content") or ""))
                if subject:
                    keys.append("announcement|%s|%s|%s" % (company, subject, when.date()))
        else:
            keys = [it["id"], it["link"],
                    "%s|%s" % (re.sub(r"\W+", " ", it["title"].lower()).strip(),
                               it["time"].date() if it["time"] else "")]
        hit = next((seen[k] for k in keys if k and k in seen), None)
        if hit is not None:
            for t in it.get("touches", []):
                if t not in hit["touches"]:
                    hit["touches"].append(t)
            hit["touches"].sort()
            if it.get("announcement_category"):
                source_ids = hit.setdefault("source_ids", [hit["id"]])
                for source_id in it.get("source_ids", [it["id"]]):
                    if source_id not in source_ids:
                        source_ids.append(source_id)
                references = hit.setdefault("source_references", [])
                for reference in it.get("source_references", []):
                    if reference not in references:
                        references.append(reference)
                exchanges = set(hit.get("source_exchanges", []))
                exchanges.update(it.get("source_exchanges", []))
                hit["source_exchanges"] = sorted(exchanges)
            continue
        for k in keys:
            if k:
                seen[k] = it
        out.append(it)
    return out


def fingerprint(it):
    return hashlib.sha1(it["id"].encode("utf-8")).hexdigest()[:16]


def fingerprints(it):
    source_ids = it.get("source_ids") or [it["id"]]
    return [hashlib.sha1(source_id.encode("utf-8")).hexdigest()[:16]
            for source_id in source_ids]


# ---------------------------------------------------------------- the check

def collect(fetcher, watch, state, sec=True, forms=("8-K",), count=10, errors=None):
    errors = [] if errors is None else errors
    profile = market_config.current()
    india_market = profile["market"] == "IN"
    if sec and india_market:
        errors.append("SEC filings skipped for market=IN; public NSE announcements are enabled, "
                      "and BSE announcements are also enabled.")
        sec = False
    items = []
    for t in sorted(watch):
        try:
            headlines = parse_rss(fetcher.get(yahoo_url(t), "yahoo-%s.xml" % t), t)
            retrieved_at = _dt.datetime.now(_dt.timezone.utc)
            for item in headlines:
                item["retrieved_at"] = retrieved_at
            items += headlines
        except NewsError as exc:
            errors.append("headlines for %s: %s" % (t, exc))
    if india_market:
        names = nse_company_names(watch, errors)
        try:
            data = fetcher.get(NSE_ANNOUNCEMENTS, "nse-announcements.xml")
            retrieved_at = _dt.datetime.now(_dt.timezone.utc)
            items += parse_nse_announcements(data, watch, names, retrieved_at)
        except NewsError as exc:
            errors.append("NSE announcements: %s" % exc)
        try:
            data = fetcher.get(BSE_ANNOUNCEMENTS, "bse-announcements.xml")
            retrieved_at = _dt.datetime.now(_dt.timezone.utc)
            items += parse_bse_announcements(
                data, watch, names, retrieved_at, errors)
        except NewsError as exc:
            errors.append("BSE announcements: %s" % exc)
    if sec:
        try:
            ciks = cik_map(fetcher, state)
        except NewsError as exc:
            errors.append("SEC ticker list: %s" % exc)
            ciks = {}
        for t in sorted(watch):
            cik = ciks.get(t)
            if not cik:
                if ciks:
                    errors.append("no SEC CIK for %s" % t)
                continue
            for form in forms:
                try:
                    data = fetcher.get(SEC_FEED % (cik, form, count),
                                       "sec-%s-%s.xml" % (form, cik), sec=True)
                    items += parse_sec_atom(data, t)
                except NewsError as exc:
                    errors.append("SEC %s for %s: %s" % (form, t, exc))
    return items


def in_window(items, now, hours=48):
    """Items whose time falls inside the --hours window (an unknown time counts as inside)."""
    cutoff = now - _dt.timedelta(hours=hours)
    ahead = now + _dt.timedelta(minutes=10)  # a pinned --now: nothing from after it
    return [it for it in items if it["time"] is None or cutoff <= it["time"] <= ahead]


def select(items, state, now, hours=48, show_all=False):
    """Items within the window; only unseen ones unless show_all."""
    seen = state.setdefault("seen", {})
    out = []
    for it in in_window(items, now, hours):
        it["new"] = not any(fp in seen for fp in fingerprints(it))
        if it["new"] or show_all:
            out.append(it)
    out.sort(key=lambda i: (i["time"] or now), reverse=True)
    return out


def remember(items, state, now):
    seen = state.setdefault("seen", {})
    stamp = now.isoformat()
    for it in items:
        for fp in fingerprints(it):
            seen.setdefault(fp, stamp)
    cutoff = (now - _dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    state["last_check"] = stamp


def render_moves(moves, move_pct=MOVE_PCT, now=None):
    """One line a ticker. The price's date is shown when it is not today's (after midnight the
    last price is the previous session's, and its previous close is the session before that)."""
    out = []
    today = to_eastern(now).date() if now is not None else None
    for m in moves:
        flag = "MOVING" if abs(m["pct"]) >= move_pct else ""
        when = ""
        if m.get("time"):
            local = to_eastern(m["time"])
            when = " at %s %s" % (local.strftime("%H:%M") if today is None or local.date() == today
                                  else local.strftime("%a %d %b %H:%M"),
                                  market_config.current()["timezone_label"])
        out.append("%-6s %s %+.2f%% vs the previous close %s%s  %s" % (
            m["ticker"], format_move_price(m["price"]), m["pct"],
            format_move_price(m["prev_close"]), when, flag))
    return out


def format_move_price(value):
    text = market_config.format_money(value)
    if market_config.current()["currency"] == "USD":
        return text[1:]
    return text


def _quiet_line(hours, include_seen, hidden=None):
    """What an empty result means: nothing at all in the window, or only nothing new.

    hidden is how many items in the window were already shown on an earlier check (None: unknown)."""
    window = ("in the last %g hour%s" % (hours, "" if hours == 1 else "s")) if hours else "in the window"
    if include_seen or hidden == 0:
        return "No items %s." % window
    if hidden is None:
        return "Nothing new %s (--all includes items shown on an earlier check)." % window
    return "Nothing new %s (items shown on an earlier check are hidden; --all includes them)." % window


def render(items, errors, now, moves=None, move_pct=MOVE_PCT, hours=None, include_seen=False, hidden=None):
    out = render_moves(moves or [], move_pct, now)
    if out:
        out.append("")
    if not items:
        out.append(_quiet_line(hours, include_seen, hidden))
    for it in items:
        when = (to_eastern(it["time"]).strftime("%Y-%m-%d %H:%M")
                + " " + market_config.current()["timezone_label"]) if it["time"] else "time unknown"
        mark = "!" if it.get("important") else " "
        who = ",".join(it["touches"]) or it["ticker"]
        source = "/".join(it["source_exchanges"]) if len(it.get("source_exchanges") or []) > 1 else it["source"]
        out.append("%s %s  %-11s %-13s %s" % (mark, when, who, source, it["title"]))
        extra = []
        if it["tags"]:
            extra.append("tags: " + ", ".join(it["tags"]))
        extra.append("type: %s; source tier: %s; freshness: %s; sentiment: %s "
                     "(keyword heuristic, not fact)" % (
                         it.get("information_type", "unclassified"),
                         it.get("source_reliability", "unknown"),
                         it.get("freshness", "unknown"),
                         it.get("sentiment", "unclassified")))
        extra.append(it["link"])
        out.append("      " + "  ".join(extra))
    for e in errors:
        out.append("note: %s" % e)
    out.append("Checked %s. Headlines are leads, not facts; open the story before acting. "
               "Not financial advice." % (to_eastern(now).strftime("%Y-%m-%d %H:%M")
                                           + " " + market_config.current()["timezone_label"]))
    return "\n".join(out) + "\n"


def _json_ready(items):
    out = []
    for it in items:
        d = dict(it)
        for key in ("time", "published_at", "retrieved_at"):
            value = it.get(key)
            d[key] = value.isoformat() if value else None
        out.append(d)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("symbols", nargs="*", metavar="TICKER", help="same as --tickers")
    ap.add_argument("--tickers", nargs="*", help="default: watchlist + plan + portfolio")
    ap.add_argument("--portfolio", default="trader/portfolio.json")
    ap.add_argument("--watchlist", default="trader/watchlist.json")
    ap.add_argument("--plan", default="trader/plan.json")
    ap.add_argument("--state", default="trader/state/news.json")
    ap.add_argument("--hours", type=float, default=48, help="ignore items older than this")
    ap.add_argument("--all", action="store_true", help="show seen items too")
    ap.add_argument("--forms", default="8-K", help="SEC forms to watch, comma separated")
    ap.add_argument("--no-sec", action="store_true", help="skip SEC filings")
    ap.add_argument("--no-moves", action="store_true", help="skip the price line per ticker")
    ap.add_argument("--move-pct", type=float, default=MOVE_PCT, help="flag a move this big (percent)")
    ap.add_argument("--user-agent", help="SEC User-Agent: \"Your Name you@example.com\"")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--now", help="ISO time, for reproducible runs")
    ap.add_argument("--dry-run", action="store_true", help="do not update the state file")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        market_config.load_config(args.config)
    except market_config.MarketConfigError as exc:
        print("news: %s" % exc, file=sys.stderr)
        return 2
    tickers = list(args.symbols or []) + list(args.tickers or [])
    if tickers:
        watch = {t.upper(): None for t in tickers}
        known = watch_from_files(args.portfolio, args.watchlist, args.plan)
        watch.update({t: known[t] for t in watch if known.get(t)})
    else:
        watch = watch_from_files(args.portfolio, args.watchlist, args.plan)
    if not watch:
        print("news: no tickers. Pass --tickers, or run /trader-scanner first (it writes "
              "trader/watchlist.json).", file=sys.stderr)
        return 2
    now = parse_time(args.now) if args.now else _dt.datetime.now(_dt.timezone.utc)
    state = load_json(args.state) or {}
    errors = []
    sec = not args.no_sec
    if sec and market_config.current()["market"] == "IN":
        errors.append("SEC filings skipped for market=IN; public NSE announcements are enabled, "
                      "and BSE announcements are also enabled.")
        sec = False
    ua = sec_user_agent(args.user_agent, args.config) if sec else None
    if sec and not ua and not args.offline:
        errors.append("SEC filings skipped: set sec_user_agent in trader/config.json or "
                      "SEC_USER_AGENT (\"Your Name you@example.com\") to include them")
        sec = False
    fetcher = Fetcher(ua, offline=args.offline)
    forms = [f.strip().upper() for f in args.forms.split(",") if f.strip()]
    items = collect(fetcher, watch, state, sec=sec, forms=forms, errors=errors)
    items = dedupe(tag(items, watch))
    annotate_intelligence(items, now, args.hours)
    shown = select(items, state, now, hours=args.hours, show_all=args.all)
    moves = [] if args.no_moves else collect_moves(fetcher, watch, errors)
    if args.json:
        mv = [dict(m, time=m["time"].isoformat() if m.get("time") else None,
                   moving=abs(m["pct"]) >= args.move_pct) for m in moves]
        print(json.dumps({"checked": now.isoformat(), "tickers": sorted(watch), "hours": args.hours,
                          "include_seen": bool(args.all), "moves": mv, "items": _json_ready(shown),
                          "notes": errors}, indent=2))
    else:
        hidden = len(in_window(items, now, args.hours)) - len(shown)
        sys.stdout.write(render(shown, errors, now, moves, args.move_pct, args.hours, bool(args.all), hidden))
    if not args.dry_run:
        remember(shown, state, now)   # only what was shown: a later, wider window still shows the rest
        folder = os.path.dirname(args.state)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(args.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
            fh.write("\n")
    return 0 if any(i["new"] for i in shown) else 1


if __name__ == "__main__":
    sys.exit(main())
