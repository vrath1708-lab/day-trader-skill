"""Shared market profiles and session helpers. Standard library only."""

import copy
import datetime
import json
import math
import os
import re
import sys
from typing import Any, Dict, Optional, Tuple
import market_costs
from market_calendar_data import INDIA_CALENDARS

MarketProfile = Dict[str, Any]


class MarketConfigError(ValueError):
    pass


US_HOLIDAYS = {
    "2026-01-01": "New Year's Day",
    "2026-01-19": "Martin Luther King, Jr. Day",
    "2026-02-16": "Washington's Birthday",
    "2026-04-03": "Good Friday",
    "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth National Independence Day",
    "2026-07-03": "Independence Day (observed)",
    "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day",
    "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day",
    "2027-01-18": "Martin Luther King, Jr. Day",
    "2027-02-15": "Washington's Birthday",
    "2027-03-26": "Good Friday",
    "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth National Independence Day (observed)",
    "2027-07-05": "Independence Day (observed)",
    "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Day (observed)",
    "2028-01-17": "Martin Luther King, Jr. Day",
    "2028-02-21": "Washington's Birthday",
    "2028-04-14": "Good Friday",
    "2028-05-29": "Memorial Day",
    "2028-06-19": "Juneteenth National Independence Day",
    "2028-07-04": "Independence Day",
    "2028-09-04": "Labor Day",
    "2028-11-23": "Thanksgiving Day",
    "2028-12-25": "Christmas Day",
}
US_EARLY_CLOSES = {
    "2026-11-27": "day after Thanksgiving",
    "2026-12-24": "Christmas Eve",
    "2027-11-26": "day after Thanksgiving",
    "2028-07-03": "day before Independence Day",
    "2028-11-24": "day after Thanksgiving",
}

DATA_PROVIDERS = ("yahoo", "groww", "angelone")
INDIA_ONLY_PROVIDERS = ("groww", "angelone")

SWING_DEFAULTS = {
    "history_period": "2y",
    "intraday_period": "60d",
    "weekly_period": "5y",
    "four_hour_period": "6mo",
    "min_history_bars": 200,
    "relative_strength_bars": 63,
    "max_symbols": 200,
    "min_average_volume": 0,
    "fundamentals_file": "",
    "indicator_periods": {
        "ema_fast": 20,
        "ema_mid": 50,
        "ema_slow": 200,
        "rsi": 14,
        "macd_fast": 12,
        "macd_slow": 26,
        "macd_signal": 9,
        "volume": 20,
        "atr": 14,
        "weekly_fast": 20,
        "weekly_slow": 50,
    },
    "momentum_rsi_target": 60,
    "momentum_rsi_penalty_per_point": 2.5,
    "relative_strength_score_per_pct": 5,
    "relative_volume_score_cap": 2,
    "score_weights": {
        "trend": 0.35,
        "momentum": 0.20,
        "relative_strength": 0.25,
        "volume": 0.10,
        "fundamentals": 0.10,
    },
    "fundamental_max_age_days": 180,
    "fundamental_thresholds": {
        "roe_pct_min": 15,
        "revenue_growth_yoy_pct_min": 0,
        "debt_equity_max": 1,
        "pe_ratio_max": 40,
    },
}

TIMEMACHINE_VALIDATION_DEFAULTS = {
    "lookback_sessions": 20,
    "neutral_band_pct": 2.0,
    "holdout_fraction": 0.30,
    "forward_folds": 3,
    "confidence_level": 0.95,
}

SECTOR_ROTATION_DEFAULTS = {
    "indices": {
        "NIFTY Bank": "^NSEBANK",
        "NIFTY IT": "^CNXIT",
        "NIFTY Auto": "^CNXAUTO",
        "NIFTY Pharma": "^CNXPHARMA",
        "NIFTY FMCG": "^CNXFMCG",
        "NIFTY Metal": "^CNXMETAL",
        "NIFTY Energy": "^CNXENERGY",
        "NIFTY Realty": "^CNXREALTY",
        "NIFTY PSU Bank": "^CNXPSUBANK",
        "NIFTY Consumption": "^CNXCONSUM",
    },
    "periods": {"1w": 5, "1m": 21, "3m": 63},
    "ema_fast": 20,
    "ema_slow": 50,
}

TRADE_SCORING_DEFAULTS = {
    # industry_breadth and event_risk count only when the scanner is given a
    # --sectors or --news file; otherwise they are left out and the remaining
    # weights are rescaled, so scores match the base components.
    "daily_weights": {
        "trend_alignment": 0.30,
        "market_structure": 0.40,
        "momentum": 0.30,
        "industry_breadth": 0.15,
        "event_risk": 0.15,
    },
    "orb_weights": {
        "market_structure": 0.50,
        "momentum": 0.30,
        "data_quality": 0.20,
        "industry_breadth": 0.15,
        "event_risk": 0.15,
    },
    "orb_breakout_scale_pct": 0.5,
    "context": {
        "sector_max_age_days": 5,
        "min_industry_observed": 3,
        "news_max_age_hours": 24,
        "event_window_hours": 48,
        # 0-100 per news tag or exchange-announcement category; the lowest match
        # wins and untagged or unlisted news scores 100. Heuristic, user-tunable.
        "event_risk_scores": {
            "halt": 0,
            "risk": 0,
            "legal": 30,
            "earnings": 50,
            "results": 50,
            "board_meeting": 60,
            "merger_acquisition": 60,
            "fundraising": 60,
        },
    },
}

