green implements six end-to-end study types.

## Implemented Now

- `generic-conjoint`: categorical and continuous dimensions, Bayesian D-optimal or full-factorial designs, native EDSL fielding packages, and pooled/HB/latent-class analysis.
- `maxdiff`: item lists, deterministic balanced item-set designs, native EDSL fielding packages, Results ingestion, pooled paired MNL utilities, and ranking reports.
- `gabor-granger`: product and price ladders, yes/no purchase-intent fielding, demand and revenue curves.
- `van-westendorp`: four numerical price-meter questions, inversion diagnostics, and PMC/PME/OPP/IPP intersections.
- `kano`: an explicit product plus described features, paired functional/dysfunctional questions, Kano classification, and satisfaction coefficients.
- `turf`: explicitly labeled options in a recorded study context, binary item incidence, and exhaustive portfolio reach through a chosen maximum size.

## Specified For Later

- `brand-specific-conjoint`
- `brand-price-tradeoff`

Unsupported study-type-specific commands should fail with a structured validation error.

## Next Steps

Choose the study type with `green init --type …`, then run `green next` after every stage. All six types build native, inspectable EDSL packages before either model or Humanize fielding.
