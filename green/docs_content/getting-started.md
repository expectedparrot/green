Start a generic conjoint project with small, inspectable commands.

## Example

```bash
green init --type generic-conjoint
green dimension add brand --type categorical
green level add brand Dell HP Lenovo
green dimension add price --type categorical --ordered
green level add price 799 999 1199
green validate
green design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42
green field build --design main --job-name main
green plan field --design main --job-name main
```

After user approval, run the command returned by `green plan field`, then import the results.

## Next Steps

Use `green status` to inspect phase and recommendations.
