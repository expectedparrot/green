# green

Run a conjoint or preference-measurement study end-to-end. Define attributes and levels, generate choice tasks, fit utility models (MNL, hierarchical Bayes, latent-class), and run market-share or pricing simulations. Use to measure how people trade off product attributes when choosing among alternatives.

## What it supports

- Generic choice-based conjoint projects.
- Categorical and continuous dimensions.
- Levels, option-none, prohibitions, monotonic constraints, interactions, and
  reference levels.
- Agent lists for EDSL fielding.
- Design generation and fielding code generation.
- Data import, quality checks, and export.
- MNL, empirical-Bayes HB MAP, and latent-class MNL estimation.
- Partworth, importance, WTP, report, market share, sensitivity, and grid
  optimization workflows.

## Core workflow

1. Initialize the project with `green init`.
2. Define attributes and validate the study definition.
3. Generate a design.
4. Generate fielding code and run the study externally.
5. Import data and estimate a model.
6. Save reports and run market analyses.

## Key commands

```bash
green --project-dir /tmp/green-laptop init --type generic-conjoint
green --project-dir /tmp/green-laptop dimension add brand --type categorical
green --project-dir /tmp/green-laptop level add brand Dell Apple Lenovo
green --project-dir /tmp/green-laptop validate
green --project-dir /tmp/green-laptop design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42
green --project-dir /tmp/green-laptop design codegen main --job-name main
green --project-dir /tmp/green-laptop data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
green --project-dir /tmp/green-laptop estimate mnl --data field_run_1 --name mnl_main
green --project-dir /tmp/green-laptop market sensitivity mnl --market laptops --vary dell.price --range 1000:2000:500
```

## Built-in docs

Use the bundled topic docs for deeper reference:

- `green docs show getting-started`
- `green docs show workflow`
- `green docs show study-types`
- `green docs show codegen`
- `green docs show schemas`
- `green docs show troubleshooting`
