# Readiness grounding

These hand-written rules govern the tracker blocker stop, the facilitator-written implementation-facts section carried in every voter brief, and the accept-round list of unmet Definition of Ready conditions in [SKILL.md](../SKILL.md).

## Blocker stop

- Runs in Step 1 item 1, immediately after reading the story and `linear issue relation list <ID>` and evaluating the Short path, and before Step 1 item 2 (roster check), the type check, the exemplar and anchor lookups, the tracker-write preflight, the repository guard check, and any voter launch.
- A blocker is a formal blocking relation in the tracker, read in both directions with `linear issue relation list <ID>` (or the Linear MCP `get_issue` / GraphQL `relations` and `inverseRelations` fallback in Triage and Definition of Ready in [linear.md](linear.md)): an incoming `blocks` relation or an outgoing `blocked by` relation.
- A blocking story is unfinished whenever its state is not `profile.tracker.states.done`; a canceled or duplicate blocking story is not done and counts as unfinished.
- A failed relation read never counts as unblocked: if the blocking relations cannot be read through the CLI or its GraphQL/MCP fallback, stop before any tracker write or voter launch and report the read failure.
- When the story has any unfinished blocking story in the tracker, refinement stops immediately before any tracker write (no tracker-write preflight comment, no refinement comment, no Triage record, no priority or estimate write, and no metrics comment) and before any voter launch.
- This stop applies to every issue type: User Story, Bug, Investigation, and Spike.
- The closing message names the unfinished-blocker stop reason and every unfinished blocking story's key and state, and writes `not looked up` on both `exemplars:` and `anchors:`.
- Unknowns or external dependencies outside the tracker's blocking relations are not tracker blockers under this stop; they fall under the Definition of Ready check in [Unmet Definition of Ready conditions](#unmet-definition-of-ready-conditions).
- Because an unfinished blocking story stops refinement here, no unfinished tracker blocker reaches or passes the accept round, consistent with the codebook rule in Triage and Definition of Ready in [linear.md](linear.md).

## Implementation facts

- Every voter brief in the ceremony carries a facilitator-written **Implementation facts** section naming every repository file the facilitator read.
- This covers every voter launch across both stages: Step 1 independent refinement briefs, Step 2 accept-round briefs (round 1 and any round 2), Step 3 secret pointing prompts, Step 4 discussion, basis-challenge and re-vote prompts, anchoring-recovery re-launch prompts, and slice-estimate prompts under the Split rule of [SKILL.md](../SKILL.md) (where it sits outside the verbatim `Slice brief` block so the recorded `Slice brief` template stays unchanged).
- For a Bug, an Investigation or a Spike, which skips Stage 2, every Stage 1 voter brief carries it.
- Before launching the Step 1 voters, the facilitator reads the existing implementation files the story modifies (reading files only, never running or triggering any test, smoke checks included) and writes the section so tool-free voters can judge the story against the implementation.
- The section names every file read by repository path (and revision when read from git) and states the relevant factual state of the implementation, including any acceptance criterion the code cannot support as written.
- Where a story modifies no existing implementation, the section explicitly says so (stating that the story modifies no existing implementation, and naming any files read to confirm that, or stating that no existing implementation files apply).
- When reconciliation in Step 2 item 1, blocking amendments in Step 2 item 6, or a split under the Split rule change the files or relevant implementation assumptions of a story or slice, the facilitator refreshes the implementation-facts section from those files before the next voter launch.
- The facilitator supplies the current implementation-facts section (repository files read and any AC the code cannot support, or the explicit statement that the story modifies no existing implementation) to the product owner so the PO-authored refinement comment in Step 2 item 2 (and any amended refinement comment in Step 2 item 6) records it on the story via the `Implementation facts (files read and unsupported ACs):` line of [refinement-record.md](refinement-record.md).
- The section is byte-identical across the three voters in each round and is strictly factual: it carries no point value, no target estimate, no preferred vote, no voter attribution or authorship (no voter name, family, model, input file, per-voter verdict, or refinement comment id), no local or scratch path, and no secrets.

## Unmet Definition of Ready conditions

- Before each accept round (round 1 and any round 2 after blocking amendments), the facilitator checks the draft against every condition of the issue's current filing template's Definition of Ready, except estimation.
- The facilitator reads the Definition of Ready boxes directly from the issue's current filing template (for a User Story, the `linear-user-story` template), never relying on stale boxes copied from an earlier issue description.
- Each accept-round brief carries a facilitator-written **Unmet Definition of Ready conditions** section naming every condition of the current filing template's Definition of Ready, except estimation, that the draft does not yet meet, together with the concrete gap (for example, an unresolved external dependency or open external unknown outside the tracker, an unperformed or unrecorded backlog search, an unrecorded owning or overlapping story, or an unchecked implementation or repository-guard condition required for the implementation-check box).
- Estimation ("Story is estimated") is excluded from this list because pointing follows acceptance and the codebook judges it as Estimable.
- When the current filing template has Definition of Ready conditions and the draft already meets every condition except estimation, the section states `none`.
- When the issue's current filing template has no Definition of Ready (a Bug, an Investigation, or a Spike), the section states `template has no Definition of Ready`.
- The section follows the anonymisation rule in Codebook judgement in [deliberation.md](deliberation.md): it carries no authorship, no voter attribution, no voter verdict, no family or model name, no refinement comment id, no local or scratch path, and no secrets.
