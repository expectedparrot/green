# EDSL and Humanize fielding

Green builds native Expected Parrot packages; `ep` owns execution and Humanize.

```bash
green field build --design main --job-name main --agent-list panel
ep inspect green_jobs/main/jobs.ep
```

For model respondents, estimate cost and obtain approval before execution:

```bash
ep jobs cost green_jobs/main/jobs.ep
green plan field --design main --job-name main
ep run green_jobs/main/jobs.ep --model <model> \
  --output green_jobs/main/results.ep
```

For human respondents, preview before creating the external survey:

```bash
ep humanize preview --survey green_jobs/main/survey.ep
ep humanize create --jobs green_jobs/main/jobs.ep \
  --schema green_jobs/main/humanize-schema.json --name "Laptop conjoint"
green field register main --human-survey <uuid>
```

Retrieve Humanize responses and register the typed Results package:

```bash
ep humanize responses <uuid> --output green_jobs/main/results.ep
green data import-edsl green_jobs/main/results.ep \
  --design main --job-name main --name human_field_run_1
```

The manifest in `green_jobs/main/manifest.json` records these exact commands,
the design hash, EDSL package commits, and the question-to-design mapping.
