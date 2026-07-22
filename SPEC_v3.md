# green - Specification v3

A file-based, agent-first CLI for conjoint analysis and related preference-measurement studies. Designed for machine callers first: JSON by default, embedded documentation, workflow-aware status, generated runnable artifacts, event-sourced state, and reproducible end-to-end runs. Pairs with EDSL for LLM-agent-based fielding.

Named for Paul Green, whose work founded conjoint analysis as a discipline.

## Philosophy

**The event log is the project.** Every mutation appends an event; every query folds events into state. Files are self-describing: any artifact can be traced to the commands and inputs that produced it.

**Small commands, not big configs.** State accretes through many small invocations rather than one hand-authored YAML file. Agents recover from errors between commands more reliably than from one malformed spec.

**One directory, one project.** No active-project switching and no hidden global state. The shell's `cwd` selects the project.

**Fielding is someone else's job.** `green` handles study definition, design, import, estimation, simulation, and reporting. EDSL handles agent personas, question rendering, and LLM interaction. The boundary is the response file.

**Reproducible by default.** Every stochastic operation has an explicit seed, every seed is recorded, and every artifact is hash-linked to its inputs.

**Agents are first-class users.** Every command returns a stable JSON envelope by default. Human-readable output is opt-in with `--human` or `GREEN_HUMAN_OUTPUT=true`. Every error includes a recovery hint. Every successful state-changing command includes recommended next steps.

**The tool documents itself.** Operational docs are bundled in the package and exposed through `green docs list`, `green docs show <topic>`, and `green docs search <query>`. `green status` returns the current project state, operating rules, and the relevant guide in one call.

**Generated code is inspectable.** `green` may generate EDSL scripts, Make targets, plans, and manifests, but it does not silently run fielding jobs. The agent or user runs generated commands explicitly with normal shell tools and records the resulting files with `green data import-*`.

## Study Types

A project declares its study type at init. The type determines which commands are valid, which design and response schemas apply, and which reports are available. The event log, project layout, import, provenance, and reporting infrastructure are shared.

**v1 types:**

- `generic-conjoint` - choice-based conjoint (CBC). Default and richest type.
- `brand-specific-conjoint` - CBC where a brand value determines the available attribute set.
- `brand-price-tradeoff` - degenerate CBC over brand x price.
- `maxdiff` - best/worst scaling over a list of items.
- `gabor-granger` - purchase intent at ascending price points for one product.
- `van-westendorp` - four-price sensitivity for one concept.
- `kano` - functional/dysfunctional feature categorization.
- `turf` - combinatorial reach analysis on top of MaxDiff or binary preference data.

**v2 future types:**

- Monadic and concept tests, including name tests, logo tests, ad pretests, concept tests, and package tests. These require an asset entity and descriptive-statistics estimation and are not implemented in v1.

Out of scope:

- General survey and questionnaire authoring. Use EDSL directly.
- Video response collection and analysis.

## Project Model

```
<project>/
  .green/
    project.json
    docs/
      overrides/
    events/
      00000001.json
      00000002.json
      .trash/
        rewound-20260423T142107Z/
          00000007.json
          manifest.json
    cache/
      state.json
    generated/
      gen_20260423T142107Z/
        manifest.json
        run_survey.py
        design_payload.json
        Makefile
    plans/
      plan_20260423T142107Z_field_main.json
    agents/<list-name>/
      definition.json
    designs/<name>/
      design.parquet
      meta.json
    data/<name>/
      raw.jsonl
      responses.parquet
      agent_traits.parquet
      meta.json
    models/<name>/
      coefficients.parquet
      diagnostics.json
      checkpoints/
      progress.jsonl
      meta.json
    markets/<name>/
      definition.json
    reports/<name>/
      report.md
      data.json
      meta.json
  green_jobs/
    main/
      run_survey.py
      design_payload.json
      Makefile
  README.md
```

`project.json` contains:

```json
{
  "id": "uuid",
  "study_type": "generic-conjoint",
  "schema_version": 3,
  "created_at": "2026-04-23T14:21:07.442Z"
}
```

Commands run anywhere inside the project. The CLI walks up from `cwd` looking for `.green/` unless `--project-dir` is supplied. Outside a project, commands fail with exit code `1`, error code `NO_PROJECT`, and a hint pointing to `green init`.

`.green/generated/` is append-only. Each generation writes a timestamped directory with a manifest and exact file hashes. Files copied into normal project paths, such as `green_jobs/main/run_survey.py`, are working copies for agent inspection and edits.

`.green/plans/` stores execution plans returned by `green plan ...`. A plan is a structured handoff from `green` to the agent: exact commands, working directories, expected outputs, cost or runtime warnings when available, and the import command to run afterward.

