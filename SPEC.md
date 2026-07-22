# green — Specification

A file-based CLI for conjoint analysis and related preference-measurement studies. Designed for agent use: small composable commands, event-sourced state, self-describing artifacts, reproducible end-to-end. Pairs with EDSL for LLM-agent-based fielding.

Named for Paul Green, whose work founded conjoint analysis as a discipline.

## Philosophy

**The event log is the project.** Every mutation appends an event; every query folds events into state. The filesystem is self-describing — any artifact can be traced to the commands that produced it.

**Small commands, not big configs.** State accretes through many small invocations rather than one hand-authored YAML. Agents recover from errors between commands; they don't recover well from a malformed spec.

**One directory, one project.** No active-project switching, no hidden global state. The shell's `cwd` is the selector.

**Fielding is someone else's job.** `green` handles study design, estimation, simulation, and reporting. EDSL handles agent personas, question rendering, and LLM interaction. The boundary is the response file.

**Reproducible by default.** Every stochastic operation seeded, every seed recorded, every artifact hash-linked to its inputs.

## Study types

A project declares its study type at init. Type determines which commands apply; the event log, project layout, import/estimate/report infrastructure are shared.

**v1 types** (share MNL/HB estimation infrastructure):

- `generic-conjoint` — choice-based conjoint (CBC). The default and richest type.
- `brand-specific-conjoint` — brand determines available attribute sets.
- `brand-price-tradeoff` — degenerate conjoint over brand × price.
- `maxdiff` — best/worst scaling over a single list of items.
- `gabor-granger` — purchase-intent at ascending price points.
- `van-westendorp` — four-price sensitivity (too cheap / cheap / expensive / too expensive).
- `kano` — functional/dysfunctional feature categorization.
- `turf` — combinatorial reach analysis on top of MaxDiff or binary preference data.

**v2 types** (require asset entity + descriptive-statistics estimation):

- Monadic and concept tests (name tests, logo tests, ad pretests, concept tests, package tests, etc.).

Types not in scope (different tools):

- Survey and questionnaire authoring — use EDSL directly.
- Video response collection and analysis.

## Project model

```
<project>/
  .green/
    project.json              # id, study_type, schema_version, created_at
    events/
      00000001.json
      00000002.json
      .trash/                 # rewound events, recoverable
    cache/
      state.json              # derived from events, regenerable
    agents/<list-name>/
      definition.json         # derived
    designs/<name>/
      design.parquet
      meta.json
    data/<name>/
      raw.jsonl               # original (EDSL Results, CSV rows, etc.)
      responses.parquet       # normalized internal schema
      agent_traits.parquet    # present if agents had traits
      meta.json
    models/<name>/
      coefficients.parquet
      diagnostics.json
      checkpoints/
      progress.jsonl
    markets/<name>/
      definition.json         # derived
  README.md                   # user's, not ours
```

Commands run anywhere inside the project; the CLI walks up looking for `.green/`. Outside a project: clear error, pointer to `green init`.

## Event log

One event per file, zero-padded monotonic sequence. Events are immutable; state changes only by append.

```json
{
  "seq": 4,
  "ts": "2026-04-23T14:21:07.442Z",
  "schema": 1,
  "command": "level add brand Dell",
  "type": "level.added",
  "payload": {"dimension": "brand", "level": "Dell"},
  "parent": 3,
  "hash": "sha256:..."
}
```

`type` is semantic; `command` is the literal invocation. `parent` and `hash` form a chain — tamper-detection and optimistic concurrency. Payloads carry the minimum; derived state is the reducer's job.

A `.green/lock` file (flock) serializes appends. Sufficient for single-machine multi-agent use.

### Event vocabulary

```
# Project
project.initialized                 {study_type}

# Study definition (conjoint family)
dimension.added                     {name, type, ordered?, range?, unit?, utility?}
dimension.removed                   {name}
level.added                         {dimension, level}
level.removed                       {dimension, level}
level.renamed                       {dimension, from, to}
reference-levels.set                {dimension, values}
prohibition.added                   {id, when}
prohibition.removed                 {id}
interaction.added                   {dimensions}
interaction.removed                 {dimensions}
constraint.added                    {dimension, kind}
constraint.removed                  {dimension}
option.none.set                     {enabled}

# Study definition (MaxDiff / TURF / GG / VW / Kano)
item.added                          {list, item, attributes?}
item.removed                        {list, item}
price-point.added                   {value}
price-point.removed                 {value}
feature.added                       {name, description?}
feature.removed                     {name}

# Markets (product configurations for simulation)
market.created                      {name}
market.cloned                       {from, to}
market.deleted                      {name}
market.product.added                {market, product, values}
market.product.updated              {market, product, values}
market.product.removed              {market, product}

# Agent lists (EDSL respondent definitions)
agent-list.created                  {name}
agent-list.cloned                   {from, to}
agent-list.deleted                  {name}
agent.added                         {list, persona, traits}
agent.removed                       {list, persona}
agent-list.imported                 {name, source, n_agents, hash}
agent-list.generated                {name, method, params, seed, n_agents, hash}

# Artifacts (event records params + pointer; bulk in files)
design.generated                    {name, method, params, seed, input_hash, path}
design.deleted                      {name}
data.imported                       {name, source, n_respondents, design_ref,
                                     edsl_version?, models?, fresh?, hash, path}
data.simulated                      {name, design_ref, params, seed, path}
data.deleted                        {name}
model.estimated                     {name, method, params, data_ref, seed, path}
model.deleted                       {name}

# Log management
log.rewound                         {from_seq, to_seq}
```

