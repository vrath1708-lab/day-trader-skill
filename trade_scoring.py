"""Deterministic, explainable strategy scores; scores are rankings, not probabilities."""

import math


class ScoringError(ValueError):
    pass


def _finite_number(value, name):
    if isinstance(value, bool):
        raise ScoringError("%s must be a finite number" % name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ScoringError("%s must be a finite number" % name)
    if not math.isfinite(number):
        raise ScoringError("%s must be a finite number" % name)
    return number


def score(components, weights):
    """Return a 0-100 weighted score, excluding unavailable components."""
    if not isinstance(components, dict) or not isinstance(weights, dict) or not weights:
        raise ScoringError("components and non-empty weights must be objects")
    normalized = {}
    for name, raw_weight in weights.items():
        if not isinstance(name, str) or not name:
            raise ScoringError("weight names must be non-empty strings")
        weight = _finite_number(raw_weight, "weight %s" % name)
        if weight < 0:
            raise ScoringError("weight %s must be non-negative" % name)
        normalized[name] = weight
    total = sum(normalized.values())
    if total <= 0:
        raise ScoringError("at least one score weight must be positive")

    breakdown = {}
    raw_values = {}
    active = {}
    for name, weight in normalized.items():
        value = components.get(name)
        if value is None:
            breakdown[name] = None
            continue
        value = _finite_number(value, "component %s" % name)
        if not 0 <= value <= 100:
            raise ScoringError("component %s must be between 0 and 100" % name)
        raw_values[name] = value
        breakdown[name] = round(value, 1)
        if weight > 0:
            active[name] = weight

    active_total = sum(active.values())
    if active_total:
        result = round(sum(raw_values[name] * weight for name, weight in active.items())
                       / active_total, 1)
        weights_used = {name: round(weight / active_total, 4)
                        for name, weight in active.items()}
    else:
        result, weights_used = None, {}
    return {
        "score": result,
        "score_breakdown": breakdown,
        "weights_used": weights_used,
        "unavailable_components": [name for name, value in breakdown.items() if value is None],
        "interpretation": "research_rank_not_probability_or_trade_authorization",
    }


def outcome_buckets(rows, minimum_sample=20):
    """Summarize observed R outcomes by fixed score bands without fitting weights."""
    if isinstance(minimum_sample, bool) or not isinstance(minimum_sample, int) or minimum_sample < 1:
        raise ScoringError("minimum_sample must be a positive integer")
    bands = (
        ("0-49", 0.0, 50.0),
        ("50-74", 50.0, 75.0),
        ("75-100", 75.0, 100.0),
    )
    grouped = {name: [] for name, _, _ in bands}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ScoringError("outcome row %d must be an object" % index)
        value = _finite_number(row.get("score"), "outcome row %d score" % index)
        outcome = _finite_number(row.get("outcome_r"), "outcome row %d outcome_r" % index)
        if not 0 <= value <= 100:
            raise ScoringError("outcome row %d score must be between 0 and 100" % index)
        for name, lower, upper in bands:
            if lower <= value < upper or (name == "75-100" and value == 100):
                grouped[name].append(outcome)
                break
    result = []
    for name, _, _ in bands:
        values = grouped[name]
        enough = len(values) >= minimum_sample
        result.append({
            "band": name,
            "sample_size": len(values),
            "status": "observed" if enough else "insufficient_sample",
            "mean_r": round(sum(values) / len(values), 3) if enough else None,
            "positive_outcome_share": round(sum(1 for value in values if value > 0) / len(values), 3)
            if enough else None,
        })
    return {
        "method": "fixed_score_bands_out_of_sample_only",
        "minimum_sample": minimum_sample,
        "bands": result,
        "note": "Observed historical outcomes are not success probabilities or guarantees.",
    }