## Agent Interface

### JSON Envelope

Every command emits one JSON object to stdout by default:

```json
{
  "command": "green status",
  "status": "ok",
  "project_root": "/path/to/project",
  "data": {},
  "artifacts": {},
  "warnings": [],
  "errors": [],
  "next_steps": [
    {
      "label": "Generate a design",
      "command": "green design generate --name main --method bayesian-d-optimal --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42",
      "reason": "The study has dimensions and levels but no design."
    }
  ]
}
```

Failures use the same envelope:

```json
{
  "command": "green data import-edsl results.json --design main --name field_run_1",
  "status": "error",
  "project_root": "/path/to/project",
  "data": {},
  "artifacts": {},
  "warnings": [],
  "errors": [
    {
      "code": "DESIGN_HASH_MISMATCH",
      "message": "The EDSL results do not match design 'main'.",
      "context": {"design": "main", "expected": "sha256:...", "observed": "sha256:..."},
      "hint": "Re-run `green design codegen main` and field the generated survey, or import with the matching design."
    }
  ],
  "next_steps": []
}
```

Human-readable output is opt-in:

```
green status --human
GREEN_HUMAN_OUTPUT=true green status
```

`--quiet` suppresses successful human output but does not suppress JSON unless a command explicitly documents silent behavior. Progress for long-running commands goes to stderr in human mode. In JSON mode, progress is omitted unless `--jsonl-progress` is supplied, in which case progress events are JSON Lines on stderr and the final result remains one JSON object on stdout.

### `agent-start`

`green status` is the first command an agent should run. It succeeds both inside and outside a project. It returns:

```json
{
  "agent_brief": "Markdown operating rules...",
  "project_root": "/path/to/project",
  "project_exists": true,
  "state": {
    "phase": "design-ready",
    "counts": {"dimensions": 4, "designs": 0, "data": 0, "models": 0},
    "head_seq": 14,
    "checklist": ["Generate a design.", "Validate the design.", "Generate fielding code."],
    "recommended_next_steps": []
  },
  "primary_doc": "workflow",
  "useful_commands": ["green docs show workflow", "green status", "green validate"],
  "guide": "Markdown guide, omitted with --no-guide"
}
```

The `agent_brief` must state:

- All state lives under `.green/` plus generated working files under `green_jobs/`.
- JSON is the default output and agents should parse `data`, `artifacts`, `errors`, and `next_steps`.
- Destructive commands using `--force` require explicit user consent.
- Fielding plans and expensive estimation plans require user approval before the agent runs returned shell commands.
- Agents should run `green status` or `green workflow phase` before continuing existing work.
- Generated code is intended for inspection and editing; after running it, record outputs with `green data import-*`.

### Embedded Docs

The package bundles Markdown docs in `green/docs_content/` and exposes:

```
green docs list
green docs show <topic>
green docs search <query>
```

Required topics:

- `overview`: what `green` does and does not do.
- `getting-started`: first project workflow.
- `workflow`: phases, gates, and recommended commands.
- `study-types`: valid commands and reports per study type.
- `codegen`: generated EDSL files, manifests, plans, and import flow.
- `schemas`: artifact schemas.
- `troubleshooting`: error codes and recovery hints.

`agent-start --include-guide` embeds the primary doc for the current workflow phase.

### Workflow Phases

Workflow phase is inferred from active events and artifact directories, never stored as authoritative metadata.

| Phase | Condition | Typical next step |
|-------|-----------|-------------------|
| `no-project` | No `.green/` found | `green init` |
| `definition-empty` | Project exists but no study definition entities | Add dimensions, items, features, price points, or product description |
| `definition-incomplete` | Some required definition entities are missing | Continue study definition |
| `design-ready` | Definition valid and study type needs generated design, but no active design exists | `green design generate ...` |
| `fielding-ready` | Active design exists, no fielding code or plan exists | `green design codegen ...` |
| `awaiting-fielding` | Fielding code or plan exists, no imported data exists | Run plan command outside `green`, then import results |
| `data-ready` | Imported data exists, no model exists and study type supports estimation | `green estimate ...` |
| `report-ready` | Data or model exists and reports are available | `green report ...` or `green market ...` |
| `complete` | At least one saved report exists under `.green/reports/` | Inspect, export, or iterate |

`green workflow phase` returns the inferred phase, blocking validation issues, and next steps. `green workflow checklist` returns a phase-specific checklist suitable for agent task planning.

## Event Log

One event per file, zero-padded monotonic sequence. Events are immutable after append. State changes only by folding active event files in sequence order.

