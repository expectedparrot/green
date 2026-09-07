# Command Reference

This is a practical reference for the implemented `green` CLI surface. Commands return JSON envelopes by default.

## Global Options

```bash
green --project-dir <path> <command>
green --human <command>
green --quiet <command>
green --jsonl-progress <command>
```

- `--project-dir` pins the project root.
- `--human` switches successful output to display text.
- `--jsonl-progress` emits progress events on stderr for selected planning and long-running commands.

## Project And Provenance

```bash
green init [--type generic-conjoint] [--description "One-line study focus"]
green project describe "One-line study focus"
green project show
green status
green status
green validate
green show [name] [--at seq:N]
green log
green describe <path> [--depth N]
green diff seq:A seq:B
green version
```

`init --description` stores a one-line description of the study subject (e.g. "AI interview add-ons for a survey platform"). The description is threaded into the Survey built by `field build`, so model agents and Humanize respondents see the right study context. Use `project describe` to set or update the description after init.

`init` also emits an `INIT_IN_CODE_DIR` warning if the target directory contains source files (e.g. `.py`, `.ts`), to catch accidental inits inside package source trees.

`agent-start` returns project state plus packaged copies of `AGENT.md` and `README.md`. Use it as the first command when a coding agent needs the current instructions and docs in one response.

Use `validate` often. It checks event-chain integrity, artifact hashes, and generated working-copy drift.

## Workflow

```bash
green workflow phase
green workflow checklist
```

The phase is inferred from current project state. No mutable phase flag is stored.

## Definition

```bash
green dimension add brand --type categorical --label "Manufacturer"
green dimension add price --type continuous --range 1000:2000 --unit USD --grid-count 5 --label "Price per unit"
green dimension add tier --type categorical --ordered
green dimension list
green dimension set-ordered tier
green dimension set-ordered tier --unordered
green dimension label brand "Computer manufacturer"
green dimension remove <name>
```

Continuous dimensions support `--utility linear` and `--utility partworth`. Linear dimensions use evenly spaced candidates unless `--candidate-values` is provided.

`--label` attaches a human-readable display label used by `field build` to render fielding prompts (e.g. `"Manufacturer: Dell"` instead of `"brand=Dell"`). `dimension set-ordered` flips an existing categorical to/from ordered without remove+re-add.

```bash
green level add brand Dell Apple Lenovo
green level label brand Dell "Dell Computers"
green level list brand
green level rename brand Apple Mac
green level remove brand Lenovo
```

`level add` is only valid for continuous dimensions when the dimension uses `--utility partworth`. `level label` attaches a display label used in fielding packages. When a continuous dimension has `--unit USD`, values render with currency formatting (e.g. `"$2.88"`); other units render as `"2.88 unit"`.

## Design Rules

```bash
green option none --enable
green option none --disable

green prohibit add --when brand=Apple --when price=2000.0
green prohibit list
green prohibit remove p001

green constraint add price --monotone decreasing
green constraint list
green constraint remove price

green interaction add brand ram
green interaction list
green interaction remove brand ram

green reference-levels set brand Dell
```

Prohibitions filter generated alternatives. Constraints are reported in model diagnostics. Interactions are included in MNL, HB, latent-class, and market utilities.

## Agent Lists

```bash
green agent-list create panel
green agent add panel --persona "A long persona description…" --trait segment=budget
green agent add panel --persona power_user --trait segment=performance --id r_power
green agent add-batch panel --from-json panel.json
green agent-list show panel
green agent-list clone panel panel_v2
green agent remove panel --persona budget_buyer
green agent-list delete panel_v2 --force
```

Each agent gets a short respondent id (auto-generated as `r001`, `r002`, …) used downstream as `respondent_id` in responses. Override with `--id`.

`agent add-batch` reads a JSON file of the form `[{"persona": "…", "traits": {"k": "v"}, "id": "optional_short_id"}]`. Fastest way to load a large panel.

Imported EDSL runs extract agent traits to `.green/data/<name>/agent_traits.parquet`. The full `persona` text is preserved as a trait there (available for segmentation) without being duplicated as a separate column.

## Design And Fielding Packages

```bash
green design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42
green design inspect main
green design validate main
green field build --design main --job-name main --agent-list panel
green design delete main --force
```

