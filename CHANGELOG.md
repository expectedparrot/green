# Changelog

## Unreleased

- Add the packaged LaTeX manual *A Robot in the House* and `green docs manual`.
  Build a cited end-to-end conjoint textbook with actual offline synthetic-data
  results, optional four-chain HB diagnostics, editable sources, and a hash
  manifest. PDF building is optional; no EP key or external fielding is required.
- Check manual assets in distributions and compile the executable PDF in CI.
- Add decision-focused result graphics for preference allocation, price response,
  revenue-index trade-offs, and known fictional segments, with auditable plot data.
- Extend the manual's `--with-hb` path with blind two-class recovery, respondent
  bootstrap intervals, paired price comparisons, WTP upgrades, and explicitly
  provisional HB results when convergence diagnostics fail.
- Add an isolated chores-by-reliability recovery exercise and competitive price,
  entry, and withdrawal scenarios, with actual allocation graphics and an
  explicit demonstration of pooled logit's IIA restriction.
- Add the manual's executable validation chapter: native EP quality failures,
  explicit task and household exclusions, new-household prediction without
  training leakage, calibration graphics, and price-decision sensitivity.
- Stabilize conjoint log-likelihood evaluation and retry precision-limited fits
  with analytic curvature, retaining the original gradient tolerance and every
  prespecified bootstrap sample.
- Route the manual's mathematical answers through native EP Results and
  `data import-edsl`; response JSON is now derived from that import.
- Accept design-bound `--assignments` ledgers for native conjoint Results,
  preserving missing assigned and unexpected answers for quality checks.

## 0.2.0

- Fit valid opt-out responses with an explicit outside-option intercept in MNL,
  empirical-Bayes MAP, and latent-class conjoint models. Market simulation
  includes the fitted outside option. Refit earlier opt-out studies before
  relying on their results; existing models are not rewritten.
- Reject incomplete choice sets, empty MaxDiff responses, duplicate item rows,
  malformed IDs, and non-boolean selections. Validate declared respondent/task
  assignments and retain an explicit task-exclusion audit.
- Scope workflow guidance to the current design, data, model, and reports.
  Match fielding plans to generated-job hashes, preserve draft planning, save
  reports for every implemented study type, and end with verified completion.
- Require an explicit price role for automatic WTP; snapshot attribute roles
  and currency in model events. A sole continuous attribute is no longer
  assumed to be price. Use `--price-dimension` for legacy direct WTP reports.
- Add JSON parser errors, `green doctor`, and `green study example`,
  `green study validate`, and `green study import` for YAML/JSON definitions.
- Require PyArrow for new Parquet files while retaining legacy JSON readers.
  Exclude generated study work from distributions.
- Require Typer 0.27 or newer and pin the fielding extra to tested EDSL commit
  `6d06f85ebc4190ee59e08ad6e13d1aee012f7c0d`. Released EDSL 1.0.8 otherwise
  resolves an older Typer incompatible with Green's command signatures.
- Separate command modules and add statistical recovery, lifecycle,
  distribution-content, and installed-wheel checks. Tag-triggered GitHub
  releases publish only distributions that pass CI.

`estimate hb` remains empirical-Bayes MAP. It records zero posterior draws;
full MCMC inference is not implemented.