```json
{
  "seq": 4,
  "ts": "2026-04-23T14:21:07.442Z",
  "schema": 3,
  "command": "green level add brand Dell",
  "type": "level.added",
  "payload": {"dimension": "brand", "level": "Dell"},
  "parent": {"seq": 3, "hash": "sha256:..."},
  "hash": "sha256:..."
}
```

`type` is semantic. `command` is the literal invocation after shell parsing, reconstructed with normalized quoting. `payload` carries the minimum semantic mutation; derived state is the reducer's job.

A `.green/lock` file using `flock` serializes event appends and artifact creation. This is the supported concurrency model for single-machine multi-agent use.

### Hashing

Event hashes use canonical JSON:

- UTF-8 encoding.
- Object keys sorted lexicographically at every level.
- No insignificant whitespace.
- Numbers serialized using JSON's shortest round-trippable decimal representation.
- `hash` is omitted while computing the event hash.

The hash input is the canonical JSON representation of the event object without `hash`. The resulting value is stored as `sha256:<hex>`. Because the `parent` field includes both parent `seq` and parent `hash`, each event commits to the active history before it.

Artifact content hashes are SHA-256 over the exact file bytes and use the same `sha256:<hex>` representation. Directory hashes are computed from a canonical JSON array of `{path, hash}` entries sorted by relative path.

### Reducers

Reducers must be deterministic and total over valid logs. A reducer that sees an invalid event for the current study type indicates log corruption and exits `5`. User-facing validation must happen before writing the event.

The state cache is derived and disposable. Reads lazily rebuild `.green/cache/state.json` when missing or stale. Appends mark the cache stale by writing the new head sequence into the event file; no separate invalidation event is used.

### Rewind

`green rewind --to seq:N --force` is a physical log operation, not an event. It moves active event files with `seq > N` into a timestamped `.green/events/.trash/rewound-<timestamp>/` directory and writes a `manifest.json` containing:

```json
{
  "rewound_at": "2026-04-23T14:21:07.442Z",
  "from_seq": 6,
  "to_seq": 10,
  "new_head_seq": 6,
  "old_head_hash": "sha256:...",
  "new_head_hash": "sha256:...",
  "files": ["00000007.json", "00000008.json", "00000009.json", "00000010.json"]
}
```

No `log.rewound` event exists in the active log. This keeps the active hash chain linear and replayable. Trash manifests are provenance for administrative recovery, not project state.

### Undo

`green undo` appends a normal compensating event. It never edits or removes old events.

Undo targets the most recent undoable event unless `--seq N` is supplied. The reducer treats compensation events exactly like domain events. Each compensation event records the target sequence and enough payload to reverse the target's current effect.

Examples:

```
dimension.removed                  {name, previous}
level.removed                      {dimension, level}
level.added                        {dimension, level}
market.deleted                     {name, previous}
artifact.deleted                   {kind, name, previous}
event.compensated                  {target_seq, target_type, inverse_type}
```

`event.compensated` is appended immediately after the inverse event. It prevents accidental double-undo of the same target. If an inverse cannot be generated because later events depend on the target, `undo` exits `2` and explains the dependency.

### Event Vocabulary

```
# Project
project.initialized                 {study_type}

# Conjoint study definition
dimension.added                     {name, type, role?, ordered?, range?, unit?, utility?, candidate_values?, grid_count?}
dimension.removed                   {name, previous}
level.added                         {dimension, level}
level.removed                       {dimension, level}
level.renamed                       {dimension, from, to}
reference-levels.set                {dimension, values, previous?}
prohibition.added                   {id, when}
prohibition.removed                 {id, previous}
interaction.added                   {dimensions}
interaction.removed                 {dimensions}
constraint.added                    {dimension, kind, previous?}
constraint.removed                  {dimension, previous}
option.none.set                     {enabled, previous}
product.described                   {name, attributes?, previous?}

# MaxDiff / TURF / Gabor-Granger / Van Westendorp / Kano
item.added                          {list, item, attributes?}
item.removed                        {list, item, previous}
price-point.added                   {value}
price-point.removed                 {value}
feature.added                       {name, description?}
feature.removed                     {name, previous}

# Markets
market.created                      {name}
market.cloned                       {from, to}
market.deleted                      {name, previous}
market.product.added                {market, product, values}
market.product.updated              {market, product, values, previous}
market.product.removed              {market, product, previous}

# Agent lists
agent-list.created                  {name}
agent-list.cloned                   {from, to}
agent-list.deleted                  {name, previous}
agent.added                         {list, persona, traits}
agent.removed                       {list, persona, previous}
agent-list.imported                 {name, source, n_agents, hash}
agent-list.generated                {name, method, params, seed, n_agents, hash}

# Artifacts
design.generated                    {name, method, params, seed, input_hash, artifact_hash, path}
data.imported                       {name, source, n_respondents, design_ref?, source_hash, artifact_hash, path}
data.simulated                      {name, design_ref, params, seed, artifact_hash, path}
model.estimated                     {name, method, params, data_ref, seed?, artifact_hash, path}
code.generated                      {name, kind, params, input_hash, artifact_hash, path, copied_to?}
plan.created                        {name, kind, params, artifact_hash, path, requires_user_approval}
report.generated                    {name, kind, params, input_ref, artifact_hash, path}
artifact.deleted                    {kind, name, previous}

# Undo bookkeeping
event.compensated                   {target_seq, target_type, inverse_type}
```