RISK_PROFILE_FIELDS = {
    "cash_buffer_pct", "max_position_pct", "max_open_positions", "max_order_usd", "min_order_usd",
    "max_order_inr", "min_order_inr", "max_loss_per_trade_usd", "max_loss_per_trade_inr",
    "max_daily_loss_usd", "max_daily_loss_inr", "max_weekly_loss_usd", "max_weekly_loss_inr",
    "max_drawdown_pct", "max_portfolio_exposure_pct", "max_sector_exposure_pct", "max_correlation",
    "correlation_history_file", "correlation_lookback_sessions", "atr_stop_multiple",
    "gap_risk_atr_multiple", "max_trades_per_day", "max_orders_per_day", "min_reward_risk",
    "require_stop", "no_entries_before", "no_entries_after", "flat_by", "fractional", "blocked",
    "allow_options", "allow_margin", "allow_short", "pdt_guard",
}

PROFILES: Dict[str, MarketProfile] = {
    "US": {
        "market": "US",
        "timezone": "America/New_York",
        "timezone_label": "ET",
        "timezone_name": "New York",
        "exchange_name": "NYSE",
        "open_time": "09:30",
        "close_time": "16:00",
        "early_close_time": "13:00",
        "currency": "USD",
        "symbol_suffix": "",
        "universe_source": "nasdaq_trader",
        "cost_model": {"name": "none", "rates": {}},
        "broker": "alpaca",
        "yahoo_region": "US",
        "yahoo_language": "en-US",
        "flatten_minutes_before_close": 5,
        "no_entries_before": "09:45",
        "no_entries_after": "15:30",
        "holidays": US_HOLIDAYS,
        "early_closes": US_EARLY_CLOSES,
        "settlement_holidays": {},
        "special_sessions": {},
        "calendar_sources": {},
        "calendar_years": (2026, 2027, 2028),
        "holiday_calendar_available": True,
        "swing": copy.deepcopy(dict(SWING_DEFAULTS, benchmark="SPY")),
        "timemachine_validation": copy.deepcopy(TIMEMACHINE_VALIDATION_DEFAULTS),
        "sector_rotation": copy.deepcopy(SECTOR_ROTATION_DEFAULTS),
        "trade_scoring": copy.deepcopy(TRADE_SCORING_DEFAULTS),
    },
    "IN": {
        "market": "IN",
        "timezone": "Asia/Kolkata",
        "timezone_label": "IST",
        "timezone_name": "India Standard Time",
        "exchange_name": "NSE",
        "exchange": "NSE",
        "open_time": "09:15",
        "close_time": "15:30",
        "history_close_time": "15:30",
        "early_close_time": "15:30",
        "currency": "INR",
        "symbol_suffix": ".NS",
        "universe_source": "csv",
        "universe_file": "trader-scanner/nse_nifty50.csv",
        "product_type": "MIS",
        "cost_model": market_costs.DEFAULT_INDIA_COST_MODEL,
        "broker": "ticket_only",
        "yahoo_region": "IN",
        "yahoo_language": "en-IN",
        "flatten_minutes_before_close": 15,
        "no_entries_before": "09:30",
        "no_entries_after": "15:00",
        "holidays": INDIA_CALENDARS["NSE"]["holidays"],
        "settlement_holidays": INDIA_CALENDARS["NSE"]["settlement_holidays"],
        "special_sessions": INDIA_CALENDARS["NSE"]["special_sessions"],
        "calendar_sources": INDIA_CALENDARS["NSE"]["calendar_sources"],
        "early_closes": {},
        "calendar_years": INDIA_CALENDARS["NSE"]["calendar_years"],
        "holiday_calendar_available": True,
        "swing": copy.deepcopy(dict(SWING_DEFAULTS, benchmark="^NSEI")),
        "timemachine_validation": copy.deepcopy(TIMEMACHINE_VALIDATION_DEFAULTS),
        "sector_rotation": copy.deepcopy(SECTOR_ROTATION_DEFAULTS),
        "trade_scoring": copy.deepcopy(TRADE_SCORING_DEFAULTS),
    },
}

