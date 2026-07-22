---
name: green
description: >
  Run a conjoint or preference-measurement study end-to-end. Define
  attributes and levels, generate choice tasks, fit utility models (MNL,
  hierarchical Bayes, latent-class), and run market-share or pricing
  simulations. Use to measure how people trade off product attributes when
  choosing among alternatives.
tags:
  - conjoint
  - preference-measurement
  - market-research
  - survey-design
  - estimation
  - market-simulation
invoke: green
examples:
  - Build and field a generic conjoint study from local project state.
  - Generate inspectable EDSL survey code and import results back into the study.
  - Estimate MNL, HB, or latent-class models from conjoint response data.
  - Run market share, sensitivity, and product optimization analyses from fitted models.
---

# green — is this the right method?

This file is a **fit check for the calling agent**. Read it to decide
whether **conjoint analysis** is the right method for the user's task.
Implementation details (commands, file layouts, CLI shape) are out of
scope here — those are in the README.

## What the method does

Conjoint analysis (Paul Green's method) measures preference by watching
people **choose** rather than asking them to **rate**. The study:

- Decomposes a product (or service, policy, job offer) into
  **attributes** and **levels** — e.g., brand ∈ {Dell, Apple, Lenovo},
  price ∈ [$1000, $2000], screen size, RAM.
- Constructs **choice tasks**: each task shows 2–5 alternatives that
  vary across attributes, and the respondent picks one (or "none").
- Fits a **utility model** to the choices, recovering **part-worth
  utilities** for every level of every attribute.
- Translates utilities into useful quantities: **willingness-to-pay**
  per attribute (in dollars when price is a continuous dimension),
  **attribute importance**, and predicted **market shares** under
  arbitrary product configurations.

The key contrast is with **rating scales** ("how important is price on
a 1–7 scale?"). Ratings suffer from social-desirability bias, scale
anchoring, and the well-documented gap between stated and revealed
preference. Choice data forces real tradeoffs, so the recovered
utilities reflect what people actually do, not what they say they
value.

## Use this when

- The user wants to measure **how customers trade off** multiple
  product attributes (brand vs. price vs. features vs. delivery time).
- A **pricing study** needs to recover demand curves or willingness-to-pay
  per attribute, not just one absolute price.
- A **new-product simulation** is needed: given a proposed
  configuration and a competitive set, what share will it capture?
- The deliverable is a **market-share prediction** for several
  candidate concepts, possibly under price changes.
- The user explicitly wants to **avoid the noise of direct preference
  ratings** and is willing to invest in a panel that can answer 8–15
  choice tasks.
- The user wants to **segment respondents** by preference structure
  (latent classes) or recover individual-level utilities for
  fine-grained simulation.

## Do not use when

- The decision is **single-attribute pricing** with no real tradeoffs
  to measure — use `recipe:conduct-price-tiering` or a Van Westendorp
  / Gabor-Granger study instead.
- The user wants to compare **3–6 named whole concepts** (full ad
  creatives, full positioning statements, full product mockups) rather
  than attribute combinations — use `recipe:conduct-concept-testing`.
- The data is **open-ended responses** and the goal is to extract
  themes, not part-worths — use `recipe:bewley`.
- The decision is **internal/strategic** and does not need a customer
  panel at all (vendor selection, location choice, project triage) —
  use `recipe:mcda`.
- The product space cannot be **decomposed cleanly into attributes**.
  If brand is the entire story and "Apple" carries meaning that "Dell
  with the same specs" cannot, conjoint will under-estimate brand and
  mis-state tradeoffs. A whole-concept test fits better.

## Choosing the model family

Conjoint supports three estimators. Pick by what the deliverable
requires.

| Question | Pick |
|---|---|
| Quick pooled baseline; small sample; one population? | **MNL** |
| Need individual-level utilities for richer simulation or screening? | **hierarchical Bayes** |
| Believe respondents fall into a few preference *segments*? | **latent-class MNL** |
| Want WTP and importance with minimum overhead? | **MNL** |
| Reporting will lean on share-of-preference under many what-ifs? | **HB** |
| Marketing strategy hinges on naming and sizing segments? | **latent-class** |

Rules of thumb:

- **MNL** is the right starting point. It's cheap, transparent, and
  produces interpretable part-worths and WTP in one shot. Run it
  first even when you plan to upgrade.
- **Hierarchical Bayes (HB)** earns its cost when you need
  respondent-level utilities — for randomized first-choice market
  simulation, for screening high-value respondents, or when the panel
  is heterogeneous and pooled MNL feels lossy. Requires more tasks
  per respondent and more compute.
- **Latent-class MNL** fits when the strategic question is "what
  *kinds* of customers are there, and what does each kind want?"
  Class membership can be modeled with covariates (segment, region,
  prior usage) so the segments are interpretable, not just labeled by
  number.

If unsure, start with MNL, then upgrade to HB if simulation accuracy
matters or to latent-class if segmentation is the headline finding.

## Decision rule for the calling agent

Before dispatching to `green`, the calling agent should be able to
state:

1. The **attributes** (typically 3–7) and their **levels**.
2. Whether **price** (or another continuous numeric attribute) is in
   scope, and at what range.
3. The **respondent population** and how it will be reached (EDSL
   agents, Coop humanize, imported data).
4. The **deliverable**: WTP, importance ranking, market shares,
   sensitivity curves, segment profiles, or a configurator.

If the answer to **"are there 3+ attributes, real tradeoffs among
levels, and a need to predict choice (not rate preference)?"** is yes,
conjoint is the right method. Otherwise pick a different recipe and
explain why.
