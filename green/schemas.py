from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import InvalidInput
from .store import utc_now

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:  # pragma: no cover - exercised only without optional parquet deps
    pa = None
    pq = None


ROW_KEYS = {
    "design.parquet": ("rows", "cbc-design-v1"),
    "responses.parquet": ("responses", "edsl-responses-v1"),
    "coefficients.parquet": ("coefficients", "choice-counts-coefficients-v1"),
    "respondent_coefficients.parquet": ("respondent_coefficients", "respondent-coefficients-v1"),
    "class_coefficients.parquet": ("class_coefficients", "class-coefficients-v1"),
    "class_membership.parquet": ("class_membership", "class-membership-v1"),
    "agent_traits.parquet": ("traits", "agent-traits-v1"),
}

STABLE_COLUMNS = {
    "cbc-design-v1": ["design_id", "version", "task_id", "alternative_id", "profile_id", "is_none"],
    "edsl-responses-v1": ["respondent_id", "version", "task_id", "alternative_id", "choice", "profile_id", "answer_text"],
    "choice-counts-coefficients-v1": ["term", "dimension", "level", "estimate", "shown", "chosen", "choice_rate"],
    "respondent-coefficients-v1": ["respondent_id", "term", "dimension", "level", "estimate"],
    "class-coefficients-v1": ["class", "class_weight", "term", "dimension", "level", "estimate"],
    "class-membership-v1": ["respondent_id", "class", "probability", "assigned"],
    "agent-traits-v1": ["respondent_id", "trait_name", "trait_value", "trait_type"],
}


def row_key_for(path: Path) -> tuple[str, str]:
    return ROW_KEYS.get(path.name, ("rows", path.stem))


def stable_columns_for(schema_name: str, rows: list[dict[str, Any]]) -> list[str]:
    prefix = STABLE_COLUMNS.get(schema_name, [])
    observed = sorted({key for row in rows for key in row})
    return [key for key in prefix if key in observed] + [key for key in observed if key not in prefix]


def normalize_rows(schema_name: str, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    columns = stable_columns_for(schema_name, rows)
    return [{column: row.get(column) for column in columns} for row in rows], columns


def write_table_payload(path: Path, rows: list[dict[str, Any]], *, artifact_kind: str, project: dict, schema: str | None = None, row_key: str | None = None) -> None:
    row_key = row_key or row_key_for(path)[0]
    schema_name = schema or row_key_for(path)[1]
    normalized_rows, columns = normalize_rows(schema_name, rows)
    if pa is None or pq is None:
        raise InvalidInput("PyArrow is required to write Parquet artifacts.", {}, "Reinstall Green with its declared dependencies. Legacy JSON artifacts remain readable.")
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(normalized_rows, schema=pa.schema([(column, pa.string()) for column in columns])) if not normalized_rows else pa.Table.from_pylist(normalized_rows)
    if columns:
        table = table.select(columns)
    metadata = dict(table.schema.metadata or {})
    metadata.update({
        b"green_schema_version": b"3",
        b"green_artifact_kind": artifact_kind.encode("utf-8"),
        b"green_project_id": str(project.get("id", "")).encode("utf-8"),
        b"green_created_at": utc_now().encode("utf-8"),
        b"green_payload_schema": schema_name.encode("utf-8"),
        b"green_row_key": row_key.encode("utf-8"),
        b"green_columns": json.dumps(columns, separators=(",", ":")).encode("utf-8"),
    })
    table = table.replace_schema_metadata(metadata)
    pq.write_table(table, path)


def read_table_payload(path: Path, *, row_key: str | None = None) -> dict[str, Any]:
    row_key = row_key or row_key_for(path)[0]
    raw = path.read_bytes()
    if raw.lstrip().startswith(b"{"):
        return json.loads(raw.decode("utf-8"))
    if pq is None:
        raise RuntimeError(f"Cannot read Parquet artifact without pyarrow: {path}")
    table = pq.read_table(path)
    metadata = table.schema.metadata or {}
    stored_row_key = metadata.get(b"green_row_key", row_key.encode("utf-8")).decode("utf-8")
    schema = metadata.get(b"green_payload_schema", row_key_for(path)[1].encode("utf-8")).decode("utf-8")
    return {"schema": schema, stored_row_key: table.to_pylist()}
