# Seating local models and declared escalation

- **Status:** accepted
- **Date:** 2026-12-01
- **Supersedes:** none
- **Superseded by:** none

## Context

The plan calls for a local provider, routing, frontier fallback and a possible translation layer for Claude Code.
`runtime: command` already launches any CLI with a prompt file and an output file.
The skill forbids substituting a voter's model, and Anthropic models run only on the claude-code runtime.

## Options considered

* A router endpoint that silently chooses local or frontier per request.
* A translation layer so Claude Code or OpenCode drives a local model as an agent.
* Seat local models through `runtime: command` against the local endpoint, with escalation as a recorded ceremony event.

## Decision

A local voter or judgement seat is a `runtime: command` entry that calls the local OpenAI-compatible endpoint.
Its `family` is the base-model lineage, so two adapters on one base share a family.
Escalation is declared, not silent: a local seat may return an `ESCALATE` position with a reason, and the facilitator then launches that seat's configured fallback in a separate context and records the event.
The fallback must keep the three seats on distinct families.
No Anthropic model is reached through the local endpoint or any proxy.

## Consequences

* No translation layer is built; under ADR-02 no local model is driven as an agent, so the plan's Claude Code integration work reduces to validating the command seat under each orchestrator runtime.
* The "never substitute" rule gains one named exception, which is an agent-skills skill and schema change.
* Fallback rate is measurable from ceremony records.
