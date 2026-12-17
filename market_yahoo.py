"""Shared Yahoo Finance chart fetching and chart data-quality flags.

Network: `get` is the per-host strategy that trader-entry and trader-exit used as two
identical copies: query2 first, one retry on the same host after `backoff` seconds on an
HTTP 429, then query1 on a 429 or 5xx. A 404 returns Yahoo's JSON body (it says why, for
example an unknown ticker) or raises. Responses go through market_cache, so a cached
answer is reused exactly as before.

Quality: `quality_notes` reads a parsed v8 chart and returns plain warnings. It never
changes a bar: null closes are reported (the tools already drop them) and a zero-volume
bar whose price moved is reported as unreliable volume (a price cannot move without
trades). Nothing is filled in.
"""

import datetime
import urllib.error

import market_cache

HOSTS = ("query2", "query1")


def get(path, open_url, sleep, error, cache_dir, backoff, hosts=HOSTS):
    """GET https://<host>.finance.yahoo.com<path> -> text. Raises `error` (an exception class)."""
    last = "no answer"
    for host in hosts:
        url = "https://%s.finance.yahoo.com%s" % (host, path)
        for attempt in (0, 1):
            try:
                return market_cache.cached_get(url, lambda: open_url(url), cache_dir)
            except market_cache.CacheError as e:
                raise error(str(e))
            except urllib.error.HTTPError as e:
                code, body = e.code, None
                try:
                    if code == 404:     # Yahoo says why in the body: an unknown ticker
                        body = e.read().decode("utf-8", "replace")
                except OSError as exc:
                    raise error("could not read Yahoo's HTTP 404 response: %s" % exc)
                finally:
                    try:
                        e.close()
                    except OSError as exc:
                        raise error("could not close Yahoo's HTTP %d response: %s" % (code, exc))
                if code == 404:
                    if body:
                        return body
                    raise error("Yahoo has no chart at %s (HTTP 404)" % url.split("?")[0])
                last = "HTTP %d" % code
                if code == 429 and attempt == 0:
                    sleep(backoff)
                    continue
                if code == 429 or code >= 500:
                    break
                raise error("Yahoo answered HTTP %d for %s" % (code, url.split("?")[0]))
            except urllib.error.URLError as e:
                last = "could not connect: %s" % (e.reason,)
                break
            except OSError as e:
                last = "network error: %s" % (e,)
                break
    raise error("Yahoo did not answer (%s on query2 and query1): wait a minute and try again" % last)


def _local_hhmm(ts, utc_offset_seconds):
    t = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(ts) + int(utc_offset_seconds or 0))
    return t.strftime("%H:%M"), t.date()