`--tasks-per-respondent N` is honored exactly. If the profile space requires more than N tasks to cover all combinations, the generator samples N tasks deterministically (shuffle seeded with `--seed`) and emits a `TASKS_SUBSAMPLED` warning. If fewer than N combinations exist (e.g. tight prohibitions), it emits `TASKS_CAPPED` at the actual task count. The resulting `actual_tasks_per_respondent` and `full_factorial_tasks` are recorded in `meta.json`.

Green keeps a durable provenance copy under `.green/generated/<generation>/`.
Public artifacts are written to the current directory by default; pass
`--output-dir PATH` to choose another explicit location.

## Fielding And Data

```bash
green plan field --design main --job-name main
green simulate stub --design main --name stub --seed 1 --respondents 3
green data import responses.json --design main --name field
green data import-edsl results.ep --design main --job-name main --name field_run_1
green data quality field_run_1
green data export field_run_1 --format csv
green data export field_run_1 --format parquet
green data delete field_run_1 --force
```

`data import` expects normalized response rows. `data import-edsl` accepts a native EDSL Results `.ep` package and uses the fielding job's question map to normalize choices. Legacy normalized JSON remains accepted for compatibility.

## Estimation

```bash
green plan estimate --data field_run_1 --method mnl --name mnl_main
green estimate mnl --data field_run_1 --name mnl_main
green estimate mnl --data field_run_1 --name counts --method choice-counts
green estimate hb --data field_run_1 --name hb_main --chains 4 --warmup 1000 --iterations 2000 --seed 42
green estimate latent-class --data field_run_1 --name lc_main --classes auto --covariates segment
green estimate diagnose mnl_main
green estimate delete mnl_main --force
```

All estimators write `.green/models/<name>/coefficients.parquet`, `diagnostics.json`, and `meta.json`. HB also writes respondent-level coefficients and checkpoints. Latent-class also writes class coefficients and class membership.

HB now defaults to full posterior sampling and saves joint inference draws. Its
checkpoint is a status record, not resumable sampler state. Use `--method map` for
the old fixed-shrinkage estimator. MNL supports `--bootstrap 200` for respondent
bootstrap intervals. Read `green docs show statistical-methods` for convergence,
RFC semantics, interval interpretation, and compatibility details.

## Reports

```bash
green report partworths mnl_main
green report partworths mnl_main --attribute brand
green report importance mnl_main
green report wtp mnl_main                                   # all non-price dimensions at once
green report wtp mnl_main --price-dimension price --attribute brand
green report segments mnl_main --trait segment              # per-segment MNL fit (default)
green report segments mnl_main --trait segment --method choice-counts
green report save --name wtp_brand --kind wtp --input mnl_main --attribute brand
```

`report wtp` without `--attribute` returns WTP for every non-price categorical dimension — one call covers the whole study.

`report segments` defaults to `--method mnl`, re-fitting MNL per segment so interactions are respected. Use `--method choice-counts` for the simpler choice-marginal analysis that ignores interactions and constraints.

Saved reports write `.green/reports/<name>/report.md`, `data.json`, and `meta.json`.

## Markets

```bash
green market create laptop_market
green market add-product laptop_market dell_16 brand=Dell ram=16GB price=1000
green market update-product laptop_market dell_16 price=1200
green market remove-product laptop_market dell_16 --force
green market show laptop_market
green market list
green market clone laptop_market scenario_b
green market delete scenario_b --force

green market simulate mnl_main --market laptop_market --rule share
green market simulate mnl_main --market laptop_market --rule first-choice
green market simulate mnl_main --market laptop_market --rule rfc --draws 500 --seed 42

green market sensitivity mnl_main --market laptop_market --vary dell_16.price --range 1000:2000:250
green market sensitivity mnl_main --market laptop_market --vary dell_16.brand --values Dell,Apple,Lenovo

green market optimize mnl_main --market laptop_market --product dell_16 --maximize share --attributes brand,ram,price
green market optimize mnl_main --market laptop_market --product dell_16 --maximize revenue --attributes brand,price --top 5
```

For continuous dimensions, `market simulate`, `market sensitivity`, and `market optimize` **linearly interpolate** both main-effect partworths and continuous-in-interaction partworths between estimated grid points. Values below the smallest grid point clamp to the lowest estimate; values above the largest clamp to the highest. This means sensitivity sweeps over continuous ranges produce correct utilities at arbitrary values — you do not need to pin prices to the estimation grid.

## Embedded Docs

```bash
green docs list
green docs show codegen
green docs search humanize
```
