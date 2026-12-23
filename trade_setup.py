"""Setup tags shared by trader-budget, trader-broker, trader-paper and trader-journal.

A tag names the rule a trade came from and the parameters that rule ran with, so the
journal can compare setups after costs. Old records without a tag still load: every
reader treats a missing or malformed tag as "not recorded", never as a guess.

Shape, stored flat on a record:
    "setup": "orb"
    "setup_params": {"interval": "5m", "or_minutes": 15, "stop_rule": "or_mid", "target_r": 2.0}
    "setup_version": 1
"""

SETUP_VERSION = 1
# data providers a record may name (market_config.DATA_PROVIDERS plus offline files)
KNOWN_PROVIDERS = ("yahoo", "groww", "angelone", "offline")

# the plan fields that change what a setup is; anything else is left out of the tag
PARAM_KEYS = ("interval", "or_minutes", "stop_rule", "target_r", "horizon", "max_hold_sessions", "exit_rule")


def _clean_name(name):
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def _clean_params(params):
    if not isinstance(params, dict):
        return {}
    out = {}
    for key in PARAM_KEYS:
        value = params.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip()):
            out[key] = value.strip() if isinstance(value, str) else value
    return out


def from_plan(plan):
    """The tag for a trader-exit plan (or a budget order's plan) -> dict, {} when it names no setup."""
    if not isinstance(plan, dict):
        return {}
    name = _clean_name(plan.get("setup"))
    if name is None:
        return {}
    params = dict(plan.get("setup_params") or {}) if isinstance(plan.get("setup_params"), dict) else {}
    for key in ("interval", "stop_rule", "target_r"):
        if key not in params and plan.get(key) is not None:
            params[key] = plan.get(key)
    rng = plan.get("opening_range")
    if "or_minutes" not in params and isinstance(rng, dict) and rng.get("minutes") is not None:
        params["or_minutes"] = rng.get("minutes")
    version = plan.get("setup_version")
    out = {"setup": name, "setup_params": _clean_params(params),
           "setup_version": version if isinstance(version, int) and not isinstance(version, bool)
           else SETUP_VERSION}
    if provider(plan):
        out["data_provider"] = provider(plan)
    return out


def provider(record):
    """The data provider a record names ("data_provider"), or None when absent or unknown."""
    if not isinstance(record, dict):
        return None
    name = record.get("data_provider")
    return name if name in KNOWN_PROVIDERS else None


def read(record):
    """(name or None, params dict, version or None) from any stored record, tolerating old shapes."""
    if not isinstance(record, dict):
        return None, {}, None
    name = _clean_name(record.get("setup"))
    if name is None:
        return None, {}, None
    version = record.get("setup_version")
    if not isinstance(version, int) or isinstance(version, bool):
        version = None
    return name, _clean_params(record.get("setup_params")), version


def _num_text(value):
    try:
        return "%g" % float(value)
    except (TypeError, ValueError):
        return str(value)


def label(name, params=None, version=None):
    """A short, stable label: 'orb 5m OR15 stop=or_mid 2R v1'. None when there is no name."""
    name = _clean_name(name)
    if name is None:
        return None
    params = _clean_params(params)
    parts = [name]
    if "interval" in params:
        parts.append(str(params["interval"]))
    if "or_minutes" in params:
        parts.append("OR%s" % _num_text(params["or_minutes"]))
    if "stop_rule" in params:
        parts.append("stop=%s" % params["stop_rule"])
    if "target_r" in params:
        parts.append("%sR" % _num_text(params["target_r"]))
    if version is not None:
        parts.append("v%d" % version)
    return " ".join(parts)
