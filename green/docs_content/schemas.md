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

Run `green design inspect <name>` to view normalized design rows.
