# Structured contracts for ceremony role outputs

- **Status:** accepted
- **Date:** 2026-12-01
- **Supersedes:** none
- **Superseded by:** none

## Context

The plan sets "structured output validity 100%" for both roles, but role outputs are free text under prose contracts.
Constrained decoding, trace collection and automatic scoring all need a schema.

## Options considered

* Parse the existing free text in the pipeline.
* Versioned JSON schemas in agent-skills for every role output, with tracker records rendered from them.

## Decision

agent-skills defines versioned JSON schemas for: refinement input, accept-round position, point vote (value, rationale, priced shared-unknown ledger), re-vote accepted set, and each facilitator judgement task.
Voters emit the schema; the existing Markdown records are rendered from it.
The schema version is recorded in every trace.

## Consequences

* Local models can be served with schema-constrained decoding, which makes validity a property of the serving path.
* Frontier seats change output format too, so the baseline is taken after this lands.
* The behavioural contracts in the plan (LMP-9, LMP-32) reduce to these schemas plus invariants.
