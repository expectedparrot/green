green generates inspectable fielding files and plans, but it does not silently run model jobs.

## Generated Files

`green design codegen main --job-name main` writes:

- `.green/generated/<generation>/manifest.json`
- `.green/generated/<generation>/run_survey.py`
- `.green/generated/<generation>/design_payload.json`
- `green_jobs/main/run_survey.py`
- `green_jobs/main/design_payload.json`
- `green_jobs/main/jobs.json` after the local build stage

The working files under `green_jobs/` are normal project files. Agents may inspect and edit them.

`run_survey.py` is a standalone EDSL adapter. It can build an inspectable Jobs
JSON, normalize native Results JSON, or run in-process for backward
compatibility. It embeds:

- `DESIGN_HASH`
- `DESIGN_PAYLOAD_HASH`
- one multiple-choice question per conjoint task
- the study description set via `green init --description` or `green project describe` (falls back to a neutral "product, service, or policy decision" if no description is set)
- per-dimension and per-level human labels set via `green dimension label` and `green level label`
- a humanize mode that turns conjoint tasks into EDSL scenarios and creates a Coop respondent URL
- the agent list supplied via `--agent-list` (or three generic fallback personas when no list is provided)
- normalized response writing

Option labels render with the attached labels — e.g. `"Manufacturer: Dell Computers; Price: $2.88"` — instead of machine-readable `"brand=Dell | price=2.875"`. A continuous dimension with `--unit USD` renders with currency formatting (`"$2.88"`); other units render as `"2.88 unit"`.

Each agent in `DEFAULT_AGENTS` has a short `id` (auto-generated as `r001`, `r002`, …), the full `persona` text, and a `traits` dict (with no duplicated `persona` key). The `id` becomes `respondent_id` in the emitted responses, keeping join keys short.

The script supports `--dry-run`, which writes deterministic local response rows without importing EDSL. This is useful for testing the green import path before spending model calls.

The script also supports `--humanize`, which calls EDSL/Coop `.humanize()` and writes `results/human_survey.json` with the respondent and admin URLs. Humanize mode uses one EDSL scenario per conjoint task, with `scenario_list_method="ordered"` by default. Use `--humanize-dry-run` to validate the generated human-survey metadata without contacting Coop.

## Plans

`green plan field --design main --job-name main` returns the exact external command and expected outputs. The plan requires user approval before running.

The canonical handoff is:

```bash
python green_jobs/main/run_survey.py --build-job green_jobs/main/jobs.json
ep jobs cost green_jobs/main/jobs.json
ep run --jobs green_jobs/main/jobs.json --output green_jobs/main/results/edsl_results.json
python green_jobs/main/run_survey.py --normalize-results green_jobs/main/results/edsl_results.json --output green_jobs/main/results/results.json
green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
```

Only the `ep run` stage can make model calls. Green marks it as requiring user
approval and reports the prediction count, model, runtime range, and cost note
in the fielding plan.

## Next Steps

For a local smoke test:

```bash
cd green_jobs/main
python run_survey.py --dry-run
cd ../..
green data import-edsl green_jobs/main/results/results.json --design main --name field_run_1
```

For real fielding, install EDSL and run the same script without `--dry-run`.

For real human fielding:

```bash
cd green_jobs/main
python run_survey.py --humanize --human-survey-name "Laptop conjoint"
```
