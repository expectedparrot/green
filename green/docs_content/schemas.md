green stores project mutations as event JSON files and derived artifacts under `.green/`.

## Events

Events live in `.green/events/00000001.json` and contain:

- `seq`
- `ts`
- `schema`
- `command`
- `type`
- `payload`
- `parent`
- `hash`

The hash is SHA-256 over canonical JSON with the `hash` field omitted.

## Table Artifacts

New design, response, coefficient, and agent-trait artifacts are always written
as real Parquet. PyArrow is a required dependency; missing it produces a
structured error before writing. Readers remain backward-compatible with the
earlier JSON milestone files, including files with a `.parquet` suffix.

Required Parquet metadata:

- `green_schema_version`
- `green_artifact_kind`
- `green_project_id`
- `green_created_at`
- `green_payload_schema`
- `green_row_key`

Current row payloads:

- `.green/designs/<name>/design.parquet`: `cbc-design-v1`
- `.green/data/<name>/responses.parquet`: `edsl-responses-v1`
- `.green/data/<name>/agent_traits.parquet`: `agent-traits-v1`
- `.green/models/<name>/coefficients.parquet`: `choice-counts-coefficients-v1`

## Next Steps

For native conjoint EP Results, `green data import-edsl` accepts an optional
`--assignments ledger.json`. The ledger must contain `design_hash` matching the
saved design artifact and a nonempty `assignments` object mapping respondent IDs
to nonempty lists of `[version, task_id]` pairs from that design. For example,
`{"design_hash": "sha256:ACTUAL_HASH", "assignments": {"r1": [[1, 1], [1, 2]]}}`.
The hash placeholder must be replaced with the real design hash.

Unanswered, unassigned questions are omitted during normalization. Missing
assigned answers, unexpected answers, and unknown respondents remain detectable
by `data quality`; the ledger is not inferred from observed answers. The importer
archives `assignments-source.json` and records its source hash in metadata and
the import event. Human deployments must supply their actual allocation records.

Run `green design inspect <name>` to view normalized design rows.
