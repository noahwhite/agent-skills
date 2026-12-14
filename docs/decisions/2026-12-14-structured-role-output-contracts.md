# Structured contracts for ceremony role outputs

- **Status:** accepted
- **Date:** 2026-12-14
- **Supersedes:** none
- **Superseded by:** none

## Context

Ceremony roles return free text under prose contracts.
Constrained decoding, trace collection and automatic scoring each need a schema, and validity of structured output cannot be required without one.

## Options considered

1. Parse the existing free text - changes no role output, and leaves validity dependent on a parser.
2. Versioned JSON schemas for every role output, with tracker records rendered from them - makes validity checkable, at the cost of changing every seat's output format.

## Decision

This repository defines versioned JSON schemas for the refinement input, the accept-round position, the point vote (value, rationale and priced shared-unknown ledger), the re-vote accepted set and each facilitator judgement task, which is option 2.
Voters emit the schema, the Markdown records are rendered from it, and the schema version is recorded in every trace.

## Consequences

- Positive: a local model can be served with schema-constrained decoding, which makes validity a property of the serving path.
- Negative: hosted seats change output format too, so a comparison baseline can only be taken after the schemas are in use.
- Follow-up: define the schemas and render the records from them.