Not every event applies to every study type. `green` validates at event-write time.

## Study Definition Rules

### Categorical Dimensions

Categorical dimensions require at least two levels before design generation. Levels are strings. Reference levels are optional; if omitted, the first active level by insertion order is the reference for treatment-coded reports.

### Continuous Dimensions

Continuous dimensions require `--range A:B`. They may use either:

- `--utility linear`: one numeric coefficient, default for continuous dimensions.
- `--utility partworth --candidate-values v1,v2,...`: values treated as discrete design candidates while reports still display the dimension as continuous.

`green level add` is invalid for continuous dimensions unless `utility=partworth`; in that case it is an alias for adding candidate values. Monotonic constraints are valid only for ordered categorical dimensions and continuous dimensions.

Design generation samples only from explicit levels for categorical dimensions and from `candidate_values` for continuous partworth dimensions. For continuous linear dimensions without `candidate_values`, design generation uses evenly spaced candidate values from `--range` with default count `5`, overridable by `--grid-count N`.

### Brand-Specific Conjoint

One categorical dimension must be marked as the brand dimension with:

```
green dimension add brand --type categorical --role brand
```

Prohibitions define which attributes or levels are unavailable for each brand. Design generation excludes invalid brand-specific profiles and records the resolved availability map in design metadata.

### Non-CBC Types

`maxdiff` uses `item` commands and the MaxDiff design schema. MNL, HB, and latent-class estimation are valid by transforming best/worst choices into paired choice observations.

`gabor-granger` uses one `product.described` event and two or more `price-point` events. It does not use `design generate`; `design generate` exits `2`. Reports use purchase-intent curves and acceptable price summaries.

`van-westendorp` uses one `product.described` event. It does not require price points or `design generate`. Reports use the four standard price questions and derive PMC, PME, OPP, and IPP.

`kano` uses `feature` commands. It does not use MNL/HB estimation. Reports classify features from functional/dysfunctional response pairs.

`turf` uses `item` commands plus imported binary preference data, or a MaxDiff-derived data set. It does not use MNL/HB estimation in v1.

## Command Surface

All commands support:

```
--human                 # rich human-readable output instead of JSON
--quiet                 # suppress non-error human output
--project-dir <dir>     # override cwd discovery
```

Commands that can emit progress over time support `--jsonl-progress`. Without it, default JSON output remains one object.

### Project Lifecycle

```
green init [<dir>] [--type <study-type>]
green status [--include-guide | --no-guide]
green show [<name>]
green show --at seq:N
green status
green workflow phase
green workflow checklist
green describe <path> [--depth N]
green log [--since seq:N] [--filter type:X]
green diff seq:A seq:B
green undo [--seq N]
green rewind --to seq:N --force
green import <spec-file> [--dry-run]
green validate
green defaults show
green defaults explain <name>
green docs list
green docs show <topic>
green docs search <query>
```

`green init` defaults to `generic-conjoint`.

### Study Definition - Conjoint Family

```
green dimension add <name> --type <categorical|continuous>
                           [--role brand]
                           [--ordered] [--range A:B] [--unit U]
                           [--utility linear|partworth]
                           [--candidate-values v1,v2,...]
                           [--grid-count N]
green dimension remove <name>
green dimension list

green level add <dim> <level>...
green level remove <dim> <level>
green level rename <dim> <from> <to>
green level list <dim>

green reference-levels set <dim> <values>...

green prohibit --when <key=value>...
green prohibit list
green prohibit remove <id>

green interaction add <dim> <dim>
green interaction remove <dim> <dim>
green interaction list

green constraint add <dim> --monotone <increasing|decreasing>
green constraint remove <dim>
green constraint list

green option none --enable | --disable
```

### Study Definition - Other Types

```
# MaxDiff / TURF
green item add <list> <item>... [--attribute key=value]...
green item remove <list> <item>
green item list <list>

# Gabor-Granger
green product describe <name> [--attribute key=value]...
green price-point add <value>...
green price-point remove <value>

# Van Westendorp
green product describe <name> [--attribute key=value]...

# Kano
green feature add <name> [--description "..."]
green feature remove <name>
green feature list
```

