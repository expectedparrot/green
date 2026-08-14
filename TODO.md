# green TODO

Working backlog against `SPEC_v3.md`, updated after the current milestone implementation.

## Current Milestone Status

Implemented:

- JSON-first Typer CLI with project discovery, `--project-dir`, `--human`, and standard envelopes.
- Event-sourced project store with hash-chained events and file locking.
- Generic conjoint study setup: dimensions, levels, design generation, design inspection/validation.
- Native git-backed EDSL Survey, AgentList, Jobs, and Results packages with default or custom agents.
- EDSL result import with design-hash validation and agent trait extraction.
- Data quality checks for imported CBC-style response rows.
- `estimate mnl` using maximum-likelihood MNL by default, with centered choice counts retained as a diagnostic mode.
- `estimate hb` using an empirical-Bayes respondent-level MAP estimator with dry-run, checkpoint, seed, progress, and diagnostics.
- `estimate latent-class` using EM over respondent class membership, with `--classes auto`, seeds, covariate diagnostics, and class artifacts.
- Reports for partworths, importance, and trait-sliced segments.
- Report saving to `.green/reports/<name>/`.
- Basic markets and share/first-choice simulation.
- Embedded docs list/show/search and workflow phase/checklist/status.
- `agent-start` returns an agent-readable conjoint setup playbook with discovery questions, method-selection guidance, and command templates.
- Top-level `README.md` and `docs/` guides for commands, laptop workflows, humanize fielding, reports/markets, and provenance.
- Project description threaded into codegen prompts via `green init --description` and `green project describe`; dimension/level labels render human-readable option strings (USD formatted as `$X.YY`).
- `green dimension set-ordered`, `green agent add-batch --from-json`, and auto-generated short respondent IDs.
- `green plan field` reports a `runtime_seconds: {lower, upper}` range instead of a single misleading point estimate.
- Constraint diagnostics apply a `1e-6` tolerance so numerical noise does not masquerade as a violation.
- `green report segments` defaults to re-fit MNL per segment (so interactions and constraints carry through); `--method choice-counts` preserves the old behavior.
- Market simulator, sensitivity, and optimizer interpolate continuous main effects and interactions between estimated grid points, instead of silently returning zero for off-grid values.
- `green design generate --tasks-per-respondent` is honored exactly; a `TASKS_SUBSAMPLED` or `TASKS_CAPPED` warning is emitted when the profile space forces a different count.
- `finish()` emits a human-readable fallback when `--human` is set without an explicit text, so every command prints something useful instead of silently returning.

## Next Recommended Work

1. Complete lifecycle and provenance commands.
   - Done: `green show --at seq:N`.
   - Done: entity-specific `green show <name>` across current resource collections.
   - Done: initial `green describe <path> [--depth N]` with producing event, artifact files, hashes, and direct references.
   - Done: initial `green diff seq:A seq:B` with collection-level added/removed/changed summaries.
   - Improve `green describe` to recursively expand references up to `--depth`.
   - Done: `green validate` event-chain integrity checks.
   - Done: `green validate` artifact existence/hash checks.
   - Done: `green validate` generated manifest and working-copy drift checks.

2. Fill out mutation surfaces for implemented resource types.
   - Done: `dimension remove`.
   - Done: `level remove`, `level rename`.
   - Done: `agent remove`, `agent-list clone`, `agent-list delete`.
   - Done: `agent-list import --from-json` with unique id/persona validation.
   - Done: `design delete`.
   - Done: `data delete`.
   - Done: `estimate delete`.
   - Done: `market list`, `market clone`, `market delete`, `market update-product`, `market remove-product`.
   - Keep deletes as tombstone events; do not physically remove artifact directories.

3. Add first-class stub simulation and generic import/export.
   - Done: `green simulate stub --design <design> --name <name> --seed N`.
   - Done: `green data import <file> --design <design> --name <name>` for the normalized response schema.
   - Done: `green data export <name> --format <csv|parquet>`.
   - Strengthen `data quality` for duplicate choices, impossible alternatives, missing tasks, and response-time fields.

4. Replace milestone JSON artifacts with real table artifacts.
   - Done: introduce `schemas.py` for stable table read/write helpers.
   - Done: write real Parquet when `pyarrow` is available.
   - Done: add required metadata: `green_schema_version`, `green_artifact_kind`, `green_project_id`, `green_created_at`.
   - Done: preserve current JSON milestone compatibility for existing demos.
   - Done: enforce stable column order explicitly per artifact schema.

