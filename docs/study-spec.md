# Declarative study definitions

Use `green study example` for an editable example in `data.specification`.
Save the specification itself as YAML or JSON, then run:

```bash
green study validate study.yaml
green --project-dir study study import study.yaml --dry-run
green --project-dir study study import study.yaml
green --project-dir study next
```

Validation and dry-run create no project. Import requires a new destination,
validates the complete input first, and records one definition event with a
source hash after project initialization. Existing projects are never replaced.

```yaml
schema_version: '1.0'
study_type: generic-conjoint
description: Laptop subscription preferences
dimensions:
  - name: brand
    type: categorical
    levels: [A, B]
  - name: monthly_price
    type: continuous
    range: '10:50'
    role: price
    unit: USD
    grid_count: 3
option_none: true
agent_lists:
  panel:
    - id: r001
      persona: Target customer
      traits:
        segment: general
```

The supported `study_type` values and required inputs are:

| Type | Inputs |
| --- | --- |
| `generic-conjoint` | `dimensions`: named categorical levels or continuous ranges |
| `maxdiff` | `item_lists`: one mapping entry containing at least four items |
| `gabor-granger` | `product` and at least two `price_points` |
| `van-westendorp` | `product` |
| `kano` | `product` and `features` |
| `turf` | `item_lists`: one mapping entry containing at least two items |

A product has `name`, `description`, and optional currency `unit`. Features are
objects with `id`, `label`, and optional `description`. An item list can contain
string IDs or `{id: offline, label: Offline support}` objects. Agent lists map
panel names to lists of `{id, persona, traits}` objects.

Conjoint supports `interactions: [[brand, monthly_price]]`, constraints such as
`{dimension: monthly_price, monotone: decreasing}`, `reference_levels` mappings,
and `prohibitions` as a list of attribute/value mappings. Dimension objects
support labels, ordered categorical levels, candidate values, and grid counts.
The existing `utility` metadata is accepted; conjoint estimation currently
fits utilities at candidate levels and interpolates continuous effects.

Price roles must be explicit. Specification imports require a currency unit for
price. For incremental setup use `dimension add ... --role price --unit USD`,
or `dimension set-role NAME --role price --unit USD` before fitting. Model events
snapshot the definition, so later currency or role edits do not change old WTP.

Normalized choice-data JSON can include `assignments`, mapping respondent IDs
to lists of `[version, task_id]` pairs. This detects entirely missing respondents
and avoids requiring versions a respondent was never assigned. Native simulated
fielding records assignments from the generated panel. For human fielding or
legacy imports without assignments, quality checks require all design tasks
for each observed respondent and explicitly identify that assumption.

This definition file does not authorize external execution. Review generated
fielding artifacts and approve their matching plan before any paid run.
