# Statistical methods and uncertainty

These commands work with human or synthetic response data. They do not execute
fielding jobs or incur model costs. Run `green next` after each study stage.

## Full hierarchical Bayes

```bash
green estimate hb --data observed --name hb_main --chains 4 --warmup 1000 --iterations 2000 --seed 42
green estimate diagnose hb_main
green next
```

`--iterations` is the number of retained draws **per chain**, after `--warmup`
discarded iterations. Defaults are four chains, 500 warmup iterations, and 1000
retained draws per chain. These are starting settings, not convergence guarantees.
At least two chains are required. `--dry-run` validates inputs without sampling.
There is no sampler-resume implementation: `--resume` is explicitly rejected.
`checkpoint.json` records run status, not resumable Markov-chain state.

Conjoint HB (`hb-mcmc`) uses a multinomial-logit likelihood. MaxDiff HB
(`maxdiff-hb-mcmc`) uses the joint best–worst likelihood:

`P(best=b, worst=w) = exp(u_b-u_w) / sum_{i != j} exp(u_i-u_j)`.

The population hierarchy, in p identifiable orthonormal contrast coordinates, is:

- `beta_r | mu, Sigma ~ Normal(mu, Sigma)`
- `Sigma ~ InverseWishart(p+2, I)`
- `mu | Sigma ~ Normal(0, Sigma / 0.1)`

Respondent utilities use elliptical slice updates. Population mean and covariance
use conjugate normal-inverse-Wishart Gibbs updates. The design contrast matrix's
row space removes unidentified offsets; exported attribute utilities are centered.
Population arrays remain in contrast coordinates, with the exported `basis`
mapping them to report coefficients. Priors are currently fixed and recorded in
diagnostics; they are not automatically calibrated to a particular market.
Interactions are represented in the estimable contrast space; decomposition of
redundant main/interaction terms uses the minimum-norm representation.

Diagnostics monitor the population mean, upper-triangle covariance, and every
respondent contrast. `converged` requires rank-normalized split/folded R-hat <= 1.01
and bulk and tail effective sample sizes >= 400. Insufficient draws or constant
chains do not pass. A completed computation is not necessarily a converged fit:
inspect `sampling_diagnostics` and `MCMC_NOT_CONVERGED` warnings. Increase warmup
and retained draws, and check design/data/prior sensitivity before relying on a
poorly mixed fit. These diagnostics are checks, not a proof of convergence.

The old fixed-shrinkage estimator remains available explicitly:

```bash
green estimate hb --data observed --name map_fast --method map
```

It reports `respondent-map` or `maxdiff-map`, no posterior draws, and no posterior
uncertainty. Existing `hb-map`/`maxdiff-hb-map` artifacts remain readable, but cannot
acquire posterior intervals without refitting. For MAP, iterations/seed are legacy
interface inputs, not MCMC controls. Monotonicity constraints remain **diagnostic
checks**, not hard restrictions on either estimator's posterior or MAP fit.

## Saved inference and intervals

HB saves joint chain × draw × respondent × term arrays in `inference.npz`, plus
population mean/covariance draws and the contrast basis. `inference.json` records
the schema, term ordering, respondent IDs, prior, and convergence status. NumPy
archives are read with pickle disabled. New model events bind coefficient and
inference files by hash; altered or missing files fail validation and consumption.
Draw storage is bounded by an in-memory safety budget; this is not an out-of-core
sampler for arbitrarily large panels.

Coefficient point estimates are posterior means. Aggregate coefficients describe
the **mean of fitted respondents**, not a newly drawn population. Their intervals
and importance intervals use joint posterior draws. Individual coefficient
intervals describe each respondent's posterior. These are 95% equal-tailed marginal
credible intervals, not simultaneous bands or population-sampling confidence
intervals. Reports retain uncertainty metadata and display available intervals.

For conjoint pooled MNL, optional respondent bootstrap inference is available:

```bash
green estimate mnl --data observed --name mnl_bootstrap --bootstrap 200 --seed 42
```

It resamples whole respondents with all their tasks, refits each replicate, and
saves joint coefficient draws for percentile confidence intervals. At least 20
replicates are required; 200 or more is recommended. Any failed replicate aborts
the interval calculation rather than silently dropping failures. Bootstrap is
currently unavailable for MaxDiff MNL, latent class, and MAP. Those paths do not
fabricate downstream uncertainty; use full HB for MaxDiff posterior inference.

