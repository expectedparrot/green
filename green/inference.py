"""Versioned inference artifacts shared by estimation, simulation and reports."""

import json

import numpy as np

from .errors import ValidationFailed
from .store import file_hash, write_json
from .schemas import read_table_payload


def save_inference(directory, analysis):
    posterior = analysis.get("posterior")
    if posterior is None:
        return {}
    arrays = {
        key: value for key, value in posterior.items() if isinstance(value, np.ndarray)
    }
    metadata = {key: value for key, value in posterior.items() if key not in arrays}
    metadata.update(
        schema="green-inference-v1",
        converged=analysis.get("converged"),
        uncertainty=analysis.get("uncertainty"),
        prior=analysis.get("prior"),
    )
    np.savez_compressed(directory / "inference.npz", **arrays)
    write_json(directory / "inference.json", metadata)
    return {
        name: file_hash(directory / name)
        for name in ("inference.npz", "inference.json")
    }


def verify_model_artifacts(store, event):
    directory = store.root / event["path"]
    hashes = {
        "coefficients.parquet": event["artifact_hash"],
        **event.get("artifact_hashes", {}),
    }
    for name, expected in hashes.items():
        path = directory / name
        if not path.exists() or file_hash(path) != expected:
            raise ValidationFailed(
                "Model inference artifact is missing or changed.", {"file": name}
            )


def load_model_payload(store, event):
    directory = store.root / event["path"]
    verify_model_artifacts(store, event)
    declared = event.get("artifact_hashes")
    payload = read_table_payload(
        directory / "coefficients.parquet", row_key="coefficients"
    )
    for field in ("respondent_coefficients", "class_coefficients"):
        path = directory / f"{field}.parquet"
        if path.exists() and (declared is None or path.name in declared):
            payload[field] = read_table_payload(path, row_key=field)[field]
    metadata_path = directory / "inference.json"
    if metadata_path.exists() and (declared is None or metadata_path.name in declared):
        metadata = json.loads(metadata_path.read_text())
        if metadata.get("schema") != "green-inference-v1":
            raise ValidationFailed(
                "Unsupported inference artifact schema.",
                {"schema": metadata.get("schema")},
            )
        with np.load(directory / "inference.npz", allow_pickle=False) as arrays:
            payload["posterior"] = {
                **metadata,
                **{key: arrays[key] for key in arrays.files},
            }
    return payload


def add_wtp_uncertainty(result, posterior, price_dimension):
    """Ratios of joint coefficient draws; never silently discard wrong-sign prices."""
    from .simulation import posterior_samples

    if posterior is None:
        result["uncertainty"] = {
            "kind": "unavailable",
            "reason": "Model has no joint inference draws.",
        }
        return result
    draws = posterior_samples(posterior).mean(axis=1)
    terms = posterior["terms"]
    indexes = [i for i, row in enumerate(terms) if row["dimension"] == price_dimension]
    prices = np.array([float(terms[i]["level"]) for i in indexes])
    centered = prices - prices.mean()
    slopes = draws[:, indexes] @ centered / (centered @ centered)
    interval = np.quantile(slopes, [0.025, 0.975])
    # With a slope interval crossing zero, a finite WTP interval is misleading.
    stable = bool(interval[1] < -1e-10 and np.all(np.abs(slopes) > 1e-10))
    kind = (
        "credible" if posterior.get("kind") == "posterior" else "bootstrap-percentile"
    )
    result["uncertainty"] = {
        "kind": kind,
        "level": 0.95,
        "draws": len(draws),
        "estimand": "ratio of finite-sample mean utility to its fitted linear price slope",
        "price_slope_interval": interval.tolist(),
        "probability_negative_price_slope": float(np.mean(slopes < 0)),
        "wtp_interval_available": stable,
        "converged": posterior.get("converged"),
        "warning": None
        if stable
        else "Price slope is insufficiently separated from zero; WTP intervals withheld.",
    }
    mapping = {(row["dimension"], str(row["level"])): i for i, row in enumerate(terms)}
    for row in result["wtp"]:
        values = (
            -draws[:, mapping[row["dimension"], str(row["level"])]] / slopes
            if stable
            else None
        )
        row.update(
            ci_lower=float(np.quantile(values, 0.025)) if stable else None,
            ci_upper=float(np.quantile(values, 0.975)) if stable else None,
            interval_kind=kind,
            interval_level=0.95,
        )
    return result