### Markets

```
green market create <name>
green market clone <from> <to>
green market delete <name> --force
green market list
green market show <name>
green market add-product <market> <product> <key=value>...
green market update-product <market> <product> <key=value>...
green market remove-product <market> <product> --force
```

Markets are valid only for conjoint-family model simulation.

### Agent Lists

```
green agent-list create <name>
green agent-list clone <from> <to>
green agent-list delete <name> --force
green agent-list list
green agent-list show <name>

green agent add <list> --persona "..." [--trait key=value]...
green agent remove <list> --persona "..."
green agent-list import <list-name> <edsl-agent-list-file>
green agent-list generate <name> --method <method> --params <json-or-path> --seed N
```

### Design Generation

```
green design generate --name <name> --method <method>
                      --tasks-per-respondent N
                      --alternatives N
                      --versions N
                      --seed N
                      [--priors <file>]
                      [--grid-count N]
green design inspect <name>
green design validate <name>
green design delete <name> --force

green design codegen <name>
                     [--agent-list <name>]
                     [--model <model-id>]
                     [--job-name <name>]
                     [--copy-working | --no-copy-working]
                     [--replace-generated]
                     [--dry-run]

green plan field --design <name> [--job-name <name>]
green plan estimate --data <data> --method <mnl|hb|latent-class> --name <name>
```

For CBC types, `design generate` creates choice tasks. For MaxDiff, it creates balanced item sets. For Gabor-Granger, Van Westendorp, Kano, and TURF, it exits `2` because those studies use type-specific response formats instead of generated CBC tasks.

`design codegen` writes generated files to `.green/generated/gen_<timestamp>/` and, by default, copies working files to `green_jobs/<job-name>/`. It refuses to overwrite hand-edited working files. `--replace-generated` is allowed only when the existing working files contain a manifest marker proving they came from a previous `green design codegen` run.

### Fielding and Import

```
green simulate stub --design <design> --name <name> --seed N
green data import <file> --design <design> --name <name>
green data import-edsl <results-file> --design <design> --name <name>
green data import-sawtooth <cho-file> --design <design> --name <name>

green data import-gg <file> --name <name>
green data import-vw <file> --name <name>
green data import-kano <file> --name <name>
green data import-turf <file> --name <name>

green data quality <name>
green data export <name> --format <csv|parquet>
green data delete <name> --force
```

`simulate stub` creates numerical synthetic respondents for pipeline testing only. It is not a substitute for real or EDSL-agent fielding.

Sawtooth `.cho` / `.chs` import is v1 optional. If the parser is not installed, the command exits `1` with an installation hint.

### Estimation

```
green estimate mnl --data <data> --name <name> [--dry-run]
green estimate hb --data <data> --name <name>
                  [--iterations N] [--burnin N] [--skip N]
                  [--constraints] [--resume]
                  [--checkpoint-every N] --seed N
                  [--dry-run]
green estimate latent-class --data <data> --name <name>
                            [--classes N|--classes auto]
                            [--covariates trait1,trait2,...]
                            [--dry-run]
green estimate diagnose <model>
green estimate delete <name> --force
```

MNL, HB, and latent-class estimation are valid for CBC, brand-specific conjoint, brand-price-tradeoff, and MaxDiff-derived choice data. Other study types use report commands directly from imported data.

### Reports and Market Simulation

```
green report importance <model>
green report partworths <model> [--attribute <dim>]
green report wtp <model> [--attribute <dim>]
green report gg <data>
green report psm <data>
green report kano <data>
green report turf <data> --n <k>
green report save --name <name> --kind <importance|partworths|wtp|gg|psm|kano|turf>
                  --input <model-or-data>
                  [--attribute <dim>]
                  [--n <k>]

green market simulate <model> --market <market>
                              [--rule <first-choice|share|rfc>]
                              [--draws N]
                              [--seed N]
green market sensitivity <model> --market <market>
                                 --vary <product.attribute> --range A:B:step
green market optimize <model> --market <market>
                              --product <product>
                              --maximize <share|revenue>
                              [--method grid]
```

`share` returns analytic logit share-of-preference. `first-choice` assigns all share to the highest-utility product. `rfc` performs randomized first choice draws from the logit probabilities and returns draw counts and standard errors. `market optimize` uses grid search in v1. Gradient-based optimization for continuous attributes is deferred.

Report commands without `save` are read-only and return report data in the JSON envelope. `green report save` writes `.green/reports/<name>/report.md`, `.green/reports/<name>/data.json`, and `.green/reports/<name>/meta.json`, then appends `report.generated`.