Not every event type applies to every study type. `green` validates at event-write time.

## Command surface

### Project lifecycle

```
green init [<dir>] [--type <study-type>]    # defaults to generic-conjoint
green show [<name>]                          # state, or detail on one entity
green status                                 # pipeline readiness summary
green describe <path>                        # provenance of any artifact
green log [--since seq:N] [--filter type:X] [--json]
green show --at seq:N                        # state at a point in time
green diff seq:A seq:B
green undo                                   # compensating event
green rewind --to seq:N                      # truncate (events → .trash/, gated)
green import <spec-file>                     # bootstrap via a sequence of events
```

### Study definition — conjoint family

```
green dimension add <name> --type <categorical|continuous>
                           [--ordered] [--range A:B] [--unit U]
                           [--utility linear|partworth]
green dimension remove <name>
green dimension list

green level add <dim> <level>...             # variadic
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

### Study definition — other types

```
# MaxDiff / TURF
green item add <list> <item>...
green item remove <list> <item>
green item list <list>

# Gabor-Granger
green price-point add <value>...
green price-point remove <value>
green product describe <name>                # the single product being priced

# Van Westendorp
green product describe <name>                # the single concept

# Kano
green feature add <name> [--description "..."]
green feature remove <name>
```

### Markets (product configurations for simulation)

```
green market create <name>
green market clone <from> <to>
green market delete <name>
green market list
green market show <name>
green market add-product <market> <product> <key=value>...
green market update-product <market> <product> <key=value>...
green market remove-product <market> <product>
```

### Agent lists (EDSL respondent definitions)

```
green agent-list create <name>
green agent-list clone <from> <to>
green agent-list delete <name>
green agent-list list
green agent-list show <name>

green agent add <list> --persona "..." [--trait key=value]...
green agent remove <list> --persona "..."
green agent-list import <list-name> <edsl-agent-list-file>
green agent-list generate <name> --method <...> --params <...> --seed N
```

### Design generation

```
green design generate --name <n> --method <...> --tasks-per-respondent N
                      --alternatives N --versions N --seed N
green design inspect <name>
green design validate <name>
green design delete <name>

green design codegen <name>                  # stdout by default
  # Emits EDSL Python: Survey + ScenarioList + optional AgentList ref + Model
  # Embeds design hash as a constant and as Survey metadata
```

### Fielding and import

```
green simulate stub --design <d> --name <n> --seed N
  # Numerical synthetic respondents for pipeline testing only.
  # Not a substitute for real (or EDSL-agent) fielding.

green data import <file> --design <d> --name <n>
  # Generic CSV/parquet import.

green data import-edsl <results-file> --design <d> --name <n>
  # EDSL Results. Verifies embedded design hash. Extracts agent traits.

green data import-sawtooth <cho-file> --design <d> --name <n>
  # Sawtooth .cho/.chs format. Optional; interop with existing tooling.

green data quality <name>
green data export <name> --format <csv|parquet>
green data delete <name>
```

### Estimation

```
green estimate mnl --data <d> --name <n>
green estimate hb --data <d> --name <n>
                  --iterations N --burnin N --skip N
                  [--constraints] [--resume]
                  --checkpoint-every N --seed N
green estimate latent-class --data <d> --name <n> --classes N
                            [--covariates trait1,trait2,...]
green estimate diagnose <model>
green estimate delete <name>
```

### Reports and market simulation

```
green report importance <model>
green report partworths <model> [--attribute <dim>]
green report wtp <model> [--attribute <dim>]
green report kano <data>                     # Kano-type only
green report psm <data>                      # Van Westendorp-type only
green report turf <data> --n <k>             # TURF optimizer

green market simulate <model> --market <m>
                              --rule <first-choice|share|rfc>
green market sensitivity <model> --market <m>
                                 --vary <product.attribute> --range A:B:step
green market optimize <model> --market <m>
                              --product <p> --maximize <share|revenue>
