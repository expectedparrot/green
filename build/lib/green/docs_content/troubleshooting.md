green errors include machine-readable codes and recovery hints.

## Common Errors

- `NO_PROJECT`: run `green init` or pass `--project-dir`.
- `ALREADY_EXISTS`: choose a new name or delete with explicit user approval.
- `INVALID_INPUT`: inspect the command arguments.
- `VALIDATION_FAILED`: run `green validate` and fix listed issues.
- `HASH_MISMATCH`: regenerate or restore the artifact.

## Common Warnings

- `INIT_IN_CODE_DIR`: you ran `green init` in a directory with source files. Usually fine; check you wanted `.green` there.
- `TASKS_CAPPED`: profile space has fewer combinations than `--tasks-per-respondent`. Reduce the request or add attribute levels.
- `TASKS_SUBSAMPLED`: `--tasks-per-respondent` is less than a full-factorial covering the profile space. A deterministic (seed-shuffled) subsample is used.

## LLM-agent conjoint pitfalls

When fielding with EDSL model agents, inspect the first MNL fit before trusting the result. Typical failure modes:

- One dimension has `importance ≈ 1.0` and every other dimension `≈ 0`: agents are lexicographically sorting on the most "feature-rich-sounding" attribute and ignoring tradeoffs. Cut the dominating attribute, strengthen the prompt with `green init --description`, or attach human labels via `dimension label` / `level label` to disambiguate.
- Modality or categorical dimensions show near-uniform choice frequencies when cross-tabulated with prices: agents aren't engaging with price. Try a more capable model in `design codegen --model` or run a humanize pass with real respondents.
- `agent-traits.parquet` is missing: only EDSL imports populate traits. Stub data has none.

Re-fielding is cheap — the EDSL cache usually makes the second run substantially faster than the first.

## Next Steps

Use `green status` after resolving an error.