5. Improve conjoint design generation.
   - Done: add continuous dimensions with `--range`, `--unit`, `--utility`, `--candidate-values`, and `--grid-count`.
   - Done: add option-none support in generated designs and EDSL scripts.
   - Done: add prohibitions.
   - Done: add constraints.
   - Done: add interactions and reference levels.
   - Done: Bayesian D-optimal CBC is the default, with deterministic candidate-set optimization, flat-zero defaults, optional JSON prior distributions, D-error, and log-determinant diagnostics.

6. Expand planning and approval flows.
   - Done: make `green plan field` write durable plan artifacts with `requires_user_approval: true`.
   - Done: add `green plan estimate --data <data> --method <mnl|hb|latent-class> --name <name>`.
   - Done: add rough runtime/cost estimates for EDSL fielding and expensive model fitting.
   - Done: add `--jsonl-progress` support for planning commands; reuse for future long-running commands.

7. Add real estimators.
   - Done: upgrade `estimate mnl` from choice-counts to a real maximum-likelihood MNL.
   - Done: add `estimate hb` with dry-run, checkpointing, resume, seed, and basic diagnostics.
   - Done: add `estimate latent-class`, including `--classes auto` and `--covariates` using imported agent traits.
   - Done: keep the current choice-counts estimator available as a fast smoke-test or diagnostic mode.

8. Complete reports and market analysis.
   - Done: `report wtp`.
   - Done: `market sensitivity`.
   - Done: `market optimize` using grid search.
   - Done: support `--draws` and RFC semantics for market simulation.
   - Done: saved importance, part-worth, WTP, and MaxDiff reports include JSON, Markdown, SVG, and standalone HTML artifacts.
   - Done: saved Gabor-Granger, Van Westendorp, Kano, and TURF decision reports.
   - Extend `report save` to segment reports.

9. Implement additional study types.
   - Done: MaxDiff item commands, balanced designs, native `.ep` fielding/import, pooled paired MNL, and ranking reports.
   - Done: MaxDiff empirical-Bayes respondent MAP, latent-class Bradley-Terry, covariance-aware contrasts, asymptotic rank uncertainty, preference shares, and saved reports.
   - Done: Gabor-Granger product/price-point commands, native fielding, import, demand/revenue report, and tutorial.
   - Done: Van Westendorp product command, native fielding, import, PSM intersections, inversion checks, and tutorial.
   - Done: Kano feature commands, paired native fielding, import, classification/coefficient report, and tutorial.
   - Done: TURF item commands, native fielding, import, enumerated reach report, and tutorial.

10. Add defaults and config-file parity.
    - Done: `green defaults show`.
    - Done: `green defaults explain <name>`.
    - Done: global `--config <file>` YAML/JSON command defaults, with explicit flags overriding config values.
    - Document methodological citations for defaults.

11. Package structure cleanup.
    - Split `green/cli.py` into command modules once behavior stabilizes.
    - Consider extracting event replay/hash-chain code from `store.py` into `events.py`.
    - Keep package data declarations for docs/templates in `pyproject.toml`.
    - Done: add `README.md` with the agent-first quickstart.
    - Done: add `docs/` resources for commands, workflows, humanize, markets/reports, and provenance.
    - Done: add `green docs show agent-conjoint-playbook` and include its structured version in `agent-start`.

## Useful Demo Commands

```bash
python -m green.cli --project-dir /tmp/green-codegen-demo status
python -m green.cli --project-dir /tmp/green-codegen-demo data quality custom_panel_real
python -m green.cli --project-dir /tmp/green-codegen-demo estimate hb --data custom_panel_real --name hb_custom_panel --iterations 50 --seed 42
python -m green.cli --project-dir /tmp/green-codegen-demo report segments mnl_custom_panel_mle --trait segment
python -m green.cli --project-dir /tmp/green-codegen-demo market simulate mnl_custom_panel_mle --market laptop_market --rule share
pytest -q
```

## Known Caveats

- Real Parquet is written when `pyarrow` is installed; JSON milestone compatibility remains for old artifacts and environments without `pyarrow`.
- `estimate hb` is currently an empirical-Bayes MAP estimator rather than full MCMC HB.
- Segment reports are read-only and not yet supported by `report save`.
- Generated EDSL jobs are working, but overwrite/replace semantics are still minimal.
- Generic conjoint, MaxDiff, Gabor-Granger, Van Westendorp, Kano, and TURF have end-to-end vertical slices.
