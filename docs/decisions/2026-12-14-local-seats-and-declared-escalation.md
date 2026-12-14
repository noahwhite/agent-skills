# Seating local models and declared escalation

- **Status:** accepted
- **Date:** 2026-12-14
- **Supersedes:** none
- **Superseded by:** none

## Context

Seating local models needs a provider, a way to route work to it and a fallback to a hosted model.
The `command` runtime already launches any CLI with a prompt file and an output file.
The refinement skill forbids substituting a voter's model, and Anthropic models run only on the claude-code runtime.

## Options considered

1. A router endpoint that silently chooses a local or hosted model per request - simple for callers, and hides which model cast a vote.
2. A translation layer so that an agent runtime drives a local model as an agent - gives the model tools, at the cost of building and maintaining the layer.
3. Local seats through the `command` runtime against a local endpoint, with escalation as a recorded ceremony event - reuses the existing launch path, and needs a skill and schema change.

## Decision

A local voter or judgement seat is a `command` runtime entry that calls a local OpenAI-compatible endpoint, with escalation declared and recorded, which is option 3.
Its `family` is the base-model lineage, so two adapters on one base share a family.
A local seat may return an `ESCALATE` position with a reason, and the facilitator then launches that seat's configured fallback in a separate context and records the event.
The fallback keeps the three seats on distinct families, and no Anthropic model is reached through the local endpoint or any proxy.

## Consequences

- Positive: no translation layer is built, since no local model is driven as an agent, and the fallback rate can be measured from ceremony records.
- Negative: the rule against substituting a model gains one named exception.
- Follow-up: change the skill and the profile schema to support escalation, and validate the command seat under each orchestrator runtime.
