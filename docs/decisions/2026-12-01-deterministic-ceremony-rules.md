# Deterministic ceremony rules, model for judgement only

- **Status:** accepted
- **Date:** 2026-12-01
- **Supersedes:** none
- **Superseded by:** none

## Context

The plan's Facilitator hypothesis is that a small model can meet protocol and consensus requirements.
Today the facilitator model does two different kinds of work.
Mechanical: the consensus check, off-sequence re-recording, re-vote intersection, residual variance, slice and split rules, and roster distinctness.
Judgement: reconciling refinement inputs, classifying rationale grounds as on or off the pointing basis, detecting anchoring events, and the scope-signal read.
The plan targets 98% correct consensus determination, which code delivers at 100%.
The facilitator is also the orchestrator, so "a local Facilitator" as the plan frames it means driving a multi-step tool-using session with a 4B to 8B model.

## Options considered

* A local model as the full orchestrator and facilitator.
* A frontier orchestrator with every facilitator step delegated to a local model.
* Mechanical rules in code, judgement tasks as discrete single-call model tasks.

## Decision

Mechanical ceremony rules become a tested library in agent-skills that the facilitator calls.
The Facilitator model in this POC is specialized and evaluated only on the judgement tasks, each as a single structured call.
A local model is not asked to orchestrate.

## Consequences

* "Correct consensus determination" leaves the model acceptance table and becomes a property-tested code requirement at 100%.
* Facilitator model metrics become per-task: reconciliation fidelity, basis classification accuracy, anchoring detection recall and precision.
* The rules library benefits the current frontier ceremony regardless of the POC outcome.
* The share of facilitator latency and tokens spent on judgement tasks must be measured in the baseline (story B-7); if it is small, the Facilitator half of the POC has little to save and that is a valid no-go.
