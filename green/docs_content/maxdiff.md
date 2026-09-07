# MaxDiff

Green supports a pooled MaxDiff workflow over one list of four or more items.

```bash
green init --type maxdiff --description "Product roadmap priorities"
green item add priorities speed security ease support price \
  --label speed="Fast performance" --label ease="Ease of use"
green validate
green design generate --name main --method balanced \
  --tasks-per-respondent 8 --alternatives 4 --versions 2 --seed 42
green design inspect main
```

For MaxDiff, `--alternatives` means items per task. Design diagnostics report
item exposure and pair-frequency ranges. Item exposure may differ by at most
one across the generated design.

Build and inspect native Expected Parrot packages:

```bash
green field build --design main --job-name main --agent-list panel
ep inspect jobs.ep
green plan field --design main --job-name main
```

Each task asks one best and one worst question. Green's import quality gate
requires exactly one best item, exactly one worst item, distinct selections,
and complete task coverage.

After approved fielding, register the native Results package and estimate:

```bash
green data import-edsl results.ep \
  --design main --job-name main --name field_run
green data quality field_run
green estimate mnl --data field_run --name maxdiff_mnl
green report maxdiff maxdiff_mnl
green estimate hb --data field_run --name maxdiff_hb --iterations 1000 --seed 42
green estimate latent-class --data field_run --name maxdiff_classes --classes auto --seed 42
green report save --name maxdiff_decision --kind maxdiff --input maxdiff_mnl
```

The pooled estimator expands each task into implied winner-loser comparisons
and fits centered Bradley-Terry item utilities. Reports include best-minus-worst
counts, preference shares, covariance-aware contrasts, confidence intervals,
and asymptotic rank uncertainty. Full HB uses a joint best–worst likelihood and
writes respondent utilities, population covariance, posterior draws, credible
intervals, and chain diagnostics. The old fixed-shrinkage path is available with
`estimate hb --method map`. Latent class writes class utilities and membership
probabilities. See `green docs show statistical-methods` before interpreting intervals.
