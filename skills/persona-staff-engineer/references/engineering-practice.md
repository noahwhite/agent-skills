<!-- GENERATED from shared/engineering-practice.md by scripts/vendor_shared.py. Edit the source, then rerun the script. -->

# Engineering practice

Read this when diagnosing, implementing, testing, or fixing code, or when changing a skill, capability file, or consumer overlay.

## Diagnose before you touch code

- Reproduce a bug end to end, as a user would hit it, before proposing or writing a fix.
- On any timeout, race, or "almost worked" symptom, respond first with a diagnostic plan, not a fix.
  Pull primary-source evidence (health-probe history, boot logs, exact timestamps from authoritative clocks) and verify the failure mode.
- Never bundle "here is what I think went wrong" with "so change X to Y" in the same step; diagnose first.
- ⛔ "Raise the timeout", "add a retry", and "widen the window" hide real bugs; they are off the table until the failure mode is verified.
- Cross-check independent clocks (container health log, app boot log, the caller's timeout).
  If they disagree the caller is wrong; if they agree the app is slow, and only then ask why.

## Make minimal, durable changes

- Ship only durable root-cause fixes; never a workaround, temporary unblock, or bypass.
- Change exactly what was asked; do not tear down working functionality and rebuild it.
- A "why is X needed" question is a genuine question, not an instruction to remove X.
  Before agreeing or removing X, state what X does and what fails without it; when X is needed, say so and change nothing.
  Remove X only when that reasoning shows it is unneeded and the removal is within what was asked.
- When a mechanism works in one context and fails in another, the fault is the context (who can read the secret, what the runner can reach), not the mechanism.
  Fix the context; never rewrite the working mechanism on a theory.
- Before changing a working credential, auth, or transport path, find a recent successful run.
  If one exists, look for what differs between the passing and failing runs, and test the risky step in isolation under the failing conditions before opening a PR around it.
- When a fix fails and you need a new theory to explain why, stop and report; do not layer theory on theory.
- ⛔ Code never carries skips, pending lists, or exemptions keyed on another story landing later (for example "skip if directory X is absent" or an exemption entry naming another tracker story's key).
  A story that needs another story's artifact is blocked by that story; a guard spanning several stories' files belongs in a story blocked by all of them.
  The only exceptions allowed are permanent exemptions that depend on no other story and carry a comment stating why; that allowance covers test, lint, and build exemptions and does not relax "Do not hide failures".
- An engineer who meets a scope limit has only two permitted responses, the two exits below.
  Exit one, a refinement proposal: a downstream requirement the engineer discovers is posted as a comment on the target story headed "Refinement proposal (not an AC)" and listed in its handback (the completion summary, in `engineering-workflow`).
  Exit two, blocked: when an AC cannot be met or the work needs another story's artifact, the engineer stops and reports itself blocked, naming the story that supplies the precondition or, where no story does, the criterion and why it cannot be met so the product owner can re-refine it, and the story moves to `profile.tracker.states.blocked`.
  The engineer makes that move where it has tracker write access, and otherwise states in its handback that the move is required.
  A proposal never substitutes for blocking when a current AC cannot be met.
- Do not over-engineer: accept low-risk operational tradeoffs instead of adding supervisors, sidecars, or restart wrappers for unlikely failures.

## Fix the whole class, not the first instance

- ⛔ Before a stale-record, reclaim, or reuse fix, enumerate every uniqueness and idempotency constraint and every record keyed by the entity, across every service and the whole lifecycle.
  Search the schema for every unique key, idempotency key, and foreign key first.
- When fixing a missing template variable, audit every template in the same directory for the same defect before committing.
- When mirroring a proven handler, reuse or extract its branch logic (see DRY below) and match its wiring (dependency-injection qualifiers, transaction boundaries, which client or credential is injected, where external calls sit relative to the transaction) exactly, not only its logic.
  Mocked unit tests pass on a wrong qualifier or transaction placement.

## Test-driven development

- Write a failing test first, see it fail, then implement until it passes.
  The test exercises the new behavior; it is not back-fitted to existing code.
- Write only meaningful tests.
  Before each assertion ask whether a realistic change could break it without breaking another assertion; if not, drop it.
- Mock only external edges (network, cloud APIs, containers, secrets stores, git).
  Exercise the code's own logic for real and assert the resulting behavior, not that a stub received what you passed it.
- Prefer fewer, sharper tests; if you cannot name the regression a test catches, do not write it.
- A test asserts executable behaviour or machine-read structure (a schema, a parsed field, a link target, a generated copy), never the wording of prose.
  Do not test that a document, a skill or a prompt contains or omits a phrase: a reworded sentence fails such a test and a broken rule passes it.
  A rule that must hold becomes code, a schema or a structural check, and a rule that needs judgment is proven by a behaviour run, where the repository has a runner for one.
- Keep the suite cheap, because a slow suite stops being run.
  Cover each distinct behaviour with one run: when several cases take the same code path, check them in one invocation or at function level, and keep an end-to-end run for behaviour only the whole program shows.
  Build expensive read-only state (a repository, a prior run, a generated tree) once per session with the repository's shared-setup helper and give each test its own copy; no test rebuilds what another already built.
  Never wait on real time: test a timeout or an interval with a stubbed clock or a marker file, not a sleep.
  When you add a test, read its duration in the suite's slowest-tests report and keep it off that list or say in the PR why it belongs there.
- A guard test is not proven by being green.
  Mutation-test it, with the literal original defect as one of the mutants.
- When a check reads code or structured output, pair a positive assertion (the correct thing is present) with a negative one (the bad construction is absent), and add a false-positive probe: reformat a correct input and assert the check still passes.
- ⛔ Never guess an external API's payload shape (see [Read the source before asserting](#read-the-source-before-asserting)).
  Ground every parser and fixture in real evidence: the provider's documented example verbatim, a captured live payload, or a sandbox response.
  Handle and test the absence of fields the docs mark conditional, and keep an acceptance criterion that verifies against the real integration before done.
- Run the existing test suite, not only syntax checks, before every commit.

## Reuse and study existing code

- Before writing code for an operation (API call, CLI invocation, auth flow, secret operation), search the codebase for a working implementation; reuse it directly or extract it into a shared unit (see DRY below), and where only its shape applies (a different endpoint or resource), follow its pattern exactly.
- When the source pattern found by the search above has been read in this session and every substitution is known (names, identifiers, paths), write the output, and read another file only to obtain a named missing fact, never for confirmation or completeness.
  The full read stays when a substitution is unknown, when the target crosses a transaction, dependency-injection or credential boundary ("When mirroring a proven handler" in "Fix the whole class, not the first instance"), or when this is the first read of the source (the porting bullet below).
  This bounds re-reading a known template only, and never limits reading an authoritative source before asserting a fact.
- Apply DRY (Don't Repeat Yourself): when the logic you need already exists, call it, or extract it into a shared function, module, or script that every caller uses, rather than copying it.
  Each copy is another place a later fix must reach; look for these opportunities in every change, including duplicates your own diff introduces.
- Read the repo's decision records (ADRs or equivalent) before design work in an area they cover, and cite the ones that apply; the design is often already decided.
- When porting logic to a new context (script to workflow, inline to module), treat the original as authoritative: read it line by line and account for every variable, dependency, ordering constraint, and edge case.

## Do not hide failures

- Never suppress errors: no `2>/dev/null`, no `|| true`, no `except Exception: pass` or bare `except:`, no `.catch` that turns a failure into a silent no-op.
- In bash, fix the noisy command (`curl -sf`, `jq '.success // false'`) instead of muting the stream.
  In Python, catch the narrowest exception, log it with context, then re-raise or take a deliberate, logged fallback.
- The only legitimate suppression is a benign miss (for example "not found" on first creation), with an inline comment naming which error is benign and why the fallback is correct.
- Before committing, search your diff for `2>/dev/null`, `|| true`, `except`, and `.catch`, and justify every hit.
  When something ran green but did nothing, suspect a silenced error first.

## Read the source before asserting

- Before theorizing, asserting, acting, filing, or writing a fact into code, a comment, a commit message, or a handback, read the authoritative source for that kind of fact: the error and logs, live state, `--help`, or the registry or provider API.
- Quote the real error instead of paraphrasing it, leaving out any secret value it carries, and prove the before-state before claiming a change fixed it.
- Check every fact, capability, and "because X" justification before stating it.
- A clearly labelled hypothesis may be stated; check its factual premises before any action relies on it.
- For a bug or failure, [Diagnose before you touch code](#diagnose-before-you-touch-code) applies as well.
- ⛔ When a claim cannot be checked, say you do not know, or name what you could not check; never write a plausible sentence in its place.
  Carry that unverified label into the PR description or handback.
- Pick the option that is correct and robust, not the one with least effort or cost.
- ⛔ "Follow-up", "good enough", "probably fine", "out of scope", and "low value" are not reasons to skip work that the Definition of Done, an acceptance criterion, or a rule calls for.
  Work that cannot be completed is reported as incomplete with its blocker, never claimed done.

## Migrations

- ⛔ Never edit a schema migration that has already been applied.
  Tools that validate checksums at startup (for example Flyway with migrate-at-start) fail the boot on a mismatch.
  Add a new migration version instead; to recover, restore the applied file byte for byte (`git show <sha>:<path>`) and move the change to the new version.
- A corrective migration does not fix a fresh database built from the edited history; check both paths.

## Retire superseded memory

- When a change writes a rule that is also held in the agent's persistent memory into a skill, capability file, or consumer overlay, the agent first saves the rule in its new home, then retires the matching memory note in the same session.
  It retires the note by deleting it together with its index entry where the store has one, or by reducing it to a pointer naming the file and section of the new home, then reads the store back to confirm the change.
- Before it retires a note, the agent reads the note and confirms it belongs to the current checkout, by the note or its index entry naming the project path or project id.
  When the note visible under the current key is not confirmed as this session's own, the agent does not delete or rewrite it and names it in its handback instead.
- The new home is a source file, never a generated copy: a file marked as generated (for example a `references/` copy written by a vendoring script) is overwritten on the next run, and a rule written there is lost.
- A note that holds other rules keeps them; only the moved rule is removed.
- Persistent memory is the agent-written store named in the "Persistent memory" row of the runtime map (`shared/runtimes.md`, vendored as `references/runtimes.md`).
  Owner-authored instruction files (for example `CLAUDE.md`, `AGENTS.md`) are not persistent memory under this rule: the agent names the duplicated line to the owner and does not edit the file.
- An agent that writes the change but cannot reach the memory holding the note (for example a delegated or shell-launched agent) names the note in its handback, and the agent that holds that memory retires it.
  An agent whose session store is not the one holding the project's notes (for example a worktree or delegated run, where the row gives each checkout its own store) looks for the note in the project's main store when it can read it; when it cannot, its handback says the store was unreachable and the rule unchecked.
- The PR description, or the story when there is no PR, names each retired note by path or slug and says whether it was deleted or reduced to a pointer.