## Artifact Schemas

All Parquet files must include schema metadata:

- `green_schema_version`
- `green_artifact_kind`
- `green_project_id`
- `green_created_at`

Column order is part of the schema and must be stable.

### CBC `design.parquet`

Required columns:

- `design_id` string
- `version` int32
- `task_id` int32
- `alternative_id` int32
- `profile_id` string
- `is_none` bool
- One column per dimension using the dimension name.

Dimension columns use string values for categorical dimensions and double values for continuous dimensions. `is_none=true` rows have null dimension values.

### MaxDiff `design.parquet`

Required columns:

- `design_id` string
- `version` int32
- `task_id` int32
- `item_position` int32
- `item_id` string
- `item_label` string

### CBC / MaxDiff `responses.parquet`

For CBC:

- `respondent_id` string
- `version` int32
- `task_id` int32
- `alternative_id` int32
- `choice` bool
- `response_time_ms` int64 nullable
- `source_row` int64

For MaxDiff:

- `respondent_id` string
- `version` int32
- `task_id` int32
- `item_id` string
- `best` bool
- `worst` bool
- `response_time_ms` int64 nullable
- `source_row` int64

### Gabor-Granger `responses.parquet`

- `respondent_id` string
- `price` double
- `intent` string
- `purchase` bool nullable
- `source_row` int64

`purchase` is derived during import when the source uses a configured top-box threshold. If no threshold is supplied, it remains null and reports use intent distributions only.

### Van Westendorp `responses.parquet`

- `respondent_id` string
- `too_cheap` double
- `cheap` double
- `expensive` double
- `too_expensive` double
- `source_row` int64

Import validates `too_cheap <= cheap <= expensive <= too_expensive` per respondent unless `--allow-inversions` is supplied. Inversions are reported by `data quality`.

### Kano `responses.parquet`

- `respondent_id` string
- `feature` string
- `functional` string
- `dysfunctional` string
- `category` string nullable
- `source_row` int64

`category` is derived from the standard Kano evaluation table when functional and dysfunctional responses use the supported five-point Kano scale.

### TURF `responses.parquet`

- `respondent_id` string
- `item_id` string
- `reached` bool
- `source_row` int64

### `agent_traits.parquet`

- `respondent_id` string
- `trait_name` string
- `trait_value` string
- `trait_type` string

Trait values are stored as strings for portability. Estimation commands cast covariates using simple inference unless a future schema file is supplied.

### `coefficients.parquet`

For MNL and latent class:

- `model_name` string
- `class_id` int32 nullable
- `term` string
- `dimension` string nullable
- `level` string nullable
- `estimate` double
- `std_error` double nullable

For HB:

- `model_name` string
- `respondent_id` string nullable
- `term` string
- `dimension` string nullable
- `level` string nullable
- `mean` double
- `sd` double
- `q025` double
- `q500` double
- `q975` double

## Metadata

Every artifact directory has `meta.json`.

Design metadata:

```json
{
  "name": "main",
  "kind": "design",
  "study_type": "generic-conjoint",
  "created_by_event": 12,
  "input_hash": "sha256:...",
  "artifact_hash": "sha256:...",
  "method": "bayesian-d-optimal",
  "params": {},
  "seed": 42,
  "schema": "cbc-design-v1"
}
```

Data metadata records:

- `source`: original file path
- `source_hash`: content hash
- `design_ref`: design name and hash when applicable
- `edsl_version`: if importable from EDSL Results
- `models`: LLM identifiers that produced responses
- `fresh`: if EDSL indicated fresh inference
- `n_respondents`, `n_tasks`, `imported_at`
- `schema`: response schema name
- `artifact_hash`
- `created_by_event`

Model metadata records:

- `method`
- `params`
- `data_ref`
- `seed` when applicable
- `started_at`, `finished_at`
- `artifact_hash`
- `created_by_event`

## EDSL Integration

### Fielding Flow

```
green design codegen main --agent-list panel --model gpt-5.4-mini --job-name main
green plan field --design main --job-name main
python green_jobs/main/run_survey.py
green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
green estimate hb --data field_run_1 --name hb_main --iterations 20000 --seed 42
```

`green plan field` returns the exact shell command, working directory, expected result paths, approval gate, and follow-up import command. The CLI does not run EDSL fielding jobs itself.

### Generated Files

`green design codegen` creates a generation directory under `.green/generated/` and optionally copies editable working files to `green_jobs/<job-name>/`.

Generated files:

- `run_survey.py`: runnable EDSL script.
- `design_payload.json`: canonical task payload used for import verification.
- `manifest.json`: generated file inventory, hashes, inputs, and copy destinations.
- `Makefile`: convenience targets such as `run`, `validate`, and `clean-results`.
- `README.md`: short local instructions for the job directory.

