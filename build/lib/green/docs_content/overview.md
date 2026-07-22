green is a JSON-first CLI for conjoint analysis and related preference-measurement studies.

It stores durable project state in `.green/`, records mutations as hashed events, and generates inspectable fielding artifacts for agents to run explicitly.

## Scope

The first implementation milestone supports the generic choice-based conjoint workflow:

1. Initialize a project.
2. Add categorical dimensions and levels.
3. Validate the study definition.
4. Generate a deterministic design artifact.
5. Generate editable EDSL-oriented fielding files.
6. Create a fielding plan for the agent to run outside green.

## Agent Contract

All commands return JSON by default. Use `--human` only for display. On failure, parse `errors[0].hint` for the recovery action.

## Next Steps

Run `green agent-start`, then follow `next_steps`.