## Heterogeneous market simulation

```bash
green market simulate hb_main --market competition --rule share
green market simulate hb_main --market competition --rule first-choice
green market simulate hb_main --market competition --rule rfc --draws 1000 --seed 42 --attribute-scale 1 --product-scale 0
```

Simulation uses respondent utilities when present, otherwise class utilities
weighted by class shares, otherwise aggregate utilities. Logit probabilities or
first-choice votes are calculated **within each unit before aggregation**.
First-choice ties split equally. None-option intercepts and continuous utility
interpolation apply to each respondent/class and each inference draw.

When inference draws exist, simulations evaluate each joint draw, then report
mean shares and 95% equal-tailed intervals. By default, up to 200 draws are selected
evenly across all chains; `--uncertainty-draws N` controls this budget, and zero
disables propagation. This is not an effective sample size. For bootstrap models,
the point share remains the original fit; bootstrap replicates determine intervals.
No inference artifact means no inferential interval. HB market intervals condition
on the fitted respondent panel; they exclude population sampling, real-market
calibration error, and RFC integration error. Shares describe preference, not
automatically observed market shares.

RFC adds shared attribute-level **normal** errors to utilities before first choice.
Products sharing a level share its error; continuous attributes interpolate level
errors. Separate product-level **Gumbel** errors are optional. Attribute and product
scales default to 1 and 0. Price dimensions marked `role=price` (and dimensions
literally named `price`) receive no shared attribute error. Mark nonstandard price
names explicitly. Interactions receive no separate attribute errors. The outside
option has no attribute error but can receive product error.

Identical products split votes without increasing their combined share when
product error is zero. Product error can reintroduce duplication effects. The
implementation is **Green's correlated-attribute RFC**, not a claim of numerical
equivalence with Sawtooth's defaults or calibration. The default seed is zero.

`--draws` controls integration draws per respondent/class, not posterior draws.
`draw_count` is an effective weighted/tie-split count, potentially fractional.
`monte_carlo_standard_error_at_point_estimate` estimates numerical integration
noise at fitted coefficients, **not** inferential uncertainty in the market share.
The old aggregate-logit `draw_probability` and ambiguous `standard_error` fields
have been removed. Sensitivity uses the requested rule, with reproducible common
random numbers; it no longer silently substitutes logit for RFC. Optimization
uses heterogeneous shares, and each candidate's simulation retains its intervals.
Candidate-specific intervals are not selection-adjusted guarantees for the winner.

## Willingness to pay

```bash
green report wtp hb_main --price-dimension price
green report save --name wtp_main --kind wtp --input hb_main
```

WTP propagation takes the ratio within each **joint** coefficient draw. It uses
the linear slope fitted through price-level utilities and the centered utility of
each categorical level. This is WTP relative to the attribute's centered utility,
not automatically WTP for a change between two specified levels, and not the
average of individual WTP ratios. If the price-slope interval reaches zero or its
draws are numerically singular, WTP intervals are withheld with a warning and the
probability of a negative price slope. Wrong-sign draws are not silently discarded.

## Validation and remaining limits

Tests cover analytic Gaussian slice-sampler recovery, chain diagnostic failures,
synthetic heterogeneity, joint best–worst sampling, reproducibility, none options,
respondent/class aggregation, RFC duplication behavior, bootstrap/WTP propagation,
and artifact round trips. They are not independent commercial parity certification
or a broad empirical coverage study. External human-data benchmarks, configurable
hierarchical priors/covariates, hard utility constraints, resumable chains, and
population-weighted/poststratified inference remain further work.

Method references:

- [Murray, Adams & MacKay: Elliptical slice sampling](https://homepages.inf.ed.ac.uk/imurray2/pub/10ess/)
- [Murphy: Conjugate Bayesian analysis of the Gaussian distribution](https://cbmm.mit.edu/sites/default/files/learning-hub/Murphy07_gaussian.pdf)
- [Vehtari et al.: Improved R-hat and ESS](https://arxiv.org/abs/1903.08008)
- [Sawtooth's description of simulation models](https://sawtoothsoftware.com/help/lighthouse-studio/manual/market-simulator-models.html)
