# EDSL And Humanize Fielding

green-generated EDSL jobs support two fielding modes:

- model-agent fielding through EDSL `Survey.by(...).run()`
- human fielding through EDSL/Coop `.humanize()`

Both are generated in `green_jobs/<job-name>/run_survey.py`.

## Model-Agent Fielding

```bash
green design codegen main --job-name main --agent-list panel --model gpt-5.4-mini
cd green_jobs/main
python run_survey.py
```

The script writes:

```text
green_jobs/main/results/results.json
```

Import it:

```bash
green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
```

## Human Fielding

```bash
cd green_jobs/main
python run_survey.py --humanize --human-survey-name "Laptop conjoint"
```

The script writes:

```text
green_jobs/main/results/human_survey.json
```

That file contains a `human_survey` object with fields returned by EDSL/Coop, including:

- `respondent_url`
- `admin_url`
- `uuid`
- `survey_uuid`
- `scenario_list_uuid`

## Why Humanize Uses Scenarios

The generated model-agent job creates one EDSL question per conjoint task. Humanize mode instead creates:

- one templated EDSL multiple-choice question
- one EDSL scenario per conjoint task

Each scenario contains:

- `version`
- `task_id`
- `question_text`
- `question_options`
- `label_to_alternative_id`

The default scenario method is:

```bash
--human-scenario-method ordered
```

EDSL/Coop also supports `randomize`, `loop`, and `single_scenario` where appropriate.

## Local Humanize Smoke Test

Use this before calling Coop:

```bash
cd green_jobs/main
python run_survey.py --humanize-dry-run --human-survey-name "Laptop conjoint"
```

This writes deterministic metadata with fake URLs under `results/human_survey.json`.

## Humanize Options

```bash
python run_survey.py --humanize \
  --human-survey-name "Laptop conjoint" \
  --human-survey-description "Laptop purchase preference study" \
  --human-survey-visibility private \
  --human-scenario-method ordered
```

Optional alias and visibility fields:

```bash
--human-survey-alias laptop-conjoint
--human-scenario-alias laptop-conjoint-scenarios
--human-scenario-visibility private|public|unlisted
```

## Importing Human Responses

The current green importer handles generated EDSL result envelopes from `run_survey.py`. Humanize response retrieval from Coop is the next integration step; for now, `human_survey.json` records the survey identifiers needed to fetch responses through EDSL/Coop.