The generated `run_survey.py` contains:

1. Header comments with project path, design name, and generation timestamp.
2. `GREEN_GENERATION_ID` and `GREEN_MANIFEST_HASH`.
3. `DESIGN_HASH` matching the stored design artifact hash.
4. `DESIGN_PAYLOAD_HASH` matching the canonical choice-task payload.
5. EDSL `Survey` construction with one question per task.
6. `ScenarioList` data for alternatives.
7. Survey metadata containing both hashes.
8. Optional `AgentList` reference if `--agent-list` was supplied.
9. `ModelList` with the requested model or a sensible editable default.
10. The `.run()` invocation.
11. A stable output path defaulting to `green_jobs/<job-name>/results/results.json`.

Generated files are normal project files. Agents may inspect and edit working copies. `green` refuses to overwrite working files unless `--replace-generated` is supplied and the existing files match a previous manifest or carry a valid generated-file marker.

The emitted file is freely editable. `import-edsl` verifies the response by reconstructing the answered task payload from EDSL Results and comparing it to `DESIGN_PAYLOAD_HASH`. The embedded constant alone is not trusted. Minor edits to copy, model selection, comments, batching, or output handling do not invalidate import. Edits that change tasks, alternatives, values, or task ordering do invalidate import.

### Codegen Manifest

`manifest.json` contains:

```json
{
  "generation_id": "gen_20260423T142107Z",
  "kind": "edsl-fielding",
  "created_at": "2026-04-23T14:21:07.442Z",
  "created_by_event": 18,
  "design": {"name": "main", "artifact_hash": "sha256:...", "payload_hash": "sha256:..."},
  "agent_list": {"name": "panel", "hash": "sha256:..."},
  "model": "gpt-5.4-mini",
  "files": [
    {"path": "run_survey.py", "sha256": "sha256:...", "copied_to": "green_jobs/main/run_survey.py"},
    {"path": "design_payload.json", "sha256": "sha256:...", "copied_to": "green_jobs/main/design_payload.json"}
  ],
  "run": {
    "cwd": "green_jobs/main",
    "argv": ["python", "run_survey.py"],
    "expected_outputs": ["green_jobs/main/results/results.json"]
  },
  "record_after": {
    "command": "green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1"
  }
}
```

### Execution Plans

`green plan field` writes `.green/plans/plan_<timestamp>_field_<job>.json` and returns it in the JSON envelope. Plans include `requires_user_approval: true` because EDSL fielding may spend money or call external services. The agent must show the plan to the user and obtain approval before running the returned command.

`green plan estimate` does the same for expensive estimation runs, including rough runtime inputs such as respondents, tasks, alternatives, parameters, iterations, and checkpoint path.

### Caching

EDSL's prompt-hash cache is transparent to `green`. Cached and fresh responses are identical by construction because the cache is content-addressed. Users who want guaranteed fresh inference pass `--fresh` to their EDSL run. `import-edsl` records `fresh: true` in `meta.json` when detectable from EDSL metadata.

### Agent Traits as Covariates

EDSL agents carry arbitrary traits. On import, traits are extracted into `agent_traits.parquet` and are available to `estimate latent-class --covariates ...` and post-hoc reports.

## Conventions

**Output.** JSON goes to stdout by default using the standard envelope. Human-readable output is opt-in with `--human` or `GREEN_HUMAN_OUTPUT=true`. Progress goes to stderr. Data exports go to stdout unless `--output` is supplied; when exporting raw CSV or Parquet bytes, the command documents that stdout is data rather than an envelope.

**Exit codes.**

- `0` success
- `1` user error: bad args, nonexistent entity, missing optional parser
- `2` validation error: invalid study, incompatible inputs, stale artifact
- `3` data error: malformed input, schema mismatch, hash mismatch
- `4` convergence or numerical failure
- `5` system error or corrupted active event log

Errors emit the standard JSON envelope on stdout by default and use a nonzero exit code. In human mode, concise errors go to stderr and include the recovery hint.

Standard error codes:

| Code | Meaning |
|------|---------|
| `NO_PROJECT` | `.green/` not found |
| `NOT_FOUND` | Requested resource does not exist |
| `ALREADY_EXISTS` | Resource already exists |
| `INVALID_INPUT` | Bad argument or malformed config |
| `VALIDATION_FAILED` | Study, design, data, or model validation failed |
| `HASH_MISMATCH` | Artifact hash does not match expected input |
| `DESIGN_HASH_MISMATCH` | Imported responses do not match the referenced design |
| `STALE_ARTIFACT` | Artifact was produced from older state |
| `APPROVAL_REQUIRED` | Plan or destructive operation requires explicit user approval |
| `CONVERGENCE_FAILED` | Estimation failed to converge |
| `IO_ERROR` | Filesystem read/write failure |
| `LOG_CORRUPT` | Active event log cannot be replayed |

