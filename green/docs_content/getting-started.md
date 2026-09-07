Start a generic conjoint project with small, inspectable commands.

## Example

```bash
green init --type generic-conjoint
green dimension add brand --type categorical
green level add brand Dell HP Lenovo
green dimension add price --type continuous --range 799:1199 --role price --unit USD --grid-count 3
green validate
green design generate --name main --method bayesian-d-optimal --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42
green field build --design main --job-name main
green plan field --design main --job-name main
```

After user approval, run the command returned by `green plan field`, then import the results.

## Next Steps

Use `green status` to inspect phase and recommendations.

Inspect methodological defaults with `green defaults show`. For reproducible
flag sets, pass a nested YAML or JSON file globally:

```yaml
commands:
  design:
    generate:
      method: bayesian-d-optimal
      tasks_per_respondent: 12
      alternatives: 3
      versions: 1
      seed: 42
```

`green --config green.yaml design generate --name main --seed 43` uses the
file defaults and the explicit seed override.

Worked HTML tutorials for the additional methods live at
`docs/gabor-granger.html`, `docs/van-westendorp.html`, `docs/kano.html`, and
`docs/turf.html`.
