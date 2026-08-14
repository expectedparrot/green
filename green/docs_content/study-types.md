green currently implements `generic-conjoint` and a pooled-estimation MaxDiff vertical slice.

## Implemented Now

- `generic-conjoint`: categorical dimensions, categorical levels, deterministic full-factorial design artifact, generated fielding job.
- `maxdiff`: item lists, deterministic balanced item-set designs, native EDSL fielding packages, Results ingestion, pooled paired MNL utilities, and ranking reports.

## Specified For Later

- `brand-specific-conjoint`
- `brand-price-tradeoff`
- `gabor-granger`
- `van-westendorp`
- `kano`
- `turf`

Unsupported study-type-specific commands should fail with a structured validation error.

## Next Steps

Use `green init --type generic-conjoint` for CBC or `green init --type maxdiff` for best/worst scaling. MaxDiff HB and latent-class estimation are not yet implemented.
