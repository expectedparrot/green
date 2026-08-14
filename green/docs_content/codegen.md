Green builds native, git-backed Expected Parrot artifacts. It does not generate
or execute a Python survey adapter.

## Build fielding packages

```bash
green field build --design main --job-name main --agent-list panel
```

This writes an immutable generation under `.green/generated/` and a reviewable
working copy under `green_jobs/main/`:

- `survey.ep`: typed EDSL Survey package.
- `agent_list.ep`: typed EDSL AgentList package when a panel is supplied.
- `jobs.ep`: typed, model-free EDSL Jobs package.
- `humanize-schema.json`: Humanize presentation settings.
- `question-map.json`: design-bound answer normalization map.
- `manifest.json`: hashes, git commits, and exact handoff commands.

`green design codegen` remains as a deprecated compatibility alias for
`green field build`.

## Model respondents

Inspect and estimate before requesting approval:

```bash
ep inspect green_jobs/main/jobs.ep
ep jobs cost green_jobs/main/jobs.ep
green plan field --design main --job-name main
```

Only after the user approves the fielding plan:

```bash
ep run green_jobs/main/jobs.ep \
  --model <model-name> \
  --output green_jobs/main/results.ep
```

Register and normalize the returned Results package:

```bash
green data import-edsl green_jobs/main/results.ep \
  --design main --job-name main --name field_run_1
```

## Human respondents

Preview the instrument locally, then create it only after approval:

```bash
ep humanize preview --survey green_jobs/main/survey.ep
ep humanize create \
  --jobs green_jobs/main/jobs.ep \
  --schema green_jobs/main/humanize-schema.json \
  --name "Laptop conjoint"
```

Register the returned Humanize UUID in Green:

```bash
green field register main --human-survey <uuid>
```

Retrieve and ingest responses as the same native Results type:

```bash
ep humanize responses <uuid> --output green_jobs/main/results.ep
green data import-edsl green_jobs/main/results.ep \
  --design main --job-name main --name human_field_run_1
```

Green never runs a paid model job or publishes a Humanize survey implicitly.