_ACTIVE: MarketProfile = copy.deepcopy(PROFILES["US"])
_NOTES_SHOWN = set()    # (key, value) pairs already noted on stderr in this process
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_time(value: Any, name: str = "time") -> datetime.time:
    match = _HHMM.match(str(value or ""))
    if not match:
        raise MarketConfigError("%s must be a 24-hour time like 09:15" % name)
    return datetime.time(int(match.group(1)), int(match.group(2)))


def _validate(profile: MarketProfile) -> MarketProfile:
    market = profile.get("market")
    if market not in PROFILES:
        raise MarketConfigError("market must be exactly 'US' or 'IN', got %r" % market)
    if market == "IN" and (not isinstance(profile.get("exchange"), str)
                           or profile.get("exchange") not in INDIA_CALENDARS):
        raise MarketConfigError("exchange must be exactly 'NSE' or 'BSE' for market 'IN'")
    opening = parse_time(profile.get("open_time"), "open_time")
    closing = parse_time(profile.get("close_time"), "close_time")
    if closing <= opening:
        raise MarketConfigError("close_time must be after open_time")
    history_close = parse_time(profile.get("history_close_time", profile.get("close_time")),
                               "history_close_time")
    if not opening < history_close <= closing:
        raise MarketConfigError("history_close_time must be after open_time and no later than close_time")
    flatten = profile.get("flatten_minutes_before_close")
    if isinstance(flatten, bool) or not isinstance(flatten, int) or flatten < 0:
        raise MarketConfigError("flatten_minutes_before_close must be a non-negative integer")
    if flatten >= session_minutes(profile):
        raise MarketConfigError("flatten_minutes_before_close must be shorter than the session")
    for key in ("no_entries_before", "no_entries_after"):
        if profile.get(key) is not None:
            parse_time(profile[key], key)
    if not isinstance(profile.get("holidays"), dict):
        raise MarketConfigError("holidays must be a date-to-name object")
    if not isinstance(profile.get("early_closes"), dict):
        raise MarketConfigError("early_closes must be a date-to-name object")
    if not isinstance(profile.get("settlement_holidays", {}), dict):
        raise MarketConfigError("settlement_holidays must be a date-to-name object")
    if not isinstance(profile.get("special_sessions", {}), dict):
        raise MarketConfigError("special_sessions must be a date-to-session object")
    return profile


