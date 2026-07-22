green v3 specifies several study types, but this implementation milestone focuses on `generic-conjoint`.

## Implemented Now

- `generic-conjoint`: categorical dimensions, categorical levels, deterministic full-factorial design artifact, generated fielding job.

## Specified For Later

- `brand-specific-conjoint`
- `brand-price-tradeoff`
- `maxdiff`
- `gabor-granger`
- `van-westendorp`
- `kano`
- `turf`

Unsupported study-type-specific commands should fail with a structured validation error.

## Next Steps

Use `green init --type generic-conjoint` for the current milestone.
