# Agent instructions for Green

Green is an agent-first CLI for conjoint and preference studies. Its bundled,
state-aware guide is the source of truth:

```bash
green guide
green next
```

Run `green next` after every completed stage and follow its returned action.
Every command emits exactly one versioned JSON envelope on stdout by default;
parse `data`, `artifacts`, `warnings`, `errors`, and `next_steps`. Use `--human`
only when rendering output for a person.

Green owns study definition, durable provenance, job construction, ingestion,
analysis, and reports. Generated fielding work is inspectable and must be
reviewed before external EDSL execution. Never run a fielding command that can
incur model cost until the user has reviewed and approved the plan. Never pass
`--force` without explicit user approval.