def quality_notes(chart_json, open_hhmm=None, utc_offset_seconds=None, label=""):
    """Plain warnings about a parsed Yahoo v8 chart dict ({"chart": {"result": [...]}}).

    - null closes: counted; the bars are dropped by the tools, never filled.
    - zero volume on a bar whose price moved: counted; with open_hhmm ("09:15") the opening
      bars are counted separately, since Yahoo often reports 0 for NSE's 09:15 bar.
    Returns [] for anything it cannot read (the caller's own parser reports that)."""
    try:
        res = chart_json["chart"]["result"][0]
        ts = res.get("timestamp") or []
        q = res["indicators"]["quote"][0]
        opens, highs, lows, closes = q.get("open"), q.get("high"), q.get("low"), q.get("close")
        vols = q.get("volume")
    except (KeyError, IndexError, TypeError):
        return []
    if not ts or not isinstance(closes, list):
        return []
    if utc_offset_seconds is None:
        utc_offset_seconds = (res.get("meta") or {}).get("gmtoffset") or 0
    null_close, zero_open, zero_other, open_days = 0, 0, 0, set()
    for i in range(len(ts)):
        c = closes[i] if i < len(closes) else None
        if c is None:
            null_close += 1
            continue
        if not isinstance(vols, list) or i >= len(vols) or vols[i] != 0:
            continue
        o = opens[i] if isinstance(opens, list) and i < len(opens) else None
        h = highs[i] if isinstance(highs, list) and i < len(highs) else None
        lo = lows[i] if isinstance(lows, list) and i < len(lows) else None
        prices = [p for p in (o, h, lo, c) if p is not None]
        if len(prices) < 2 or max(prices) == min(prices):
            continue   # no price movement: a zero may be genuine
        hhmm, day = _local_hhmm(ts[i], utc_offset_seconds)
        if open_hhmm and hhmm == open_hhmm:
            zero_open += 1
            open_days.add(day)
        else:
            zero_other += 1
    who = (label + ": ") if label else ""
    notes = []
    if null_close:
        notes.append("%s%d bar%s had no close and %s left out, not filled in."
                     % (who, null_close, "" if null_close == 1 else "s", "was" if null_close == 1 else "were"))
    if zero_open:
        notes.append("%sthe %s opening bar showed zero volume while its price moved on %d day%s: Yahoo's volume "
                     "for that bar is unreliable, so any volume figure using it is understated."
                     % (who, open_hhmm, len(open_days), "" if len(open_days) == 1 else "s"))
    if zero_other:
        notes.append("%s%d other bar%s showed zero volume while the price moved (unreliable volume)."
                     % (who, zero_other, "" if zero_other == 1 else "s"))
    run = _longest_frozen_run(ts, opens, highs, lows, closes)
    if run and run[1] >= FROZEN_BARS:
        hhmm, day = _local_hhmm(ts[run[0]], utc_offset_seconds)
        notes.append("%sprice frozen (open = high = low = close) for %d bars in a row from %s %s: a halt or a "
                     "circuit lock is likely, and a fill at that price is not assured."
                     % (who, run[1], day, hhmm))
    return notes


FROZEN_BARS = 3   # this many flat bars in a row are flagged as a possible halt or circuit lock


def _longest_frozen_run(ts, opens, highs, lows, closes):
    """(start index, length) of the longest run of bars with open = high = low = close, or None."""
    def flat(i):
        vals = []
        for col in (opens, highs, lows, closes):
            if not isinstance(col, list) or i >= len(col) or col[i] is None:
                return False
            vals.append(col[i])
        return max(vals) == min(vals)
    best, start, length = None, None, 0
    for i in range(len(ts)):
        if flat(i):
            if length == 0:
                start = i
            length += 1
            if best is None or length > best[1]:
                best = (start, length)
        else:
            length = 0
    return best


class ChartShapeError(ValueError):
    """A chart whose bars cannot be trusted as they are (conflicting or out-of-order timestamps)."""


def dedupe_result(res, label=""):
    """A chart result with exact repeats of a bar removed -> (result, repeats dropped).

    Two bars with the same timestamp and the same values are one bar sent twice: the
    copy is dropped. The same timestamp with different values, or a timestamp earlier
    than the one before it, raises ChartShapeError: the tool stops rather than pick one."""
    stamps = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    cols = {k: v for k, v in q.items() if isinstance(v, list)}

    def row(i):
        return tuple(cols[k][i] if i < len(cols[k]) else None for k in sorted(cols))
    keep, seen, last = [], {}, None
    for i, t in enumerate(stamps):
        if t is None:
            keep.append(i)
            continue
        if t in seen:
            if row(seen[t]) != row(i):
                raise ChartShapeError("%s has two different bars stamped %s: refusing to pick one"
                                      % (label or "the chart", t))
            continue
        if last is not None and t < last:
            raise ChartShapeError("%s has bars out of time order at %s" % (label or "the chart", t))
        seen[t], last = i, t
        keep.append(i)
    dropped = len(stamps) - len(keep)
    if not dropped:
        return res, 0
    out = dict(res)
    out["timestamp"] = [stamps[i] for i in keep]
    nq = dict(q)
    for k, v in cols.items():
        nq[k] = [v[i] if i < len(v) else None for i in keep]
    out["indicators"] = dict(res.get("indicators") or {})
    out["indicators"]["quote"] = [nq] + list(((res.get("indicators") or {}).get("quote") or [{}])[1:])
    return out, dropped
