# Reports And Market Analysis

This guide covers report and market commands after a model has been estimated.

## Reports

Partworths:

```bash
green report partworths mnl_main
green report partworths mnl_main --attribute brand
```

Importance:

```bash
green report importance mnl_main
```

Willingness to pay:

```bash
green report wtp mnl_main                                   # all non-price dimensions
green report wtp mnl_main --price-dimension price --attribute brand
```

WTP requires a continuous price dimension with at least two estimated price levels and a negative price slope. Without `--attribute`, the report returns WTP for every categorical dimension in one call. A continuous dimension's `--price-dimension` is auto-detected when there is exactly one continuous dim, or when the name is `price`/`cost`.

Segments:

```bash
green report segments mnl_main --trait segment
green report segments mnl_main --trait segment --attribute brand
green report segments mnl_main --trait segment --method choice-counts
```

Segment reports use `agent_traits.parquet`, which is created during EDSL import when agent traits are present. The default method is `mnl`: per-segment MNL is re-fit on the segment's choice rows, so interactions and constraints carry through. Use `--method choice-counts` for a simpler attribute-marginals summary (faster but ignores interactions).

## Saving Reports

```bash
green report save --name importance_main --kind importance --input mnl_main
green report save --name brand_partworths --kind partworths --input mnl_main --attribute brand
green report save --name wtp_brand --kind wtp --input mnl_main --attribute brand
```

Saved report artifacts:

```text
.green/reports/<name>/report.md
.green/reports/<name>/data.json
.green/reports/<name>/meta.json
```

## Market Setup

```bash
green market create laptop_market
green market add-product laptop_market dell_16 brand=Dell ram=16GB price=1000
green market add-product laptop_market apple_32 brand=Apple ram=32GB price=1500
green market show laptop_market
```

Update and clone:

```bash
green market update-product laptop_market dell_16 price=1200
green market clone laptop_market laptop_market_alt
```

## Simulation Rules

Analytic share:

```bash
green market simulate mnl_main --market laptop_market --rule share
```

Deterministic first-choice:

```bash
green market simulate mnl_main --market laptop_market --rule first-choice
```

Randomized first choice:

```bash
green market simulate mnl_main --market laptop_market --rule rfc --draws 500 --seed 42
```

All simulation rules aggregate respondent-level predictions, or weighted class
predictions, when those coefficients are available. RFC adds correlated
attribute-level normal errors before first choice, with optional product-level
Gumbel errors (`--attribute-scale 1 --product-scale 0`). Price similarity correction
is disabled for marked price dimensions. Ties split equally.

`draw_count` can be fractional. `monte_carlo_standard_error_at_point_estimate`
measures integration noise, not inferential uncertainty. HB posterior draws and
optional MNL respondent-bootstrap draws propagate separately into share and WTP
intervals. Sensitivity honors RFC rather than substituting logit.

See `green docs show statistical-methods` for priors, convergence diagnostics,
interval meanings, artifact schemas, and compatibility changes.

## Sensitivity

Vary a numeric attribute:

```bash
green market sensitivity mnl_main \
  --market laptop_market \
  --vary dell_16.price \
  --range 1000:2000:250
```

Vary categorical values:

```bash
green market sensitivity mnl_main \
  --market laptop_market \
  --vary dell_16.brand \
  --values Dell,Apple,Lenovo
```

## Optimization

Maximize share:

```bash
green market optimize mnl_main \
  --market laptop_market \
  --product dell_16 \
  --maximize share \
  --attributes brand,ram,price \
  --top 5
```

Maximize revenue:

```bash
green market optimize mnl_main \
  --market laptop_market \
  --product dell_16 \
  --maximize revenue \
  --attributes brand,price \
  --top 5
```

Optimization uses grid search over dimension metadata. Categorical dimensions use levels. Continuous dimensions use candidate values or the generated grid from range and grid count.

## Continuous Interpolation

For simulations (share, first-choice, rfc), sensitivity sweeps, and optimization, `green` linearly interpolates continuous partworths between estimated grid points. Values below the lowest grid point clamp to the lowest partworth; values above the highest clamp to the highest.

This applies to both main effects (`price_per_unit: 1500` when the model was estimated at `{1000, 1250, 1500, 1750, 2000}`) and interactions whose continuous component is off-grid (e.g. `brand:price = "Dell|1500"` using the interaction partworths at 1250 and 1750). Interactions with more than one continuous component are not interpolated and return zero — use additional grid points or a different interaction choice in that case.

As a result you can sweep sensitivity over any numeric range with `--range A:B:step` without pinning to the estimation grid. Earlier releases silently zeroed off-grid continuous lookups, so the simulation did not reflect real price effects; this is fixed.
