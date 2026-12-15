"""Small standard-library cache for public Yahoo Finance responses."""

import hashlib
import json
import os
import tempfile
import time


DEFAULT_TTL_SECONDS = 300
CACHE_DIR = os.path.join(tempfile.gettempdir(), "day-trader-skill", "yahoo-cache")


class CacheError(IOError):
    pass


def yahoo_has_data(text):
    try:
        doc = json.loads(text)
    except (TypeError, ValueError):
        return False
    chart = doc.get("chart") if isinstance(doc, dict) else None
    if isinstance(chart, dict):
        result = chart.get("result") or []
        return bool(result and isinstance(result[0], dict) and (result[0].get("timestamp") or []))
    spark = doc.get("spark") if isinstance(doc, dict) else None
    if isinstance(spark, dict):
        for item in spark.get("result") or []:
            if not isinstance(item, dict):
                continue
            responses = item.get("response") or []
            if (responses and isinstance(responses[0], dict)
                    and (responses[0].get("timestamp") or [])):
                return True
    return False


def cached_get(url, fetch, cache_dir=CACHE_DIR, ttl=DEFAULT_TTL_SECONDS,
               validate=yahoo_has_data):
    """Return a fresh cached response or fetch and cache a non-empty Yahoo result."""
    cache_name = hashlib.sha256(url.encode("utf-8")).hexdigest() + ".json"
    path = os.path.join(cache_dir, cache_name)
    now = time.time()
    if ttl > 0:
        try:
            if now - os.path.getmtime(path) <= ttl:
                with open(path, encoding="utf-8") as fh:
                    cached = fh.read()
                if validate is None or validate(cached):
                    return cached
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise CacheError("could not read Yahoo cache %s: %s" % (path, exc))

    text = fetch()
    if not isinstance(text, str) or not text.strip():
        raise CacheError("Yahoo returned an empty response for %s" % url.split("?")[0])
    if ttl <= 0 or (validate is not None and not validate(text)):
        return text

    temporary = None
    try:
        os.makedirs(cache_dir, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".yahoo-", suffix=".tmp", dir=cache_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(temporary, path)
    except OSError as exc:
        raise CacheError("could not write Yahoo cache %s: %s" % (path, exc))
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError as exc:
                raise CacheError("could not clean temporary Yahoo cache file %s: %s"
                                 % (temporary, exc))
    return text