**Determinism.** Every stochastic operation takes `--seed` unless deterministic by definition. Seeds are recorded in event payloads and artifact metadata. Same seed plus same inputs must produce byte-identical artifacts, except for metadata timestamps. Content hashes exclude metadata timestamps.

**Idempotency.** Mutations that would be no-ops add a warning to the JSON envelope and exit `0`. In human mode the warning is also printed to stderr. Attempts to create an existing entity with different content exit `2` unless the command provides an explicit delete-and-recreate workflow. Delete and rewind commands require `--force`.

**Artifact immutability.** Designs, data sets, and models are write-once. Changing them means delete plus recreate. Delete events tombstone artifacts in derived state but do not physically remove artifact directories. `green gc` may be added later for physical cleanup.

**Hash propagation.** Designs hash the study state and design payload at generation. Data references a design by name and hash when applicable. Models reference data by name and hash. Commands mixing incompatible artifacts refuse with exit `2`.

**Validate before expense.** `design validate` and `estimate ... --dry-run` check inputs and estimate runtime without writing artifacts.

**Config-file parity.** Anything expressible through flags can come from `--config <file>`. Flags override file values. Config files are YAML or JSON.

## Key Behaviors

**`green show`** folds the active log and prints current state. `show --at seq:N` folds through that sequence only. `show <name>` prints detail on one entity.

**`green status`** prints pipeline readiness: stages complete, existing artifacts, stale artifacts, validation blockers, and recommended next commands.

**`green describe <path>`** prints provenance for any file inside `.green/`: producing event, inputs recursively up to `--depth`, parameters, seeds, and hashes. Default depth is `3`.

**`green import <spec-file>`** translates a YAML or JSON project spec into a sequence of validated events. `--dry-run` prints the events that would be appended and validation errors, but writes nothing.

**`green data quality`** validates schema, missingness, duplicate respondents/tasks, impossible choices, response-time availability, and type-specific invariants. It exits `2` when the data cannot be estimated or reported.

**`green validate`** is idempotent and safe. It never writes events or artifacts. It validates active event replay, study definition completeness, artifact hashes, stale artifacts, generated-code manifests, and phase-specific blockers.

## Package Structure

The implementation should follow the same agent-first package pattern as other tools in this repository:

```
green/
  pyproject.toml
  README.md
  green/
    __init__.py
    cli.py
    output.py              # JSON envelope, --human handling, finish/fail helpers
    errors.py              # GreenError(code, message, context, hint)
    workflow.py            # infer_phase, checklists, next_steps
    docs.py                # docs registry and search
    docs_content/
      overview.md
      getting-started.md
      workflow.md
      study-types.md
      codegen.md
      schemas.md
      troubleshooting.md
    events.py              # canonical JSON, hash chain, reducers
    store.py               # project discovery, locks, atomic writes
    schemas.py             # Pydantic or dataclass schemas
    codegen/
      edsl.py              # generated EDSL job files
      templates/
    commands/
      agent_start.py
      docs.py
      lifecycle.py
      study.py
      design.py
      data.py
      estimate.py
      report.py
      market.py
```

`pyproject.toml` must include docs and templates as package data:

```toml
[tool.setuptools.package-data]
green = ["docs_content/*.md", "codegen/templates/*"]
```

## Documented Defaults

Surfaced through `green defaults show`; overridable through flags.

**Design.** CBC default is Bayesian D-optimal design with flat priors unless `--priors <file>` specifies otherwise. Continuous linear dimensions use five evenly spaced design candidates unless `--grid-count N` or `--candidate-values` is supplied.

**HB estimation.** 20,000 iterations, 10,000 burn-in, skip 10. Prior variance diagonal, prior degrees of freedom 5, prior mean zero. RLH greater than 0.5 is acceptable; greater than 0.7 is good. Constraints are off by default.

**Latent class.** `--classes auto` evaluates 2 through 5 classes and selects by BIC.

**Market simulation.** Randomized first choice with 5 draws per respondent is the default. Alternatives are first-choice and logit share-of-preference.

**Implementation choices.** State cache rebuild is lazy. `describe` depth defaults to 3. `market optimize` uses grid search. HB v1 uses a pure NumPy Gibbs sampler; PyMC or Stan can be optional backends later. Sawtooth import is optional v1 interop.

All defaults are documented in `green defaults explain <name>` with citations to relevant methodological sources.