def configure(values: Optional[MarketProfile] = None) -> MarketProfile:
    """Activate a profile merged with the user's shared trader/config.json values."""
    global _ACTIVE
    raw = values or {}
    if not isinstance(raw, dict):
        raise MarketConfigError("market config must be a JSON object")
    market = raw.get("market", "US")
    if market not in PROFILES:
        raise MarketConfigError("market must be exactly 'US' or 'IN', got %r" % market)
    if market == "IN":
        exchange = raw.get("exchange", PROFILES["IN"]["exchange"])
        if not isinstance(exchange, str) or exchange not in INDIA_CALENDARS:
            raise MarketConfigError("exchange must be exactly 'NSE' or 'BSE' for market 'IN'")
    elif "exchange" in raw:
        raise MarketConfigError("exchange can only be set when market is 'IN'")
    overrides = dict(raw)
    swing_overrides = overrides.pop("swing", None)
    if swing_overrides is not None and not isinstance(swing_overrides, dict):
        raise MarketConfigError("swing must be an object")
    validation_overrides = overrides.pop("timemachine_validation", None)
    if validation_overrides is not None and not isinstance(validation_overrides, dict):
        raise MarketConfigError("timemachine_validation must be an object")
    sector_overrides = overrides.pop("sector_rotation", None)
    if sector_overrides is not None and not isinstance(sector_overrides, dict):
        raise MarketConfigError("sector_rotation must be an object")
    scoring_overrides = overrides.pop("trade_scoring", None)
    if scoring_overrides is not None and not isinstance(scoring_overrides, dict):
        raise MarketConfigError("trade_scoring must be an object")
    risk_profiles = overrides.pop("risk_profiles", None)
    active_risk_profile = overrides.pop("risk_profile", None)
    if risk_profiles is not None:
        if not isinstance(risk_profiles, dict):
            raise MarketConfigError("risk_profiles must be an object mapping names to risk settings")
        for name, settings in risk_profiles.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(settings, dict):
                raise MarketConfigError("risk_profiles must map non-empty names to settings objects")
            unsupported = set(settings) - RISK_PROFILE_FIELDS
            if unsupported:
                raise MarketConfigError("risk profile %s has unsupported fields: %s"
                                        % (name, ", ".join(sorted(unsupported))))
    if active_risk_profile is not None:
        if not isinstance(active_risk_profile, str) or not active_risk_profile.strip():
            raise MarketConfigError("risk_profile must be a non-empty profile name")
        if not isinstance(risk_profiles, dict) or active_risk_profile not in risk_profiles:
            raise MarketConfigError("risk_profile %r must name an entry in risk_profiles"
                                    % active_risk_profile)
        overrides.update(risk_profiles[active_risk_profile])
    replaced = []
    if market == "IN":
        # A config switched from US may still carry the US defaults. Keep any that are valid in
        # the India session (no_entries_before 09:45 is a later, allowed entry time); replace only
        # those that are not (a time at or after the India close, the US broker) with the India
        # default, and say so on stderr.
        try:
            india_close = parse_time(overrides.get("close_time", PROFILES["IN"]["close_time"]))
        except MarketConfigError:
            india_close = parse_time(PROFILES["IN"]["close_time"])
        for key, us_default in (("no_entries_after", PROFILES["US"]["no_entries_after"]), ("flat_by", "15:55")):
            if overrides.get(key) == us_default and parse_time(us_default) >= india_close:
                overrides.pop(key)
                replaced.append((key, us_default, "at or after the India %s close" % india_close.strftime("%H:%M")))
        if overrides.get("broker") == PROFILES["US"]["broker"]:
            overrides.pop("broker")
            replaced.append(("broker", PROFILES["US"]["broker"], "a US broker; India orders are manual tickets"))
    profile = copy.deepcopy(PROFILES[market])
    if market == "IN":
        profile.update(copy.deepcopy(INDIA_CALENDARS[exchange]))
        profile["swing"]["benchmark"] = "^BSESN" if exchange == "BSE" else "^NSEI"
        if exchange == "BSE":
            profile["symbol_suffix"] = ".BO"
    if swing_overrides is not None:
        for key, value in swing_overrides.items():
            if key in ("indicator_periods", "score_weights", "fundamental_thresholds") \
                    and isinstance(value, dict):
                profile["swing"][key].update(value)
            else:
                profile["swing"][key] = value
    if validation_overrides is not None:
        profile["timemachine_validation"].update(validation_overrides)
    if sector_overrides is not None:
        for key, value in sector_overrides.items():
            if key in ("indices", "periods") and isinstance(value, dict):
                profile["sector_rotation"][key].update(value)
            else:
                profile["sector_rotation"][key] = value
    if scoring_overrides is not None:
        for key, value in scoring_overrides.items():
            if key in ("daily_weights", "orb_weights", "context") and isinstance(value, dict):
                profile["trade_scoring"][key].update(value)
            else:
                profile["trade_scoring"][key] = value
    cost_model = overrides.pop("cost_model", None)
    profile.update(overrides)
    if cost_model is not None:
        if not isinstance(cost_model, dict):
            raise MarketConfigError("cost_model must be an object")
        base_cost_model = copy.deepcopy(profile.get("cost_model", {}))
        base_cost_model.update({key: value for key, value in cost_model.items() if key != "rates"})
        if "rates" in cost_model:
            if not isinstance(cost_model["rates"], dict):
                raise MarketConfigError("cost_model.rates must be an object")
            rates = dict(base_cost_model.get("rates") or {})
            rates.update(cost_model["rates"])
            base_cost_model["rates"] = rates
        profile["cost_model"] = base_cost_model
    if market == "IN":
        try:
            market_costs.validate_model(profile.get("cost_model"))
        except market_costs.CostModelError as exc:
            raise MarketConfigError(str(exc))
    validation = profile["timemachine_validation"]
    if set(validation) != set(TIMEMACHINE_VALIDATION_DEFAULTS):
        raise MarketConfigError("timemachine_validation must define all supported validation settings")
    for key in ("lookback_sessions", "forward_folds"):
        value = validation[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 2:
            raise MarketConfigError("timemachine_validation.%s must be an integer of at least 2" % key)
    for key in ("neutral_band_pct", "holdout_fraction", "confidence_level"):
        value = validation[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise MarketConfigError("timemachine_validation.%s must be a finite number" % key)
    if validation["neutral_band_pct"] < 0:
        raise MarketConfigError("timemachine_validation.neutral_band_pct must be non-negative")
    if not 0 < validation["holdout_fraction"] < 1:
        raise MarketConfigError("timemachine_validation.holdout_fraction must be between 0 and 1")
    if not 0.5 < validation["confidence_level"] < 1:
        raise MarketConfigError("timemachine_validation.confidence_level must be between 0.5 and 1")
    sectors = profile["sector_rotation"]
    if (set(sectors) != set(SECTOR_ROTATION_DEFAULTS) or
            not isinstance(sectors["indices"], dict) or not sectors["indices"]):
        raise MarketConfigError("sector_rotation must define supported indices, periods and EMA lengths")
    if any(not isinstance(name, str) or not name.strip() or
           not isinstance(symbol, str) or not symbol.strip()
           for name, symbol in sectors["indices"].items()):
        raise MarketConfigError("sector_rotation.indices must map non-empty names to Yahoo symbols")
    if (not isinstance(sectors["periods"], dict) or
            set(sectors["periods"]) != set(SECTOR_ROTATION_DEFAULTS["periods"])):
        raise MarketConfigError("sector_rotation.periods must define 1w, 1m and 3m observations")
    for key in ("1w", "1m", "3m"):
        value = sectors["periods"][key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise MarketConfigError("sector_rotation.periods.%s must be a positive integer" % key)
    for key in ("ema_fast", "ema_slow"):
        value = sectors[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise MarketConfigError("sector_rotation.%s must be a positive integer" % key)
    if sectors["ema_fast"] >= sectors["ema_slow"]:
        raise MarketConfigError("sector_rotation.ema_fast must be shorter than ema_slow")
    scoring = profile["trade_scoring"]
    if (not isinstance(scoring, dict) or set(scoring) != set(TRADE_SCORING_DEFAULTS) or
            not isinstance(scoring["daily_weights"], dict) or
            not isinstance(scoring["orb_weights"], dict) or
            set(scoring["daily_weights"]) != set(TRADE_SCORING_DEFAULTS["daily_weights"]) or
            set(scoring["orb_weights"]) != set(TRADE_SCORING_DEFAULTS["orb_weights"])):
        raise MarketConfigError("trade_scoring must define the supported daily and orb weights")
    for strategy in ("daily_weights", "orb_weights"):
        weights = scoring[strategy]
        for key, weight in weights.items():
            if (isinstance(weight, bool) or not isinstance(weight, (int, float))
                    or not math.isfinite(weight) or weight < 0):
                raise MarketConfigError("trade_scoring.%s.%s must be a non-negative finite number"
                                        % (strategy, key))
        if sum(weights.values()) <= 0:
            raise MarketConfigError("trade_scoring.%s must have a positive total weight" % strategy)
    scale = scoring["orb_breakout_scale_pct"]
    if (isinstance(scale, bool) or not isinstance(scale, (int, float))
            or not math.isfinite(scale) or scale <= 0):
        raise MarketConfigError("trade_scoring.orb_breakout_scale_pct must be a positive finite number")
    context = scoring["context"]
    if not isinstance(context, dict) or set(context) != set(TRADE_SCORING_DEFAULTS["context"]):
        raise MarketConfigError("trade_scoring.context must define %s"
                                % ", ".join(sorted(TRADE_SCORING_DEFAULTS["context"])))
    for key in ("sector_max_age_days", "min_industry_observed", "news_max_age_hours",
                "event_window_hours"):
        value = context[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise MarketConfigError("trade_scoring.context.%s must be a positive finite number" % key)
    event_scores = context["event_risk_scores"]
    if not isinstance(event_scores, dict):
        raise MarketConfigError("trade_scoring.context.event_risk_scores must be an object")
    for label, value in event_scores.items():
        if (not isinstance(label, str) or not label or isinstance(value, bool)
                or not isinstance(value, (int, float)) or not 0 <= value <= 100):
            raise MarketConfigError("trade_scoring.context.event_risk_scores.%s must be a number "
                                    "from 0 to 100" % label)
    provider = check_provider(profile.get("data_provider", "yahoo"), market, "data_provider")
    fallback = profile.get("data_fallback", [])
    if fallback is None:
        fallback = []
    if isinstance(fallback, str) or not isinstance(fallback, (list, tuple)):
        raise MarketConfigError("data_fallback must be a list of provider names, like [\"yahoo\"] "
                                "(empty, the default, means no fallback)")
    seen = [provider]
    for name in fallback:
        check_provider(name, market, "data_fallback")
        if name in seen:
            raise MarketConfigError("data_fallback lists %r twice or repeats data_provider" % name)
        seen.append(name)
    profile["data_fallback"] = list(fallback)
    rate = profile.get("angelone_requests_per_second", 1.0)
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 < rate <= 10:
        raise MarketConfigError("angelone_requests_per_second must be a number above 0 and at most 10")
    if "holiday_calendar_available" not in overrides and overrides.get("holidays"):
        profile["holiday_calendar_available"] = True
        if "calendar_years" not in overrides:
            profile["calendar_years"] = tuple(sorted({int(day[:4]) for day in overrides["holidays"]}))
    if "flat_by" not in overrides or overrides.get("flat_by") in (None, ""):
        closing = parse_time(profile["close_time"], "close_time")
        flat = datetime.datetime.combine(datetime.date(2000, 1, 1), closing)
        flat -= datetime.timedelta(minutes=profile["flatten_minutes_before_close"])
        profile["flat_by"] = flat.strftime("%H:%M")
    _validate(profile)
    for key, value, why in replaced:
        if (key, value) not in _NOTES_SHOWN:
            _NOTES_SHOWN.add((key, value))
            shown = (lambda v: repr(v)) if key == "broker" else (lambda v: str(v))
            print("NOTE: config %s %s is %s, so market IN ignores it, using %s."
                  % (key, shown(value), why, shown(profile.get(key))), file=sys.stderr)
    _ACTIVE = profile
    return copy.deepcopy(profile)


_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))


def bundled_path(path: Optional[str]) -> Optional[str]:
    """A relative path as given if it exists from the working folder, else the copy inside this
    project if that exists (so the bundled NSE lists work from any folder), else unchanged."""
    if not path or os.path.isabs(path) or os.path.exists(path):
        return path
    inside = os.path.join(_REPO_ROOT, path)
    return inside if os.path.exists(inside) else path


def load_config(path: Optional[str] = "trader/config.json") -> MarketProfile:
    """Load the shared runtime config, using US defaults when the file is absent."""
    values = {}
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                values = json.load(fh)
        except ValueError as exc:
            raise MarketConfigError("%s is not valid JSON: %s" % (path, exc))
        except OSError as exc:
            raise MarketConfigError("%s cannot be read: %s" % (path, exc))
        if not isinstance(values, dict):
            raise MarketConfigError("%s must contain a JSON object" % path)
    return configure(values)


def current() -> MarketProfile:
    return copy.deepcopy(_ACTIVE)


def session_minutes(config: Optional[MarketProfile] = None) -> int:
    cfg = config or _ACTIVE
    opening = parse_time(cfg["open_time"], "open_time")
    closing = parse_time(cfg["close_time"], "close_time")
    return int((datetime.datetime.combine(datetime.date(2000, 1, 1), closing)
                - datetime.datetime.combine(datetime.date(2000, 1, 1), opening)).total_seconds() // 60)


def calendar_known(day: datetime.date, config: Optional[MarketProfile] = None) -> bool:
    cfg = config or _ACTIVE
    return day.year in cfg.get("calendar_years", ())


def calendar_note(day: datetime.date, config: Optional[MarketProfile] = None) -> str:
    if calendar_known(day, config):
        return ""
    cfg = config or _ACTIVE
    if cfg["market"] == "IN":
        return ("%s holiday calendar for %s is not verified in this tool, so it is refusing to assume a trading day "
                "and India intraday tools are blocked; add the official %s NSE/BSE holiday list to "
                "market_calendar_data.py" % (cfg["exchange"], day.year, day.year))
    return ("%s holiday calendar is unavailable for %s; using weekdays only."
            % (cfg["market"], day.year))


CALENDAR_WARN_DAYS = 31


def calendar_expiry_note(day: datetime.date, config: Optional[MarketProfile] = None,
                         days: int = CALENDAR_WARN_DAYS) -> str:
    """India only: a loud advance warning when the verified calendar ends within `days` days.

    Returns "" when next year is verified, when the current year itself is unknown (calendar_note
    already says so), or for US profiles (which fall back to weekdays rather than refusing)."""
    cfg = config or _ACTIVE
    if cfg["market"] != "IN" or not calendar_known(day, cfg):
        return ""
    nxt = datetime.date(day.year + 1, 1, 1)
    if calendar_known(nxt, cfg) or (nxt - day).days > days:
        return ""
    return ("WARNING: the verified %s holiday calendar ends on 31 Dec %d. From 1 Jan %d India intraday tools "
            "will refuse to run until the official %d NSE/BSE holiday list is added to market_calendar_data.py."
            % (cfg["exchange"], day.year, nxt.year, nxt.year))


def trading_day(day: datetime.date, config: Optional[MarketProfile] = None) -> Tuple[bool, str]:
    cfg = config or _ACTIVE
    if day.weekday() >= 5:
        return False, "weekend"
    if cfg["market"] == "IN" and not calendar_known(day, cfg):
        return False, calendar_note(day, cfg)
    name = cfg.get("holidays", {}).get(day.isoformat())
    if name:
        reason = "%s holiday: %s" % (cfg.get("exchange_name", cfg["market"]), name)
        special = cfg.get("special_sessions", {}).get(day.isoformat())
        if special:
            window = ("%s to %s" % (special["trading_open"], special["trading_close"])
                      if special.get("trading_open") and special.get("trading_close") else "timings TBA")
            reason += ("; SPECIAL SESSION: %s (%s) is not a normal trading day and is not modeled"
                       % (special.get("name", "special session"), window))
        return False, reason
    return True, calendar_note(day, cfg)


REDUCED_LIQUIDITY_MIN_CLOSED_DAYS = 3
REDUCED_LIQUIDITY_SIZE_FACTOR = 0.5


def reduced_liquidity_settings(config: Optional[MarketProfile] = None) -> Tuple[bool, int, float]:
    """(on, min closed days, size factor) from the config; on by default, easy to turn off.

    "reduced_liquidity_day": false turns it off; "reduced_liquidity_min_closed_days" (3) and
    "reduced_liquidity_size_factor" (0.5) tune it. A bad value raises MarketConfigError."""
    cfg = config or _ACTIVE
    on = cfg.get("reduced_liquidity_day", True)
    if not isinstance(on, bool):
        raise MarketConfigError("reduced_liquidity_day must be true or false")
    try:
        days = int(cfg.get("reduced_liquidity_min_closed_days", REDUCED_LIQUIDITY_MIN_CLOSED_DAYS))
        factor = float(cfg.get("reduced_liquidity_size_factor", REDUCED_LIQUIDITY_SIZE_FACTOR))
    except (TypeError, ValueError):
        raise MarketConfigError("reduced_liquidity_min_closed_days must be a whole number and "
                                "reduced_liquidity_size_factor a number")
    if days < 1 or not 0 < factor <= 1:
        raise MarketConfigError("reduced_liquidity_min_closed_days must be at least 1 and "
                                "reduced_liquidity_size_factor between 0 (exclusive) and 1")
    return on, days, factor


def reduced_liquidity_day(day: datetime.date, config: Optional[MarketProfile] = None) -> Optional[str]:
    """A plain reason when `day` is the last session before a closure of N or more days, else None.

    A normal weekend is 2 closed days, so the default of 3 flags only longer closures (for example
    Thu 24 Dec 2026, before Christmas and the weekend). When the calendar cannot see the next
    session (an unverified year), it says so rather than guessing."""
    cfg = config or _ACTIVE
    on, min_closed, factor = reduced_liquidity_settings(cfg)
    if not on or not trading_day(day, cfg)[0]:
        return None
    for ahead in range(1, 16):
        nxt = day + datetime.timedelta(days=ahead)
        if nxt.weekday() < 5 and cfg["market"] == "IN" and not calendar_known(nxt, cfg):
            return None
        if trading_day(nxt, cfg)[0]:
            closed = ahead - 1
            if closed < min_closed:
                return None
            return ("REDUCED-LIQUIDITY DAY: the last session before a %d-day closure (closed %s to %s; next "
                    "session %s). Volume is usually thin and the next open can gap, so the default position "
                    "size is cut to %d%%. Turn off with \"reduced_liquidity_day\": false in trader/config.json"
                    % (closed, (day + datetime.timedelta(days=1)).strftime("%a %d %b"),
                       (nxt - datetime.timedelta(days=1)).strftime("%a %d %b"), nxt.strftime("%a %d %b"),
                       round(factor * 100)))
    return None


def check_provider(name, market, field="data_provider"):
    """A known provider available for the market, or a loud MarketConfigError (never a silent default)."""
    if name not in DATA_PROVIDERS:
        raise MarketConfigError("%s must be one of: %s (got %r)" % (field, ", ".join(DATA_PROVIDERS), name))
    if name in INDIA_ONLY_PROVIDERS and market != "IN":
        raise MarketConfigError("%s %r is available only for market 'IN'" % (field, name))
    return name


def session(day: datetime.date, config: Optional[MarketProfile] = None) -> Optional[Tuple[datetime.time, datetime.time]]:
    cfg = config or _ACTIVE
    if not trading_day(day, cfg)[0]:
        return None
    opening = parse_time(cfg["open_time"], "open_time")
    closing = parse_time(cfg["close_time"], "close_time")
    early = cfg.get("early_closes", {}).get(day.isoformat())
    if early:
        closing = parse_time(cfg["early_close_time"], "early_close_time")
    return opening, closing


def last_completed_session(utc: datetime.datetime,
                           config: Optional[MarketProfile] = None) -> Optional[datetime.date]:
    """The latest session that has closed at this UTC time, or None when the calendar cannot say."""
    cfg = config or _ACTIVE
    local = to_local(utc, cfg)
    for back in range(15):
        day = local.date() - datetime.timedelta(days=back)
        if day.weekday() < 5 and not calendar_known(day, cfg) and cfg["market"] == "IN":
            return None
        hours = session(day, cfg)
        if hours is None or (back == 0 and local.time() < hours[1]):
            continue
        return day
    return None


def stale_close_note(last_date: Optional[datetime.date], utc: datetime.datetime,
                     config: Optional[MarketProfile] = None) -> str:
    """A warning when the newest daily close is older than the last completed session."""
    if last_date is None:
        return ""
    expected = last_completed_session(utc, config)
    if expected is None or last_date >= expected:
        return ""
    return ("STALE: the newest daily close is %s, but the %s session has closed; its close is missing "
            "from the data. Results are a session or more behind: rerun later before acting on them."
            % (last_date.isoformat(), expected.isoformat()))


def early_close(day: datetime.date, config: Optional[MarketProfile] = None) -> Optional[str]:
    cfg = config or _ACTIVE
    return cfg.get("early_closes", {}).get(day.isoformat())


def settlement_holiday(day: datetime.date, config: Optional[MarketProfile] = None) -> Optional[str]:
    cfg = config or _ACTIVE
    return cfg.get("settlement_holidays", {}).get(day.isoformat())


def settlement_only_holiday(day: datetime.date,
                            config: Optional[MarketProfile] = None) -> Optional[str]:
    name = settlement_holiday(day, config)
    if name and trading_day(day, config)[0]:
        return name
    return None


def special_session(day: datetime.date, config: Optional[MarketProfile] = None) -> Optional[Dict[str, Any]]:
    cfg = config or _ACTIVE
    session_data = cfg.get("special_sessions", {}).get(day.isoformat())
    return copy.deepcopy(session_data) if session_data else None


def _nth_sunday(year: int, month: int, n: int) -> datetime.date:
    day = datetime.date(year, month, 1)
    day += datetime.timedelta(days=(6 - day.weekday()) % 7)
    return day + datetime.timedelta(weeks=n - 1)


def utc_offset_hours(utc: datetime.datetime, config: Optional[MarketProfile] = None) -> float:
    cfg = config or _ACTIVE
    if cfg["market"] == "IN":
        return 5.5
    year = utc.year
    starts = datetime.datetime.combine(_nth_sunday(year, 3, 2), datetime.time(7, 0))
    ends = datetime.datetime.combine(_nth_sunday(year, 11, 1), datetime.time(6, 0))
    naive = utc.replace(tzinfo=None)
    return -4 if starts <= naive < ends else -5


def to_local(utc: datetime.datetime, config: Optional[MarketProfile] = None) -> datetime.datetime:
    if utc.tzinfo is not None:
        utc = utc.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return utc + datetime.timedelta(hours=utc_offset_hours(utc, config))


def utc_offset(utc: datetime.datetime, config: Optional[MarketProfile] = None) -> datetime.timedelta:
    return datetime.timedelta(hours=utc_offset_hours(utc, config))


def to_utc(local, config=None):
    cfg = config or _ACTIVE
    if local.tzinfo is not None:
        return (local - local.utcoffset()).replace(tzinfo=None)
    if cfg["market"] == "IN":
        return local - datetime.timedelta(hours=5, minutes=30)
    for offset in (-4, -5):
        utc = local - datetime.timedelta(hours=offset)
        if utc_offset_hours(utc, cfg) == offset:
            return utc
    return local + datetime.timedelta(hours=5)


def yahoo_symbol(symbol: str, config: Optional[MarketProfile] = None) -> str:
    cfg = config or _ACTIVE
    symbol = str(symbol).upper()
    suffix = cfg.get("symbol_suffix", "")
    if suffix:
        return symbol if symbol.endswith(suffix) else symbol + suffix
    return symbol.replace(".", "-")


def clock(hour: int, minute: int, config: Optional[MarketProfile] = None) -> str:
    """A wall-clock time in the market's usual style: 24-hour for India (15:00), 12-hour for the US."""
    cfg = config or _ACTIVE
    if cfg.get("market") == "IN":
        return "%02d:%02d" % (hour, minute)
    return "%d:%02d %s" % (hour % 12 or 12, minute, "AM" if hour < 12 else "PM")


def yahoo_url_symbol(symbol: str, config: Optional[MarketProfile] = None) -> str:
    """yahoo_symbol made safe for a URL: NSE names such as M&M carry characters that would
    otherwise split the query string."""
    import urllib.parse
    text = str(symbol).upper()
    # an index such as ^NSEI is already a Yahoo symbol and never takes an exchange suffix
    return urllib.parse.quote(text if text.startswith("^") else yahoo_symbol(text, config), safe="^")


def base_symbol(symbol: str, config: Optional[MarketProfile] = None) -> str:
    """Return a market's canonical symbol without its data-source suffix."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise MarketConfigError("symbol must be a non-empty string")
    cfg = config or _ACTIVE
    symbol = symbol.strip().upper()
    suffixes = [cfg.get("symbol_suffix", "").upper()]
    if cfg.get("market") == "IN":
        suffixes.extend((".NS", ".BO"))
    result = symbol
    for suffix in suffixes:
        if suffix and result.endswith(suffix):
            result = result[:-len(suffix)]
            break
    if not result:
        raise MarketConfigError("symbol must include a ticker before its market suffix")
    return result


def format_money(value: float, config: Optional[MarketProfile] = None, decimals: int = 2,
                 trim_zeros: bool = False) -> str:
    cfg = config or _ACTIVE
    amount = float(value)
    text = ("{:,.%df}" % decimals).format(amount)
    if trim_zeros and decimals and text.endswith("." + ("0" * decimals)):
        text = text[:-(decimals + 1)]
    if cfg.get("currency") == "INR":
        whole, dot, fraction = text.partition(".")
        whole = whole.replace(",", "")
        sign = ""
        if whole.startswith("-"):
            sign, whole = "-", whole[1:]
        if len(whole) > 3:
            tail, head = whole[-3:], whole[:-3]
            groups = []
            while len(head) > 2:
                groups.insert(0, head[-2:])
                head = head[:-2]
            groups.insert(0, head)
            whole = sign + ",".join(groups + [tail])
        else:
            whole = sign + whole
        text = whole + (dot + fraction if dot else "")
        return "INR " + text
    return "$" + text