```

## Conventions

**Output.** Human-readable to stdout by default; `--json` produces structured output (single object for queries, JSONL for streams). Progress to stderr, data to stdout — pipes work.

**Exit codes.**

- `0` success
- `1` user error (bad args, nonexistent entity)
- `2` validation error (invalid study, incompatible inputs)
- `3` data error (malformed input, schema mismatch, hash mismatch)
- `4` convergence or numerical failure
- `5` system error

With `--json`, errors emit `{"error": {"code": "...", "message": "...", "details": {...}}}` on stderr.

**Determinism.** Every stochastic operation takes `--seed`. Seeds recorded in event payloads. Same seed + same inputs = same output.

**Idempotency.** Mutations that would be no-ops warn on stderr and exit 0. Destructive operations require `--force` to overwrite existing artifacts.

**Hash propagation.** Designs hash the study state at generation. Data references a design by hash; models reference data. Commands mixing incompatible artifacts refuse with exit 2.

**Validate before expense.** `design validate`, `estimate --dry-run` check inputs and estimate runtime without doing the work.

**Config-file parity.** Anything expressible via flags can come from `--config <file>`. Flags override file values.

## EDSL integration

### Fielding flow

```
green design codegen main > run_survey.py
# (edit run_survey.py freely if needed; design hash is embedded)
python run_survey.py                          # runs the EDSL survey
green data import-edsl results.json --design main --name field_run_1
green estimate hb --data field_run_1 --name hb_main --iterations 20000 --seed 42
```

### What codegen emits

A single Python file containing:

1. Header comments with project path, design name, generation timestamp.
2. `DESIGN_HASH` constant matching the current design.
3. EDSL `Survey` construction: one question per task, `ScenarioList` for alternatives, design hash attached as Survey metadata.
4. `AgentList` reference (if an agent-list was named on codegen; otherwise left as a user-supplied variable).
5. `ModelList` with sensible default (user edits to choose models).
6. The `.run()` invocation.

Freely editable. Embedded hash survives minor edits; edits that change the choice tasks invalidate the hash and `import-edsl` flags the mismatch.

### Caching

EDSL's prompt-hash cache is transparent to `green`. Cached and fresh responses are identical by construction — the cache is content-addressed. Users who want guaranteed fresh inference pass `--fresh` to their EDSL run; `import-edsl` records `fresh: true` in `meta.json` when detectable from EDSL metadata.

### Agent traits as covariates

EDSL agents carry arbitrary traits (persona, demographics, etc.). On import, traits are extracted into `agent_traits.parquet` and available to `estimate latent-class --covariates ...` and to post-hoc reporting.

### Data provenance on import

`meta.json` records:

- `source`: path of the original file
- `source_hash`: content hash
- `design_ref`: design name and hash
- `edsl_version`: if importable from Results
- `models`: LLM identifiers that produced responses
- `fresh`: if EDSL indicated fresh inference
- `n_respondents`, `n_tasks`, `imported_at`

## Key behaviors

**`green show`** folds the log, prints current state. `show --at seq:N` folds only to that seq. `show <name>` prints detail on one entity.

**`green status`** prints pipeline readiness — which stages complete, which artifacts exist, what's stale. The primary orientation command after a context reset.

**`green describe <path>`** prints provenance of any file inside `.green/`: the event that produced it, the inputs (recursively, up to `--depth`), parameters, seed.

**`green undo`** appends a compensating event. History preserved.

**`green rewind --to seq:N`** moves later events to `.trash/` after confirmation. Recoverable but not in active log.

**Artifact immutability.** Designs, data, and models are write-once. Changing them means delete + recreate. Keeps provenance clean.

**`green import <spec-file>`** translates a YAML/JSON spec into a sequence of events. Escape hatch for bootstrapping from external study definitions without becoming a side door around the event model.

## Documented defaults

Surfaced via `green defaults show`; overridable via flags.

**Bayesian D-optimal design.** Flat priors assumed unless `--priors <file>` specifies otherwise.

**HB estimation.** 20,000 iterations / 10,000 burn-in / skip 10 by default. Prior variance diagonal, prior degrees-of-freedom 5, prior mean zero. RLH > 0.5 acceptable, > 0.7 good. Constraints off by default.

**Latent class.** 2–5 classes as default sweep when `--classes` not specified.

**Market simulation.** Randomized first choice (RFC) with 5 draws per respondent as default; alternatives are first-choice and logit share-of-preference.

All defaults documented in `green defaults explain <name>` with citation to the relevant methodological source.

## Open questions to decide during implementation

- Snapshot cadence for state cache. Lazy rebuild on read, persist, invalidate on append — upgrade only if fold time becomes noticeable.
- `describe` depth: recursive with `--depth N` cap; default depth 3.
- `market optimize`: grid search initially; gradient-based on continuous attributes as a v2 extension.
- HB implementation: pure NumPy Gibbs sampler for v1 (roughly 300 lines, no heavy dependencies); PyMC/Stan backend as optional faster path later.
- Sawtooth `.cho` import: v1 if cheap, v2 otherwise. The format is documented but not entirely pleasant.