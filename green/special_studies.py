from __future__ import annotations

import itertools
from collections import Counter, defaultdict


KANO_ANSWERS = ("like", "expect", "neutral", "tolerate", "dislike")
KANO_MATRIX = (
    ("questionable", "attractive", "attractive", "attractive", "one-dimensional"),
    ("reverse", "indifferent", "indifferent", "indifferent", "must-be"),
    ("reverse", "indifferent", "indifferent", "indifferent", "must-be"),
    ("reverse", "indifferent", "indifferent", "indifferent", "must-be"),
    ("reverse", "reverse", "reverse", "reverse", "questionable"),
)


def _bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "buy", "selected"}:
        return True
    if text in {"0", "false", "no", "n", "not buy", "not selected"}:
        return False
    raise ValueError(f"Expected a boolean response, got {value!r}")


def analyze_gabor_granger(rows: list[dict], threshold: float = 0.5) -> dict:
    grouped: dict[float, list[bool]] = defaultdict(list)
    for row in rows:
        grouped[float(row["price"])].append(_bool(row["purchase"]))
    curve = []
    running = 1.0
    for price in sorted(grouped):
        raw = sum(grouped[price]) / len(grouped[price])
        running = min(running, raw)
        curve.append({"price": price, "n": len(grouped[price]), "purchase_rate": raw, "monotone_rate": running, "revenue_index": price * running})
    eligible = [row["price"] for row in curve if row["monotone_rate"] >= threshold]
    best = max(curve, key=lambda row: (row["revenue_index"], -row["price"])) if curve else None
    violations = sum(curve[i]["purchase_rate"] > curve[i - 1]["purchase_rate"] for i in range(1, len(curve)))
    return {"kind": "gabor-granger", "curve": curve, "threshold": threshold, "acceptable_price": max(eligible) if eligible else None, "revenue_maximizing_price": best["price"] if best else None, "monotonicity_violations": violations}


def _intersection(grid: list[float], left, right) -> dict:
    price = min(grid, key=lambda value: abs(left(value) - right(value)))
    return {"price": price, "gap": abs(left(price) - right(price))}


def analyze_van_westendorp(rows: list[dict]) -> dict:
    values = {key: sorted(float(row[key]) for row in rows) for key in ("too_cheap", "bargain", "expensive", "too_expensive")}
    grid = sorted({value for series in values.values() for value in series})
    n = len(rows)
    cdf = lambda key, price: sum(value <= price for value in values[key]) / n
    survival = lambda key, price: sum(value >= price for value in values[key]) / n
    points = {
        "PMC": _intersection(grid, lambda p: survival("too_cheap", p), lambda p: cdf("expensive", p)),
        "PME": _intersection(grid, lambda p: survival("bargain", p), lambda p: cdf("too_expensive", p)),
        "OPP": _intersection(grid, lambda p: survival("too_cheap", p), lambda p: cdf("too_expensive", p)),
        "IPP": _intersection(grid, lambda p: survival("bargain", p), lambda p: cdf("expensive", p)),
    }
    curves = [
        {
            "price": price,
            "too_cheap": survival("too_cheap", price),
            "bargain": survival("bargain", price),
            "expensive": cdf("expensive", price),
            "too_expensive": cdf("too_expensive", price),
        }
        for price in grid
    ]
    inversions = sum(not (float(r["too_cheap"]) <= float(r["bargain"]) <= float(r["expensive"]) <= float(r["too_expensive"])) for r in rows)
    return {"kind": "van-westendorp", "n_respondents": n, "curves": curves, "points": points, "acceptable_range": {"low": points["PMC"]["price"], "high": points["PME"]["price"]}, "inversions": inversions, "inversion_rate": inversions / n if n else None}


def analyze_kano(rows: list[dict]) -> dict:
    by_feature: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        functional = str(row["functional"]).strip().lower()
        dysfunctional = str(row["dysfunctional"]).strip().lower()
        category = KANO_MATRIX[KANO_ANSWERS.index(functional)][KANO_ANSWERS.index(dysfunctional)]
        by_feature[str(row["feature_id"])][category] += 1
    features = []
    for feature, counts in sorted(by_feature.items()):
        substantive = sum(counts[key] for key in ("attractive", "one-dimensional", "must-be", "indifferent"))
        features.append({"feature_id": feature, "classification": counts.most_common(1)[0][0], "counts": dict(counts), "satisfaction": (counts["attractive"] + counts["one-dimensional"]) / substantive if substantive else None, "dissatisfaction": -(counts["must-be"] + counts["one-dimensional"]) / substantive if substantive else None})
    return {"kind": "kano", "features": features}


def analyze_turf(rows: list[dict], max_items: int = 3) -> dict:
    selected: dict[str, set[str]] = defaultdict(set)
    respondents = set()
    for row in rows:
        respondent = str(row["respondent_id"])
        respondents.add(respondent)
        selected[str(row["item_id"])]
        if _bool(row["selected"]):
            selected[str(row["item_id"])].add(respondent)
    items = sorted(selected)
    solutions = []
    for size in range(1, min(max_items, len(items)) + 1):
        for combo in itertools.combinations(items, size):
            reached = set().union(*(selected[item] for item in combo))
            solutions.append({"items": list(combo), "size": size, "reach": len(reached), "reach_rate": len(reached) / len(respondents) if respondents else 0})
    solutions.sort(key=lambda row: (-row["reach"], row["size"], row["items"]))
    return {"kind": "turf", "n_respondents": len(respondents), "max_items": max_items, "best": solutions[0] if solutions else None, "solutions": solutions[:25]}
