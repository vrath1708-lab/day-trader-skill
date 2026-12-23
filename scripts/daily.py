"""The day's bookends: `morning` before the open, `evening` after the close.

    python3 scripts/daily.py morning              # holiday status, data health, Angel One token expiry,
                                                  # open paper positions, yesterday's journal, GO / NO-GO
    python3 scripts/daily.py morning --dry-run    # also replay a past session scan-to-journal (offline)
    python3 scripts/daily.py evening              # today's paper trades, a dated journal snapshot; open
                                                  # swing positions get the day's bar, a raised trailing
                                                  # stop, and their exit-date close (daily charts fetched)

Both read your own files (trader/config.json, trader/watchlist.json,
trader/paper/state.json, trader/state/broker.json) and, in the morning, fetch
one daily chart to check the data provider. Neither talks to a broker or sends
anything anywhere else. A problem is printed as FAIL and makes the exit code
1; a WARN is printed but does not.
"""

import argparse
import datetime
import importlib.util
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import market_config  # noqa: E402
import market_data  # noqa: E402

HEALTH_SYMBOL = {"IN": "INFY", "US": "SPY"}
JOURNAL_DIR = os.path.join("trader", "journal")


def _load(folder, name):
    spec = importlib.util.spec_from_file_location("daily_" + name, os.path.join(_ROOT, folder, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Check:
    """Collects OK / WARN / FAIL lines; FAIL makes the exit code 1."""

    def __init__(self):
        self.lines, self.fails, self.warns = [], 0, 0

    def ok(self, text):
        self.lines.append("  ok    " + text)

    def warn(self, text):
        self.warns += 1
        self.lines.append("  WARN  " + text)

    def fail(self, text):
        self.fails += 1
        self.lines.append("  FAIL  " + text)

    def info(self, text):
        self.lines.append("        " + text)


def previous_session(day, cfg):
    """The last trading day before `day`, or None if the calendar cannot say (unknown year)."""
    d = day - datetime.timedelta(days=1)
    for _ in range(15):
        if cfg["market"] == "IN" and not market_config.calendar_known(d, cfg):
            return None
        if market_config.trading_day(d, cfg)[0]:
            return d
        d -= datetime.timedelta(days=1)
    return None


def expected_last_close(now_local, cfg):
    """The session whose daily close should be available now: today after the close, else the one before."""
    today = now_local.date()
    bounds = market_config.session(today, cfg) if market_config.trading_day(today, cfg)[0] else None
    if bounds is not None and now_local.time() >= bounds[1]:
        return today
    return previous_session(today, cfg)


def calendar_check(chk, today, cfg):
    trading, reason = market_config.trading_day(today, cfg)
    note = market_config.calendar_note(today, cfg)
    if cfg["market"] == "IN" and not market_config.calendar_known(today, cfg):
        chk.fail("holiday calendar: %s" % note)
        return False
    if trading:
        bounds = market_config.session(today, cfg)
        chk.ok("%s is a trading day (%s to %s %s)" % (today.isoformat(), bounds[0].strftime("%H:%M"),
                                                      bounds[1].strftime("%H:%M"), cfg["timezone_label"]))
    else:
        chk.ok("%s: market closed (%s)" % (today.isoformat(), reason))
    try:
        thin = market_config.reduced_liquidity_day(today, cfg)
    except market_config.MarketConfigError as exc:
        chk.fail("reduced-liquidity setting: %s" % exc)
        thin = None
    if thin:
        chk.warn(thin)
    expiry = market_config.calendar_expiry_note(today, cfg)
    if expiry:
        chk.warn(expiry[len("WARNING: "):] if expiry.startswith("WARNING: ") else expiry)
    return trading


def _default_yahoo(symbol, cfg, rng="10d"):
    import time
    import urllib.request
    import market_cache
    import market_yahoo

    def open_url(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", "replace")
    return market_yahoo.get("/v8/finance/chart/%s?range=%s&interval=1d" % (market_config.yahoo_url_symbol(
        symbol, cfg), rng), open_url, time.sleep, market_data.ProviderError, market_cache.CACHE_DIR, 5.0)


def _one_day_close(one_day, expected, cfg):
    """Yahoo's 1-day chart close dated `expected`, or None. Yahoo's multi-day daily series can
    carry the last session's bar with no close for hours after the close (seen 17 Dec 2026)
    while the 1-day chart already has it: that bar is Yahoo's own, nothing is derived."""
    try:
        res = json.loads(one_day())["chart"]["result"][0]
        closes = res["indicators"]["quote"][0].get("close") or []
        for stamp, close in zip(res.get("timestamp") or [], closes):
            local = market_config.to_local(datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc)
                                           .replace(tzinfo=None), cfg)
            if close is not None and local.date() == expected:
                return close
    except (market_data.ProviderError, ValueError, KeyError, IndexError, TypeError):
        return None
    return None


def _in_session(now_local, cfg):
    """True between today's open and close on a trading day."""
    today = now_local.date()
    if not market_config.trading_day(today, cfg)[0]:
        return False
    bounds = market_config.session(today, cfg)
    return bounds is not None and bounds[0] <= now_local.time() < bounds[1]


def provider_check(chk, now_local, cfg, symbol=None, yahoo=None, one_day=None):
    """Fetch one daily chart from the active provider; FAIL if it fails or its last close is stale."""
    name = market_data.selected_provider(cfg)
    symbol = symbol or HEALTH_SYMBOL.get(cfg["market"], "SPY")
    yahoo = yahoo or (lambda: _default_yahoo(symbol, cfg))
    try:
        result = market_data.fetch_text(symbol, "1d", 10, yahoo, cfg, warn=chk.warn)
        res = json.loads(result.text)["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        stamps = [t for t, c in zip(res.get("timestamp") or [], q.get("close") or []) if c is not None]
    except (market_data.ProviderError, ValueError, KeyError, IndexError, TypeError) as exc:
        chk.fail("data provider %s: %s" % (name, exc))
        return None
    if not stamps:
        chk.fail("data provider %s returned no closes for %s" % (name, symbol))
        return None
    last = market_config.to_local(datetime.datetime.fromtimestamp(stamps[-1], datetime.timezone.utc)
                                  .replace(tzinfo=None), cfg).date()
    expected = expected_last_close(now_local, cfg)
    label = "%s (%s)" % (result.provider, market_data.PROVIDER_LABELS.get(result.provider, "Yahoo, free, can lag"))
    if expected is None:
        chk.warn("data provider %s answered; last %s close %s (the calendar cannot say which session to expect)"
                 % (label, symbol, last))
    elif last < expected and result.provider == "yahoo" and _one_day_close(
            one_day or (lambda: _default_yahoo(symbol, cfg, "1d")), expected, cfg) is not None:
        chk.ok("data provider %s healthy: %s closes through %s (the %s close from Yahoo's 1-day chart; "
               "its longer daily series had none yet)" % (label, symbol, expected, expected))
        last = expected
    elif last < expected:
        chk.fail("STALE: %s's last %s close is %s, but the %s session has closed; do not scan on it yet"
                 % (label, symbol, last, expected))
    elif last > expected and _in_session(now_local, cfg) and last == now_local.date():
        dates = {market_config.to_local(datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
                                        .replace(tzinfo=None), cfg).date() for t in stamps}
        if expected in dates:
            chk.ok("data provider %s healthy: %s closes through %s, and today's session is in progress "
                   "(its bar is still forming)" % (label, symbol, expected))
        else:
            chk.fail("STALE: %s has today's %s bar but no close for the %s session; do not scan on it yet"
                     % (label, symbol, expected))
    elif last > expected:
        chk.warn("%s's last %s bar is %s, a session still in progress (expected the %s close)"
                 % (label, symbol, last, expected))
    else:
        chk.ok("data provider %s healthy: %s closes through %s" % (label, symbol, last))
    for note in result.metadata.get("quality") or []:
        chk.warn("data note: %s" % note)
    return last


def watchlist_check(chk, path, now_local, cfg):
    """The watchlist's data date (the first 10 characters of as_of, as both scans write it) against
    the session whose close should be available now."""
    if not os.path.exists(path):
        chk.info("no watchlist at %s yet (run the scanner)" % path)
        return
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        as_of = str(doc.get("as_of") or "")
        data_day = datetime.date.fromisoformat(as_of[:10])
    except (OSError, ValueError) as exc:
        chk.warn("watchlist %s is unreadable or undated: %s" % (path, exc))
        return
    expected = expected_last_close(now_local, cfg)
    hits = len(doc.get("hits") or [])
    if expected is not None and data_day < expected and data_day != now_local.date():
        chk.warn("watchlist %s is built on %s data (%s); the %s close is due: rescan before acting on it"
                 % (path, data_day, as_of, expected))
    else:
        chk.ok("watchlist %s: %s, %d hit%s" % (path, as_of, hits, "" if hits == 1 else "s"))


PATHS = ("swing", "intraday")


def default_path(cfg):
    """"swing" (the default) or "intraday", from "default_path" in trader/config.json; anything else fails."""
    value = cfg.get("default_path", "swing")
    if value not in PATHS:
        raise market_config.MarketConfigError("default_path must be one of %s (got %r)" % (", ".join(PATHS), value))
    return value


def swing_check(chk, path, now_local, cfg, show=5):
    """The latest swing research (trader-swing's watchlist): its date, gaps and top names, never a pick."""
    try:
        which = default_path(cfg)
    except market_config.MarketConfigError as exc:
        chk.fail(str(exc))
        return None
    budget = cfg.get("budget")
    money = (market_config.format_money(budget, cfg, 0) if isinstance(budget, (int, float)) and budget > 0
             else "this budget")
    if which == "swing":
        chk.info("Default path at %s: swing research (weekly, daily, 4-hour or hourly bars, relative strength "
                 "vs %s). Every tested day's 5-minute breakouts were COST-DOMINATED; an intraday trade needs a "
                 "stop at least as wide as the \"min\" width the scanner prints on each row." % (money, "NIFTY 50" if cfg["market"] == "IN" else "the market benchmark"))
    else:
        chk.info("Default path: intraday (\"default_path\": \"intraday\" in the config). Skip any row the "
                 "scanner marks COST-DOMINATED.")
    if not os.path.exists(path):
        chk.info("no swing research at %s yet: python3 trader-swing/swing.py --timeframe daily "
                 "(or weekly, 4h, 1h)" % path)
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        last = datetime.date.fromisoformat(str(doc.get("last_bar_date") or "")[:10])
    except (OSError, ValueError) as exc:
        chk.warn("swing research %s is unreadable or undated: %s" % (path, exc))
        return None
    expected = expected_last_close(now_local, cfg)
    timeframe = doc.get("timeframe", "?")
    if timeframe in ("daily", "weekly") and expected is not None and last < expected:
        chk.warn("swing research %s (%s bars) ends %s; the %s close is due: rerun swing before using it"
                 % (path, timeframe, last, expected))
    else:
        chk.ok("swing research %s: %s bars through %s, %s of %s charts scored"
               % (path, timeframe, last, doc.get("scanned"), doc.get("universe")))
    if doc.get("benchmark_behind"):
        chk.warn(doc["benchmark_behind"])
    ranked = sorted(doc.get("candidates") or [], key=lambda c: -(c.get("score") or 0))[:show]
    if ranked:
        chk.info("highest scores (research, not picks): " + ", ".join(
            "%s %.0f (RS %+.1f%%)" % (c["symbol"], c.get("score") or 0, c.get("relative_strength_pct") or 0)
            for c in ranked))
    return doc


def paper_positions(cfg, root):
    """-> (positions, error, closed trades). No paper account yet is not an error (positions None,
    error None); a corrupt or unreadable state file is, and the caller prints it as FAIL."""
    paper = _load("trader-paper", "paper")
    if not os.path.exists(os.path.join(root, paper.STATE_RELATIVE_PATH)):
        return None, None, []
    try:
        _, state = paper._read_state(cfg, root)
    except paper.PaperError as exc:
        return None, str(exc), []
    return state.get("positions") or [], None, state.get("closed_trades") or []


# ---------------------------------------------------------------- swing positions, each evening

TICK = 0.05


def _default_chart(symbol, interval, rng, cfg):
    """One Yahoo chart (or the configured provider's) as text: daily or 5-minute bars."""
    import time
    import urllib.request
    import market_cache
    import market_yahoo

    def open_url(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", "replace")

    def yahoo():
        return market_yahoo.get("/v8/finance/chart/%s?range=%s&interval=%s" % (
            market_config.yahoo_url_symbol(symbol, cfg), rng, interval), open_url, time.sleep,
            market_data.ProviderError, market_cache.CACHE_DIR, 5.0)
    days = {"5d": 5, "1mo": 30, "3mo": 90, "6mo": 180, "1y": 365}.get(rng, 90)
    return market_data.fetch_text(symbol, interval, days, yahoo, cfg).text


def _chart_bars(text, cfg):
    """[(local datetime, open, high, low, close)] with every OHLC present; incomplete bars are left out."""
    res = json.loads(text)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(res.get("timestamp") or []):
        vals = [(q.get(k) or [None] * (i + 1))[i] if i < len(q.get(k) or []) else None
                for k in ("open", "high", "low", "close")]
        if t is None or any(v is None for v in vals):
            continue
        local = market_config.to_local(datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
                                       .replace(tzinfo=None), cfg)
        out.append((local,) + tuple(float(v) for v in vals))
    return out


def _floor_tick(x):
    return round(int(x / TICK + 1e-9) * TICK, 2)


def _move_stop_alert(root, sym, new_stop):
    """Point the plan's stop alert (trader/alerts.json, id <sym>-plan-stop) at the raised stop. True if moved."""
    path = os.path.join(root, "trader", "alerts.json")
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return False
    moved = False
    for rule in doc.get("rules") or [] if isinstance(doc, dict) else []:
        if isinstance(rule, dict) and rule.get("id") == "%s-plan-stop" % sym.lower():
            rule["price"] = new_stop
            moved = True
    if moved:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    return moved


def swing_update(chk, cfg, root, today, now_local, chart=None, write=True):
    """Feed each open swing paper position the sessions it has not seen, up to `today`'s close:
    the rest of the entry day from 5-minute bars after the entry, then one daily bar a session. After
    each session a trailing stop is raised (never lowered), and on the exit date a position still
    open is closed at the close. A session with no complete bar stops that position's update: nothing
    is filled. Paper only; no broker is called."""
    paper = _load("trader-paper", "paper")
    chart = chart or (lambda sym, interval, rng: _default_chart(sym, interval, rng, cfg))
    try:
        _, state = paper._read_state(cfg, root)
    except paper.PaperError as exc:
        chk.fail("paper account: %s" % exc)
        return
    swings = [p for p in state.get("positions") or [] if p.get("horizon") == "swing"]
    if not swings:
        return
    bounds = market_config.session(today, cfg) if market_config.trading_day(today, cfg)[0] else None
    done_today = now_local.date() > today or (bounds is not None and now_local.time() >= bounds[1])
    last_done = today if done_today and bounds is not None else previous_session(today, cfg)
    for pos in swings:
        sym = pos["symbol"]
        opened = datetime.datetime.fromisoformat(str(pos["opened_at"])[:19])
        last_bar = datetime.datetime.fromisoformat(str(pos["last_bar_at"])[:19]) if pos.get("last_bar_at") else None
        try:
            daily = _chart_bars(chart(sym, "1d", "6mo"), cfg)
        except (market_data.ProviderError, ValueError, KeyError, IndexError, TypeError) as exc:
            chk.fail("%s swing update: no daily chart (%s); nothing was fed" % (sym, exc))
            continue
        by_day = {b[0].date(): b for b in daily}
        sessions, d = [], opened.date()
        while last_done is not None and d <= last_done:
            if market_config.trading_day(d, cfg)[0]:
                sessions.append(d)
            d += datetime.timedelta(days=1)
        rule = pos.get("exit_rule") or {}
        fed = 0
        closed = False
        for day in sessions:
            close_dt = datetime.datetime.combine(day, market_config.session(day, cfg)[1])
            if last_bar is not None and close_dt <= last_bar:
                continue
            if day == opened.date():
                try:
                    rest = [b for b in _chart_bars(chart(sym, "5m", "1mo"), cfg)
                            if b[0].date() == day and b[0] >= opened and b[0].minute % 5 == 0 and b[0].second == 0
                            and b[0] + datetime.timedelta(minutes=5) <= close_dt]
                except (market_data.ProviderError, ValueError, KeyError, IndexError, TypeError) as exc:
                    chk.warn("%s: no 5-minute bars for the entry day %s (%s); not fed, rerun later" % (sym, day, exc))
                    break
                if not rest or rest[-1][0] + datetime.timedelta(minutes=5) != close_dt:
                    chk.warn("%s: the 5-minute bars after the %s entry on %s do not reach the %s close yet "
                             "(last %s); not fed, rerun later" % (
                                 sym, opened.strftime("%H:%M"), day, close_dt.strftime("%H:%M"),
                                 rest[-1][0].strftime("%H:%M") if rest else "none"))
                    break
                bar = (close_dt, rest[0][1], max(b[2] for b in rest), min(b[3] for b in rest), rest[-1][4])
                what = "the rest of %s after the %s entry (%d five-minute bars)" % (day, opened.strftime("%H:%M"),
                                                                                    len(rest))
            elif day in by_day:
                bar = (close_dt,) + by_day[day][1:]
                what = "the %s daily bar" % day
            else:
                chk.warn("%s: the provider has no complete %s bar yet; stopped before it, nothing filled. "
                         "Rerun evening later" % (sym, day))
                break
            if not write:
                chk.info("%s: would feed %s (O %.2f H %.2f L %.2f C %.2f)" % ((sym, what) + bar[1:]))
                fed += 1
                continue
            stamp = close_dt.strftime("%Y-%m-%dT%H:%M:%S")
            result = paper.update_bar(sym, bar[1], bar[2], bar[3], bar[4], cfg, stamp, project_root=root)
            fed += 1
            item = (result.get("results") or [{}])[0]
            if item.get("status") == "closed":
                chk.ok("%s: %s closed it at %s (%s), net %s" % (sym, what, item["exit"], item["reason"],
                                                                market_config.format_money(item["net_pnl"], cfg)))
                closed = True
                break
            if rule.get("type") == "trail":
                best = max([by_day[x][4] for x in sessions if x in by_day and x <= day] + [bar[4]])
                new = _floor_tick(best - float(rule["atr_multiple"]) * float(rule["atr"]))
                _, now_state = paper._read_state(cfg, root)
                cur = next(p for p in now_state["positions"] if p["symbol"] == sym)
                if new > cur["stop"] and new < bar[4] and new < cur["target"]:
                    paper.raise_stop(sym, new, cfg, stamp, project_root=root, why="trail")
                    chk.ok("%s: trailing stop raised from %s to %s (highest close %.2f - %s x ATR %s)%s"
                           % (sym, cur["stop"], new, best, rule["atr_multiple"], rule["atr"],
                              "; the stop alert moved too" if _move_stop_alert(root, sym, new) else ""))
            if pos.get("exit_by") and day.isoformat() >= str(pos["exit_by"]):
                after = (close_dt + datetime.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S")
                res = paper.close_trade(sym, bar[4], cfg, after, reason="time_exit", project_root=root)
                t = (res.get("trades") or [{}])[0]
                chk.ok("%s: the hold's exit date %s: closed at the close %s, net %s"
                       % (sym, pos["exit_by"], bar[4], market_config.format_money(t.get("net_pnl") or 0, cfg)))
                closed = True
                break
        if not sessions or (last_bar is not None and all(
                datetime.datetime.combine(x, market_config.session(x, cfg)[1]) <= last_bar for x in sessions)):
            chk.info("%s swing: nothing new to feed (the next session to record has not closed yet)" % sym)
        if not closed and write:
            _, now_state = paper._read_state(cfg, root)
            cur = next((p for p in now_state["positions"] if p["symbol"] == sym), None)
            if cur:
                chk.info("%s swing: held, stop %s, target %s, last %s, exit by %s (%d session%s fed now)"
                         % (sym, cur["stop"], cur["target"], cur["mark_price"], cur.get("exit_by"), fed,
                            "" if fed == 1 else "s"))


def journal_summary(cfg, day_from, day_to, root="."):
    """The journal for the period from the paper ledger and broker log under `root`; an unreadable
    or corrupt record comes back as the error (a FAIL for the caller)."""
    journal = _load("trader-journal", "journal")
    try:
        rep = journal.build(cfg, "all", day_from, day_to, os.path.join(root, journal.PAPER_STATE),
                            os.path.join(root, journal.BROKER_STATE))
    except journal.JournalError as exc:
        return None, str(exc)
    return rep, None


def _position_stop(p):
    """trader-paper stores the stop as "stop"; older records may say "stop_loss"."""
    return p.get("stop") if p.get("stop") is not None else p.get("stop_loss")


def _journal_lines(rep, cfg):
    m = rep["metrics"]
    n = m.get("trades", 0)
    if not n:
        return ["no completed trades"]
    money = lambda v: market_config.format_money(v, cfg)  # noqa: E731
    pnl = sum(t["pnl"] for t in rep["trades"])
    r_values = [t.get("r_basis") for t in rep["trades"] if t.get("r_basis") is not None]
    line = "%d trade%s, %s P&L %s" % (n, "" if n == 1 else "s", m.get("pnl_basis", "net"), money(round(pnl, 2)))
    if r_values:
        line += ", average %+.2fR" % (sum(r_values) / len(r_values))
    return [line, "confidence: %s" % confidence_label(n)]


def confidence_label(n):
    if n < 30:
        return "noise (under 30 trades)"
    if n < 100:
        return "weak (30 to 99 trades)"
    return "usable (100+ trades)"


def cmd_morning(a, cfg, now_local, yahoo=None, one_day=None, environ=None):
    chk = Check()
    today = now_local.date()
    print("Morning check, %s %s (%s market)." % (now_local.strftime("%a %Y-%m-%d %H:%M"), cfg["timezone_label"],
                                                 cfg["market"]))
    print("Calendar:")
    calendar_check(chk, today, cfg)
    print("\n".join(chk.lines)); chk.lines = []
    print("Data:")
    if a.offline:
        chk.info("provider check skipped (--offline)")
    else:
        provider_check(chk, now_local, cfg, a.symbol, yahoo, one_day)
    watchlist_check(chk, a.watchlist, now_local, cfg)
    print("\n".join(chk.lines)); chk.lines = []
    print("Research path:")
    swing_check(chk, a.swing, now_local, cfg)
    print("\n".join(chk.lines)); chk.lines = []
    if cfg["market"] == "IN":
        print("Angel One token:")
        token_check(chk, now_local, cfg, environ)
        print("\n".join(chk.lines)); chk.lines = []
    print("Paper account:")
    positions, err, _ = paper_positions(cfg, a.root)
    if err:
        chk.fail("paper account: %s" % err)
    elif positions is None:
        chk.info("no isolated paper account at %s yet" % os.path.join("trader", "paper", "state.json"))
    elif positions:
        for p in positions:
            chk.warn("OPEN overnight: %s %s shares from %s, stop %s, target %s (a day trade should be flat)"
                     % (p.get("symbol"), p.get("quantity"), p.get("entry_price"), _position_stop(p),
                        p.get("target")))
    else:
        chk.ok("no open paper positions")
    print("\n".join(chk.lines)); chk.lines = []
    prev = previous_session(today, cfg)
    print("Journal, last session (%s):" % (prev or "unknown"))
    if prev is None:
        chk.warn("cannot tell the previous session from the calendar")
    else:
        rep, err = journal_summary(cfg, prev, prev, a.root)
        if err:
            chk.fail("journal: %s" % err)
        else:
            for line in _journal_lines(rep, cfg):
                chk.info(line)
    print("\n".join(chk.lines)); chk.lines = []
    if getattr(a, "dry_run", False):
        here = os.path.dirname(os.path.realpath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import dry_run
        print("Pipeline:")
        code, results = dry_run.run(out=lambda line: print("  " + line))
        for stage, state, text in results:
            if state != "PASS":
                chk.fails += 1
    return finish(chk, go_no_go=True)


def token_check(chk, now_local, cfg, environ=None):
    """The saved Angel One token's expiry, read locally; the token itself is never printed."""
    import market_angelone
    hours = market_config.session(now_local.date(), cfg)
    close_utc = None
    if hours:
        close_utc = market_config.to_utc(datetime.datetime.combine(now_local.date(), hours[1]), cfg)
        if close_utc.tzinfo is None:
            close_utc = close_utc.replace(tzinfo=datetime.timezone.utc)
    now_utc = market_config.to_utc(now_local, cfg)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=datetime.timezone.utc)
    st = market_angelone.token_status(environ, now_utc, close_utc)
    active = market_data.selected_provider(cfg) == "angelone"
    if st["state"] == "valid":
        chk.ok("Angel One token " + st["text"])
    elif st["state"] == "not_configured":
        (chk.fail if active else chk.info)("Angel One " + st["text"] + (
            "" if active else "; only needed for --provider angelone"))
    elif st["state"] == "expired" and active:
        chk.fail("Angel One token " + st["text"])
    else:
        chk.warn("Angel One token " + st["text"] + ("" if active else " (only needed for --provider angelone)"))
    return st


def cmd_evening(a, cfg, now_local):
    chk = Check()
    today = now_local.date()
    print("Evening wrap-up, %s %s (%s market)." % (now_local.strftime("%a %Y-%m-%d %H:%M"), cfg["timezone_label"],
                                                   cfg["market"]))
    if cfg["market"] == "IN" and not market_config.calendar_known(today, cfg):
        chk.fail("holiday calendar: %s" % market_config.calendar_note(today, cfg))
        return finish(chk)
    trading = market_config.trading_day(today, cfg)[0]
    bounds = market_config.session(today, cfg) if trading else None
    in_session = bounds is not None and bounds[0] <= now_local.time() < bounds[1]
    if in_session and not a.force:
        chk.fail("the %s session is still open until %s; run evening after the close (or --force)"
                 % (today, bounds[1].strftime("%H:%M")))
        return finish(chk)
    before_close = in_session
    if not in_session and not (bounds is not None and now_local.time() >= bounds[1]):
        # before today's open, or a weekend or holiday: wrap up the last session that closed
        last = previous_session(today, cfg)
        if last is None:
            chk.fail("cannot tell which session to wrap up: %s" % market_config.calendar_note(
                today - datetime.timedelta(days=1), cfg))
            return finish(chk)
        print("Wrapping up the last session, %s (the %s session has not started)."
              % (last.isoformat(), today.isoformat()) if bounds is not None else
              "Wrapping up the last session, %s (%s is not a trading day)." % (last.isoformat(), today.isoformat()))
        today = last
    positions, err, closed = paper_positions(cfg, a.root)
    print("Paper trades on %s:" % today.isoformat())
    if err:
        chk.fail("paper account: %s" % err)
    elif positions is None:
        chk.info("no isolated paper account at %s yet" % os.path.join("trader", "paper", "state.json"))
    else:
        todays = [t for t in closed if str(t.get("closed_at", ""))[:10] == today.isoformat()]
        for t in todays:
            chk.info("%s %s x %s: %s at %s, net %s" % (
                t.get("trade_id"), t.get("symbol"), t.get("quantity"), t.get("exit_reason"), t.get("exit_price"),
                market_config.format_money(t.get("net_pnl") or 0, cfg)))
        if not todays:
            chk.info("no paper trades closed on %s" % today.isoformat())
        if any(p.get("horizon") == "swing" for p in positions or []):
            print("\n".join(chk.lines)); chk.lines = []
            print("Swing positions:")
            swing_update(chk, cfg, a.root, today, now_local, chart=getattr(a, "_chart", None),
                         write=not a.no_write)
            positions = paper_positions(cfg, a.root)[0] or []
        for p in [p for p in positions or [] if p.get("horizon") != "swing"]:
            chk.fail("%s: %s %s shares. Record the exit with paper.py close (at the price "
                     "you would have got) or paper.py bars --flat-by; nothing was closed for you"
                     % ("still open (before the close, --force)" if before_close else "STILL OPEN after the close",
                        p.get("symbol"), p.get("quantity")))
    print("\n".join(chk.lines)); chk.lines = []
    print("Journal:")
    rep, jerr = journal_summary(cfg, today, today, a.root)
    if jerr:
        chk.fail("journal: %s" % jerr)
    else:
        for line in _journal_lines(rep, cfg):
            chk.info("%s: %s" % (today.isoformat(), line))
        start = today - datetime.timedelta(days=27)
        month, _ = journal_summary(cfg, start, today, a.root)
        if month:
            for line in _journal_lines(month, cfg):
                chk.info("last 4 weeks: " + line)
        if not a.no_write:
            path = snapshot_path(a.root, today)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"date": today.isoformat(), "today": rep,
                           "last_4_weeks": month, "written_at": now_local.isoformat(sep=" ")}, fh, indent=2)
            chk.ok("wrote %s" % os.path.relpath(path, a.root))
    print("\n".join(chk.lines)); chk.lines = []
    return finish(chk)


def snapshot_path(root, day):
    """trader/journal/YYYY-MM-DD.json; an existing snapshot is never overwritten (-2, -3 ... instead)."""
    base = os.path.join(root, JOURNAL_DIR, day.isoformat())
    path, n = base + ".json", 2
    while os.path.exists(path):
        path, n = "%s-%d.json" % (base, n), n + 1
    return path


def finish(chk, go_no_go=False):
    if chk.lines:
        print("\n".join(chk.lines))
    if chk.fails:
        print("%d problem%s (FAIL above). Fix before trading." % (chk.fails, "" if chk.fails == 1 else "s"))
        if go_no_go:
            print("NO-GO: do not start the session until every FAIL above is fixed.")
        return 1
    if go_no_go:
        print("GO for a supervised PAPER session%s. Tickets only; nothing is ever sent to a broker." % (
            "" if not chk.warns else ", after reading the %d warning%s above" % (
                chk.warns, "" if chk.warns == 1 else "s")))
    print("No failures%s. No proven edge: paper trade first." % (
        "" if not chk.warns else " (%d warning%s)" % (chk.warns, "" if chk.warns == 1 else "s")))
    return 0


def main(argv=None, yahoo=None, one_day=None, environ=None, chart=None):
    ap = argparse.ArgumentParser(description="Morning check and evening wrap-up. Read-only; no broker calls.")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("morning", "evening"):
        p = sub.add_parser(name)
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--now", default=None, help='pin the market-local time, "YYYY-MM-DD HH:MM"')
        p.add_argument("--root", default=".", help="the folder holding trader/ (default: here)")
    sub.choices["morning"].add_argument("--offline", action="store_true", help="skip the provider check")
    sub.choices["morning"].add_argument("--symbol", default=None, help="the chart used to check the provider")
    sub.choices["morning"].add_argument("--watchlist", default=os.path.join("trader", "watchlist.json"))
    sub.choices["morning"].add_argument("--swing", default=os.path.join("trader", "swing-watchlist.json"),
                                        help="trader-swing's output (default trader/swing-watchlist.json)")
    sub.choices["morning"].add_argument("--dry-run", action="store_true",
                                        help="also replay a past session end to end from cached data "
                                             "(scan to journal), PASS/FAIL per stage; offline")
    sub.choices["evening"].add_argument("--force", action="store_true", help="run before the close")
    sub.choices["evening"].add_argument("--no-write", action="store_true", help="do not write the journal snapshot")
    market_data.add_provider_argument(ap)
    a = ap.parse_args(argv)
    market_data.start_run(a)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        cfg = market_config.load_config(os.path.join(a.root, a.config) if not os.path.isabs(a.config) else a.config)
    except market_config.MarketConfigError as exc:
        print("daily.py: FAIL config: %s" % exc, file=sys.stderr)
        return 1
    if a.now:
        try:
            now_local = datetime.datetime.strptime(a.now, "%Y-%m-%d %H:%M")
        except ValueError:
            print("daily.py: --now wants YYYY-MM-DD HH:MM", file=sys.stderr)
            return 1
    else:
        now_local = market_config.to_local(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None), cfg)
    if a.cmd == "morning":
        return cmd_morning(a, cfg, now_local, yahoo, one_day, environ)
    a._chart = chart
    return cmd_evening(a, cfg, now_local)


if __name__ == "__main__":
    sys.exit(main())
