# green Agent Guide

`green` is the system of record for conjoint and preference-study state.

## Operating rules

- Run `green agent-start` first.
- Parse JSON output by default; use `--human` only for terminal inspection.
- Durable study state lives under `.green/`.
- Generated fielding code under `green_jobs/` is inspectable working output, not
  the canonical state store.
- Do not use destructive or forceful options without explicit user approval.
- Before resuming work, check `green status` or `green workflow phase`.
- After any external fielding run, import results back into `green`.

## Workflow shape

1. Initialize the project and frame the study.
2. Define dimensions, levels, constraints, interactions, and optional none.
3. Validate the conjoint definition.
4. Generate a design and inspect the artifact.
5. Generate fielding code and run the study externally.
6. Import data, estimate models, then produce reports and market analyses.

## Start commands

- `green agent-start`
- `green status`
- `green validate`
- `green docs show workflow`
- `green docs show codegen`

For the full reference, run `green readme`.
