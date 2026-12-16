"""Optional scanner context: industry breadth and news/event risk.

Both come from files other skills already write, so the scanner makes no extra
network requests:

  - industry breadth: a swing run with --sector-rotation (its JSON output or
    trader/swing-watchlist.json). A stock's industry comes from the universe
    CSV's Industry column; the component is the share of that industry's
    observed members closing above their fast EMA.
  - event risk: `news.py --json --all` output. Each news tag or exchange
    announcement category can carry a 0-100 score in config; the lowest match
    within the window wins, and news with no scored label counts as 100.

A missing, stale or unusable input leaves the component out (None) with a
reason, never a guessed value. Inputs dated after the scan time are refused.
"""

import csv
import datetime
import json
import os

import market_config


class ContextError(ValueError):
    pass


def _read_json(path, what):
    try:
        with open(path, encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ContextError("could not read %s file %s: %s" % (what, path, exc))


def _symbol(value, config=None):
    try:
        return market_config.base_symbol(str(value or ""), config)
    except market_config.MarketConfigError:
        return None


def industry_map(path, config=None, symbols=None):
    """{SYMBOL: industry} from a universe CSV with Symbol and Industry columns."""
    if not path or not os.path.isfile(path):
        return {}
    selected = set(symbols) if symbols is not None else None
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns = {str(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
            if "symbol" not in columns or "industry" not in columns:
                return {}
            industries = {}
            for line, row in enumerate(reader, 2):
                symbol = _symbol(row.get(columns["symbol"]), config)
                industry = (row.get(columns["industry"]) or "").strip()
                if not symbol or not industry or (selected is not None and symbol not in selected):
                    continue
                prior = industries.get(symbol)
                if prior and prior != industry:
                    raise ContextError("universe CSV line %d conflicts on industry for %s" % (line, symbol))
                industries[symbol] = industry
    except (OSError, UnicodeError, csv.Error) as exc:
        raise ContextError("could not read industry metadata from %s: %s" % (path, exc))
    return industries


def load_sectors(path, as_of_date, settings):
    """Read industry breadth from a swing --sector-rotation output."""
    doc = _read_json(path, "sector")
    rotation = doc.get("sector_rotation") if isinstance(doc, dict) else None
    if rotation is None and isinstance(doc, dict) and "industry_breadth" in doc:
        rotation = doc
    if not isinstance(rotation, dict) or not isinstance(rotation.get("industry_breadth"), list):
        raise ContextError("%s has no sector_rotation.industry_breadth; run swing with "
                           "--sector-rotation" % path)
    try:
        end = datetime.date.fromisoformat(str(rotation.get("observation_end")))
    except ValueError:
        raise ContextError("%s has no readable observation_end date" % path)
    if end > as_of_date:
        raise ContextError("%s runs through %s, after the scan date %s; refusing to look ahead"
                           % (path, end.isoformat(), as_of_date.isoformat()))
    age = (as_of_date - end).days
    by_industry = {}
    for row in rotation["industry_breadth"]:
        if isinstance(row, dict) and row.get("industry"):
            by_industry[str(row["industry"]).strip()] = row
    return {
        "file": os.path.basename(path),
        "observation_end": end.isoformat(),
        "age_days": age,
        "stale": age > settings["sector_max_age_days"],
        "by_industry": by_industry,
    }


def industry_component(symbol, industries, sectors, settings):
    """-> (0-100 or None, detail or None)."""
    if sectors is None:
        return None, None
    detail = {"file": sectors["file"], "observation_end": sectors["observation_end"]}
    if sectors["stale"]:
        detail.update(status="stale", reason="sector file is %d days old (limit %g)"
                      % (sectors["age_days"], settings["sector_max_age_days"]))
        return None, detail
    industry = industries.get(symbol)
    if not industry:
        detail.update(status="no_industry", reason="the universe CSV gives no Industry for %s" % symbol)
        return None, detail
    detail["industry"] = industry
    row = sectors["by_industry"].get(industry)
    if row is None:
        detail.update(status="industry_not_in_file", reason="%s is not in the sector file" % industry)
        return None, detail
    observed, value = row.get("observed"), row.get("above_ema_pct")
    if (isinstance(observed, bool) or not isinstance(observed, (int, float))
            or observed < settings["min_industry_observed"]
            or isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100):
        detail.update(status="too_few_observed",
                      reason="%s has %s observed member%s (need %g)"
                      % (industry, observed, "" if observed == 1 else "s", settings["min_industry_observed"]))
        return None, detail
    detail.update(status="ok", above_ema_pct=float(value), observed=int(observed),
                  members=row.get("members_in_selected_universe"), ema_period=row.get("above_ema_period"))
    return float(value), detail


def _utc(text):
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return market_config.to_utc(parsed)
    return parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def load_news(path, now_utc, settings, config=None):
    """Read `news.py --json --all` output. Unusable files are reported, not guessed at."""
    doc = _read_json(path, "news")
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise ContextError("%s is not news.py --json output" % path)
    checked = _utc(doc.get("checked"))
    if checked is None:
        raise ContextError("%s has no readable 'checked' time" % path)
    if checked > now_utc + datetime.timedelta(minutes=1):
        raise ContextError("%s was checked at %s, after the scan time; refusing to look ahead"
                           % (path, doc["checked"]))
    age_hours = (now_utc - checked).total_seconds() / 3600.0
    news = {"file": os.path.basename(path), "checked": doc["checked"], "age_hours": round(age_hours, 1),
            "usable": True, "reason": None, "tickers": set(), "items": []}
    if not isinstance(doc.get("tickers"), list):
        news.update(usable=False, reason="the file does not list the tickers it checked; "
                                         "re-run news.py --json --all")
    elif not doc.get("include_seen"):
        news.update(usable=False, reason="already-seen items were left out; re-run news.py with --all")
    elif age_hours > settings["news_max_age_hours"]:
        news.update(usable=False, reason="news was checked %.1f hours ago (limit %g)"
                                         % (age_hours, settings["news_max_age_hours"]))
    if not news["usable"]:
        return news
    news["tickers"] = {s for s in (_symbol(t, config) for t in doc["tickers"]) if s}
    for item in doc["items"]:
        if not isinstance(item, dict):
            continue
        symbols = {_symbol(t, config) for t in (item.get("touches") or [])}
        symbols.add(_symbol(item.get("symbol") or item.get("ticker"), config))
        symbols.discard(None)
        labels = set(item.get("tags") or []) | set(item.get("announcement_categories") or [])
        news["items"].append({"symbols": symbols, "time": _utc(item.get("published_at") or item.get("time")),
                              "labels": labels, "title": str(item.get("title") or "")[:120]})
    return news


def event_component(symbol, news, now_utc, settings):
    """-> (0-100 or None, detail or None). Lowest configured label score in the window."""
    if news is None:
        return None, None
    detail = {"file": news["file"], "checked": news["checked"]}
    if not news["usable"]:
        detail.update(status="unusable", reason=news["reason"])
        return None, detail
    if symbol not in news["tickers"]:
        detail.update(status="not_checked", reason="the news run did not cover %s" % symbol)
        return None, detail
    start = now_utc - datetime.timedelta(hours=settings["event_window_hours"])
    scores = settings["event_risk_scores"]
    matched, undated, labels = [], 0, set()
    for item in news["items"]:
        if symbol not in item["symbols"]:
            continue
        if item["time"] is None:
            undated += 1
            continue
        if start <= item["time"] <= now_utc:
            matched.append(item)
            labels |= item["labels"]
    scored = {label: scores[label] for label in labels if label in scores}
    value = float(min(scored.values())) if scored else 100.0
    detail.update(status="ok", items=len(matched), labels=sorted(labels),
                  scored_labels=dict(sorted(scored.items())),
                  window_hours=settings["event_window_hours"],
                  headlines=[item["title"] for item in matched[:3]])
    if undated:
        detail["undated_items_ignored"] = undated
    return value, detail
