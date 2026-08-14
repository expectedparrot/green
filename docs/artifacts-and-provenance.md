# Artifacts And Provenance

green stores a project as an event log plus derived artifacts.

## Directory Layout

```text
.green/
  project.json
  events/
    00000001.json
    00000002.json
  designs/<name>/
    design.parquet
    meta.json
  generated/<generation>/
    manifest.json
    survey.ep/
    agent_list.ep/
    jobs.ep/
    question-map.json
    humanize-schema.json
    design_payload.json
  data/<name>/
    responses.parquet
    agent_traits.parquet
    meta.json
  models/<name>/
    coefficients.parquet
    diagnostics.json
    meta.json
  reports/<name>/
    report.md
    data.json
    meta.json
  markets/<name>/
    definition.json
```

Generated working copies live outside `.green/`:

```text
green_jobs/<job-name>/survey.ep/
green_jobs/<job-name>/agent_list.ep/
green_jobs/<job-name>/jobs.ep/
green_jobs/<job-name>/manifest.json
```

## Events

Every mutation appends an event with:

- `seq`
- `ts`
- `schema`
- `command`
- `type`
- `payload`
- `parent`
- `hash`

The hash is computed over canonical JSON without the `hash` field. Each event points to the previous event.

## Validation

```bash
green validate
```

Checks:

- event-chain hashes
- artifact existence
- artifact hashes
- generated manifest files
- generated working-copy drift

Working-copy drift is a warning when an editable file under `green_jobs/` differs from the generated manifest.

## Inspection

Show current state:

```bash
green show
```

Get the packaged agent instructions and current state:

```bash
green status
```

Show a named entity:

```bash
green show main
green show mnl_main
green show laptop_market
```

Show historical state:

```bash
green show --at seq:12
```

Describe an artifact:

```bash
green describe .green/designs/main/design.parquet
green describe .green/models/mnl_main/coefficients.parquet
```

Diff two event states:

```bash
green diff seq:4 seq:12
```

## Table Artifacts

When `pyarrow` is installed, green writes real Parquet with metadata:

- `green_schema_version`
- `green_artifact_kind`
- `green_project_id`
- `green_created_at`
- `green_payload_schema`
- `green_row_key`
- `green_columns`

Without `pyarrow`, green writes JSON-compatible milestone payloads to the same paths so the pipeline remains usable.

## Deletion Semantics

Deletes are event-backed tombstones:

```bash
green design delete main --force
green data delete field_run_1 --force
green estimate delete mnl_main --force
green market delete laptop_market --force
```

They do not physically remove artifact directories. This preserves auditability.
