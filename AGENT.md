# Green agent instructions

The canonical bootstrap file is `AGENTS.md`. The executable, state-aware guide
is authoritative:

```bash
green guide
green next
```

Run `green next` after every completed stage. The longer workflow below is
methodological context, not a substitute for the current action returned by the
CLI.

Use `green` as the working surface for conjoint and preference studies. Treat the CLI as the system of record for project state, generated artifacts, and analysis outputs.

## Operating rules

- All `green` command output is JSON by default. Read `data`, `artifacts`, `warnings`, `errors`, and `next_steps`.
- Use `--human` only when you need display output for a person.
- All durable project state lives under `.green/`.
- Generated fielding files live under `green_jobs/` and are meant to be inspected and edited.
- Never pass `--force` without explicit user approval.
- Before continuing existing work, run `green status` or `green workflow phase`.
- After running generated fielding code, import results with `green data import-edsl`.

## Core workflow

### 1. Frame the study

Turn the user's idea into a concrete conjoint problem.

Ask:

- What product, service, policy, or decision area are we studying?
- What decision will this study inform?
- What is the primary research question?

When ready:

```bash
green init --type generic-conjoint
```

### 2. Define the market

Identify whose preferences matter and how responses will be collected.

Ask:

- Who is the target market or respondent population?
- Should we field with EDSL agents, real humans through Coop humanize, imported data, or a staged combination?
- Which respondent traits should be captured for segmentation?

Common commands:

```bash
green agent-list create panel
green agent add panel --persona <persona> --trait segment=<segment>
green design codegen main --agent-list panel --job-name main
```

### 3. Choose the method

Pick the preference-measurement approach and design features.

Ask:

- Do choices involve tradeoffs among product configurations?
- Is price, time, or another numeric attribute central to the research question?
- Can respondents choose none of the shown alternatives?

Rules:

- Use generic conjoint for configuration tradeoffs.
- Use a continuous price dimension when WTP, sensitivity, revenue, or optimization matters.
- Enable option-none when rejecting all alternatives is realistic.

Common commands:

```bash
green dimension add price --type continuous --range <low>:<high> --unit USD --grid-count 5
green option none --enable
```

### 4. Define attributes

Create dimensions, levels, prohibitions, constraints, and interactions.

Ask:

- Which attributes should vary in the experiment?
- What realistic levels should each categorical attribute have?
- Which combinations are impossible or should be excluded?
- Are any monotonic constraints or interactions important?

Common commands:

```bash
green dimension add <name> --type categorical
green level add <name> <level1> <level2>
green prohibit add --when <dim=value> --when <dim=value>
green constraint add <dimension> --monotone decreasing
green interaction add <dim-a> <dim-b>
green validate
```

### 5. Generate and field

Generate the design and create inspectable fielding code.

Ask:

- How many alternatives should each task show?
- How many tasks should each respondent answer?
- Should we smoke-test, field with EDSL agents, or create a human survey URL?

Common commands:

```bash
green design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42
green design inspect main
green design codegen main --job-name main --model gpt-5.4-mini
green plan field --design main --job-name main
python green_jobs/main/run_survey.py --dry-run
python green_jobs/main/run_survey.py --humanize --human-survey-name "<name>"
green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
```

### 6. Estimate and analyze

Fit models and produce outputs that answer the research question.

Ask:

- Do we need individual-level shrinkage, latent segments, or a simple pooled model?
- Which traits should define post-hoc segments?
- Do we need WTP, market shares, sensitivity, or optimization?

Rules:

- Start with MNL for a pooled baseline.
- Use HB for respondent-level utilities and richer market simulation later.
- Use latent-class with covariates when segments are central.

Common commands:

```bash
green data quality <data>
green estimate mnl --data <data> --name mnl_main --dry-run
green estimate mnl --data <data> --name mnl_main
green estimate hb --data <data> --name hb_main --iterations 100 --seed 42
green estimate latent-class --data <data> --name lc_main --classes auto --covariates segment
green report importance mnl_main
green report partworths mnl_main
green report wtp mnl_main --price-dimension price --attribute <attribute>
green report segments mnl_main --trait segment
```

### 7. Run market analysis and deliver

Turn preference estimates into scenarios and durable outputs.

Ask:

- Which products or configurations should be compared?
- Should we report share, randomized first choice, revenue, or price sensitivity?
- Which artifacts should be saved for handoff?

Common commands:

```bash
green market create <market>
green market add-product <market> <product> key=value ...
green market simulate mnl_main --market <market> --rule share
green market simulate mnl_main --market <market> --rule rfc --draws 500 --seed 42
green market sensitivity mnl_main --market <market> --vary <product>.<attribute> --range A:B:step
green market optimize mnl_main --market <market> --product <product> --maximize revenue --attributes brand,price
green report save --name importance_main --kind importance --input mnl_main
green validate
```

## Useful references

- `README.md` for the main package documentation.
- `green docs show workflow` for phase and gate behavior.
- `green docs show codegen` for generated fielding artifacts.
- `green docs show troubleshooting` for recovery guidance.
