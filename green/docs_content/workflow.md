green infers workflow phase from files and events rather than stored phase metadata.

## Phases

- `no-project`: run `green init`.
- `definition-empty`: add dimensions.
- `definition-incomplete`: add missing levels or fix validation issues.
- `agents-empty` / `agents-populate`: create and populate the respondent list.
- `design-ready`: run `green design generate`.
- `invalid-design`: regenerate because requested effects are not estimable.
- `fielding-ready`: run `green field build`.
- `awaiting-fielding`: run `green plan field`, get approval, execute the Jobs package, and import Results.
- `data-quality`: persist the blocking quality check.
- `data-invalid`: correct/re-import data or record an explicit exclusion policy.
- `data-ready`: estimate the validated data.
- `report-ready`: save reports for the current analysis.
- `verification-ready`: assert saved report integrity and freshness.
- `complete`: required reports passed final validation; no action remains.

## Approval Gates

Never use `--force` without user approval. Do not run fielding or expensive estimation commands until the user has reviewed the plan.

## Canonical Agent Loop

Run `green next` after every stage. During fielding it advances through four
explicit boundaries:

1. Inspect the already-built `jobs.ep` package locally.
2. Ask the user to approve the fielding plan.
3. Hand the job to `ep run` for EDSL execution.
4. Register and normalize the returned Results `.ep` artifact.

Every recommended action contains a copy/paste-safe command, exact `argv`, an
absolute `cwd`, blockers, the expected state transition, and explicit
`may_spend_money` and `requires_user_approval` flags. Green commands always
carry the absolute `--project-dir`.

A new design supersedes earlier generated jobs in workflow guidance. New data
requires its own estimate and saved reports. Fielding plans match a specific
generated-job hash; a draft plan or a plan for another job cannot advance the
current job to execution guidance. Approval flags remain mandatory.

Automatic WTP requires a continuous dimension declared with `--role price`.
Set currency with `--unit USD` (or the study's currency). Numeric attributes
such as battery hours are never inferred to be price. Model events preserve
the definition used for reports, including the price role and currency.

Before Green calls a design fielding-ready, it verifies per-term within-task
variation and the rank of a reference-coded conditional design matrix. A
rank-deficient design routes `green next` to regeneration and blocks validation,
code generation, fielding planning, and estimation.

## Next Steps

Run `green next`. `workflow phase` and `workflow checklist` remain available for compatibility and deeper inspection.
