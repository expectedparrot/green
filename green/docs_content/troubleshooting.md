green errors include machine-readable codes and recovery hints.

## Common Errors

- `NO_PROJECT`: run `green init` or pass `--project-dir`.
- `ALREADY_EXISTS`: choose a new name or delete with explicit user approval.
- `INVALID_INPUT`: inspect the command arguments.
- `VALIDATION_FAILED`: run `green validate` and fix listed issues.
- `HASH_MISMATCH`: regenerate or restore the artifact.
- `TASK_CHOICE_COUNT_INVALID`: a task has zero or multiple choices. Missing is not the none option.
- `REPORT_HASH_MISMATCH`: a saved report changed after Green recorded it.
- `NO_WITHIN_TASK_VARIATION`: a requested term is constant across the real alternatives in every task.
- `DESIGN_MATRIX_RANK_DEFICIENT`: planned contrasts are aliased or collinear in the conditional choice matrix.

## Design Identifiability

`green design generate`, `green design inspect`, `green design validate`, and
`green validate` expose per-term task variation, distinct contrasts, matrix
columns/rank, aliased terms, and whether none-option encoding changes rank.

If a design is blocked, increase within-task mixing, alternatives, tasks, or
versions; relax prohibitions; or remove an interaction that the available
profile space cannot identify. Never interpret an unidentified coefficient as
measured zero preference.

## Analytic Gates

Run `green data quality <data>` after every import. Green persists the result
against the data hash, and `green next` blocks estimation while it is missing
or invalid. MNL, HB, and latent-class estimators fail closed by default.

`--missing-choice-policy drop-task` is the explicit escape hatch. Green records
the excluded tasks, effective task counts, policy, and pre-fit quality state in
model diagnostics and saved reports. It never treats a null answer as none.

Use `green report list` for a structured inventory. Assert downstream report
postconditions with:

```bash
green validate --require-report partworths --require-report importance --require-report wtp
```

## Common Warnings

- `INIT_IN_CODE_DIR`: you ran `green init` in a directory with source files. Usually fine; check you wanted `.green` there.
- `TASKS_CAPPED`: profile space has fewer combinations than `--tasks-per-respondent`. Reduce the request or add attribute levels.
- `TASKS_SUBSAMPLED`: with explicit `--method full-factorial`, the task request is smaller than full coverage. A deterministic seed-shuffled subset is used. Bayesian D-optimal designs honor the requested task count directly.

## LLM-agent conjoint pitfalls

When fielding with EDSL model agents, inspect the first MNL fit before trusting the result. Typical failure modes:

- One dimension has `importance ≈ 1.0` and every other dimension `≈ 0`: agents are lexicographically sorting on the most "feature-rich-sounding" attribute and ignoring tradeoffs. Cut the dominating attribute, strengthen the prompt with `green init --description`, or attach human labels via `dimension label` / `level label` to disambiguate.
- Modality or categorical dimensions show near-uniform choice frequencies when cross-tabulated with prices: agents aren't engaging with price. Run the Jobs package with a more capable `ep run --model`, or use Humanize with real respondents.
- `agent-traits.parquet` is missing: only EDSL imports populate traits. Stub data has none.

Re-fielding is cheap — the EDSL cache usually makes the second run substantially faster than the first.

## Next Steps

Use `green status` after resolving an error.
