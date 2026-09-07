# Editing the manual

`manual.tex` assembles the original chapter sources and bibliography in this
directory. The literal `lstlisting` blocks in `02-setup.tex` construct the study
with ordinary Green commands; the build executes those same listings without
a shell and records additional agent workflow checks in `commands.json`.
Those `green next` checks are omitted from the teaching examples and readable
transcript. Keep one complete command per source line (LaTeX wraps it visually).
`housekeeper.json` is a reference copy checked for agreement in tests, not the
build's initialization shortcut. These files ship in
Green's wheel and source distribution. Edit these packaged sources, not an
exported build, when making lasting changes to the book.

`green.manual` generates responses, executes the real Green CLI in an isolated
project, and turns its actual results into `generated/results.tex`. Never hand
edit generated tables or pass off the synthetic panel as market evidence.

`green.manual_scenarios` runs competitive scenarios in the baseline study and a
separate interaction study under `interaction/study`. Its generator adds an
explicit 1.2 laundry-by-high-reliability bonus; it never rewrites baseline data.
`scenario-results.json`, `scenario-commands.json`, and `interaction/commands.json`
retain the numerical comparisons and command envelopes. The default build runs
these exercises; `--with-hb` also compares the fitted classes' competitive shares.

`green.manual_validation` constructs a third isolated project, `validation/study`.
Its native EP copies demonstrate missing-answer and duplicate failures, a
documented synthetic timing screen, and disjoint household training/test sets.
`prepare_validation_inputs` checks design and question-map equivalence before
rebinding assignment ledgers. `score_validation_models` verifies model/data
bindings and rejects full-panel models as held-out predictors. It writes each
task's probabilities and proper scores to `validation/holdout-scores.json`.
No new choices, real timings, paid models or true segment labels are used.

Build from Green with its `fielding` extra installed. The offline generator
saves native EP Results and imports them through `data import-edsl`; no model
execution or credentials are involved. Source-only exports do not require EDSL.

```bash
green docs manual --output-dir build/robot-manual --pdf
```

Choose a new output directory for each run. See `green docs show manual` for
options and TeX requirements. Product claims are a dated evidence snapshot and
must be rechecked before updating their stated evidence date.

## Survey screenshots

`survey-desktop.png` and `survey-mobile.png` are real browser captures of the
generated EDSL survey rendered by Runway, not mockups. `screenshots.json` binds
them to their inputs, browser settings, and Runway revision. They are reference
captures; default manual builds copy them without launching a browser or fielding.

From the Green checkout, use the environment with Green's pinned fielding extra.
Install the optional authoring tools without replacing its tested EDSL revision:

```bash
uv pip install --python .venv/bin/python --no-deps 'runway @ git+https://github.com/expectedparrot/runway.git@9fcba0bc91e424d8e52e1170c0e6bb50fb4cbbbf'
uv pip install --python .venv/bin/python 'Jinja2>=3.1' 'markdown-it-py[linkify]>=3' 'playwright>=1.50,<2'
```

First build the survey locally with the chapter's `green field build` command.
Then capture its preview with a locally installed Chrome:

```bash
.venv/bin/python scripts/capture_manual_preview.py \
  --survey build/robot-manual-explicit-setup/study/robot-jobs/survey.ep \
  --schema build/robot-manual-explicit-setup/study/robot-jobs/humanize-schema.json \
  --output-dir build/robot-manual-explicit-setup/survey-preview \
  --assets-dir green/manual_content \
  --assets-dir build/robot-manual-explicit-setup
```

This overwrites the two screenshots and `screenshots.json` in the specified asset
directories. The script uses Runway's actual HTML and browser scrolling, without
restyling or reconstructing the survey. Browser network requests are blocked;
Google Fonts therefore falls back to local fonts. No survey is published and no
answers are submitted. Review the captures before rebuilding the PDF in place.

Keep the current caveats visible: narrow-screen labels wrap heavily, and the
preview package contains all 24 tasks rather than an implemented 12-task-per-person
allocation. Static screenshots cannot validate submission, skip logic, or version
assignment. Retest a hosted flow before recruitment; `ep humanize preview` itself
contacts Expected Parrot and is not the command used for these offline captures.
