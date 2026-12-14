# Deterministic ceremony rules, a model for judgement only

- **Status:** accepted
- **Date:** 2026-12-14
- **Supersedes:** none
- **Superseded by:** none

## Context

The refinement facilitator does two kinds of work.
Mechanical work: the consensus check, re-recording off-sequence values, the re-vote intersection, residual variance, the slice and split rules, and roster distinctness.
Judgement work: reconciling refinement inputs, classifying rationale grounds as on or off the pointing basis, detecting anchoring events, and reading the scope signal.
Code can determine consensus correctly every time, while a model can only approach that.
The facilitator is also the orchestrator, so a locally served facilitator would have to drive a multi-step session with tools.

## Options considered

1. A local model as the full orchestrator and facilitator - removes the hosted model from the seat, and asks a small model to drive a tool-using session.
2. A hosted orchestrator that delegates every facilitator step to a local model - keeps orchestration reliable, and leaves mechanical rules to a model that can get them wrong.
3. Mechanical rules in code, and judgement tasks as discrete single-call model tasks - makes the rules testable and narrows what a model must do, at the cost of building a rules library.

## Decision

Mechanical ceremony rules become a tested library in this repository that the facilitator calls, and a facilitator model is specialized and evaluated only on the judgement tasks, each as one structured call, which is option 3.
A local model is not asked to orchestrate.

## Consequences

- Positive: correct consensus determination becomes a property-tested code requirement, and the rules library helps the current ceremony whatever models fill its seats.
- Negative: facilitator model results are measured per task (reconciliation fidelity, basis classification accuracy, anchoring detection recall and precision) rather than as one figure.
- Follow-up: build the rules library, and measure the share of facilitator latency and tokens spent on judgement tasks; a small share is a valid reason not to specialize a facilitator model.
