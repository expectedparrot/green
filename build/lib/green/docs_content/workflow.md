green infers workflow phase from files and events rather than stored phase metadata.

## Phases

- `no-project`: run `green init`.
- `definition-empty`: add dimensions.
- `definition-incomplete`: add missing levels or fix validation issues.
- `design-ready`: run `green design generate`.
- `fielding-ready`: run `green design codegen`.
- `awaiting-fielding`: run `green plan field`, get approval, run generated code, import results.
- `data-ready`: run data quality and estimation.
- `report-ready`: create reports.
- `complete`: inspect, export, or iterate.

## Approval Gates

Never use `--force` without user approval. Do not run fielding or expensive estimation commands until the user has reviewed the plan.

## Next Steps

Run `green workflow phase` for the current phase and `green workflow checklist` for a concise task list.
