"""Validated, declarative study definitions; importing never fields a study."""

from copy import deepcopy
import math

from .errors import InvalidInput
from .store import validate_name

STUDY_TYPES = {
    "generic-conjoint",
    "maxdiff",
    "gabor-granger",
    "van-westendorp",
    "kano",
    "turf",
}


def validate_spec(spec: dict) -> dict:
    def require(condition, message):
        if not condition:
            raise InvalidInput(
                message, {}, "Run green study example for a complete specification."
            )

    require(isinstance(spec, dict), "Study specification must be a mapping.")
    allowed = {
        "schema_version",
        "study_type",
        "description",
        "dimensions",
        "option_none",
        "item_lists",
        "product",
        "price_points",
        "features",
        "agent_lists",
        "interactions",
        "constraints",
        "prohibitions",
        "reference_levels",
    }
    require(
        not set(spec) - allowed,
        f"Unknown specification fields: {sorted(set(spec) - allowed)}",
    )
    require(spec.get("schema_version") == "1.0", "Study schema_version must be 1.0.")
    require(spec.get("study_type") in STUDY_TYPES, "Unsupported study_type.")
    require(isinstance(spec.get("description", ""), str), "Description must be text.")
    require(
        type(spec.get("option_none", False)) is bool, "option_none must be boolean."
    )
    result = {
        "dimensions": {},
        "item_lists": {},
        "product": None,
        "price_points": [],
        "features": {},
        "agent_lists": {},
        "interactions": {},
        "constraints": {},
        "prohibitions": {},
        "reference_levels": {},
        "option_none": spec.get("option_none", False),
    }

    def finite(value):
        try:
            return not isinstance(value, bool) and math.isfinite(float(value))
        except (TypeError, ValueError):
            return False

    def records(key):
        value = spec.get(key, [])
        require(
            isinstance(value, list) and all(isinstance(item, dict) for item in value),
            f"{key} must be a list of objects.",
        )
        return value

    for raw in records("dimensions"):
        dim = deepcopy(raw)
        require(
            not set(dim)
            - {
                "name",
                "type",
                "levels",
                "ordered",
                "role",
                "range",
                "unit",
                "utility",
                "candidate_values",
                "grid_count",
                "label",
                "level_labels",
            },
            "Unknown dimension fields.",
        )
        require(isinstance(dim.get("name"), str), "Each dimension needs a name.")
        name = validate_name(dim["name"], "dimension")
        require(
            name not in result["dimensions"] and name != "__none__",
            "Dimension names must be unique and cannot be __none__.",
        )
        require(
            dim.get("type") in {"categorical", "continuous"},
            "Dimension type must be categorical or continuous.",
        )
        if dim["type"] == "categorical":
            levels = dim.get("levels")
            require(
                isinstance(levels, list)
                and all(isinstance(level, str) and level for level in levels),
                "Categorical levels must be nonempty strings.",
            )
            require(
                len(set(levels)) == len(levels) and len(levels) >= 2,
                "Categorical dimensions need at least two unique levels.",
            )
        else:
            bounds = str(dim.get("range", "")).split(":")
            require(
                len(bounds) == 2 and all(finite(value) for value in bounds),
                "Continuous range must use finite A:B values.",
            )
            low, high = map(float, bounds)
            require(low < high, "Continuous range must increase.")
            grid = dim.get("grid_count", 3)
            require(
                type(grid) is int and grid >= 2,
                "grid_count must be an integer of at least two.",
            )
            if "candidate_values" in dim:
                values = dim["candidate_values"]
                require(
                    isinstance(values, list)
                    and len(values) >= 2
                    and all(
                        finite(value) and low <= float(value) <= high
                        for value in values
                    ),
                    "Candidate values must lie within the range.",
                )
                require(
                    len(set(map(float, values))) == len(values),
                    "Candidate values must be unique.",
                )
            dim["levels"] = []
        require(
            dim.get("utility", "partworth") in {"linear", "partworth"},
            "Unknown utility type.",
        )
        if dim.get("role") == "price":
            require(
                dim["type"] == "continuous" and bool(dim.get("unit")),
                "Price must be continuous with an explicit currency unit.",
            )
        result["dimensions"][name] = dim
    require(
        sum(dim.get("role") == "price" for dim in result["dimensions"].values()) <= 1,
        "Only one price dimension is supported.",
    )

    lists = spec.get("item_lists", {})
    require(isinstance(lists, dict), "item_lists must be a mapping.")
    for name, items in lists.items():
        validate_name(name, "item list")
        require(isinstance(items, list), "Item lists must contain a list of items.")
        normalized = {}
        for item in items:
            item = {"id": item, "label": item} if isinstance(item, str) else item
            require(
                isinstance(item, dict) and isinstance(item.get("id"), str),
                "Items need a string id.",
            )
            identifier = validate_name(item["id"], "item")
            require(identifier not in normalized, "Duplicate item ID.")
            normalized[identifier] = {
                "id": identifier,
                "label": item.get("label", identifier),
            }
        result["item_lists"][name] = normalized
    if "product" in spec:
        product = spec["product"]
        require(
            isinstance(product, dict)
            and isinstance(product.get("name"), str)
            and isinstance(product.get("description"), str)
            and bool(product["description"].strip()),
            "Product needs a name and description.",
        )
        validate_name(product["name"], "product")
        result["product"] = deepcopy(product)
    prices = spec.get("price_points", [])
    require(
        isinstance(prices, list) and all(finite(p) and float(p) >= 0 for p in prices),
        "Price points must be finite and nonnegative.",
    )
    require(len(set(map(float, prices))) == len(prices), "Price points must be unique.")
    result["price_points"] = sorted(map(float, prices))
    for feature in records("features"):
        require(
            isinstance(feature.get("id"), str) and bool(feature.get("label")),
            "Features need an id and label.",
        )
        identifier = validate_name(feature["id"], "feature")
        require(identifier not in result["features"], "Duplicate feature ID.")
        result["features"][identifier] = {**feature, "feature_id": identifier}
    panels = spec.get("agent_lists", {})
    require(isinstance(panels, dict), "agent_lists must be a mapping.")
    for name, agents in panels.items():
        validate_name(name, "agent list")
        require(isinstance(agents, list), "Each panel must be a list of agents.")
        normalized, ids = {}, set()
        for agent in agents:
            require(
                isinstance(agent, dict)
                and isinstance(agent.get("id"), str)
                and bool(agent["id"])
                and isinstance(agent.get("persona"), str)
                and bool(agent["persona"].strip()),
                "Agents need a string id and persona.",
            )
            require(
                agent["id"] not in ids and agent["persona"] not in normalized,
                "Agent IDs and personas must be unique within each panel.",
            )
            require(
                isinstance(agent.get("traits", {}), dict),
                "Agent traits must be a mapping.",
            )
            ids.add(agent["id"])
            normalized[agent["persona"]] = {
                "id": agent["id"],
                "traits": deepcopy(agent.get("traits", {})),
            }
        result["agent_lists"][name] = {"name": name, "agents": normalized}
    interactions = spec.get("interactions", [])
    require(
        isinstance(interactions, list),
        "interactions must be a list of dimension pairs.",
    )
    for pair in interactions:
        require(
            isinstance(pair, list)
            and len(pair) == 2
            and all(
                isinstance(name, str) and name in result["dimensions"] for name in pair
            )
            and pair[0] != pair[1],
            "Interactions must reference two different dimensions.",
        )
        result["interactions"][":".join(sorted(pair))] = {"dimensions": sorted(pair)}
    for constraint in records("constraints"):
        require(
            constraint.get("dimension") in result["dimensions"]
            and constraint.get("monotone") in {"increasing", "decreasing"},
            "Invalid monotonicity constraint.",
        )
        dimension = result["dimensions"][constraint["dimension"]]
        require(
            dimension["type"] == "continuous" or dimension.get("ordered") is True,
            "Monotonicity requires a continuous or ordered dimension.",
        )
        result["constraints"][constraint["dimension"]] = {
            "dimension": constraint["dimension"],
            "kind": constraint["monotone"],
        }
    for index, prohibition in enumerate(records("prohibitions"), 1):
        require(
            prohibition and all(name in result["dimensions"] for name in prohibition),
            "Prohibitions must reference defined dimensions.",
        )
        identifier = f"p{index:03d}"
        result["prohibitions"][identifier] = {
            "id": identifier,
            "when": deepcopy(prohibition),
        }
    references = spec.get("reference_levels", {})
    require(isinstance(references, dict), "reference_levels must be a mapping.")
    for name, values in references.items():
        require(
            name in result["dimensions"]
            and isinstance(values, list)
            and all(value in result["dimensions"][name]["levels"] for value in values),
            "Reference levels must exist in the dimension.",
        )
    result["reference_levels"] = deepcopy(references)
    kind = spec["study_type"]
    require(
        kind != "generic-conjoint" or bool(result["dimensions"]),
        "Conjoint needs dimensions.",
    )
    require(
        kind not in {"maxdiff", "turf"}
        or (
            len(result["item_lists"]) == 1
            and len(next(iter(result["item_lists"].values())))
            >= (4 if kind == "maxdiff" else 2)
        ),
        "This study requires one sufficiently populated item list.",
    )
    require(
        kind not in {"gabor-granger", "van-westendorp", "kano"}
        or result["product"] is not None,
        "This study needs a product definition.",
    )
    require(
        kind != "gabor-granger" or len(prices) >= 2,
        "Gabor-Granger needs at least two prices.",
    )
    require(kind != "kano" or bool(result["features"]), "Kano needs features.")
    return {
        "study_type": kind,
        "description": spec.get("description", ""),
        "state": result,
    }


EXAMPLE = {
    "schema_version": "1.0",
    "study_type": "generic-conjoint",
    "description": "Laptop choice study",
    "dimensions": [
        {"name": "brand", "type": "categorical", "levels": ["A", "B"]},
        {
            "name": "monthly_price",
            "type": "continuous",
            "range": "10:50",
            "role": "price",
            "unit": "USD",
            "grid_count": 3,
        },
    ],
    "option_none": True,
    "agent_lists": {
        "panel": [
            {
                "id": "r001",
                "persona": "Target customer",
                "traits": {"segment": "general"},
            }
        ]
    },
}
