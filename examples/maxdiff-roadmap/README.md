# MaxDiff roadmap example

This is the reproducible study behind `docs/maxdiff.html`. Green's durable
`.green/` state and generated `green_jobs/` packages are intentionally ignored;
the tutorial records the commands, immutable EDSL Results identifier, quality
decision, and fitted summary needed to reproduce the run.

- Design: 8 items, 4 per task, 10 tasks per version, 2 versions, seed 2026
- Panel: 6 research/product personas
- Model run: `gpt-5.4-mini`, EDSL Results UUID
  `20401842-a04d-4f6e-833f-ad4825a1d63d`
- Humanize study: `a49f8dde-e9a6-4cf9-bf97-a57fa826f9dd`
- Analysis: pooled paired Bradley–Terry MNL, 120 valid tasks and 600 implied
  comparisons
- Quality: all 120 tasks passed with distinct best and worst selections

New Green fielding packages pipe the best response into the worst question so
EDSL schedules it afterward and the instruction names the item that must not be
selected.
