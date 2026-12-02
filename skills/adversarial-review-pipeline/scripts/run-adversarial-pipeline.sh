#!/usr/bin/env bash
# Pre-PR adversarial gate helper: the deterministic preflight plus a generic launcher for the
# model phases (sweep, hunt, arbitrate). It never edits the working tree.
#
# Run it by its installed path with the current directory inside the repository under review:
#   cd <consumer repo> && <skill dir>/scripts/run-adversarial-pipeline.sh <command> ...
# The target repository is the current directory's, or --repo DIR. It is never the script's own
# location, and the skills repository itself is refused unless --repo names it explicitly.
#
# Usage:
#   run-adversarial-pipeline.sh preflight --base REF [--full-suite on|off] [--test-cmd CMD] [--test-dir DIR] [--scratch DIR]
#                               # --full-suite off: no suite run, 'full-suite: off' logged in its place;
#                               # omitted: resolve-full-suite.py resolves it from the profile (off when none)
#   run-adversarial-pipeline.sh run <sweep|hunt|arbitrate> --base REF --agent-cmd TEMPLATE
#                               [--model ID] [--agent NAME] [--probe-cmd TEMPLATE] [--probe-timeout SECONDS]
#                               [--spec FILE] [--no-sweep] [--scratch DIR] [--timeout SECONDS]
#                               [--shard K/N]   (hunt only)
#   run-adversarial-pipeline.sh dossier <sweep|hunt|arbitrate> --base REF [--spec FILE] [--no-sweep] [--scratch DIR]
#                               [--shard K/N]   (hunt only)
#                               # also creates the phase's checkout and prints 'CHECKOUT: <path>' on stderr
#   run-adversarial-pipeline.sh record <sweep|hunt|arbitrate> --base REF [--model ID] [--agent NAME] [--spec FILE] [--no-sweep]
#                               [--shard K/N]   (hunt only; pass the same value as `dossier hunt`)
#                               # accept a subagent's report
#   run-adversarial-pipeline.sh checkout --base REF [--scratch DIR]   # an extra throwaway detached worktree at HEAD
#   run-adversarial-pipeline.sh cleanup <checkout-path>               # removes a checkout this script made
#   run-adversarial-pipeline.sh paths --base REF                      # prints this run's artifact paths,
#                               # then 'reuse_hits <n>' and 'reuse_misses <n>', one
#                               # 'reused <phase> <identity> <producing run>' line per reused phase,
#                               # and a final 'dossier_sizes <path>' line naming the size log
#   run-adversarial-pipeline.sh checklist --base REF                  # prints the review checklist items
#                               # for the paths changed in REF...HEAD (see "Review checklist")
# Every command also takes --repo DIR. Every command except cleanup takes its run's base as
# --base REF or, for a re-gate, --delta (which resolves the base from the run store; see
# "Delta base and reuse"). --story-base REF names the story's own base when --base or --delta
# names only the delta; omitted, it is inherited from the accepted run the base came from, and
# otherwise equals the run's base.
#
# Runs: artifacts live in a run directory keyed by the base and head commit SHAs, under
# `git rev-parse --git-path adversarial-pipeline`. A phase is accepted only when its artifact is
# non-empty, not older than that phase's launch, starts with the line `REVIEW-RAN: yes`, and is
# stamped by this script for the same run. The stamp binds the artifact's sha256, the spec's sha256
# and the sha256 of every predecessor artifact it was built from; changing any of them un-accepts it.
# Each phase refuses to start unless its predecessors are accepted for the same run (exit 13):
# sweep needs a PASS preflight; hunt needs the sweep; arbitrate needs the sweep and the hunt.
# --no-sweep (no sweeper configured) drops the sweep from both requirements; pass it consistently.
# The inputs (spec, --no-sweep, predecessor artifacts, and for the hunt the identity of the emitted
# prompt) are bound when the dossier is written; `record`
# and `run` refuse a report whose inputs changed since then (exit 13), so pass `record` the same
# --spec and --no-sweep as `dossier`.
# Re-running a phase (or the preflight) discards every later phase: its acceptance, its launch and
# binding, and any report in flight (a later `record` then exits 15).
#
# Sharded hunt: `run hunt`, `dossier hunt` and `record hunt` accept `--shard K/N`. K and N are
# decimal integers with 1 <= K <= N and no leading zero; N = 1 is accepted only as `--shard 1/1`.
# Every other value is a usage error (exit 2) with one stderr line naming it, and so is `--shard`
# given more than once. `--shard` on sweep or arbitrate, or on any command other than run, dossier
# or record, is a usage error (exit 2) naming the command and the flag; the ADVERSARIAL_SHARD
# default applies only to those hunt commands, so a leftover value never refuses another command.
# `record hunt` must be passed the same `--shard` as `dossier hunt`, exactly as for `--spec` and
# `--no-sweep`. The launch file records that exact selection (`shard=<k>/<n>`, or `shard=none` when
# the flag was omitted), because `--shard 1/1` and an omitted flag share a byte-identical binding;
# a missing, empty, unreadable or malformed launch is a state error (exit 15), `record` refuses a
# launch whose selection differs (exit 13), and a record for another shard index finds no launch of
# its own and exits 15.
# With N >= 2 the invocation writes <run dir>/phase2-hunt.<k>.md and never writes or accepts
# phase2-hunt.md for that run; its stamp and its binding carry the line shard=<k>/<n>. Each shard
# owns its run-state files beside its artifact, suffixed with the shard index - hunt.<k>.launch,
# hunt.<k>.binding, hunt.<k>.primary, hunt.<k>.dossier (size sidecar), hunt.<k>-agent.err and
# hunt.<k>-agent.log - and each is created, replaced and discarded only for its own shard. The
# unsharded names stay exactly today's. A later shard's re-run leaves every other shard's
# acceptance standing; a failed shard leaves no stamp and no accepted artifact for itself and is
# diagnosed with its shard=<k>/<n> on the progress, completion and diagnosis stderr lines.
# The first sharded hunt invocation of a run records the run's hunt plan in <run dir>/hunt.shards:
# a first line `n=<n>` followed by each shard's artifact path, one per line in shard order. It is
# written only when the invocation is sharded, so an unsharded plan is the file's absence. An
# omitted `--shard` and `--shard 1/1` both select the unsharded plan. A run whose hunt already ran
# unsharded rejects a later `--shard K/N` with N >= 2; a run whose plan is sharded requires an
# explicit `--shard K/N` carrying that recorded N. Any conflict is a usage error (exit 2) that
# changes neither the plan nor any acceptance. Re-running the preflight, or the sweep when the run
# uses one, removes the plan and every shard artifact and state file exactly as it discards an
# unsharded hunt today. When the plan is sharded, `paths` prints one `hunt.<k> <path>` line per
# recorded shard in shard order in place of the single `hunt` line, `dossier hunt`'s save-path
# line names the shard's artifact, and `dossier-sizes.md` lists one `hunt.<k>: <bytes> bytes` line
# per shard in shard order in place of the single `hunt` line. A plan that exists is the run's
# authority: a first line that is not n=<count> of at least two, or a path line that is not that
# shard's phase2-hunt.<k>.md, is refused with exit 13 naming the plan, never read as an absent plan.
# With no `--shard`, or with
# `--shard 1/1`, the artifact path, the stamp, the binding, the phase's file set and the `paths`
# output are exactly today's, and the dossier is identical to today's once each occurrence of its
# own checkout path is normalised. The launch is the phase's one run-state file whose content
# differs from today's: it records the hunt's selection (`shard=<k>/<n>`, or `shard=none` when the
# flag was omitted), and that recorded selection is what `record` enforces. A later
# `run arbitrate` requires every recorded hunt shard to
# be accepted and exits 13 naming the first unaccepted one. Chain mode's `--phases hunt,arbitrate`
# does not carry `--shard`; one shard is one invocation.
#
# Delta base and reuse: a re-gate may pass the head of the last accepted run as --base, or pass
# --delta and let the script resolve that head from the run store. When HEAD itself already has an
# accepted run for this spec, --delta resolves to that run's own base, so evidence retrieval and a
# forced re-gate name the existing run instead of an empty successor. Otherwise `--delta` takes the
# accepted run whose head is a proper ancestor of HEAD, whose arbitrate stamp records this
# invocation's spec= value, and whose head is a descendant of every other such candidate's head;
# equally maximal (divergent) candidates break on the latest head committer date, then on the run
# directory name in LC_ALL=C order (the greatest of each). An accepted run is one whose arbitrate
# phase satisfies the existing rule (a non-empty report, not older than its launch, a stamp equal to
# the recomputed stamp, the first line 'REVIEW-RAN: yes', and every predecessor accepted, including
# the producing run of a reused phase). With no candidate, --delta exits 12 and changes no run
# state; it never falls back to the story base. The first gate of a story passes the story base with
# --base. The run and its acceptance are keyed on (base, HEAD, spec), so a delta run has its own run
# directory and its own stamps. The story base is provenance, not a diff range: it is recorded once
# per spec in the run directory at a gate start and never rewritten, an explicit story base need not
# be an ancestor of HEAD, and a conflicting explicit value is refused (exit 12). An inspection
# command only reads it. An inherited ADVERSARIAL_BASE is overridden by an explicit --delta; an
# explicit --base together with --delta is a usage error.
#
# The arbitrate dossier names both the story base and the run's base (the delta base) and states
# the reviewed commit range whenever the two differ. A non-delta run emits no such lines, so its
# dossier bytes are unchanged.
#
# Reuse of an identical tree: a run's reuse identity is the tree OID of the merge base of
# (base, HEAD), the tree OID of HEAD, and the sha256 of the spec, written
# <mergeBaseTree>-<headTree>-<specSha> (specSha is `none` when no spec is supplied). Tree OIDs are
# content-addressed, so no diff option, diff algorithm, indent heuristic, path prefix, quote-path
# setting, core.autocrlf setting or submodule setting changes the identity. When an accepted run
# for the same spec has the same identity, `run sweep` and `run hunt` accept that run's artifact
# for the new head without launching a model: the artifact is copied, the phase's stamp gains
# `reused=<identity>` and `reused_run=<producing run dir>`, and no launch marker is written. Only
# those two model phases are reusable; the preflight always runs fresh (its acceptance is bound to
# the head tree), and arbitrate is never reused. A sharded hunt invocation is never reused either:
# its artifacts are a shard set, so it launches fresh and prints its one `reuse:` line as a miss. A
# hunt is reused only from a producing
# run with the same --no-sweep mode and, when the sweep is enabled, the same accepted sweep
# artifact, because a hunt verifies the sweep report it actually read. Reuse never marks a phase
# accepted that was not accepted before: a run that completed arbitration appends to a durable
# per-run acceptance log (`arbitrate.accepted.log`), candidacy is the recomputed acceptance, and the
# log separates a producer that lapsed after acceptance (exit 13) from an attempt that was never
# accepted (ignored). A producing run whose acceptance no longer holds - including one that lapses
# after the reuse - refuses at exit 13 naming the phase and that run. Each phase prints exactly one
# 'reuse:' line on stderr -
#   reuse: hit <identity> from run <producing run dir>
# or
#   reuse: miss reason=<no accepted run|spec mismatch|identity mismatch|acceptance lapsed>
# and the preflight and arbitrate phases print their miss line too (they are never reused, so their
# reason is 'no accepted run'), so a reuse that does not fire is visible; a fresh run therefore
# reports four misses. A hit blocked by this run's own missing predecessor prints a miss and then
# refuses at exit 13 without counting a hit. The `paths` output carries the hit and miss counts and
# one `reused <phase> <identity> <producing run dir>` line per reused phase.
#
# Isolation: every model phase runs in its own throwaway detached worktree at HEAD ({checkout},
# also the command's working directory), never in the primary checkout. The checkout exists before
# the phase's dossier is written, and every dossier names it on a 'CHECKOUT: <path>' line beside
# 'BASE: <ref> <base SHA>' and 'HEAD: <sha>', so what a dossier does not embed is readable there:
# the sweep and hunt dossiers embed the diff, the arbitrate dossier only its diffstat. A dossier
# that cannot be written removes its checkout: `run` through its exit teardown, `dossier` itself
# before it exits; after a successful `dossier`, `cleanup` removes it. A tripwire, not a boundary,
# compares the primary checkout before and after the agent and the availability probe: HEAD and the
# branch it names, tracked and untracked status, the diff, the git config keys and values (the
# shared config and the primary checkout's own config.worktree, read by git's parser without
# include expansion) and the hooks directory. Any change fails the phase (exit 18), and a config
# change is reported by key name only, never by value (a subsection that could carry a credential
# is shown as a hash). Any part git cannot read (a config it cannot parse, an unreadable index)
# fails the phase too, before the agent when it is so at launch. Excluded set, in the shared config
# only: `branch.<name>.*` keys for every branch other than the one checked out in the primary
# checkout when the phase starts (nothing on a detached HEAD), because every worktree shares one
# config and a sibling session's `git push -u`, `git checkout -b x origin/x`, `gh pr
# checkout` and branch cleanup write those keys (SKL-147). Residual risks: a change to another
# branch's upstream or push remote is not detected, include.path target files are not fingerprinted
# by content, and a sibling session's write to any other key during a phase still fails it. It does
# not see ignored files or edits to files that were already untracked; the agent's sandbox is the
# real boundary (see references/runtimes.md).
#
# Exclusion: the sweep and hunt dossiers leave generated, vendored and fixture files out of the
# embedded diff; they stay in the diffstat and in the checkout, and an 'EXCLUDED' section lists each
# one as '"<path>" | <reason>', the full repo-relative path always double-quoted and escaped exactly as the
# truncation marker and the size sidecar escape a quoted path (one shared escape: a quote or a backslash
# backslash-escaped, a control byte as its named escape or a three-digit octal escape, a byte of 127 or more as
# a three-digit octal escape). A changed path (repo-relative, without 'a/' or
# 'b/') is excluded when either arm holds, both read from the head under review, never the working
# tree:
#   (a) `git check-attr --source=<head SHA>` reports linguist-generated or linguist-vendored as
#       `set` or `true` (reason `linguist-generated` or `linguist-vendored`); `unset`, `unspecified`
#       and `false` never exclude. Only the head's .gitattributes files count: info/attributes,
#       core.attributesFile, init templates and the system attributes file are not read.
#   (b) the path matches a line of the exclusion list `.adversarial-exclude` at the root of the
#       repository under review, read from the head (reason `glob:<pattern>`). One glob per line,
#       surrounding whitespace stripped, a line whose first non-space character is '#' is a comment,
#       and a leading './' is stripped; each glob matches the whole path with bash
#       `[[ "$path" == <pattern> ]]` semantics, so '*' and '?' match '/' and '*.json' matches
#       'a/b.json'. Inline comments and '!' negation are unsupported. A missing or empty list
#       excludes nothing.
# An attribute reason wins over a matching glob. Changes are matched with rename detection on, and
# when either side of a rename is excluded both sides are, the other side listed with the excluded
# side's reason. Test modules get no automatic exclusion. The kept diff takes the same pinned options
# and per-file cap as the embedded diff below. The arbitrate dossier embeds no diff, so it lists no
# exclusions.
#
# Review checklist: `.agent-skills/review-checklist.txt` in the repository under review, read from the
# base commit (so a change cannot rewrite the checklist its own review uses), holds one
# `<bash glob> | <review item>` per line; blank lines and lines whose first non-space character is
# '#' are ignored, and any other line without ' | ', or holding a NUL or \001 byte, is skipped
# with a warning on stderr. The glob is the text before the first ' | ' and is matched unquoted with bash
# `[[ path == glob ]]` against each changed path as git prints it (repo-relative, no leading './',
# rename detection off, so both sides of a rename count): '*' crosses '/', and '**/x' does not match
# a top-level 'x'. `checklist` prints each matching item once (keyed on its text), in file order; a
# file absent at the base or no match prints nothing and exits 0, and a git failure exits 22. The
# sweep dossier ends with the same items, each prefixed '- ', under a '===== Review checklist'
# heading: every whole item that fits in CHECKLIST_CAP_CHARS, in order, then a truncation notice if
# any was left out. It has no such heading when none matches. With the sweep skipped (--no-sweep),
# no phase shows them.
#
# Acceptance-rule probes (AC9): the sweep and hunt dossiers carry an '===== ACCEPTANCE RULES ARE
# BEHAVIOURAL PROBES' block, placed before the embedded context so it points at the criteria below it,
# and each phase's report answers it: every explicitly stated behavioural rule in the story's acceptance
# criteria is enumerated and exercised against the reviewed head by running the command or sequence the
# rule names, and each is reported PASSED or FAILED with the command and the observation, never passed
# from the diff or the documentation alone. A rule the code asserts, documents or claims but does not
# enforce is an enforcement finding at blocking severity (High or Critical), never a low-severity
# documentation finding. The sweep keeps its own checkout read-only and runs a rule whose command
# writes against a copy of that checkout it makes in the session scratch directory; a rule it cannot
# exercise at all is named separately and repeated as a candidate for the hunt. The
# arbitrate dossier carries no such block: the correction is the sweep's and the hunt's only.
#
# Embedded diff: the sweep and hunt dossiers embed `git diff --no-ext-diff --unified=1` of the run's
# range, and DIFF_CAP_BYTES (4096, in bytes of unified-diff text, per file and not a bound on the whole
# diff) caps each file's section: its `diff --git` header, hunk headers and hunks together. A section at
# or below the cap is emitted byte-identical to git's output. A larger one keeps whole hunks from the
# start and drops the rest; only when the header lines plus the first hunk already exceed the cap is
# that hunk clipped, and a header that alone exceeds the cap is cut, both at a line boundary (zero
# bytes when no complete line fits). The dropped remainder becomes one marker line,
#   <!-- TRUNCATED: <path> (<shown>/<total> bytes) - the full diff of this file is in your checkout at <CHECKOUT> -->
# where <path> is the destination path (the source path of a deletion), git-quoted only when it holds
# a double quote, backslash or control byte, <total> is the file's uncapped section and <shown> what
# was emitted, in bytes, and <CHECKOUT> is the dossier's own CHECKOUT: value. The diffstat is untouched,
# and a failing `git diff` still fails the dossier write. The call pins --no-color, the a/ and b/
# prefixes, --submodule=short, --diff-algorithm=myers and --no-indent-heuristic, so a user's
# color.ui, diff.noprefix, diff.mnemonicPrefix, diff.submodule, diff.algorithm or
# diff.indentHeuristic setting cannot hide a section boundary from the splitter, which streams the
# diff one section at a time. The diffstat pins --no-ext-diff, --no-color, the a/ and b/ prefixes,
# --no-textconv, --find-renames, --submodule=short and the inter-hunk context for the same reason;
# the embedded diff pins the same plus the algorithm and indent heuristic, and every diff and
# diffstat call pins core.quotePath, core.abbrev, diff.renameLimit (1000, the story-base rendering
# policy, so an ordinary diffstat is unchanged), diff.suppressBlankEmpty and diff.orderFile so a
# non-ASCII path, an object id and the hunk/rename layout render the same way everywhere. The
# exclusion enumeration runs in the same isolated context but pairs renames exhaustively, because a
# bounded limit that git skips above would let a generated destination read as an addition and
# embed its content. Every call runs in a bare throwaway git dir over this repository's object store, with
# the system attributes file off and core.attributesFile at /dev/null, so neither a user's
# `*.py -diff` (or a textconv or diff driver it names), the system attributes file nor this clone's
# .git/info/attributes can turn a textual change into a binary notice the reviewer never sees, while
# the repository's own committed .gitattributes still apply. The diffstat fixes --stat-width=80 and
# pins diff.statNameWidth and diff.statGraphWidth to git's own auto allocation, so neither COLUMNS nor
# a user's stat-width config can change it and an ordinary non-delta diffstat stays what it was.
# These pins are for determinism, never for the reuse identity: the identity is content-addressed by
# tree OIDs and stays the same without them.
# The splitter needs python3, which the preflight checks, and the isolated rendering needs
# --attr-source, which git has had since 2.41 (the container's 2.43 is the tested version).
#
# Size sidecars: every completed dossier write, on `run` or `dossier`, leaves `<phase>.dossier` in the
# run directory: a `path=<absolute dossier path>` line, a `bytes=<n>` line (`LC_ALL=C wc -c` of that
# dossier), and one `excluded <path> reason=<reason>` line per path the exclusion step left out of the
# dossier's diff (the arbitrate dossier lists none); both paths are escaped as the truncation marker
# escapes its path, so every record is one physical line. A phase's start removes its own sidecar, a re-run removes the sidecars of the phases it
# discards, and a `dossier` whose write fails or is undone removes the one it wrote; an invocation
# refused before its phase starts removes nothing. `run` measures its dossier once, as its phase
# attempt exits, since the agent can rewrite its dossier, so no record outlives a rewrite. Each
# record is written to a temporary file and renamed into place. Sidecars are measurements only: they are not in any binding or stamp and never change
# acceptance. One that cannot be written prints a WARNING, removes only its own temporary file and
# changes no exit status.
#
# Size log: `dossier-sizes.md` in the run directory (`paths` names it) renders the sidecars present,
# rebuilt after every completed sidecar write and after every sidecar removal point (a phase's start
# and the phases it discards, whether or not a sidecar was there, and the `dossier` exit trap). It
# lists sweep, hunt and arbitrate in that order: '<phase>: <bytes> bytes' followed by the sidecar's
# `excluded` lines, or '<phase>: not run' without a usable sidecar. Under --no-sweep the sweep line is
# 'sweep: absent (--no-sweep)' and any sweep sidecar is ignored. A final 'total: <bytes> bytes' line
# appears once every phase --no-sweep does not disable has a sidecar, and sums those phases. The log
# is a view only: no phase demands it, it is in no binding or stamp, and one that cannot be written
# prints one WARNING and changes no exit status or acceptance.
#
# Env equivalents: ADVERSARIAL_REPO, ADVERSARIAL_TEST_CMD, ADVERSARIAL_TEST_DIR, ADVERSARIAL_BASE,
# ADVERSARIAL_STORY_BASE, ADVERSARIAL_DELTA (0/1), ADVERSARIAL_SPEC_FILE, ADVERSARIAL_SCRATCH,
# ADVERSARIAL_AGENT_CMD, ADVERSARIAL_MODEL, ADVERSARIAL_AGENT, ADVERSARIAL_SHARD,
# ADVERSARIAL_PROBE_CMD, ADVERSARIAL_PROBE_TIMEOUT (30), ADVERSARIAL_TIMEOUT (900).
#
# Arbiter identity and retention: --agent NAME (ADVERSARIAL_AGENT) carries the name of the profile
# arbiter entry; --agent wins over ADVERSARIAL_AGENT when both are set, and it must not contain control
# characters. When the script accepts an arbitrate phase, on `run` or on `record`, it (not the model)
# writes three lines directly after the unchanged first line 'REVIEW-RAN: yes' and before it stamps
# the artifact:
#   ARBITER-AGENT: <name>
#   ARBITER-MODEL: <model id exactly as given by --model>
#   ARBITER-HEAD: <full HEAD SHA>
# An absent --agent or --model value is written as not-supplied, and so is an empty one where the
# command accepts it (`run` still refuses an empty --model with exit 2). Lines 2 to 4 are the only
# identity block: the body below them is the model's text, copied unchanged, so a reader never scans
# it for ARBITER- lines. ARBITER-HEAD is the HEAD when the script runs, so run `record arbitrate` at
# the reviewed head. A report whose first line is not exactly 'REVIEW-RAN: yes' (trailing whitespace
# or a CR included) fails (exit 17) and writes and retains nothing. The report with its identity
# lines is retained, before it is stamped, as an immutable (read-only) copy in
#   <git common dir>/adversarial-pipeline/arbitration-rounds
# where <git common dir> is the output of `git rev-parse --path-format=absolute --git-common-dir`, so every worktree of the
# clone resolves the same directory, independent of the run directory, --scratch and the worktree:
#   round-<UTC timestamp>-<full HEAD SHA>-<first 12 hex of the report sha256>-<n>.md
# The timestamp is `date -u +%Y%m%dT%H%M%SZ`. The copy is written to a temporary file in that
# directory and published with a no-clobber hard link; when the name exists the next <n> is tried,
# so two byte-identical arbitrations at one head leave two files and nothing is overwritten. Any
# failure to write or publish the copy, or to stamp the report after it, fails the phase (exit 21):
# no stamp is left, a copy it had published is removed, and the report is restored as the agent
# wrote it. A signal before publishing
# starts restores it the same way; once publishing starts, the copy and the stamp land together and
# the phase stays accepted. An accepted phase prints
#   Retained arbitration report -> <path>
# on stderr, the absolute path of the copy; stdout still carries the artifact alone. One dossier
# accepts one arbitration: recording an accepted arbitration again fails (exit 15), and a new round
# needs a new `dossier arbitrate` or `run arbitrate`. No re-run, discard or `cleanup` removes a
# retained copy.
#
# --model ID (ADVERSARIAL_MODEL) is the model id this phase was given, quoted whole into the probe
# and echoed on every line as a label in which anything outside letters, digits and . _ / : @ # + ~
# , [ ] - becomes '_' (so no id can forge a field of a progress line), and an unset model prints as
# not-supplied. It must not contain control characters. The script never resolves a model: it echoes back the id it was handed. A phase that cannot run is failed, never skipped and
# never substituted with another model, provider or reviewer.
#
# --probe-cmd (ADVERSARIAL_PROBE_CMD) is an optional availability check for `run` (dossier and
# record say so and never probe): a shell command template whose {model} placeholder is filled like
# the --agent-cmd placeholders below, from ADVERSARIAL_PROBE_MODEL, the model id exported to the
# probe, so an id containing a space, an ampersand or a quote stays one word whether the template
# writes {model} or "{model}". A template without {model} or ADVERSARIAL_PROBE_MODEL is refused
# (exit 2). That check is a lint on the text, not proof that the template queries the provider: a
# placeholder after an unquoted '#' or inside single quotes is not expanded, so it does not count.
# Keep the probe a real call. It runs under
# its own --probe-timeout (ADVERSARIAL_PROBE_TIMEOUT, 30 seconds, never past the phase deadline),
# with stdin from /dev/null, in a fresh empty directory under the run's scratch directory - never
# inside the checkout under review. A configured probe that exits non-zero, prints a provider error (rate
# limit, authentication, quota exhaustion, unavailable or unknown model), or outlives its timeout
# fails the phase with exit 20 before the dossier is built and before any agent command runs,
# naming the phase, the model id supplied, the probe's exit code and its output tail (the timeout is
# named instead of an exit code when the probe outlived it). With no probe configured the phase
# records 'availability check: not configured' on stderr, so the absence is visible rather than
# silent.
#
# One deadline bounds the phase's work against a provider: the availability check, the throwaway
# checkout and the agent command with its whole process group share --timeout (ADVERSARIAL_TIMEOUT,
# default 900, at least 1). The local bookkeeping after the agent - the tripwire fingerprint and the
# acceptance checks - and the dossier write are not model work and are not bounded by it; they cost
# a few git calls each. The agent command runs in its own
# process group under one SIGKILL deadline of that whole group, and the group is killed when the
# command returns too, so a child the CLI leaves retrying after the main call failed cannot keep
# running past the phase. A phase killed by
# --timeout exits 19, naming the phase, the model id when supplied and the timeout in seconds; an
# interrupted gate (SIGINT, SIGTERM, SIGHUP) kills the same process group before it exits. No other
# failure path changes its exit code.
#
# Progress: while the agent runs, `run` writes an elapsed-time line to its own stderr - the first
# after one second, then at least every 30 seconds - carrying the phase, the elapsed seconds, the
# configured timeout and the availability-check state, and one completion line with the elapsed time
# and the phase's exit status on every exit of the phase attempt, success or failure. It is the last
# line the phase writes, after the artifact-path line and after an arbitration report has been
# echoed, so the status it reports is the status the process exits with (only teardown's own output
# can follow it). Its 'elapsed' covers everything up to that line, where a heartbeat line reports the agent's own
# elapsed seconds, and it carries 'exit=<status>' after the model id. The attempt starts once `run`
# accepts its agent command, so a `run` refused before that - usage, not a Git repository, a bad base
# - prints no completion line, because no phase ran. An agent can write anything to its own stderr,
# including a line shaped like this one: the phase's completion line is the last such line the phase
# writes (the phase's own last line: teardown and a checkout-cleanup warning can still follow it).
# Progress never reaches the artifact or the agent's stdout, so the artifact's first line
# stays 'REVIEW-RAN: yes'; stdout carries the artifact alone (arbitration's report), never progress,
# so do not merge the two streams and read the last line. A report the gate cannot write to stdout
# exits 1 through the same path, so its completion line names that failure; the phase itself stays
# accepted and stamped, because the model's work succeeded and only its delivery failed.
#
# Diagnosis: a non-zero agent exit, a timeout kill, and a report `accept_phase` rejects all print the
# phase, the exit code, the model id when supplied, and the last 40 lines of ${phase}-agent.err and
# ${phase}-agent.log (or, for `record`, the reason and the report tail) before exiting non-zero, plus
# every provider-error line from the full stderr log, so one is never lost past the tail window. The
# script cannot read a runtime's own session or event stream: a runtime that reports provider errors
# only there must surface them on the phase's stderr in its --agent-cmd template
# (references/runtimes.md, Models).
#
# A failed phase is never acceptable: it removes its own launch and binding, so a later `record` of
# the leftover report fails instead of stamping a report the run declared failed, and a re-run that
# fails before the agent starts still discards this phase's previous acceptance and every later
# phase.
#
# --scratch DIR names the session's scratch directory (references/runtimes.md, Scratch files): the
# script gives each run its own directory inside it, so a run's dossiers and checkouts do not
# collide. Never pass the profile's base directory itself. Omitted, the script creates its own
# standalone directory per invocation and exposes that directory to the phase agent. A phase agent
# also receives the session directory (the supplied one, else the standalone run directory) in
# ADVERSARIAL_SESSION_SCRATCH, so it can keep its own artifacts beside the run.
#
# --agent-cmd is a shell command template built from the profile's agent definition for that phase.
# Placeholders: {prompt_file} the dossier, {output_file} the artifact, {checkout} the phase's
# throwaway worktree. Each value is exported to the command (ADVERSARIAL_PROMPT_FILE,
# ADVERSARIAL_OUTPUT_FILE, ADVERSARIAL_CHECKOUT) and the placeholder becomes a reference to it
# (scripts/fill-command-placeholders.py), so the value is never parsed as shell code: a placeholder
# may stand unquoted (`--file {prompt_file}`) or inside double quotes (`out="{output_file}"`), and a
# path with a space, a quote, `$`, a backtick, a backslash or `;` stays one literal word. Like any
# variable it does not expand inside single quotes, so never put a placeholder there, and the helper refuses one right after a backslash. If the template has no {output_file}, its stdout becomes the artifact. The command's stdin is the dossier, and it runs under a SIGKILL timeout.
# Read the prompt from stdin (for codex: `codex exec ... -`) or from {prompt_file}; never expand
# its contents into argv (argv is visible to other processes and one argument is capped at 128 KiB).
#
# Exit codes: 0 ok / PASS, 1 preflight FAIL, 2 usage, 3 preflight INCOMPLETE, 11 not a git repo,
# 12 bad base, 13 missing or invalid prior artifact, or a phase's inputs (spec, --shard, --no-sweep,
# a predecessor artifact) changed since its dossier was written, 14 cleanup refused, 15 agent command
# failed, wrote no fresh report, or left a hunt launch marker that is missing, empty, unreadable or
# not exactly the one selection line it wrote, 17 agent ran blind (sandbox error on its stderr, or no
# `REVIEW-RAN: yes` first line), 18 the agent changed the primary checkout, 19 the phase was killed by
# --timeout,
# 20 the phase's availability check failed before any agent ran, 21 the arbitrate phase could not
# write its identity lines or retain its accepted report (not accepted), 22 the review checklist or
# the changed paths could not be read (checklist, dossier sweep). An accepted arbitration report that
# cannot be written to stdout still exits 1, as it did before the completion-line work; the message
# names the stamped artifact so a driver does not re-run the model call.
# A checkout that cannot be created exits with git's own status, which is what that path did before
# the checkout became deadline-bounded.
set -euo pipefail

DIFF_CAP_BYTES=4096   # bytes of unified-diff text per file in an embedded diff (see "Embedded diff" above)
CHECKLIST_CAP_CHARS=8192   # characters of matched items in the sweep dossier (see "Review checklist" above)

SCRIPT_DIR="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"   # the real directory, through any symlink

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0" >&2; exit 2; }
die() { local code="$1"; shift; echo "ERROR: $*" >&2; exit "$code"; }

# Does a probe template reference the model somewhere the shell actually expands it? Walks the text
# with shell quoting state: {model} or ADVERSARIAL_PROBE_MODEL in normal text and inside double
# quotes (both expand there), but never inside single quotes or a comment.
probe_names_model() {
  local t="$1" i=0 n=${#1} c state=normal
  while [ "$i" -lt "$n" ]; do
    c="${t:$i:1}"
    case "$state" in
      normal)
        case "$c" in
          "'") state=single ;;
          '"') state=double ;;
          '#')
            case "${t:$(( i > 0 ? i - 1 : 0 )):1}" in
              ""|" "|"	"|";"|"|"|"&"|"("|")") state=comment ;;
            esac ;;
          *) case "${t:$i}" in
               "{model}"*) return 0 ;;
               ADVERSARIAL_PROBE_MODEL*)
                 case "${t:$(( i + 23 )):1}" in
                   ""|[!A-Za-z0-9_]*) return 0 ;;
                 esac ;;
             esac ;;
        esac ;;
      single)
        [ "$c" = "'" ] && state=normal ;;
      double)
        case "$c" in
          '"') state=normal ;;
          '\\') i=$(( i + 1 )) ;;
          *) case "${t:$i}" in
               "{model}"*) return 0 ;;
               ADVERSARIAL_PROBE_MODEL*)
                 case "${t:$(( i + 23 )):1}" in
                   ""|[!A-Za-z0-9_]*) return 0 ;;
                 esac ;;
             esac ;;
        esac ;;
      comment) : ;;
    esac
    i=$(( i + 1 ))
  done
  return 1
}
# Prints template $1 with each listed placeholder replaced by a reference to the environment
# variable holding its value; the remaining arguments are NAME=VAR pairs. Fails when the helper
# cannot run, a pair is malformed, or a listed placeholder follows a backslash.
fill_template() {
  local t="$1"; shift
  python3 -I "$SCRIPT_DIR/fill-command-placeholders.py" "$@" <<< "$t"
}
abspath() { realpath -m -- "$1"; }
# Canonical decimals with no leading zero compare by length, then lexically: no integer range.
dec_le() {  # $1 $2 -> 0 when $1 <= $2
  [ "${#1}" -lt "${#2}" ] && return 0
  [ "${#1}" -gt "${#2}" ] && return 1
  [ "$1" = "$2" ] || [[ "$1" < "$2" ]]
}

cmd="${1:-}"; [ -n "$cmd" ] || usage; shift
phase=""; target=""
case "$cmd" in
  dossier|run|record) phase="${1:-}"; [ -n "$phase" ] || usage; shift ;;
  cleanup)
    # A leading dash is a flag, not the checkout path: name the flag the command does not take.
    case "${1:-}" in
      --shard|--shard=*)
        die 2 "--shard is not valid for the cleanup command; it applies to run hunt, dossier hunt and record hunt" ;;
      -*) ;;
      *) target="${1:-}"; [ -n "$target" ] || usage; shift; target="$(abspath "$target")" ;;
    esac
    ;;
  preflight|checkout|paths|checklist) ;;
  -h|--help|help) usage ;;
  *) echo "ERROR: unknown command '$cmd'" >&2; usage ;;
esac

REPO="${ADVERSARIAL_REPO:-}"
BASE="${ADVERSARIAL_BASE:-}"
BASE_SET=0
STORY_BASE="${ADVERSARIAL_STORY_BASE:-}"
STORY_BASE_SET=0
if [ -n "$STORY_BASE" ]; then STORY_BASE_SET=1; fi
DELTA="${ADVERSARIAL_DELTA:-0}"
SPEC_FILE="${ADVERSARIAL_SPEC_FILE:-}"
TEST_CMD="${ADVERSARIAL_TEST_CMD:-}"
TEST_DIR="${ADVERSARIAL_TEST_DIR:-}"
SCRATCH="${ADVERSARIAL_SCRATCH:-}"
AGENT_CMD="${ADVERSARIAL_AGENT_CMD:-}"
TIMEOUT="${ADVERSARIAL_TIMEOUT:-900}"
MODEL="${ADVERSARIAL_MODEL:-}"
MODEL_SET=0
ARBITER_AGENT="${ADVERSARIAL_AGENT:-}"
# The env equivalent is a default for the commands that take the flag, so a leftover value never
# refuses a command that does not read it (the same rule ADVERSARIAL_MODEL follows).
SHARD="${ADVERSARIAL_SHARD:-}"
SHARD_SET=0
SHARD_SEEN=0
case "$cmd" in
  run|dossier|record) if [ "$phase" = "hunt" ] && [ -n "$SHARD" ]; then SHARD_SET=1; fi ;;
esac
PROBE_CMD="${ADVERSARIAL_PROBE_CMD:-}"
PROBE_TIMEOUT="${ADVERSARIAL_PROBE_TIMEOUT:-30}"
PROBE_SET=0
NO_SWEEP=0
SCRATCH_SET=0
FULL_SUITE=""
FULL_SUITE_SET=0
while [ $# -gt 0 ]; do
  case "$1" in
    --repo|--base|--story-base|--spec|--test-cmd|--test-dir|--scratch|--agent-cmd|--agent|--timeout|--model|--probe-cmd|--probe-timeout|--full-suite|--shard)
      [ $# -ge 2 ] || die 2 "$1 needs a value"
      case "$1" in
        --full-suite) FULL_SUITE="$2"; FULL_SUITE_SET=1 ;;
        --repo) REPO="$2" ;;
        --base) BASE="$2"; BASE_SET=1 ;;
        --story-base) STORY_BASE="$2"; STORY_BASE_SET=1 ;;
        --spec) SPEC_FILE="$2" ;;
        --test-cmd) TEST_CMD="$2" ;;
        --test-dir) TEST_DIR="$2" ;;
        --scratch) SCRATCH="$2"; SCRATCH_SET=1 ;;
        --agent-cmd) AGENT_CMD="$2" ;;
        --agent) ARBITER_AGENT="$2" ;;
        --timeout) TIMEOUT="$2" ;;
        --model) MODEL="$2"; MODEL_SET=1 ;;
        --probe-cmd) PROBE_CMD="$2"; PROBE_SET=1 ;;
        --probe-timeout) PROBE_TIMEOUT="$2" ;;
        --shard) SHARD_SEEN=$(( SHARD_SEEN + 1 )); SHARD="$2"; SHARD_SET=1 ;;
      esac
      shift 2 ;;
    --no-sweep) NO_SWEEP=1; shift ;;
    --delta) DELTA=1; shift ;;
    *) echo "ERROR: unknown option $1" >&2; usage ;;
  esac
done
case "$DELTA" in
  0|1) ;;
  *) die 2 "--delta (ADVERSARIAL_DELTA) must be 1 or 0, not '$DELTA'." ;;
esac
if [ "$DELTA" -eq 1 ] && [ "$BASE_SET" -eq 1 ]; then
  die 2 "--delta resolves the base from the run store; do not also pass --base."
fi
if [ "$FULL_SUITE_SET" -eq 1 ]; then
  case "$FULL_SUITE" in
    on|off) ;;
    *) printf 'ERROR: --full-suite must be on or off, not %q\n' "$FULL_SUITE" >&2; usage ;;
  esac
  [ "$cmd" = "preflight" ] || { echo "ERROR: --full-suite is a preflight option; $cmd does not read it" >&2; usage; }
fi

# A named spec that is missing is an error; only an omitted spec gets the "no spec" fallback.
if [ -n "$SPEC_FILE" ]; then
  if [ ! -f "$SPEC_FILE" ] || [ ! -r "$SPEC_FILE" ]; then
    die 2 "--spec file '$SPEC_FILE' does not exist or is not readable."
  fi
  SPEC_FILE="$(abspath "$SPEC_FILE")"
fi
[[ "$TIMEOUT" =~ ^[1-9][0-9]*$ ]] || die 2 "--timeout must be a whole number of seconds, at least 1."
[[ "$PROBE_TIMEOUT" =~ ^[1-9][0-9]*$ ]] || die 2 "--probe-timeout must be a whole number of seconds, at least 1."
# A model id may be anything on one line; only `run` insists on a value when the flag is given.
# An explicitly empty model id is a usage error where the model is used; elsewhere it is unset.
if [ "$MODEL_SET" -eq 1 ] && [ -z "$MODEL" ] && [ "$cmd" = "run" ]; then
  die 2 "--model needs a non-empty model id"
fi
# Only `run` probes, so only `run` insists on a probe template that names the model it checks.
if [ "$PROBE_SET" -eq 1 ] && [ -z "$PROBE_CMD" ] && [ "$cmd" = "run" ]; then
  die 2 "--probe-cmd needs a non-empty template"
fi
if [ "$cmd" = "run" ] && [ -n "$PROBE_CMD" ]; then
  probe_names_model "$PROBE_CMD" \
    || die 2 "--probe-cmd must reference the supplied model where the shell expands it ({model} or ADVERSARIAL_PROBE_MODEL outside single quotes and comments); this is a lint, not proof that the template queries the provider"
  fill_template "$PROBE_CMD" model=ADVERSARIAL_PROBE_MODEL > /dev/null \
    || die 2 "--probe-cmd cannot be filled (see the reason above)"
fi
# A control character in a model id is a broken configuration on any command: refusing it loudly is
# better than printing a line it could forge.
case "$MODEL" in
  *[[:cntrl:]]*) die 2 "--model must not contain control characters; pass the model id on one line" ;;
esac
case "$ARBITER_AGENT" in
  *[[:cntrl:]]*) die 2 "--agent (ADVERSARIAL_AGENT) must not contain control characters; pass the agent name on one line" ;;
esac
# --shard is the hunt's shard selector: grammar here, plan validation once the run directory is known.
SHARD_K="" SHARD_N="" SHARDED=0
if [ "$SHARD_SEEN" -gt 1 ]; then
  die 2 "--shard given $SHARD_SEEN times; pass it once"
fi
if [ "$SHARD_SET" -eq 1 ]; then
  case "$cmd" in
    run|dossier|record) ;;
    *) die 2 "--shard is not valid for the $cmd command; it applies to run hunt, dossier hunt and record hunt" ;;
  esac
  [ "$phase" = "hunt" ] || die 2 "--shard is not valid for the $phase phase of $cmd; it applies to hunt only"
  # AC1 wants one stderr line that names the offending value: escape anything that could forge a line.
  SHARD_SHOWN="${SHARD//$'\n'/\\n}"
  SHARD_SHOWN="${SHARD_SHOWN//$'\r'/\\r}"
  SHARD_SHOWN="${SHARD_SHOWN//$'\t'/\\t}"
  SHARD_SHOWN="$(printf '%s' "$SHARD_SHOWN" | tr -c '[:print:]' '?')"
  [[ "$SHARD" =~ ^([1-9][0-9]*)/([1-9][0-9]*)$ ]] \
    || die 2 "--shard value '$SHARD_SHOWN' is invalid: expected K/N with decimal integers 1 <= K <= N and no leading zero"
  SHARD_K="${BASH_REMATCH[1]}"
  SHARD_N="${BASH_REMATCH[2]}"
  dec_le "$SHARD_K" "$SHARD_N" \
    || die 2 "--shard value '$SHARD_SHOWN' is invalid: K must be at least 1 and at most N"
fi
# The label is printed by every command, so any character that could forge a field or a line is
# mapped to '_' here; the model id's own shell metacharacters are still quoted whole into the probe.
if [ -z "$MODEL" ]; then
  MODEL_LABEL="not-supplied"
else
  MODEL_LABEL="$(printf '%s' "$MODEL" | tr -c 'A-Za-z0-9._/:@#+~,][-' '_')" || MODEL_LABEL="not-supplied"
fi

availability_state="availability check: not configured"

# Git reads the repository's config while it finds the repository, so a config it cannot parse
# fails `rev-parse --show-toplevel` the same way a directory outside any repository does. Before the
# caller reports "not a Git repository", look for a .git directory or gitfile above $1 and parse its
# shared config, and its own config.worktree, from outside the repository: if one of them is what
# failed, a phase command exits 18 (its tripwire cannot fingerprint the primary checkout, SKL-147)
# and every other command says which file to repair. Prints nothing and returns when no such file
# is found or both parse; never prints a config value.
die_if_repo_config_unreadable() {  # $1 = the directory whose repository could not be resolved
  local dir gitdir="" common bad="" f
  dir="$(cd -- "$1" 2>/dev/null && pwd -P)" || return 0
  while :; do
    if [ -d "$dir/.git" ]; then gitdir="$dir/.git"; break; fi
    if [ -f "$dir/.git" ]; then
      gitdir="$(sed -n '1s/^gitdir: //p' -- "$dir/.git" 2>/dev/null)" || return 0
      [ -n "$gitdir" ] || return 0
      case "$gitdir" in /*) ;; *) gitdir="$dir/$gitdir" ;; esac
      break
    fi
    [ "$dir" != "/" ] || return 0
    dir="$(dirname -- "$dir")"
  done
  common="$gitdir"
  if [ -f "$gitdir/commondir" ]; then
    common="$(cat -- "$gitdir/commondir" 2>/dev/null)" || return 0
    case "$common" in /*) ;; *) common="$gitdir/$common" ;; esac
  fi
  for f in "$common/config" "$gitdir/config.worktree"; do
    [ -f "$f" ] || continue
    if ! (cd / && git config --file "$f" --no-includes --list) > /dev/null 2>&1; then
      bad="${bad:+$bad and }$f"
    fi
  done
  [ -n "$bad" ] || return 0
  case "$cmd" in
    run|dossier|record)
      die 18 "git could not parse $bad, so the primary checkout cannot be fingerprinted and the $cmd${phase:+ $phase} phase is not accepted; repair the file and start the phase again." ;;
    *) die 11 "git could not parse $bad, so the repository cannot be read; repair the file and run the command again." ;;
  esac
}

# The target repository: --repo, else the current directory. Never this script's location.
if [ -n "$REPO" ]; then
  ROOT="$(git -C "$REPO" rev-parse --show-toplevel 2>/dev/null)" \
    || { die_if_repo_config_unreadable "$REPO"; die 11 "--repo '$REPO' is not inside a Git repository."; }
else
  ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" \
    || { die_if_repo_config_unreadable .; die 11 "not inside a Git repository (cd into the repository under review, or pass --repo)."; }
  if [ -f "$ROOT/skills.json" ] && [ -f "$ROOT/shared/runtimes.md" ]; then
    die 2 "the current directory is the skills repository ($ROOT), not a repository under review; cd into the consumer repository, or pass --repo to review the skills repository itself."
  fi
fi
cd "$ROOT"

# A supplied scratch directory is validated once, here and before any command creates something:
# a phase must never write a partial artifact and then reject the directory, a relative path would
# dirty the reviewed tree, and a directory inside the checkout dirties it too. Only the commands
# that use it validate it, so `cleanup` never fails on an unrelated flag.
validate_scratch() {
  local resolved_scratch resolved_root
  case "$cmd" in
    preflight|dossier|run|checkout|checklist) ;;
    *) return 0 ;;
  esac
  if [ "$SCRATCH_SET" -eq 1 ] && [ -z "$SCRATCH" ]; then
    die 2 "--scratch needs a directory value; omit the flag to let the script choose one"
  fi
  [ -n "${SCRATCH:-}" ] || return 0
  case "$SCRATCH" in
    /*) ;;
    *) die 2 "--scratch must be an absolute path: $SCRATCH" ;;
  esac
  if [ -e "$SCRATCH" ] && [ ! -d "$SCRATCH" ]; then
    die 2 "--scratch must be a directory, not a file: $SCRATCH"
  fi
  resolved_scratch="$(realpath -m -- "$SCRATCH")"
  resolved_root="$(realpath -m -- "$ROOT")"
  case "$resolved_scratch" in
    "$resolved_root" | "$resolved_root"/*)
      die 2 "--scratch must be outside the repository under review: $resolved_scratch"
      ;;
  esac
  mkdir -p -- "$SCRATCH" || die 2 "--scratch is not usable as a directory: $SCRATCH"
  [ -w "$SCRATCH" ] || die 2 "--scratch is not writable: $SCRATCH"
}

validate_scratch

OUT_BASE="$(git rev-parse --git-path adversarial-pipeline)"
mkdir -p "$OUT_BASE"
OUT_BASE="$(cd "$OUT_BASE" && pwd)"
REGISTRY="$OUT_BASE/checkouts.registry"

# Removes a checkout only if this script created and registered it and git still lists it as a
# worktree of this repository. There is no recursive-delete fallback: if git refuses, nothing is deleted.
# Git's own error text is discarded, because it can quote a config value (a config git cannot use is
# exactly what a failed phase may leave behind); a listing git cannot produce keeps the checkout and
# its registration, so `cleanup` can remove it once the config is repaired.
remove_checkout() {  # $1 = absolute path
  local path="$1" listed=0 wt_line parent listing
  if [ ! -f "$REGISTRY" ] || ! grep -qxF -- "$path" "$REGISTRY"; then
    die 14 "'$path' is not a checkout this script created; refusing to remove it."
  fi
  listing="$(git worktree list --porcelain 2>/dev/null)" \
    || die 14 "git could not list the worktrees of $ROOT, so '$path' was kept; repair the repository's git config, then run 'cleanup $path'."
  while IFS= read -r wt_line; do
    case "$wt_line" in
      "worktree "*) if [ "$(abspath "${wt_line#worktree }")" = "$path" ]; then listed=1; fi ;;
    esac
  done <<< "$listing"
  [ "$listed" -eq 1 ] || die 14 "'$path' is registered but is not a worktree of $ROOT; refusing to remove it (run 'git worktree prune')."
  git worktree remove --force -- "$path" 2>/dev/null || die 14 "git refused to remove '$path'; nothing was deleted."
  grep -vxF -- "$path" "$REGISTRY" > "$REGISTRY.tmp" || true   # grep exits 1 when no line remains
  mv -- "$REGISTRY.tmp" "$REGISTRY"
  parent="$(dirname -- "$path")"
  case "$(basename -- "$parent")" in
    adversarial-checkout.*) rmdir -- "$parent" 2>/dev/null || true ;;   # our own mktemp dir, only if empty
  esac
  git worktree prune 2>/dev/null || true
}

if [ "$cmd" = "cleanup" ]; then
  remove_checkout "$target"
  echo "Removed checkout $target" >&2
  exit 0
fi

# --- every other command is bound to one run: base SHA + head SHA. --------------------------------
HEAD_SHA="$(git rev-parse --verify 'HEAD^{commit}')" || die 11 "could not resolve HEAD."

# Hashed through stdin: sha256sum escapes the digest of a named file whose path holds a backslash or newline.
sha_of() { sha256sum < "$1" | cut -d' ' -f1; }

# The hex width of this repository's commit IDs (SHA-1 40, SHA-256 64), so a run directory name is
# recognised in either object format.
case "$(git rev-parse --show-object-format 2>/dev/null || echo sha1)" in
  sha256) HEX_LEN=64 ;;
  *) HEX_LEN=40 ;;
esac
RUN_NAME_RE="^([0-9a-f]{${HEX_LEN}})-([0-9a-f]{${HEX_LEN}})$"

# Does $1 sort after $2 in the AC's LC_ALL=C order? (Bash's [[ > ]] uses the ambient locale.)
name_greater() {
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort | tail -n 1)" = "$1" ]
}

artifact_name() {  # $1 = phase -> its file name inside a run directory
  case "$1" in
    preflight) echo phase0-preflight.md ;;
    sweep) echo phase1-sweep.md ;;
    hunt) echo phase2-hunt.md ;;
    arbitrate) echo phase3-arbitration.md ;;
    *) die 2 "unknown phase '$1' (preflight|sweep|hunt|arbitrate)" ;;
  esac
}

# The acceptance-rule probe block every sweep and hunt dossier carries (see "Acceptance-rule probes" in
# the header). Its first sentence points at the criteria, so it is emitted before the embedded context;
# each phase adds its own sentence about where it may run the rules' commands and where the answers go.
emit_rule_probes() {
  echo "===== ACCEPTANCE RULES ARE BEHAVIOURAL PROBES ====="
  echo "Every explicitly stated behavioural rule in the acceptance criteria below - each command, flag,"
  echo "argument, sequence, exit code, file name and state change a criterion names - is a probe you run,"
  echo "never a claim you judge: exercise each one against the reviewed head by running the command or"
  echo "sequence the rule names, and report it PASSED or FAILED with the command you ran and what you"
  echo "observed. Never pass a rule from reading the diff or the documentation alone."
  echo "A rule the code asserts, documents or claims but does not enforce is an ENFORCEMENT finding at"
  echo "blocking severity (High or Critical), naming the documented rule and the command that contradicts"
  echo "it - never a low-severity documentation finding."
}

# The hunt's exploration budget (SKL-406): the hunt is bounded by what it explores, not by its input
# payload. The mode, and only the mode, decides the candidate source: the script's --no-sweep flag.
# Exactly one candidate-source sentence is emitted per mode, so a dossier never carries both. The
# command count is a number, and tests/test_pipeline_hunt_budget.py pins every sentence in the
# dossiers these functions write. $1 = 1 when a sweep report is embedded, 0 when --no-sweep ran no
# sweep.
HUNT_BUDGET_COMMANDS=40
hunt_budget_lines() {  # $1 = 1 when the dossier embeds an accepted sweep report
  local has_sweep="${1:-0}"
  echo "EXPLORATION BUDGET - this hunt is bounded by its exploration, not by its input payload:"
  if [ "$has_sweep" -eq 1 ]; then
    echo "- Verify only the candidates listed in the sweep report, plus defects those candidates directly point at."
  else
    echo "- With no sweep report in this hunt-only run, derive the candidate list from the diff yourself, then verify only those candidates, plus defects they directly point at."
  fi
  echo "- Never run a repository-wide grep, find or rg; any search must be path-scoped to a path named in the diffstat or by a candidate."
  echo "- At most ${HUNT_BUDGET_COMMANDS} shell commands in total."
  echo "- Read only paths named in the diffstat unless a candidate names another path."
  echo "- stop and report once the candidate list is exhausted rather than continuing to explore."
  echo "- If the candidate list is empty, run one minimal check that the checkout is at the reviewed head and that the list is empty, report no findings with 'REVIEW-RAN: yes', and do not start further exploration."
  echo "- Acceptance-rule probes share this command budget and this stop point; a rule you could not execute inside them is listed as 'NOT-REACHED - <n>: <reason>' with the rules, never PASSED or FAILED, before your final unchecked-candidate list."
  echo "- Report VERIFIED or REFUTED only for a candidate you actually checked; a candidate you did not check is NOT-REACHED (budget spent)."
  echo "- End your report with the list of candidates you did not check, or 'none'."
}

# The hunt prompt, one emission per mode. $2 is the per-run scratch directory the prompt names; it is
# passed in so the prompt's identity never depends on where this invocation's scratch happens to be.
hunt_prompt_text() {  # $1 = 1 when a sweep report is embedded, $2 = the scratch directory to name
  local has_sweep="${1:-0}" scratch="$2"
  echo "You are an empirical adversarial reviewer working in a THROWAWAY checkout of the unfixed head: the"
  echo "one on the CHECKOUT: line below. You may edit files in that checkout to run experiments; never"
  echo "commit, push, or touch any other tree."
  echo "Never write secrets to files or command arguments."
  printf "The session's scratch directory is %s; keep any artifact you create there.\n" "$scratch"
  echo
  if [ "$has_sweep" -eq 1 ]; then
    echo "Job 1 - VERIFY. For each candidate in the sweep report below:"
  else
    echo "Job 1 - VERIFY. For each candidate you derive from the diff (see the exploration budget below):"
  fi
  echo "write and run a minimal adversarial check (mutate the code, run the relevant tests, revert) and"
  echo "report VERIFIED with the exact command and observed result, or REFUTED with the observation that disproves it."
  if [ "$has_sweep" -eq 1 ]; then
    echo "Job 2 - HUNT only for defects those candidates directly point at, inside the exploration budget below: a"
  else
    echo "Job 2 - HUNT only for defects the candidates you derived directly point at, inside the exploration budget below: a"
  fi
  echo "change that applies wrongly, a gate that acts in the wrong environment, a test that passes"
  echo "vacuously, a regression to shipped behaviour. Mutate and run to prove each one."
  echo
  hunt_budget_lines "$has_sweep"
  echo
  echo "Execute, do not just reason. Report each finding with file:line, severity, the command run and"
  echo "the observed result. If your sandbox prevents reading or running anything, say so in the first"
  echo "line of your report; never report a clean result for a review that could not run."
  echo "The FIRST line of your report must be exactly 'REVIEW-RAN: yes' when you read the diff below and ran your checks in the checkout; otherwise"
  echo "make it 'REVIEW-RAN: no - <reason>'. A report without that line is treated as a review that did not run."
  echo
  emit_rule_probes
  echo "Mutate and revert inside your throwaway checkout as needed to exercise each rule, and put the"
  echo "probe lines after your findings, one rule per line, and list a rule the budget did not reach as 'NOT-REACHED - <n>: <reason>' beside them:"
  echo "RULE <n> | PASSED or FAILED | the rule in one line | the command you ran | what you observed"
}

# The candidate-list header and its static body line, one per mode, so "(Phase 1 sweep)" never heads
# the hunt-only placeholder. In sweep mode the body the agent reads is the accepted sweep report
# itself, which is bound as a predecessor; the fallback text is what the template fixes.
hunt_candidates_header() {  # $1 = 1 when a sweep report is embedded
  if [ "${1:-0}" -eq 1 ]; then
    echo "===== CANDIDATES (Phase 1 sweep) ====="
  else
    echo "===== CANDIDATES (sweep not configured - hunt only) ====="
  fi
}
hunt_candidates_body() {  # $1 = 1 when a sweep report is embedded
  if [ "${1:-0}" -eq 1 ]; then
    echo "(sweep not configured - hunt only)"
  else
    echo "(derive the candidate list from the diff, per the exploration budget above)"
  fi
}

# The identity of the hunt prompt this script would emit for a mode. It covers the whole fixed prompt
# text, the candidate-list header and body included, and not the run's scratch path, so it changes
# exactly when the prompt changes.
hunt_prompt_id() {  # $1 = 1 when a sweep report is embedded
  # The sweep-mode body is the accepted sweep report, already bound as a predecessor, so the
  # fallback body text is part of the identity only in hunt-only mode, where the agent reads it.
  { hunt_prompt_text "${1:-0}" "@scratch@"; hunt_candidates_header "${1:-0}";
    if [ "${1:-0}" -eq 0 ]; then hunt_candidates_body 0; fi; } | sha256sum | cut -d' ' -f1
}

deps_of_ns() {  # $1 = phase, $2 = the no_sweep value of the run -> its predecessors, one per line
  case "$1" in
    sweep) echo preflight ;;
    hunt) echo preflight; if [ "$2" -eq 0 ]; then echo sweep; fi ;;
    arbitrate) echo preflight; if [ "$2" -eq 0 ]; then echo sweep; fi; echo hunt ;;
  esac
}

# The binding and stamp of a named run, so a producing run's acceptance is recomputed in that run
# rather than this invocation's. A reuse file adds the two reused= fields the run's own stamp has.
binding_text_for() {  # $1 run dir, $2 run id, $3 spec sha, $4 no_sweep, $5 phase, [$6 shard K/N]
  local rd="$1" runid="$2" spec="$3" ns="$4" ph="$5" shard="${6:-}" p dep ident prod n k
  printf 'run=%s\nphase=%s\n' "$runid" "$ph"
  if [ -n "$shard" ]; then printf 'shard=%s\n' "$shard"; fi
  # SKL-406: the hunt's binding also carries the identity of the prompt its dossier emitted, so a
  # change to that prompt un-accepts a recorded hunt through the existing inputs-changed path.
  if [ "$ph" = "hunt" ]; then printf 'prompt=%s\n' "$(hunt_prompt_id "$(( 1 - ns ))")"; fi
  if [ "$ph" != "preflight" ]; then
    printf 'spec=%s\nno_sweep=%s\n' "$spec" "$ns"
    if [ -f "$rd/$ph.reuse" ]; then
      ident="$(sed -n 's/^identity=//p' "$rd/$ph.reuse" | head -n 1)"
      prod="$(sed -n 's/^run=//p' "$rd/$ph.reuse" | head -n 1)"
      printf 'reused=%s\nreused_run=%s\n' "$ident" "$prod"
    fi
  fi
  for p in $(deps_of_ns "$ph" "$ns"); do
    # A sharded run's hunt predecessor is its shard set: bind every shard's bytes by name.
    if [ "$p" = "hunt" ] && [ -f "$rd/hunt.shards" ]; then
      n="$(head -n 1 -- "$rd/hunt.shards" | sed -n 's/^n=\([1-9][0-9]*\)$/\1/p')"
      if [ -n "$n" ]; then
        for (( k=1; k <= n; k++ )); do
          dep="$rd/phase2-hunt.$k.md"
          if [ -f "$dep" ]; then printf 'dep.hunt.%s=%s\n' "$k" "$(sha_of "$dep")"
          else printf 'dep.hunt.%s=missing\n' "$k"; fi
        done
        continue
      fi
    fi
    dep="$rd/$(artifact_name "$p")"
    if [ -f "$dep" ]; then printf 'dep.%s=%s\n' "$p" "$(sha_of "$dep")"; else printf 'dep.%s=missing\n' "$p"; fi
  done
}
stamp_text_for() {  # $1 run dir, $2 run id, $3 spec sha, $4 no_sweep, $5 phase, [$6 shard K/N]
  local name
  case "${6:-}" in
    "") name="$(artifact_name "$5")" ;;
    *) name="phase2-hunt.${6%%/*}.md" ;;
  esac
  printf 'sha256=%s\n' "$(sha_of "$1/$name")"
  binding_text_for "$@"
}

# A field recorded in a run's own stamp: the first model-phase stamp that carries it.
run_field() {  # $1 run dir, $2 field name
  local f v
  for f in "$1/$(artifact_name arbitrate).stamp" "$1/$(artifact_name hunt).stamp" \
           "$1/$(artifact_name sweep).stamp"; do
    [ -f "$f" ] || continue
    v="$(sed -n "s/^$2=//p" "$f" | head -n 1)"
    if [ -n "$v" ]; then printf '%s\n' "$v"; return 0; fi
  done
  return 1
}

# A sharded run's hunt is a shard set, not one artifact: every shard's artifact is non-empty, stamped
# with its own shard=K/N binding, first line REVIEW-RAN: yes, and each shard's predecessors are
# accepted. A plan that is not the recorded shape fails, never reads as an absent plan.
phase_accepted_hunt_in_run() {  # $1 run dir, $2 base, $3 head, $4 spec, $5 no_sweep, $6 depth
  local rd="$1" b="$2" h="$3" s="$4" ns="$5" depth="$6" plan="$1/hunt.shards" n k line art first p
  [ -f "$plan" ] || return 1
  n="$(head -n 1 -- "$plan" | sed -n 's/^n=\([1-9][0-9]*\)$/\1/p')"
  [ -n "$n" ] && [ "$n" != "1" ] || return 1
  k=0
  while IFS= read -r line; do
    k=$(( k + 1 ))
    [ "$line" = "$rd/phase2-hunt.$k.md" ] || return 1
  done < <(tail -n +2 -- "$plan")
  [ "$k" = "$n" ] || return 1
  for (( k=1; k <= n; k++ )); do
    art="$rd/phase2-hunt.$k.md"
    [ -s "$art" ] && [ -f "$art.stamp" ] || return 1
    if [ -f "$rd/hunt.$k.launch" ]; then [ ! "$rd/hunt.$k.launch" -nt "$art" ] || return 1; fi
    first="$(head -n 1 -- "$art" | tr -d '\r' | sed 's/[[:space:]]*$//')"
    [ "$first" = "REVIEW-RAN: yes" ] || return 1
    [ "$(cat -- "$art.stamp")" = "$(stamp_text_for "$rd" "$b-$h" "$s" "$ns" hunt "$k/$n")" ] \
      || return 1
    for p in $(deps_of_ns hunt "$ns"); do
      phase_accepted_in_run "$rd" "$b" "$h" "$s" "$ns" "$p" "$depth" || return 1
    done
  done
}

# The stamp-level acceptance of one phase, without predecessor recursion: non-empty, the first line
# for a model phase, the launch (when still present) not newer than the artifact, and the stamp equal
# to the recomputed stamp. Used to tell "was accepted, now lapsed" from "never accepted".
phase_stamped_in_run() {  # $1 run dir, $2 base, $3 head, $4 spec, $5 no_sweep, $6 phase
  local rd="$1" b="$2" h="$3" s="$4" ns="$5" ph="$6" art first
  art="$rd/$(artifact_name "$ph")"
  [ -s "$art" ] && [ -f "$art.stamp" ] || return 1
  if [ "$ph" != "preflight" ]; then
    if [ -f "$rd/$ph.launch" ]; then
      [ ! "$rd/$ph.launch" -nt "$art" ] || return 1
    fi
    first="$(head -n 1 -- "$art" | tr -d '\r' | sed 's/[[:space:]]*$//')"
    [ "$first" = "REVIEW-RAN: yes" ] || return 1
  fi
  [ "$(cat -- "$art.stamp")" = "$(stamp_text_for "$rd" "$b-$h" "$s" "$ns" "$ph")" ] || return 1
}

# A reused phase is accepted only while its recorded producing run still accepts the copied bytes.
# Follows a reuse chain with a depth bound, so a cycle or a broken link is a lapse, never a loop.
reuse_provenance_ok() {  # $1 run dir, $2 phase, $3 depth
  local rd="$1" ph="$2" depth="${3:-0}" prod prod_dir src_base src_head src_spec src_ns recorded
  [ -f "$rd/$ph.reuse" ] || return 0
  [ "$depth" -le 8 ] || return 1
  prod="$(sed -n 's/^run=//p' "$rd/$ph.reuse" | head -n 1)"
  [ -n "$prod" ] || return 1
  [[ "$prod" =~ $RUN_NAME_RE ]] || return 1
  prod_dir="$OUT_BASE/runs/$prod"
  [ -d "$prod_dir" ] || return 1
  src_base="${BASH_REMATCH[1]}"; src_head="${BASH_REMATCH[2]}"
  src_spec="$(run_field "$prod_dir" spec)" || return 1
  src_ns="$(run_field "$prod_dir" no_sweep)" || src_ns=0
  [ -f "$prod_dir/$(artifact_name "$ph")" ] || return 1
  [ "$(sha_of "$rd/$(artifact_name "$ph")")" = "$(sha_of "$prod_dir/$(artifact_name "$ph")")" ] || return 1
  # The recorded identity is re-derived from the producer's trees, so a hand-edited reuse file
  # cannot forge a different identity for bytes the producer accepted.
  recorded="$(sed -n 's/^identity=//p' "$rd/$ph.reuse" | head -n 1)"
  [ "$recorded" = "$(reuse_identity "$src_base" "$src_head" "$src_spec")" ] || return 1
  # The producer must still accept its whole run, not only the donated phase and its predecessors.
  phase_accepted_in_run "$prod_dir" "$src_base" "$src_head" "$src_spec" "$src_ns" arbitrate \
    "$(( depth + 1 ))"
}

# Did a run ever complete arbitration at this head? A retained, immutable arbitration copy is the
# durable evidence, so a deleted or stale artifact is a lapse rather than a never-accepted attempt.
# The matching acceptance-log line for a run/spec, or empty. The log is append-only, so the last
# line for a run/spec is the most recent acceptance.
run_log_line() {  # $1 run directory, $2 head SHA, $3 spec sha
  local f="$1/arbitrate.accepted.log"
  [ -f "$f" ] || return 1
  grep -F "head=$2 spec=$3 " "$f" 2>/dev/null | tail -n 1
}
run_log_no_sweep() {  # $1 run directory, $2 head SHA, $3 spec sha -> the recorded no_sweep, or fail
  local line
  line="$(run_log_line "$1" "$2" "$3")" || return 1
  [ -n "$line" ] || return 1
  printf '%s\n' "$line" | sed 's/.*no_sweep=\([01]\).*/\1/'
}

# Does a producer's reuse chain depend on $3 (a run directory name)? Reusing such a producer into
# that run would invalidate the producer's own acceptance, so it is never a source.
provenance_includes() {  # $1 run dir, $2 phase, $3 target run name, $4 depth
  local rd="$1" ph="$2" target="$3" depth="${4:-0}" prod prod_dir p ns
  [ "$depth" -le 8 ] || return 1
  if [ -f "$rd/$ph.reuse" ]; then
    prod="$(sed -n 's/^run=//p' "$rd/$ph.reuse" | head -n 1)"
    [ -n "$prod" ] || return 1
    [ "$prod" = "$target" ] && return 0
    prod_dir="$OUT_BASE/runs/$prod"
    [ -d "$prod_dir" ] || return 1
    provenance_includes "$prod_dir" "$ph" "$target" $(( depth + 1 )) && return 0
  fi
  ns="$(run_field "$rd" no_sweep)" || ns=0
  for p in $(deps_of_ns "$ph" "$ns"); do
    provenance_includes "$rd" "$p" "$target" $(( depth + 1 )) && return 0
  done
  return 1
}

# Did this run ever complete arbitration? The append-only per-run acceptance log is written at
# acceptance and preserved before a re-run destroys the stamp, so it survives the destructive
# commands and is keyed by the run (not by the head alone): a never-accepted attempt at a shared head
# has no log line and is ignored, never a lapse. A legacy run with no log line still counts when a
# retained, immutable round matches this run's current arbitration report digest.
run_was_accepted() {  # $1 run directory, $2 head SHA, $3 spec sha
  local f art sha12 log="$1/arbitrate.accepted.log"
  if [ -f "$log" ]; then
    # A log exists: it is authoritative for this run. A spec absent from it was never accepted for
    # this run, so it is not a lapse (a retained round for another spec must not be borrowed).
    [ -n "$(run_log_line "$1" "$2" "$3")" ]
    return
  fi
  # A legacy run with no log at all still counts when a retained, immutable round matches this run's
  # current arbitration report digest.
  art="$1/$(artifact_name arbitrate)"
  [ -f "$art" ] || return 1
  [ -d "${ARBITRATION_ROUNDS:-}" ] || return 1
  sha12="$(sha_of "$art" | cut -c1-12)"
  for f in "$ARBITRATION_ROUNDS"/round-*-"$2"-"$sha12"-*.md; do
    [ -e "$f" ] && return 0
  done
  return 1
}

# Before a re-run or discard removes the arbitration stamp, copy its acceptance into the append-only
# log, so a producer that was accepted once never looks like a never-accepted attempt.
preserve_arbitrate_acceptance() {
  local art stamp spec ns sha12
  art="$RUN_DIR/$(artifact_name arbitrate)"
  stamp="$art.stamp"
  [ -f "$stamp" ] || return 0
  spec="$(sed -n 's/^spec=//p' "$stamp" | head -n 1)"
  ns="$(sed -n 's/^no_sweep=//p' "$stamp" | head -n 1)"
  [ -n "$spec" ] || return 0
  if [ -n "$(run_log_line "$RUN_DIR" "$HEAD_SHA" "$spec")" ]; then return 0; fi
  if [ -f "$art" ]; then sha12="$(sha_of "$art" | cut -c1-12)"; else sha12=""; fi
  printf 'head=%s spec=%s no_sweep=%s report_sha12=%s\n' \
    "$HEAD_SHA" "$spec" "${ns:-0}" "$sha12" >> "$RUN_DIR/arbitrate.accepted.log" 2>/dev/null \
    || echo "WARNING: could not preserve the arbitration acceptance in $RUN_DIR" >&2
}

# The existing acceptance rule, recomputed against a named run: non-empty, the stamp equal to the
# recomputed stamp, the first line REVIEW-RAN: yes, every predecessor accepted, and, for a reused
# phase, its producing run still accepting the copied bytes. A model phase's launch, when it is
# still there, must not be newer than the artifact; the arbitrate launch is consumed on acceptance,
# so its stamp is the durable check.
phase_accepted_in_run() {  # $1 run dir, $2 base, $3 head, $4 spec, $5 no_sweep, $6 phase, $7 depth
  local rd="$1" b="$2" h="$3" s="$4" ns="$5" ph="$6" depth="${7:-0}" p
  phase_stamped_in_run "$rd" "$b" "$h" "$s" "$ns" "$ph" || return 1
  reuse_provenance_ok "$rd" "$ph" "$depth" || return 1
  for p in $(deps_of_ns "$ph" "$ns"); do
    if [ "$p" = "hunt" ] && [ -f "$rd/hunt.shards" ]; then
      phase_accepted_hunt_in_run "$rd" "$b" "$h" "$s" "$ns" "$depth" || return 1
      continue
    fi
    phase_accepted_in_run "$rd" "$b" "$h" "$s" "$ns" "$p" "$depth" || return 1
  done
}

tree_prefix_of() {  # $1 base, $2 head -> "<mergeBaseTree>-<headTree>", or fail
  local mb mt ht
  mb="$(git merge-base "$1" "$2" 2>/dev/null)" || return 1
  mt="$(git rev-parse --verify -q "${mb}^{tree}")" || return 1
  ht="$(git rev-parse --verify -q "$2^{tree}")" || return 1
  printf '%s-%s\n' "$mt" "$ht"
}

reuse_identity() {  # $1 base, $2 head, $3 spec sha -> "<mergeBaseTree>-<headTree>-<specSha>"
  local prefix
  prefix="$(tree_prefix_of "$1" "$2")" || return 1
  printf '%s-%s\n' "$prefix" "$3"
}

# The distinct story bases a run directory records, one per line (its per-spec records and the
# single legacy record). Fails when it records none.
story_record_shas() {  # $1 run dir
  local -A seen=()
  local f sha
  for f in "$1/story-base" "$1"/story-base.*; do
    [ -f "$f" ] || continue
    sha="$(sed -n 's/^sha=//p' "$f" | head -n 1)"
    [ -n "$sha" ] || continue
    seen[$sha]=1
  done
  [ "${#seen[@]}" -gt 0 ] || return 1
  printf '%s\n' "${!seen[@]}"
}

# The story-base record a run carries. A run directory pins one base and one head, so every spec it
# served shares one story base: the per-spec records and the single legacy record must agree. Prints
# one record's lines; fails when the run carries none, or when its records disagree.
story_record_text() {  # $1 run dir
  local shas first="" f sha
  shas="$(story_record_shas "$1")" || return 1
  [ "$(printf '%s\n' "$shas" | sed -n '$=')" -eq 1 ] || return 1
  for f in "$1/story-base" "$1"/story-base.*; do
    [ -f "$f" ] || continue
    sha="$(sed -n 's/^sha=//p' "$f" | head -n 1)"
    if [ "$sha" = "$shas" ]; then first="$f"; break; fi
  done
  [ -n "$first" ] || return 1
  cat -- "$first"
}

# True when a run directory carries story-base records that name different bases: the run cannot say
# which base it reviewed, so a gate start must be told rather than pick one.
story_records_disagree() {  # $1 run dir
  local shas
  shas="$(story_record_shas "$1")" || return 1
  [ "$(printf '%s\n' "$shas" | sed -n '$=')" -gt 1 ]
}

# The story base recorded beside a run directory at that run's first gate; the run's base otherwise.
run_story_base() {  # $1 run dir, $2 the run's base SHA
  local text sha
  if text="$(story_record_text "$1")"; then
    sha="$(printf '%s\n' "$text" | sed -n 's/^sha=//p' | head -n 1)"
    if [ -n "$sha" ] && git rev-parse --verify -q "${sha}^{commit}" >/dev/null; then
      printf '%s\n' "$sha"; return 0
    fi
  fi
  printf '%s\n' "$2"
}
run_story_base_ref() {  # $1 run dir, $2 the run's base ref
  local text ref
  if text="$(story_record_text "$1")"; then
    ref="$(printf '%s\n' "$text" | sed -n 's/^ref=//p' | head -n 1)"
    if [ -n "$ref" ]; then printf '%s\n' "$ref"; return 0; fi
  fi
  printf '%s\n' "$2"
}

# --delta: if HEAD itself already has an accepted run for this spec, resolve to that run's base, so
# evidence retrieval and a forced re-gate name the existing run instead of an empty successor.
# Otherwise take the accepted run whose head is a proper ancestor of HEAD and whose arbitrate stamp
# records this spec, keeping those whose head is a descendant of every other candidate's head;
# equally maximal (divergent) candidates break on the latest head committer date, then the greatest
# run directory name in LC_ALL=C order. Sets BASE, BASE_SHA, STORY_BASE and STORY_BASE_SHA. No
# candidate exits 12 before any run state.
resolve_delta_base() {
  local rundir name base head spec ns date
  local -a cand_heads=() cand_dirs=() max_idx=()
  local cur_dir="" cur_base="" cur_date="" cur_name=""
  for rundir in "$OUT_BASE"/runs/*; do
    [ -d "$rundir" ] || continue
    name="$(basename -- "$rundir")"
    [[ "$name" =~ $RUN_NAME_RE ]] || continue
    base="${BASH_REMATCH[1]}"; head="${BASH_REMATCH[2]}"
    git rev-parse --verify -q "${head}^{commit}" >/dev/null || continue
    spec="$(run_field "$rundir" spec)" || continue
    [ "$spec" = "$SPEC_SHA" ] || continue
    ns="$(run_field "$rundir" no_sweep)" || ns=0
    phase_accepted_in_run "$rundir" "$base" "$head" "$spec" "$ns" arbitrate || continue
    date="$(git show -s --format=%ct "$head" 2>/dev/null)" || continue
    if [ "$head" = "$HEAD_SHA" ]; then
      if [ -z "$cur_dir" ] || [ "$date" -gt "$cur_date" ] \
        || { [ "$date" -eq "$cur_date" ] && name_greater "$name" "$cur_name"; }; then
        cur_dir="$rundir"; cur_base="$base"; cur_date="$date"; cur_name="$name"
      fi
      continue
    fi
    git merge-base --is-ancestor "$head" "$HEAD_SHA" 2>/dev/null || continue
    cand_heads+=("$head"); cand_dirs+=("$rundir")
  done
  if [ -n "$cur_dir" ]; then
    BASE_SHA="$cur_base"; BASE="$BASE_SHA"
    if [ "$STORY_BASE_SET" -eq 0 ]; then
      STORY_BASE_SHA="$(run_story_base "$cur_dir" "$cur_base")"
      STORY_BASE="$(run_story_base_ref "$cur_dir" "$cur_base")"
    fi
    return 0
  fi
  if [ "${#cand_heads[@]}" -eq 0 ]; then
    die 12 "--delta found no accepted run whose head is an ancestor of HEAD and whose spec matches; pass --base <head> instead"
  fi
  local i j ancestor
  for i in "${!cand_heads[@]}"; do
    ancestor=0
    for j in "${!cand_heads[@]}"; do
      [ "$i" = "$j" ] && continue
      # Two runs at the same head are equally maximal; only a strictly lower head eliminates one.
      [ "${cand_heads[$i]}" = "${cand_heads[$j]}" ] && continue
      if git merge-base --is-ancestor "${cand_heads[$i]}" "${cand_heads[$j]}" 2>/dev/null; then
        ancestor=1; break
      fi
    done
    [ "$ancestor" -eq 0 ] && max_idx+=("$i")
  done
  [ "${#max_idx[@]}" -gt 0 ] || max_idx=(0)
  local best="${max_idx[0]}" best_date best_name date_i name_i
  best_date="$(git show -s --format=%ct "${cand_heads[$best]}" 2>/dev/null || echo 0)"
  best_name="$(basename -- "${cand_dirs[$best]}")"
  for i in "${max_idx[@]:1}"; do
    date_i="$(git show -s --format=%ct "${cand_heads[$i]}" 2>/dev/null)" || continue
    name_i="$(basename -- "${cand_dirs[$i]}")"
    if [ "$date_i" -gt "$best_date" ] \
      || { [ "$date_i" -eq "$best_date" ] && name_greater "$name_i" "$best_name"; }; then
      best="$i"; best_date="$date_i"; best_name="$name_i"
    fi
  done
  BASE_SHA="${cand_heads[$best]}"
  BASE="$BASE_SHA"
  if [ "$STORY_BASE_SET" -eq 0 ]; then
    STORY_BASE_SHA="$(run_story_base "${cand_dirs[$best]}" "${best_name%%-*}")"
    STORY_BASE="$(run_story_base_ref "${cand_dirs[$best]}" "${best_name%%-*}")"
  fi
}

# A --base at an accepted run's head inherits that run's story base, so a re-gate names both bases.
lookup_story_base() {  # $1 base SHA -> "<story sha> <story ref>", or fail
  local rundir name base head spec ns best="" best_date="" best_name="" date
  for rundir in "$OUT_BASE"/runs/*; do
    [ -d "$rundir" ] || continue
    name="$(basename -- "$rundir")"
    [[ "$name" =~ $RUN_NAME_RE ]] || continue
    base="${BASH_REMATCH[1]}"; head="${BASH_REMATCH[2]}"
    [ "$head" = "$1" ] || continue
    spec="$(run_field "$rundir" spec)" || continue
    [ "$spec" = "$SPEC_SHA" ] || continue
    ns="$(run_field "$rundir" no_sweep)" || ns=0
    phase_accepted_in_run "$rundir" "$base" "$head" "$spec" "$ns" arbitrate || continue
    date="$(git show -s --format=%ct "$head" 2>/dev/null)" || continue
    if [ -z "$best" ] || [ "$date" -gt "$best_date" ] \
      || { [ "$date" -eq "$best_date" ] && name_greater "$name" "$best_name"; }; then
      best="$rundir"; best_date="$date"; best_name="$name"
    fi
  done
  [ -n "$best" ] || return 1
  printf '%s %s\n' "$(run_story_base "$best" "$1")" "$(run_story_base_ref "$best" "$1")"
}

if [ -n "$SPEC_FILE" ]; then SPEC_SHA="$(sha_of "$SPEC_FILE")"; else SPEC_SHA="none"; fi

if [ "$DELTA" -eq 1 ]; then
  resolve_delta_base
else
  [ -n "$BASE" ] || die 12 "--base (or ADVERSARIAL_BASE) is required; use origin/<profile.git.integration_branch> after a fetch."
  BASE_SHA="$(git rev-parse --verify -q "${BASE}^{commit}")" || die 12 "base ref '$BASE' does not exist (fetch it first)."
fi

# The story base is provenance for the arbitrate dossier, not a diff range, so it need not be an
# ancestor of HEAD: a re-gate may name an integration tip the branch does not contain, and the
# reviewed range is always the run's own base...HEAD. The value is an explicit --story-base, else
# the accepted run the base came from, else the base itself.
if [ "$STORY_BASE_SET" -eq 1 ]; then
  STORY_BASE_SHA="$(git rev-parse --verify -q "${STORY_BASE}^{commit}")" \
    || die 12 "story base ref '$STORY_BASE' does not exist (fetch it first)."
fi
if [ -z "${STORY_BASE_SHA:-}" ]; then
  if lookup="$(lookup_story_base "$BASE_SHA")"; then
    STORY_BASE_SHA="${lookup%% *}"; STORY_BASE="${lookup#* }"
  fi
fi
if [ -z "${STORY_BASE_SHA:-}" ]; then STORY_BASE_SHA="$BASE_SHA"; STORY_BASE="$BASE"; fi

RUN_ID="${BASE_SHA}-${HEAD_SHA}"
RUN_DIR="$OUT_BASE/runs/$RUN_ID"
mkdir -p "$RUN_DIR"
# Provenance is recorded per spec at a gate start (the preflight or a phase run). An explicit
# --story-base is authoritative there and (re)writes that spec's record; without it, a recorded value
# is used and never rewritten. Opposite records refuse a flagless gate start (exit 12). An inspection
# command only reads: it neither creates the record nor overrides a recorded value. A run directory
# pins one base and one head, so a spec edit at the same pair inherits the story base that run
# already recorded instead of losing the delta header.
case "$cmd" in
  preflight|run) GATE_START=1 ;;
  *) GATE_START=0 ;;
esac
if [ "$GATE_START" -eq 1 ] && [ "$STORY_BASE_SET" -eq 0 ] && story_records_disagree "$RUN_DIR"; then
  die 12 "this run's story-base records disagree; pass --story-base to name the base this run reviewed."
fi
# An explicit --story-base is authoritative at a gate start; otherwise the run's record wins, and an
# inspection may not contradict any recorded value, even while the run's records still disagree.
if [ "$GATE_START" -eq 0 ] && [ "$STORY_BASE_SET" -eq 1 ]; then
  if rec_shas="$(story_record_shas "$RUN_DIR")" \
    && ! printf '%s\n' "$rec_shas" | grep -qxF "$STORY_BASE_SHA"; then
    die 12 "this run already records story base $(printf '%s ' $rec_shas); an inspection cannot override it, and only a gate start may name another."
  fi
fi
if rec_text="$(story_record_text "$RUN_DIR")"; then
  recorded="$(printf '%s\n' "$rec_text" | sed -n 's/^sha=//p' | head -n 1)"
  recorded_ref="$(printf '%s\n' "$rec_text" | sed -n 's/^ref=//p' | head -n 1)"
  if [ -n "$recorded" ] && [ "$STORY_BASE_SET" -eq 0 ]; then
    STORY_BASE_SHA="$recorded"; STORY_BASE="$recorded_ref"
  fi
fi
# A gate start records its provenance: per spec when a spec is given, else the single legacy record.
if [ "$GATE_START" -eq 1 ] && [ -n "${STORY_BASE_SHA:-}" ]; then
  if [ "$STORY_BASE_SET" -eq 1 ] || { [ "$SPEC_SHA" != "none" ] && [ ! -f "$RUN_DIR/story-base.$SPEC_SHA" ]; }; then
    rec_name="story-base"
    [ "$SPEC_SHA" = "none" ] || rec_name="story-base.$SPEC_SHA"
    rec_tmp="$(mktemp -p "$RUN_DIR" "$rec_name.tmp.XXXXXX")" \
      || die 2 "could not record the story base in $RUN_DIR."
    if printf 'sha=%s\nref=%s\n' "$STORY_BASE_SHA" "$STORY_BASE" > "$rec_tmp" \
      && mv -f -- "$rec_tmp" "$RUN_DIR/$rec_name"; then
      :
    else
      rm -f -- "$rec_tmp"
      die 2 "could not record the story base in $RUN_DIR."
    fi
  fi
fi
if [ "$STORY_BASE_SHA" = "$BASE_SHA" ]; then DELTA_ACTIVE=0; else DELTA_ACTIVE=1; fi
PHASE0="$RUN_DIR/phase0-preflight.md"
SUITE_LOG="$RUN_DIR/phase0-suite.log"
PHASE1="$RUN_DIR/phase1-sweep.md"
PHASE2="$RUN_DIR/phase2-hunt.md"
PHASE3="$RUN_DIR/phase3-arbitration.md"
HUNT_PLAN="$RUN_DIR/hunt.shards"
SHARD_LABEL=""

# The run-state prefix of an invocation: hunt is per shard when the invocation is sharded.
state_key() {  # $1 phase -> the file-name prefix for this invocation's run-state files
  case "$1" in
    hunt) if [ "$SHARDED" -eq 1 ]; then echo "hunt.$SHARD_K"; else echo hunt; fi ;;
    *) echo "$1" ;;
  esac
}

plan_exists() { [ -e "$HUNT_PLAN" ]; }
plan_paths() { tail -n +2 -- "$HUNT_PLAN"; }

# Reads and validates the run's hunt plan, setting PLAN_N. A plan that exists is the run's
# authority, so a plan that is not the recorded shape is a state error rather than an absent plan:
# it never silently waives the shard prerequisites.
plan_read() {
  local line count=0
  PLAN_N="$(head -n 1 -- "$HUNT_PLAN" | sed -n 's/^n=\([1-9][0-9]*\)$/\1/p')"
  [ -n "$PLAN_N" ] \
    || die 13 "the run's hunt plan $HUNT_PLAN is corrupt: its first line is not n=<count>; re-run the preflight (or the sweep) to discard it"
  [ "$PLAN_N" != "1" ] \
    || die 13 "the run's hunt plan $HUNT_PLAN records n=1, but a sharded plan records at least two shards; re-run the preflight (or the sweep) to discard it"
  while IFS= read -r line; do
    count=$(( count + 1 ))
    [ "$line" = "$RUN_DIR/phase2-hunt.$count.md" ] \
      || die 13 "the run's hunt plan $HUNT_PLAN is corrupt: the artifact path on line $(( count + 1 )) is not shard $count's $RUN_DIR/phase2-hunt.$count.md; re-run the preflight (or the sweep) to discard it"
  done < <(plan_paths)
  [ "$count" = "$PLAN_N" ] \
    || die 13 "the run's hunt plan $HUNT_PLAN is corrupt: it records n=$PLAN_N but carries $count artifact paths; re-run the preflight (or the sweep) to discard it"
}

# Has this run already hunted unsharded? Its artifact, every state file its launch, dossier and
# agent left behind, and the plan file's absence are the markers.
hunt_unsharded_state_exists() {
  local f
  for f in "$PHASE2" "$PHASE2.stamp" "$RUN_DIR/hunt.launch" "$RUN_DIR/hunt.binding" \
           "$RUN_DIR/hunt.primary" "$RUN_DIR/hunt.dossier" "$RUN_DIR/hunt.model" \
           "$RUN_DIR/hunt-agent.err" "$RUN_DIR/hunt-agent.log" "$RUN_DIR/hunt-probe.log"; do
    if [ -e "$f" ]; then return 0; fi
  done
  return 1
}

# Validates the invocation against the run's plan and decides whether it is sharded.
shard_plan_validate() {
  if plan_exists; then
    plan_read
    if [ "$SHARD_SET" -eq 0 ] || [ "$SHARD_N" = "1" ]; then
      die 2 "this run's hunt plan records n=$PLAN_N shards; pass --shard K/$PLAN_N (K from 1 to $PLAN_N) to run, dossier or record a shard"
    fi
    [ "$SHARD_N" = "$PLAN_N" ] \
      || die 2 "--shard $SHARD_K/$SHARD_N conflicts with this run's recorded hunt plan n=$PLAN_N; pass --shard K/$PLAN_N"
    SHARDED=1
  elif hunt_unsharded_state_exists; then
    if [ "$SHARD_SET" -eq 1 ] && [ "$SHARD_N" != "1" ]; then
      die 2 "--shard $SHARD_K/$SHARD_N conflicts with this run's unsharded hunt; a sharded plan must start the run's first hunt"
    fi
    SHARDED=0
  else
    if [ "$SHARD_SET" -eq 1 ] && [ "$SHARD_N" != "1" ]; then SHARDED=1; else SHARDED=0; fi
  fi
  if [ "$SHARDED" -eq 1 ]; then SHARD_LABEL=" shard=$SHARD_K/$SHARD_N"; else SHARD_LABEL=""; fi
}

# Records the run's hunt plan on the first sharded invocation; never rewrites an existing plan.
# The plan is published only when it holds one artifact path per shard, so a count the shell cannot
# enumerate is refused instead of leaving a plan no invocation can satisfy.
shard_plan_write() {
  local k tmp written
  [ "$SHARDED" -eq 1 ] || return 0
  plan_exists && return 0
  tmp="$(mktemp -p "$RUN_DIR" hunt.shards.XXXXXX)" || return 1
  {
    printf 'n=%s\n' "$SHARD_N"
    for (( k=1; k <= SHARD_N; k++ )); do printf '%s\n' "$RUN_DIR/phase2-hunt.$k.md"; done
  } > "$tmp" || { rm -f -- "$tmp"; return 1; }
  written="$(tail -n +2 -- "$tmp" | wc -l)"
  if [ "$written" != "$SHARD_N" ]; then rm -f -- "$tmp"; return 1; fi
  mv -fT -- "$tmp" "$HUNT_PLAN" || { rm -f -- "$tmp"; return 1; }
}

# Removes the plan and every shard's artifact and state files, plus the unsharded names.
remove_all_hunt() {
  rm -f -- "$PHASE2" "$PHASE2.stamp" "$RUN_DIR/hunt.launch" "$RUN_DIR/hunt.binding" \
    "$RUN_DIR/hunt.primary" "$RUN_DIR/hunt.dossier" "$RUN_DIR/hunt.model" \
    "$RUN_DIR/hunt.reuse" "$RUN_DIR/hunt.reuse-line" \
    "$RUN_DIR/hunt-agent.err" "$RUN_DIR/hunt-agent.log" "$HUNT_PLAN" \
    "$RUN_DIR"/phase2-hunt.[0-9]*.md "$RUN_DIR"/phase2-hunt.[0-9]*.md.stamp \
    "$RUN_DIR"/hunt.[0-9]*.launch "$RUN_DIR"/hunt.[0-9]*.binding \
    "$RUN_DIR"/hunt.[0-9]*.primary "$RUN_DIR"/hunt.[0-9]*.dossier \
    "$RUN_DIR"/hunt.[0-9]*.model "$RUN_DIR"/hunt.[0-9]*.reuse \
    "$RUN_DIR"/hunt.[0-9]*.reuse-line \
    "$RUN_DIR"/hunt.[0-9]*-agent.err "$RUN_DIR"/hunt.[0-9]*-agent.log \
    "$RUN_DIR"/hunt-probe.log "$RUN_DIR"/hunt.[0-9]*-probe.log
}

artifact_for() {
  case "$1" in
    preflight) echo "$PHASE0" ;;
    sweep) echo "$PHASE1" ;;
    hunt) if [ "$SHARDED" -eq 1 ]; then echo "$RUN_DIR/phase2-hunt.$SHARD_K.md"; else echo "$PHASE2"; fi ;;
    arbitrate) echo "$PHASE3" ;;
    *) die 2 "unknown phase '$1' (sweep|hunt|arbitrate)" ;;
  esac
}
if [ -n "$phase" ]; then
  case "$phase" in sweep|hunt|arbitrate) ;; *) die 2 "unknown phase '$phase' (sweep|hunt|arbitrate)" ;; esac
fi

deps_of() {  # $1 = phase -> the phases its dossier is built from, one per line
  deps_of_ns "$1" "$NO_SWEEP"
}

downstream_of() {  # $1 = phase -> every later phase whose acceptance depends on it
  case "$1" in
    preflight) echo sweep hunt arbitrate ;;
    sweep) echo hunt arbitrate ;;
    hunt) echo arbitrate ;;
  esac
}

# The binding names what a phase's dossier was built from: the run, the spec (model phases), the
# --no-sweep choice, a reuse and its producing run, and the exact content of every predecessor.
binding_text() {  # $1 = phase
  binding_text_for "$RUN_DIR" "$RUN_ID" "$SPEC_SHA" "$NO_SWEEP" "$1" "$(invocation_shard "$1")"
}

# The shard label this invocation binds its hunt to: K/N when the invocation is sharded, else empty.
invocation_shard() {  # $1 = phase
  if [ "$1" = "hunt" ] && [ "$SHARDED" -eq 1 ]; then printf '%s/%s\n' "$SHARD_K" "$SHARD_N"; fi
}

# The launch records the exact invocation a dossier was written for where the binding cannot see the
# difference: `--shard 1/1` and an omitted flag are unsharded and share a byte-identical binding
# (AC1's parity clause), so the launch itself carries the flag selection. `shard=none` is the
# omitted flag, so a launch that is missing, empty or unreadable is a state error, never a selection:
# a dossier written before this release, whose launch is empty, has no recorded selection and must be
# written again.
launch_text() {  # $1 = phase -> what the launch file records; only the hunt records a selection
  if [ "$1" = "hunt" ]; then
    if [ "$SHARD_SET" -eq 1 ]; then printf 'shard=%s/%s\n' "$SHARD_K" "$SHARD_N"; else printf 'shard=none\n'; fi
  fi
}

# The stamp is the binding plus the artifact's own content.
stamp_text() {  # $1 = phase
  stamp_text_for "$RUN_DIR" "$RUN_ID" "$SPEC_SHA" "$NO_SWEEP" "$1" "$(invocation_shard "$1")"
}

stamp() {  # $1 = phase: record that this run produced and accepted the phase's artifact
  local art; art="$(artifact_for "$1")"
  stamp_text "$1" > "$art.stamp"
}

accepted() {  # $1 = phase -> 0 when its artifact is non-empty, stamped for this run and spec, and
              # it, its producing run (when reused) and every predecessor are unchanged and accepted
  local art p; art="$(artifact_for "$1")"
  [ -s "$art" ] && [ -f "$art.stamp" ] || return 1
  [ "$(cat -- "$art.stamp")" = "$(stamp_text "$1")" ] || return 1
  reuse_provenance_ok "$RUN_DIR" "$1" 0 || return 1
  for p in $(deps_of "$1"); do accepted "$p" || return 1; done
}

predecessors_ok() {  # $1 = phase -> 0 when every predecessor is accepted in this run
  local p
  for p in $(deps_of "$1"); do accepted "$p" || return 1; done
}

require_predecessors() {  # $1 = phase
  local p k n prod
  for p in $(deps_of "$1"); do
    if [ "$p" = "hunt" ] && plan_exists; then
      plan_read; n="$PLAN_N"
      for (( k=1; k <= n; k++ )); do
        SHARDED=1; SHARD_K="$k"; SHARD_N="$n"
        accepted hunt \
          || die 13 "the $1 phase needs an accepted hunt shard $k/$n from this run (base ${BASE_SHA:0:12}, head ${HEAD_SHA:0:12}, this spec, same --no-sweep); run hunt --shard $k/$n at this head first."
      done
      SHARDED=0
      continue
    fi
    accepted "$p" && continue
    if [ -f "$RUN_DIR/$p.reuse" ]; then
      prod="$(sed -n 's/^run=//p' "$RUN_DIR/$p.reuse" | head -n 1)"
      die 13 "the $1 phase needs an accepted $p artifact from this run, but its producing run ${prod:-unknown} no longer accepts the copied bytes (base ${BASE_SHA:0:12}, head ${HEAD_SHA:0:12}); repair that run or gate a new head."
    fi
    die 13 "the $1 phase needs an accepted $p artifact from this run (base ${BASE_SHA:0:12}, head ${HEAD_SHA:0:12}, this spec, same --no-sweep); run $p at this head first."
  done
}

invalidate_downstream() {  # $1 = phase: a re-run discards every later phase, including one in flight
  local p a
  for p in $(downstream_of "$1"); do
    if [ "$p" = "arbitrate" ]; then preserve_arbitrate_acceptance; fi
    if [ "$p" = "hunt" ]; then
      # A preflight or sweep re-run discards the whole shard set and its plan.
      remove_all_hunt
      continue
    fi
    a="$(artifact_for "$p")"
    rm -f -- "$a" "$a.stamp" "$RUN_DIR/$p.launch" "$RUN_DIR/$p.binding" "$RUN_DIR/$p.primary" \
      "$RUN_DIR/$p.dossier" "$RUN_DIR/$p.reuse" "$RUN_DIR/$p.reuse-line"
  done
  # Rebuilt whether or not a sidecar was there, so the log never shows a discarded phase.
  write_dossier_sizes
}

# A re-run discards this invocation's own previous output and attempt state before anything can
# fail, so a refused attempt can never leave an older report acceptable.
drop_own_output() {  # $1 = phase
  local art key; art="$(artifact_for "$1")"; key="$(state_key "$1")"
  rm -f -- "$art" "$art.stamp" "$RUN_DIR/$key.dossier" \
    "$RUN_DIR/$key.launch" "$RUN_DIR/$key.binding" "$RUN_DIR/$key.primary"
}

# Drops a phase's previous reuse decision before a new one is made or a fresh launch starts. It is
# separate from begin_phase so a fresh run keeps the reuse: miss line it just printed.
clear_phase_reuse() {  # $1 = phase
  rm -f -- "$RUN_DIR/$1.reuse" "$RUN_DIR/$1.reuse-line"
}

begin_phase() {  # $1 = phase: drop stale output and later phases, bind the inputs, mark the launch time
  local key; key="$(state_key "$1")"
  drop_own_output "$1"
  if [ "$1" = "arbitrate" ]; then preserve_arbitrate_acceptance; fi
  shard_plan_write || die 2 "could not write the hunt plan $HUNT_PLAN; the $1 phase never started."
  invalidate_downstream "$1"   # also rebuilds the size log, after this phase's own removal
  launch_text "$1" > "$RUN_DIR/$key.launch"
}

bind_phase() {  # $1 = phase: record the inputs its dossier was built from and the primary checkout
  local key; key="$(state_key "$1")"
  binding_text "$1" > "$RUN_DIR/$key.binding" || return 1
  local rc=0
  primary_state > "$RUN_DIR/$key.primary" || rc=$?
  if [ "$rc" -eq 3 ]; then
    rm -f -- "$RUN_DIR/$key.primary"
    die 18 "the primary checkout could not be fingerprinted ($PRIMARY_UNREADABLE), so the $1 phase has no tripwire baseline and is not accepted; repair it and start the phase again."
  fi
  return "$rc"
}

# --- reuse of an identical tree (sweep and hunt only) --------------------------------------------
# The one 'reuse:' line each phase prints, also kept in <phase>.reuse-line so `paths` can count.
record_reuse_line() {  # $1 = phase, $2 = the line
  printf '%s\n' "$2" > "$RUN_DIR/$1.reuse-line" \
    || die 2 "could not record the $1 reuse line in $RUN_DIR."
  printf '%s\n' "$2" >&2 || true
}

# Decide whether $1 (sweep|hunt) can be reused. Sets REUSE_STATE (hit|miss), REUSE_IDENTITY,
# REUSE_RUN (the producing run on a hit), REUSE_REASON (on a miss) and REUSE_LAPSED (the best run
# that was accepted once and no longer is). Only a run that completed arbitration is a candidate; a
# never-accepted attempt is ignored, never a lapse. For hunt, the producing run must have the same
# --no-sweep mode and, when the sweep is enabled, the same accepted sweep artifact, because a hunt
# only verifies the sweep report it actually read.
reuse_lookup() {  # $1 = phase
  local phase="$1" rundir name base head spec ns prefix cur_ident cur_prefix date
  local saw_run=0 saw_tree=0 saw_identity=0 saw_accepted=0 saw_local_blocked=0
  local best_hit="" best_date="" best_name="" best_lapsed="" lapsed_date="" lapsed_name=""
  REUSE_STATE=miss REUSE_IDENTITY="" REUSE_RUN="" REUSE_REASON="" REUSE_LAPSED=""
  cur_ident="$(reuse_identity "$BASE_SHA" "$HEAD_SHA" "$SPEC_SHA")" || { REUSE_REASON="identity mismatch"; return 0; }
  cur_prefix="${cur_ident%-*}"
  for rundir in "$OUT_BASE"/runs/*; do
    [ -d "$rundir" ] || continue
    [ "$(abspath "$rundir")" = "$RUN_DIR" ] && continue
    name="$(basename -- "$rundir")"
    [[ "$name" =~ $RUN_NAME_RE ]] || continue
    base="${BASH_REMATCH[1]}"; head="${BASH_REMATCH[2]}"
    git rev-parse --verify -q "${head}^{commit}" >/dev/null || continue
    # A run whose hunt plan is sharded never wrote one unsharded hunt artifact, so it can donate its
    # sweep but can neither donate a hunt nor read as a lapsed hunt producer. It is excluded before
    # either the live-stamp or the historical-lapse classification can select it.
    if [ "$phase" = "hunt" ] && [ -f "$rundir/hunt.shards" ]; then continue; fi
    prefix="$(tree_prefix_of "$base" "$head")" || continue
    saw_run=1
    [ "$prefix" = "$cur_prefix" ] || continue
    # A producer whose reuse chain depends on this very run would be invalidated by replacing it; walk
    # the producer's whole arbitration dependency graph, not only the phase it would donate.
    if provenance_includes "$rundir" arbitrate "$(basename -- "$RUN_DIR")"; then continue; fi
    spec="$(run_field "$rundir" spec)" || spec=""
    if [ -z "$spec" ]; then
      # A preflight re-run can discard every live model stamp. History is then the only evidence,
      # and a mode-incompatible producer never blocks a phase it could not donate.
      hist_ns="$(run_log_no_sweep "$rundir" "$head" "$SPEC_SHA")" || hist_ns=0
      if [ "$phase" = "sweep" ] && [ "$hist_ns" -eq 1 ]; then continue; fi
      if [ "$phase" = "hunt" ] && [ "$hist_ns" != "$NO_SWEEP" ]; then continue; fi
      if ! run_was_accepted "$rundir" "$head" "$SPEC_SHA"; then continue; fi
      saw_tree=1; saw_identity=1; saw_accepted=1
      date="$(git show -s --format=%ct "$head" 2>/dev/null)" || continue
      if [ -z "$best_lapsed" ] || [ "$date" -gt "$lapsed_date" ] \
        || { [ "$date" -eq "$lapsed_date" ] && name_greater "$name" "$lapsed_name"; }; then
        best_lapsed="$rundir"; lapsed_date="$date"; lapsed_name="$name"
      fi
      continue
    fi
    saw_tree=1
    if [ "$spec" != "$SPEC_SHA" ]; then
      # Live stamps for another spec must not hide this spec's recorded acceptance: a producer that
      # was accepted for this spec and no longer is was a lapse, not a spec mismatch.
      if run_was_accepted "$rundir" "$head" "$SPEC_SHA"; then
        hist_ns="$(run_log_no_sweep "$rundir" "$head" "$SPEC_SHA")" || hist_ns=0
        if [ "$phase" = "sweep" ] && [ "$hist_ns" -eq 1 ]; then continue; fi
        if [ "$phase" = "hunt" ] && [ "$hist_ns" != "$NO_SWEEP" ]; then continue; fi
        saw_identity=1; saw_accepted=1
        date="$(git show -s --format=%ct "$head" 2>/dev/null)" || continue
        if [ -z "$best_lapsed" ] || [ "$date" -gt "$lapsed_date" ] \
          || { [ "$date" -eq "$lapsed_date" ] && name_greater "$name" "$lapsed_name"; }; then
          best_lapsed="$rundir"; lapsed_date="$date"; lapsed_name="$name"
        fi
      fi
      continue
    fi
    saw_identity=1
    ns="$(run_field "$rundir" no_sweep)" || ns=0
    # A disabled or differently configured phase is not a source, and its producer never blocks this
    # phase as a lapse (a --no-sweep producer could never donate a sweep or a sweep-backed hunt).
    if [ "$phase" = "sweep" ] && [ "$ns" -eq 1 ]; then continue; fi
    if [ "$phase" = "hunt" ] && [ "$ns" != "$NO_SWEEP" ]; then continue; fi
    local accepted_run=0 phase_ok=0 was_accepted=0 lapse_candidate=0 eligible=1
    if phase_accepted_in_run "$rundir" "$base" "$head" "$spec" "$ns" arbitrate; then accepted_run=1; fi
    if phase_accepted_in_run "$rundir" "$base" "$head" "$spec" "$ns" "$phase"; then phase_ok=1; fi
    was_accepted="$accepted_run"
    if [ "$was_accepted" -eq 0 ] && run_was_accepted "$rundir" "$head" "$spec"; then was_accepted=1; fi
    [ "$was_accepted" -eq 1 ] && saw_accepted=1
    # A producer that was accepted once and now fails its own run or phase is a lapse; a never
    # accepted attempt is ignored, so it can never block a fresh gate at the same tree.
    if [ "$was_accepted" -eq 1 ] && { [ "$accepted_run" -eq 0 ] || [ "$phase_ok" -eq 0 ]; }; then
      lapse_candidate=1
    fi
    if [ "$phase" = "hunt" ] && [ "$NO_SWEEP" -eq 0 ]; then
      if [ -f "$rundir/$(artifact_name sweep)" ] && [ -f "$RUN_DIR/$(artifact_name sweep)" ]; then
        if [ "$(sha_of "$rundir/$(artifact_name sweep)")" != "$(sha_of "$RUN_DIR/$(artifact_name sweep)")" ]; then
          eligible=0; saw_local_blocked=1
        fi
      else
        # The donor matches but this run cannot use it yet: that is not a lapsed donor.
        eligible=0; saw_local_blocked=1
      fi
    fi
    date="$(git show -s --format=%ct "$head" 2>/dev/null)" || continue
    if [ "$eligible" -eq 1 ] && [ "$accepted_run" -eq 1 ] && [ "$phase_ok" -eq 1 ]; then
      if [ -z "$best_hit" ] || [ "$date" -gt "$best_date" ] \
        || { [ "$date" -eq "$best_date" ] && name_greater "$name" "$best_name"; }; then
        best_hit="$rundir"; best_date="$date"; best_name="$name"
      fi
    elif [ "$lapse_candidate" -eq 1 ]; then
      if [ -z "$best_lapsed" ] || [ "$date" -gt "$lapsed_date" ] \
        || { [ "$date" -eq "$lapsed_date" ] && name_greater "$name" "$lapsed_name"; }; then
        best_lapsed="$rundir"; lapsed_date="$date"; lapsed_name="$name"
      fi
    fi
  done
  if [ -n "$best_hit" ]; then
    REUSE_STATE=hit; REUSE_RUN="$best_hit"; REUSE_IDENTITY="$cur_ident"
  elif [ -n "$best_lapsed" ]; then
    REUSE_REASON="acceptance lapsed"; REUSE_LAPSED="$best_lapsed"
  elif [ "$saw_local_blocked" -eq 1 ]; then
    REUSE_REASON="no accepted run"
  elif [ "$saw_accepted" -eq 1 ]; then
    REUSE_REASON="identity mismatch"
  elif [ "$saw_identity" -eq 1 ]; then
    REUSE_REASON="no accepted run"
  elif [ "$saw_tree" -eq 1 ]; then
    REUSE_REASON="spec mismatch"
  elif [ "$saw_run" -eq 1 ]; then
    REUSE_REASON="identity mismatch"
  else
    REUSE_REASON="no accepted run"
  fi
}

# Accept the producing run's artifact for this run, without accept_phase and without a launch marker.
# Every write is checked: this runs inside a conditional, where Bash errexit is disabled.
reuse_accept() {  # $1 = phase, $2 = producing run dir, $3 = identity
  local phase="$1" src="$2" ident="$3" art
  art="$(artifact_for "$phase")"
  rm -f -- "$art" "$art.stamp" "$RUN_DIR/$phase.dossier" "$RUN_DIR/$phase.launch" \
    "$RUN_DIR/$phase.binding" "$RUN_DIR/$phase.primary" "$RUN_DIR/$phase.reuse" \
    "$RUN_DIR/$phase-agent.err" "$RUN_DIR/$phase-agent.log"
  invalidate_downstream "$phase"
  cp -- "$src/$(artifact_name "$phase")" "$art" \
    || die 15 "could not copy the reused $phase artifact from $src."
  printf 'identity=%s\nrun=%s\n' "$ident" "$(basename -- "$src")" > "$RUN_DIR/$phase.reuse" \
    || die 15 "could not record the reused $phase provenance in $RUN_DIR."
  bind_phase "$phase" || die 15 "could not bind the reused $phase inputs in $RUN_DIR."
  stamp "$phase" || die 15 "could not stamp the reused $phase artifact $art."
  # No dossier was written for this phase, so it records zero newly reviewed bytes; the size log
  # still counts it (a zero-byte sidecar, atomically written) so a reused run has a total. Its
  # path= names the producing dossier when that sidecar exists, so an external consumer can follow it.
  local prod_path="" tmp_side=""
  if [ -f "$src/$phase.dossier" ]; then
    prod_path="$(sed -n 's/^path=//p' "$src/$phase.dossier" | head -n 1)"
  fi
  if tmp_side="$(mktemp -p "$RUN_DIR" "$phase.dossier.tmp.XXXXXX")" \
    && printf 'path=%s\nbytes=0\n' "$prod_path" > "$tmp_side" \
    && mv -f -- "$tmp_side" "$RUN_DIR/$phase.dossier"; then
    :
  else
    [ -n "$tmp_side" ] && rm -f -- "$tmp_side"
    echo "WARNING: could not record the reused $phase size sidecar in $RUN_DIR" >&2
  fi
  write_dossier_sizes
  echo "Phase $phase reused -> $art" >&2
}

# Undo a reuse that did not end accepted: the copy, its stamp, its provenance and its state files, so
# `paths` never reports a reuse that did not happen. Reached only when the producer changes between
# the lookup and the post-copy acceptance check (a race), so no deterministic test reaches it; to
# exercise it, mutate the producer during the copy.
rollback_reuse() {  # $1 = phase
  local art key; art="$(artifact_for "$1")"; key="$(state_key "$1")"
  rm -f -- "$art" "$art.stamp" "$RUN_DIR/$key.reuse" "$RUN_DIR/$key.dossier" \
    "$RUN_DIR/$key.binding" "$RUN_DIR/$key.primary"
  write_dossier_sizes
}

# The run path's reuse attempt: prints exactly one reuse line and returns 0 on a hit. The hit line
# is written only after the copied artifact is accepted, so `paths` never counts a hit that did not
# happen. A hit blocked by this run's own missing predecessor is reported as a miss and refused at
# exit 13; a producing run whose acceptance lapsed is refused at exit 13 naming that run.
try_reuse() {  # $1 = phase (sweep|hunt)
  local phase="$1"
  reuse_lookup "$phase"
  if [ "$REUSE_STATE" = "hit" ]; then
    if predecessors_ok "$phase"; then
      reuse_accept "$phase" "$REUSE_RUN" "$REUSE_IDENTITY" \
        || die 15 "the $phase reuse from run $(basename -- "$REUSE_RUN") was not accepted."
      accepted "$phase" || {
        rollback_reuse "$phase"
        record_reuse_line "$phase" "reuse: miss reason=acceptance lapsed"
        die 13 "the reused $phase artifact from run $(basename -- "$REUSE_RUN") would not be accepted in this run; its producer chain is invalid after the replacement."
      }
      record_reuse_line "$phase" "reuse: hit $REUSE_IDENTITY from run $(basename -- "$REUSE_RUN")"
      return 0
    fi
    record_reuse_line "$phase" "reuse: miss reason=no accepted run"
    require_predecessors "$phase"   # exits 13 naming the missing predecessor
  fi
  record_reuse_line "$phase" "reuse: miss reason=$REUSE_REASON"
  if [ "$REUSE_REASON" = "acceptance lapsed" ]; then
    die 13 "the $phase phase cannot reuse run $(basename -- "$REUSE_LAPSED"): that run was accepted once and no longer accepts the copied bytes; repair that run or gate a new head."
  fi
  return 1
}

# The config part of primary_state, for one file: argv is the file's label (config or
# config.worktree) and the checked-out branch (`branch:<name>`, or `detached`); stdin is that file's
# `git config --no-includes --null --list` output, so git's own parser has already canonicalized
# section and key names to lower case (subsection names keep their case) and dropped formatting,
# comments and quoting. Prints one `config-key <label> <sha256> <shown key>` line per distinct key,
# sorted by key, so reordering independent keys changes nothing; the hash covers that key's values in
# the order git reads them, because for a repeated key the last value is the one git uses. Only a
# hash is kept, never a value. A subsection can carry a credential too (`url.<base>.insteadOf`,
# `remote.<url>.url`), so a subsection made of anything but letters, digits and `._/-` is shown as
# `<sha256:...>` both in the snapshot and in a diagnostic. In the shared config only, leaves out
# exactly `branch.<name>.*` where <name> is not the checked-out branch, and nothing on a detached
# HEAD (SKL-147): the primary checkout's own config.worktree is never written by a sibling, so all
# of it is compared. `read` returns 1 at the end of the here-document: that is how it ends.
IFS= read -r -d '' CONFIG_KEYS_PY <<'PYEOF' || true
import hashlib
import re

label = os.fsencode(sys.argv[1])
head = os.fsencode(sys.argv[2])
checked_out = head[len(b"branch:"):] if head.startswith(b"branch:") and label == b"config" else None
SAFE = re.compile(rb"[A-Za-z0-9_./-]+")


def shown(key):
    if key.count(b".") < 2:
        return key
    section, rest = key.split(b".", 1)
    subsection, _, variable = rest.rpartition(b".")
    if SAFE.fullmatch(subsection):
        return key
    return section + b".<sha256:" + hashlib.sha256(subsection).hexdigest()[:16].encode() + b">." + variable


values = {}
for record in sys.stdin.buffer.read().split(b"\0")[:-1]:
    key, has_value, value = record.partition(b"\n")
    if checked_out is not None and key.startswith(b"branch.") and key.count(b".") >= 2:
        if key[len(b"branch."):key.rindex(b".")] != checked_out:
            continue
    token = b"=" + value if has_value else b"!"
    values.setdefault(shown(key), []).append(hashlib.sha256(token).digest())
lines = []
for key in sorted(values):
    digest = hashlib.sha256(b"".join(values[key])).hexdigest().encode()
    lines.append(b"config-key " + label + b" " + digest + b" " + escape(key, force=True) + b"\n")
sys.stdout.buffer.write(b"".join(lines))
PYEOF

# The config part of a changed primary_state, as the one sentence a phase failure appends: argv is
# the baseline and the current fingerprint. Names each added, removed or changed key, and each
# config file created, deleted or unreadable; never a value, because a value can carry a credential.
IFS= read -r -d '' CONFIG_DIFF_PY <<'PYEOF' || true
LABELS = (b"config", b"config.worktree")


def read_state(path):
    keys, files = {}, {}
    with open(path, "rb") as fh:
        for line in fh.read().split(b"\n"):
            if line.startswith(b"config-key "):
                _, label, digest, key = line.split(b" ", 3)
                keys.setdefault(label, {}).setdefault(key, []).append(digest)
                continue
            parts = line.split(b" ")
            if len(parts) == 2 and parts[0] in LABELS and parts[1] in (b"absent", b"present", b"unreadable"):
                files.setdefault(parts[0], set()).add(parts[1])
    return keys, files


before_keys, before_files = read_state(sys.argv[1])
after_keys, after_files = read_state(sys.argv[2])
notes = []
for label in LABELS:
    was, now = before_files.get(label, set()), after_files.get(label, set())
    name = label.decode()
    if b"unreadable" in now:
        notes.append(name + " could not be parsed by git")
    elif b"absent" in was and b"present" in now:
        notes.append(name + " was created")
    elif b"present" in was and b"absent" in now:
        notes.append(name + " was deleted")
    old, new = before_keys.get(label, {}), after_keys.get(label, {})
    for verb, keys in (("added", sorted(set(new) - set(old))),
                       ("removed", sorted(set(old) - set(new))),
                       ("changed", sorted(k for k in set(old) & set(new) if old[k] != new[k]))):
        if keys:
            notes.append("%s %s %s" % (name, verb, ", ".join(k.decode() for k in keys)))
if notes:
    print(" Git config changes (key names only; values are never shown): %s." % "; ".join(notes))
PYEOF

# A tripwire fingerprint of the primary checkout: HEAD and the ref it names, status (untracked
# included), the content diff, the config keys of the shared git dir's config and of the primary
# checkout's own config.worktree, and the default and effective (core.hooksPath) hooks dirs. Not
# ignored files. The config is read by git's own parser without include expansion (CONFIG_KEYS_PY),
# so an include.* or includeIf.* key is itself fingerprinted but the files it names are not.
# Excluded set (SKL-147): every worktree of a repository shares one config, and a sibling session's
# ordinary commands (`git push -u`, `git checkout -b x origin/x`, `gh pr checkout`, branch cleanup)
# add and remove `branch.<name>.*` entries in it, so those keys are left out for every <name> that is
# not the branch checked out here when the baseline is taken; on a detached HEAD nothing is left out.
# Every other key, the checked-out branch's own `branch.<name>.*` included, is compared in full.
# Residual risks: a change to another branch's upstream or push remote is not detected, the content
# of an include.path target is not fingerprinted, and a sibling's write to any other key (user.*,
# gpg.*, remote.*, credential.*) during a phase still fails it. Every component must be read: when
# git cannot read HEAD, status, the diff, the hooks dirs, or parse config or config.worktree, the
# component is marked unreadable, PRIMARY_UNREADABLE names it, and the function returns 3, so the
# caller fails closed; an unparseable config is never the same outcome as an absent or empty one.
# Git's own error text is discarded rather than forwarded, because it can quote a config value, and
# a hooks dir is recorded by the hash of its path, because core.hooksPath is itself a config value.
COMMON_DIR="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)"
WORKTREE_CONFIG="$(git -C "$ROOT" rev-parse --path-format=absolute --git-path config.worktree)"
PRIMARY_STATE_FORMAT="primary-state v3"
PRIMARY_UNREADABLE=""
primary_unreadable() { PRIMARY_UNREADABLE="${PRIMARY_UNREADABLE:+$PRIMARY_UNREADABLE, }$1"; }
primary_state() {
  local head_ref branch_spec=detached f path out rc d hooks="" i=0
  PRIMARY_UNREADABLE=""
  echo "$PRIMARY_STATE_FORMAT"
  if out="$(git -C "$ROOT" rev-parse --verify -q HEAD 2>/dev/null)"; then
    echo "$out"
  else
    echo "head unreadable"; primary_unreadable "HEAD"
  fi
  rc=0; head_ref="$(git -C "$ROOT" symbolic-ref -q HEAD 2>/dev/null)" || rc=$?
  if [ "$rc" -eq 0 ] || [ "$rc" -eq 1 ]; then
    [ "$rc" -eq 0 ] || head_ref=""
    echo "head-ref ${head_ref:-detached}"
    case "$head_ref" in refs/heads/?*) branch_spec="branch:${head_ref#refs/heads/}" ;; esac
  else
    echo "head-ref unreadable"; primary_unreadable "the branch HEAD names"
  fi
  if out="$(git -C "$ROOT" status --porcelain --untracked-files=all 2>/dev/null)"; then
    printf 'status %s\n' "$(printf '%s' "$out" | sha256sum)"
  else
    echo "status unreadable"; primary_unreadable "status"
  fi
  if out="$(git -C "$ROOT" diff --no-ext-diff --binary HEAD 2>/dev/null | sha256sum)"; then
    echo "diff $out"
  else
    echo "diff unreadable"; primary_unreadable "the diff"
  fi
  for f in config config.worktree; do
    path="$COMMON_DIR/config"
    if [ "$f" = "config.worktree" ]; then path="$WORKTREE_CONFIG"; fi
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then echo "$f absent"; continue; fi
    echo "$f present"
    if ! (cd / && git config --file "$path" --no-includes --null --list 2>/dev/null) \
      | python3 -I -c "$PATH_ESCAPE_PY$CONFIG_KEYS_PY" "$f" "$branch_spec"; then
      echo "$f unreadable"; primary_unreadable "$f (git could not parse $path)"
    fi
  done
  # The default hooks dir and the effective one (core.hooksPath may point anywhere).
  if hooks="$(git -C "$ROOT" rev-parse --path-format=absolute --git-path hooks 2>/dev/null)"; then
    for d in "$COMMON_DIR/hooks" "$hooks"; do
      i=$((i + 1))
      printf 'hooks-dir %s %s ' "$i" "$(printf '%s' "$d" | sha256sum | cut -d' ' -f1)"
      if [ ! -d "$d" ]; then
        echo absent
      elif ! out="$( (cd "$d" && find . -printf '%y %m %p\n' | LC_ALL=C sort \
          && find . -type f -exec sha256sum {} + | LC_ALL=C sort) 2>/dev/null | sha256sum)"; then
        echo unreadable; primary_unreadable "hooks dir $i"
      else
        echo "$out"
      fi
    done
  else
    echo "hooks-dir unreadable"; primary_unreadable "the effective hooks dir"
  fi
  [ -z "$PRIMARY_UNREADABLE" ] || return 3
}

# Has the primary checkout changed since the baseline bound for state key $1? Returns 0 when it has,
# or when it cannot be fingerprinted now, and sets PRIMARY_CHANGES to the sentences a failure
# appends (empty when nothing it can name changed); returns 1 when it is unchanged. The comparison
# snapshot has a name of its own per invocation, so two records of one phase never share it.
primary_changed() {  # $1 = state key
  local base="$RUN_DIR/$1.primary" now rc=0
  PRIMARY_CHANGES=""
  now="$(mktemp "$RUN_DIR/$1.primary-now.XXXXXX")" || return 0
  primary_state > "$now" || rc=$?
  if [ "$rc" -eq 0 ] && cmp -s -- "$base" "$now"; then
    rm -f -- "$now"
    return 1
  fi
  PRIMARY_CHANGES="$(python3 -I -c "$PATH_ESCAPE_PY$CONFIG_DIFF_PY" "$base" "$now" 2>/dev/null)" \
    || PRIMARY_CHANGES=""
  if [ "$rc" -ne 0 ]; then
    PRIMARY_CHANGES=" It could not be fingerprinted now: $PRIMARY_UNREADABLE.$PRIMARY_CHANGES"
  fi
  rm -f -- "$now"
  return 0
}

# Does an agent's stderr log ($1) show a sandbox start-up error? The log also carries whatever the
# agent echoes while it reads files, specs and diffs (SKL-127), and the skills' own text quotes these
# markers, so this is a line-shape heuristic, not a source identifier. A marker counts only at the
# start of a line or right after a carriage return (a progress line rewritten in place), after
# optional whitespace and terminal escape sequences (CSI, colour included, and OSC), optionally
# followed by one `<word>: ` tool prefix (the word starts with a letter or digit, so a `-`/`+` diff
# line is never read as a prefix) and more whitespace or escape sequences, so `codex: bwrap: `
# trips with or without colour. A marker quoted mid-line does not trip it. Two accepted limits of
# the line shape: (a) a real error wrapped in more than one prefix (a timestamp, a log level,
# `[pid] `, `error: ...: `) is missed; (b) echoed text already in the shape (an indented error
# example, a `Note: ` line, a diff context line) still marks the phase blind, which fails safe:
# the phase is retried. A real wrapper form seen in the wild gets its own bug and fixture.
# Brackets are written as [[] and [\] because \[ and \\ are undefined inside POSIX ERE brackets;
# LC_ALL=C keeps the byte ranges of the CSI grammar locale-independent.
sandbox_error_in() {
  local esc=$'\e' cr=$'\r' bel=$'\a'
  local escseq="(${esc}[[][0-?]*[ -/]*[@-~]|${esc}][^${bel}${esc}]*(${bel}|${esc}[\\]))"
  local gap="([[:space:]]|${escseq})*"
  local lead="(^|${cr})${gap}([[:alnum:]][[:alnum:]_.-]*:[[:space:]]${gap})?"
  LC_ALL=C grep -qiE "${lead}(bwrap: |sandbox (failed|denied|could not)|Failed to make .* Permission denied)" -- "$1"
}

accept_phase() {  # $1 = phase, $2 = stderr log or "": validate a freshly written artifact, then stamp it
  local art key launched expected marker_hex marker_ok dossier_hint line_hex plain_hex inputs
  art="$(artifact_for "$1")"; key="$(state_key "$1")"
  # The recovery hint names the selection this invocation carries, so following it recreates the
  # dossier the caller is trying to record.
  dossier_hint="dossier $1"
  if [ "$1" = "hunt" ] && [ "$SHARD_SET" -eq 1 ]; then
    dossier_hint="dossier hunt --shard $SHARD_K/$SHARD_N"
  fi
  # The hunt binds one input no other phase does: the identity of its emitted prompt (SKL-406).
  inputs="spec, --shard, --no-sweep or a predecessor artifact"
  if [ "$1" = "hunt" ]; then inputs="spec, --shard, --no-sweep, the hunt prompt or a predecessor artifact"; fi
  [ -f "$RUN_DIR/$key.launch" ] && [ -f "$RUN_DIR/$key.binding" ] && [ -f "$RUN_DIR/$key.primary" ] \
    || die 15 "no launch for $1 in this run (never started, discarded by a later re-run of an earlier phase, or an arbitration already accepted); write its dossier with '$dossier_hint' first."
  # `--shard 1/1` and an omitted flag share a binding byte for byte, so the hunt's launch carries the
  # exact selection the dossier was written for: a record must repeat it exactly. The marker is the
  # one selection line the launcher writes, with or without its trailing newline; anything else - a
  # second line, a NUL, a K > N, an unreadable or oversized file - is unusable state, never a
  # selection and never a changed input. Both reads are byte-bounded by a marker-reader limit (a
  # 96-byte read, so the whole marker is at most 95 bytes and a selection line at most 94 bytes plus
  # its newline, far above any selection this launcher writes), and the comparison is exact in hex,
  # so the check never reads a whole file and can never forge a diagnosis line.
  #
  # The marker's usability is settled before the binding comparison, so exit 13 is reached only with
  # a launch that records a selection; an empty, unreadable or malformed marker is exit 15 even when
  # the inputs changed too, exactly as the header and SKILL.md describe. The selection comparison
  # itself waits until the report exists and is fresh, so a missing or stale report is never reported
  # as a selection problem.
  launched=""
  if [ "$1" = "hunt" ]; then
    marker_ok=0
    marker_hex=""
    line_hex=""
    plain_hex=""
    # An empty launch is the state a pre-release dossier and a truncated file share, and it is not a
    # reader fault: name it as the missing selection it is, so the operator re-writes the dossier.
    if [ ! -s "$RUN_DIR/$key.launch" ]; then
      die 15 "the hunt launch marker $RUN_DIR/$key.launch is missing or empty, so the dossier's selection was never recorded; start the hunt phase again with '$dossier_hint'."
    fi
    # A reader or encoder failure is unusable state, never an empty marker: two empty encodings must
    # never compare equal and let a malformed marker through.
    if ! marker_hex="$(head -c 96 -- "$RUN_DIR/$key.launch" 2>/dev/null | od -An -v -tx1 | tr -d ' \n')" \
      || [ -z "$marker_hex" ]; then
      die 15 "the hunt launch marker $RUN_DIR/$key.launch cannot be read (marker reader failed); start the hunt phase again with '$dossier_hint'."
    fi
    launched="$(head -c 95 -- "$RUN_DIR/$key.launch" 2>/dev/null | head -n 1)" || launched=""
    if [ -n "$launched" ]; then
      line_hex="$(printf '%s\n' "$launched" | od -An -v -tx1 | tr -d ' \n')" || line_hex=""
      plain_hex="$(printf '%s' "$launched" | od -An -v -tx1 | tr -d ' \n')" || plain_hex=""
    fi
    # 96 bytes or more is over the reader's limit: overflow is refused before it is classified.
    if [ -n "$line_hex" ] && [ -n "$plain_hex" ] && [ "${#marker_hex}" -lt 192 ] \
      && { [ "$marker_hex" = "$line_hex" ] || [ "$marker_hex" = "$plain_hex" ]; }; then
      case "$launched" in
        shard=none) marker_ok=1 ;;
        shard=[1-9]*)
          if [[ "$launched" =~ ^shard=([1-9][0-9]*)/([1-9][0-9]*)$ ]] \
            && dec_le "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"; then marker_ok=1; fi ;;
      esac
    fi
    if [ "$marker_ok" -eq 0 ]; then
      die 15 "the hunt launch marker $RUN_DIR/$key.launch is missing, empty, unreadable or not exactly the one selection line the launcher wrote; start the hunt phase again with '$dossier_hint'."
    fi
  fi
  if [ "$(cat -- "$RUN_DIR/$key.binding")" != "$(binding_text "$1")" ]; then
    die 13 "the $1 inputs changed since its dossier was written ($inputs); start the $1 phase again with '$dossier_hint'."
  fi
  [ -s "$art" ] || die 15 "the $1 agent produced no report ($art is missing or empty)."
  if [ "$RUN_DIR/$key.launch" -nt "$art" ]; then
    die 15 "$art is older than this $1 launch; it was not written by this run."
  fi
  if [ "$1" = "hunt" ]; then
    expected="$(launch_text "$1")"
    if [ "$launched" != "$expected" ]; then
      die 13 "the hunt launch records '$launched' but this record invocation selects '$expected'; record the dossier's selection (--shard K/N, or no --shard with ADVERSARIAL_SHARD unset when it recorded shard=none), or start the hunt phase again with '$dossier_hint'."
    fi
  fi
  # A reviewer whose sandbox could not start reads nothing yet may still exit 0: never a false clean.
  # Sandbox errors are looked for only in the agent's own stderr; the report may quote such text.
  if [ -n "$2" ] && [ -f "$2" ] && sandbox_error_in "$2"; then
    die 17 "the $1 agent ran blind (sandbox error on its stderr, see $2); treat this phase as failed, not clean."
  fi
  # The report must positively attest that the review ran.
  local first; first="$(head -n 1 -- "$art" | tr -d '\r' | sed 's/[[:space:]]*$//')"
  if [ "$first" != "REVIEW-RAN: yes" ]; then
    die 17 "the $1 report does not start with 'REVIEW-RAN: yes' (first line: '${first:0:120}'); treat this phase as failed, not clean."
  fi
  # The agent must not have touched the primary checkout. A baseline in an older format is never
  # compared with this one: it would differ in every line and name every config key as added.
  if [ "$(head -n 1 -- "$RUN_DIR/$key.primary")" != "$PRIMARY_STATE_FORMAT" ]; then
    die 15 "the $1 primary-checkout baseline $RUN_DIR/$key.primary was written by an older version of this script; start the $1 phase again with '$dossier_hint'."
  fi
  if primary_changed "$key"; then
    die 18 "the primary checkout ($ROOT) changed while the $1 agent ran; this phase is not accepted. Inspect 'git status' there.$PRIMARY_CHANGES"
  fi
  if [ "$1" = "arbitrate" ]; then
    stamp_and_retain_arbitration
  else
    stamp "$1"
  fi
}

# Arbitration identity and retention (see "Arbiter identity and retention" in the header). This
# writes the three identity lines after the first line and prepares the stamp, then publishes an
# immutable copy and puts the stamp in place as one step, so a phase is accepted exactly when its
# copy is retained. The launch is consumed for the transaction, so one dossier accepts one
# arbitration and recording it again fails (exit 15). Until publishing starts, any failure or signal
# restores the report as the agent wrote it and the launch, with no stamp, so the phase is not
# accepted and a retried `record` starts from the same report. Once publishing starts, signals are
# ignored (child processes inherit that) for the rest of the transaction, which runs in its own child
# (accept_in_child); a stamp that cannot be put in place removes the copy just published.
# The retained path goes to fd 3, which each caller points at the script's own stderr.
ARBITRATION_ROUNDS="$COMMON_DIR/adversarial-pipeline/arbitration-rounds"
ARB_SIGNALS="INT TERM HUP QUIT USR1 USR2"
ARB_ART="" ARB_LAUNCH="" ARB_CONSUMED="" ARB_ORIGINAL="" ARB_SAVED=0 ARB_HEADED="" ARB_STAMP_NEW=""
arbitration_rollback() {
  local f
  for f in "$ARB_HEADED" "$ARB_STAMP_NEW"; do
    if [ -n "$f" ]; then rm -f -- "$f"; fi
  done
  if [ "$ARB_SAVED" -eq 1 ]; then
    mv -f -- "$ARB_ORIGINAL" "$ARB_ART" || echo "WARNING: could not restore $ARB_ART as the agent wrote it" >&2
  elif [ -n "$ARB_ORIGINAL" ]; then
    rm -f -- "$ARB_ORIGINAL"   # a partial save is never restored over the report
  fi
  if [ -f "$ARB_CONSUMED" ]; then
    mv -f -- "$ARB_CONSUMED" "$ARB_LAUNCH" || echo "WARNING: could not restore the arbitrate launch" >&2
  fi
}
stamp_and_retain_arbitration() {
  local dest
  ARB_ART="$(artifact_for arbitrate)"
  ARB_LAUNCH="$RUN_DIR/arbitrate.launch"
  ARB_CONSUMED="$RUN_DIR/arbitrate.launch.accepting"
  ARB_ORIGINAL="" ARB_SAVED=0 ARB_HEADED="" ARB_STAMP_NEW=""
  # The shared check tolerates trailing whitespace and a CR; the identity block follows a first line
  # that is exactly 'REVIEW-RAN: yes', compared byte for byte (a shell variable would drop a NUL), so
  # anything else fails here, before anything is written.
  if ! head -n 1 -- "$ARB_ART" | cmp -s - <(printf 'REVIEW-RAN: yes\n') \
    && ! cmp -s -- "$ARB_ART" <(printf 'REVIEW-RAN: yes'); then
    die 17 "the arbitrate report's first line is not exactly 'REVIEW-RAN: yes' (trailing whitespace or a CR included); nothing was written or retained, and the phase is not accepted."
  fi
  # From the first change on, a signal rolls the transaction back.
  trap 'arbitration_rollback; exit 130' INT
  trap 'arbitration_rollback; exit 143' TERM
  trap 'arbitration_rollback; exit 129' HUP
  trap 'arbitration_rollback; exit 131' QUIT
  trap 'arbitration_rollback; exit 138' USR1
  trap 'arbitration_rollback; exit 140' USR2
  if ! ARB_ORIGINAL="$(mktemp -p "$RUN_DIR" arbitrate-original.XXXXXX)" \
    || ! cp -p -- "$ARB_ART" "$ARB_ORIGINAL" \
    || ! ARB_SAVED=1 \
    || ! mv -f -- "$ARB_LAUNCH" "$ARB_CONSUMED"; then
    arbitration_rollback
    die 21 "could not save the arbitration report before writing its identity lines; nothing was written or retained."
  fi
  if ! ARB_HEADED="$(mktemp -p "$RUN_DIR" arbitrate-headed.XXXXXX)" \
    || ! { printf 'REVIEW-RAN: yes\nARBITER-AGENT: %s\nARBITER-MODEL: %s\nARBITER-HEAD: %s\n' \
             "${ARBITER_AGENT:-not-supplied}" "${MODEL:-not-supplied}" "$HEAD_SHA" \
           && tail -n +2 -- "$ARB_ART"; } > "$ARB_HEADED" \
    || ! mv -f -- "$ARB_HEADED" "$ARB_ART"; then
    arbitration_rollback
    die 21 "could not write the arbiter identity lines into $ARB_ART; the phase is not accepted."
  fi
  ARB_HEADED=""
  if ! ARB_STAMP_NEW="$(mktemp -p "$RUN_DIR" arbitrate-stamp.XXXXXX)" \
    || ! stamp_text arbitrate > "$ARB_STAMP_NEW"; then
    arbitration_rollback
    die 21 "could not prepare the arbitration stamp; nothing was retained, and the phase is not accepted."
  fi
  # shellcheck disable=SC2086 # the signal list is meant to split
  trap '' $ARB_SIGNALS
  if ! dest="$(retain_arbitration "$ARB_ART")"; then
    arbitration_rollback
    die 21 "could not retain the accepted arbitration report under $ARBITRATION_ROUNDS; the phase is not accepted."
  fi
  # The stamp is the single acceptance commit point. The per-run history line is written after it,
  # best effort: a later re-run preserves the stamp into the log before removing it, so a destructive
  # re-run cannot lose the history even when this write was interrupted.
  # -T: a directory at the stamp path fails here instead of receiving the stamp.
  if ! mv -fT -- "$ARB_STAMP_NEW" "$ARB_ART.stamp"; then
    rm -f -- "$dest" || echo "WARNING: could not remove $dest, published for an arbitration that was not accepted" >&2
    arbitration_rollback
    die 21 "could not put the arbitration stamp in place; the copy published for it was removed, and the phase is not accepted."
  fi
  printf 'head=%s spec=%s no_sweep=%s report_sha12=%s\n' \
    "$HEAD_SHA" "$SPEC_SHA" "$NO_SWEEP" "$(sha_of "$dest" | cut -c1-12)" \
    >> "$RUN_DIR/arbitrate.accepted.log" 2>/dev/null \
    || echo "WARNING: could not append to the per-run acceptance log in $RUN_DIR" >&2
  # Signals stay ignored to the end: the child exits right after this, and the phase is accepted.
  rm -f -- "$ARB_ORIGINAL" "$ARB_CONSUMED"
  printf 'Retained arbitration report -> %s\n' "$dest" >&3
}

# Runs accept_phase in a child and waits for it. A signal this shell receives meanwhile is forwarded
# to the child as TERM, so the child alone decides the outcome (an arbitration not yet publishing rolls
# back; one publishing completes). Returns the child's status, and sets ACCEPT_SIGNAL to the exit code
# of the signal that arrived (empty when none did). The caller reinstalls its own traps afterwards.
ACCEPT_PID="" ACCEPT_SIGNAL="" ACCEPT_INTERRUPTED=0
forward_to_accept() {  # $1 the exit code of the signal received
  ACCEPT_SIGNAL="$1"
  ACCEPT_INTERRUPTED=1
  if [ -n "$ACCEPT_PID" ]; then kill -TERM "$ACCEPT_PID" 2>/dev/null || true; fi
}
accept_in_child() {  # $1 phase, $2 the agent's stderr log or "", $3 the reason file for the child's stderr
  local rc
  ACCEPT_SIGNAL=""
  trap 'forward_to_accept 130' INT
  trap 'forward_to_accept 143' TERM
  trap 'forward_to_accept 129' HUP
  trap 'forward_to_accept 131' QUIT
  trap 'forward_to_accept 138' USR1
  trap 'forward_to_accept 140' USR2
  ( accept_phase "$1" "$2" ) 3>&2 2> "$3" &
  ACCEPT_PID=$!
  # A trapped signal ends `wait` early; wait again until the child's own status is in.
  while :; do
    ACCEPT_INTERRUPTED=0
    rc=0
    wait "$ACCEPT_PID" || rc=$?
    [ "$ACCEPT_INTERRUPTED" -eq 1 ] || break
  done
  ACCEPT_PID=""
  return "$rc"
}

# Publishes an immutable copy of $1 as round-<UTC timestamp>-<HEAD>-<sha12>-<n>.md: written to a
# temporary file in the retention directory, then hard-linked into place, which fails rather than
# overwrites when the name exists; on that failure the next <n> is tried. Prints the published path.
retain_arbitration() {
  local src="$1" ts sha12 tmp dest n=1
  mkdir -p -- "$ARBITRATION_ROUNDS" || return 1
  ts="$(date -u +%Y%m%dT%H%M%SZ)" && [ -n "$ts" ] || return 1
  sha12="$(sha_of "$src" | cut -c1-12)" && [ "${#sha12}" -eq 12 ] || return 1
  tmp="$(mktemp -p "$ARBITRATION_ROUNDS" .round-tmp.XXXXXX)" || return 1
  if ! cat -- "$src" > "$tmp" || ! chmod 0444 -- "$tmp"; then
    rm -f -- "$tmp"
    return 1
  fi
  while :; do
    dest="$ARBITRATION_ROUNDS/round-$ts-$HEAD_SHA-$sha12-$n.md"
    if ln -T -- "$tmp" "$dest" 2>/dev/null; then
      break
    fi
    if [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
      echo "ERROR: could not publish the retained arbitration report as $dest" >&2
      rm -f -- "$tmp"
      return 1
    fi
    n=$(( n + 1 ))
  done
  rm -f -- "$tmp" || echo "WARNING: could not remove the temporary file $tmp" >&2
  printf '%s\n' "$dest"
}

# The dossier and checkouts live outside .git: some agent runtimes refuse to read files under a
# repository's git dir, and some sandboxes make it read-only.
init_scratch() {  # sets SCRATCH (this run's directory) and SESSION_SCRATCH (the supplied one)
  if [ -z "$SCRATCH" ]; then
    SCRATCH="$(mktemp -d -t adversarial-scratch.XXXXXX)" || die 2 "could not create a scratch directory"
    SESSION_SCRATCH=""
  else
    # A supplied directory is the session's scratch directory (references/runtimes.md, Scratch
    # files): give this run its own directory inside it, so two runs never share dossier names.
    SESSION_SCRATCH="$SCRATCH"
    [ -w "$SESSION_SCRATCH" ] || die 2 "--scratch is not writable: $SESSION_SCRATCH"
    SCRATCH="$(mktemp -d -p "$SESSION_SCRATCH" run.XXXXXX)" \
      || die 2 "could not create a run directory inside --scratch $SESSION_SCRATCH"
  fi
}

# --- process control: one SIGKILL deadline per phase, over the whole process group -----------------
# Seconds between progress lines once the first one has been written; the contract is "at least
# every 30 seconds", and the first line comes one second in so a short phase still shows progress.
HEARTBEAT_SECONDS=10
POLL_SECONDS=0.2
DIAGNOSIS_LINES=40
PROBE_TAIL_LINES=20
# Provider failures worth failing a phase for before spending budget on it. Each alternative names
# the provider condition or the model it is about, so healthy output that merely contains a word
# like "unavailable" does not fail a phase; the probe's own output tail is surfaced verbatim, so a
# false positive is visible and cheap to correct.
PROVIDER_ERROR_RE='rate[ _-]?limit|too many requests|unauthori[sz]ed|authentication (failed|error|required)|invalid[ _-]?api[ _-]?key|(http|status)[^[:alpha:]]{0,8}(40[13]|429|5[0-9][0-9])|(http|status)[ _-]*code[^0-9]{0,3}(40[13]|429|5[0-9][0-9])|quota[ _-]?(exceeded|exhausted|reached)|resource[ _-]?exhausted|exceeded your (current )?quota|insufficient[ _-](funds|credit|credits|quota|balance)|credit[ _-]balance([ _-]+is)?[ _-]+(too[ _-]+low|low|empty|exhausted|insufficient|zero)|credit[ _-]balance[ _:-]*[$]?[ _-]*0([^.0-9]|$)|out of quota|credits? (are )?(exhausted|depleted)|service unavailable|model[ _-]?not[ _-]?found|unknown model|no such model|model[^.]*(not found|not available|unavailable|overloaded)'

# Runs a command line in its own process group under one SIGKILL deadline of that whole group, so a
# child the CLI leaves retrying cannot keep the phase alive. The deadline is our own, so a timeout
# is attributable from this path and never guessed from an exit code (a self-killed child also
# exits 137). Results: RUN_RC (the command's exit status), RUN_TIMED_OUT (1 when the deadline
# killed the group), RUN_ELAPSED (whole seconds).
#   $1 command line  $2 timeout seconds  $3 stdin path  $4 stdout path
#   $5 stderr path, or --combined to merge stderr into $4  $6 phase to heartbeat for ("" = none)
RUN_RC=0
RUN_TIMED_OUT=0
RUN_ELAPSED=0
GUARDED_PID=""
run_guarded() {
  local line="$1" secs="$2" stdin_path="$3" stdout_path="$4" stderr_path="$5" hb_phase="$6"
  local rcfile pid start elapsed next_hb rc_extra=""
  RUN_RC=0
  RUN_TIMED_OUT=0
  RUN_ELAPSED=0
  rcfile="$(mktemp -p "$RUN_DIR" run-status.XXXXXX)" \
    || fail_phase 2 "could not create a status file for the phase's guard in the run directory ($RUN_DIR)"
  rm -f -- "$rcfile"
  if [ "$stderr_path" = "--combined" ]; then rc_extra="2>&1"; fi
  start="$SECONDS"
  next_hb=1
  # Job control gives the background job its own process group, so the kill reaches every child.
  # The status is captured with `||` so `set -e` cannot abort the job before it records it.
  set -m
  if [ -n "$rc_extra" ]; then
    { rc=0; bash -c "$line" < "$stdin_path" > "$stdout_path" 2>&1 || rc=$?; printf '%s\n' "$rc" > "$rcfile"; } &
  else
    { rc=0; bash -c "$line" < "$stdin_path" > "$stdout_path" 2> "$stderr_path" || rc=$?; printf '%s\n' "$rc" > "$rcfile"; } &
  fi
  pid=$!
  GUARDED_PID="$pid"
  set +m
  while [ ! -f "$rcfile" ]; do
    elapsed=$(( SECONDS - start ))
    if [ "$elapsed" -ge "$secs" ]; then
      kill_guarded
      wait "$pid" 2>/dev/null || true
      rm -f -- "$rcfile"
      RUN_TIMED_OUT=1
      RUN_RC=137
      RUN_ELAPSED="$elapsed"
      return 0
    fi
    if [ -n "$hb_phase" ] && [ "$elapsed" -ge "$next_hb" ]; then
      progress_line "$hb_phase" "$elapsed"
      next_hb=$(( elapsed + HEARTBEAT_SECONDS ))
    fi
    sleep "$POLL_SECONDS"
  done
  RUN_RC="$(cat -- "$rcfile" 2>/dev/null || echo "")"
  case "$RUN_RC" in ''|*[!0-9]*) RUN_RC=1 ;; esac
  wait "$pid" 2>/dev/null || true
  # A CLI can leave a retry child behind after its main call returns; never let it outlive the phase.
  kill -KILL -- "-$pid" 2>/dev/null || true
  GUARDED_PID=""
  rm -f -- "$rcfile"
  RUN_ELAPSED="$(( SECONDS - start ))"
}

kill_guarded() {  # SIGKILL the in-flight guarded process group, if any
  if [ -n "$GUARDED_PID" ]; then
    kill -KILL -- "-$GUARDED_PID" 2>/dev/null || true
    GUARDED_PID=""
  fi
}

PHASE_ACCEPTED=0  # set once `run` has accepted its phase; a later signal then leaves it accepted
on_signal() {  # $1 exit code: an interrupted gate orphans neither its process group nor its state
  kill_guarded
  if [ "$PHASE_ACCEPTED" -eq 1 ]; then
    printf 'adversarial-pipeline: phase=%s%s interrupted (exit %s) after the phase was accepted; it stays accepted\n' "$phase" "$SHARD_LABEL" "$1" >&2
    exit "$1"
  fi
  printf 'adversarial-pipeline: phase=%s%s interrupted (exit %s); this phase is not accepted\n' "$phase" "$SHARD_LABEL" "$1" >&2
  if [ -n "${phase:-}" ] && [ -n "${RUN_DIR:-}" ] && [ -d "$RUN_DIR" ]; then
    key="$(state_key "$phase")"
    rm -f -- "$RUN_DIR/$key.launch" "$RUN_DIR/$key.binding" "$RUN_DIR/$key.primary" \
      "$(artifact_for "$phase").stamp" 2>/dev/null || true
  fi
  exit "$1"
}

install_run_signal_traps() {  # a `run` attempt's handlers, also reinstalled after accept_in_child
  trap 'on_signal 130' INT
  trap 'on_signal 143' TERM
  trap 'on_signal 129' HUP
  trap 'on_signal 131' QUIT
  trap 'on_signal 138' USR1
  trap 'on_signal 140' USR2
}

progress_line() {  # $1 phase, $2 elapsed seconds: stderr only, never the artifact or the agent's stdout
  printf 'adversarial-pipeline: phase=%s%s elapsed=%ss timeout=%ss model=%s; %s\n' \
    "$1" "$SHARD_LABEL" "$2" "$TIMEOUT" "$MODEL_LABEL" "$availability_state" >&2
}

completion_line() {  # $1 phase, $2 elapsed seconds, $3 the phase's exit status
  printf 'adversarial-pipeline: phase=%s%s complete elapsed=%ss model=%s exit=%s\n' \
    "$1" "$SHARD_LABEL" "$2" "${MODEL_LABEL:-not-supplied}" "$3" >&2
}

# A phase attempt reports completion however it ends, so the elapsed time and the exit status are
# never missing from the evidence. The attempt starts once `run` accepts its agent command, so a
# refusal before it (usage, not a Git repository, a bad base) is the only path with no completion line.
PHASE_START=0
CHECKOUT_PATH=""
COMPLETION_EMITTED=0
DOSSIER_PENDING=0
DOSSIER_WRITTEN=0
on_run_exit() {  # a run attempt's single exit path: report completion, then clean up, keeping the status
  local rc=$?
  set +e
  trap - EXIT
  kill_guarded   # whatever ended the attempt, no guarded child may outlive it
  trap '' INT TERM HUP QUIT USR1 USR2   # the status is reported; a later signal must not rewrite it
  if [ "$DOSSIER_PENDING" -eq 1 ]; then
    # The dossier write failed: the phase never started, so nothing it bound may be accepted later.
    [ "$rc" -ne 0 ] || rc=1
    printf 'ERROR: could not write the %s dossier (exit %s); the phase never started, and its checkout is removed.\n' \
      "$phase" "$rc" >&2
    rm -f -- "$(artifact_for "$phase").stamp" "${dossier:-}" \
      "$RUN_DIR/$(state_key "$phase").launch" "$RUN_DIR/$(state_key "$phase").binding" \
      "$RUN_DIR/$(state_key "$phase").primary"
  fi
  # Measured only now, once the agent can no longer rewrite the dossier, so the record is never stale.
  if [ "$DOSSIER_WRITTEN" -eq 1 ]; then write_size_sidecar "$phase" "$dossier"; fi
  if [ "$COMPLETION_EMITTED" -eq 0 ] && [ -n "${phase:-}" ]; then
    COMPLETION_EMITTED=1
    completion_line "$phase" "$(( SECONDS - PHASE_START ))" "$rc"
  fi
  if [ -n "${CHECKOUT_PATH:-}" ]; then
    ( remove_checkout "$CHECKOUT_PATH" ) >/dev/null \
      || echo "WARNING: could not remove checkout $CHECKOUT_PATH (see above)" >&2
  fi
  exit "$rc"
}

emit_tail() {  # $1 label, $2 file: the last DIAGNOSIS_LINES lines, verbatim, or a note that it is absent
  local lines
  if [ ! -f "$2" ]; then
    printf '%s: (no such file: %s)\n' "$1" "$2" >&2
    return 0
  fi
  lines="$(tail -n "$DIAGNOSIS_LINES" -- "$2" 2>/dev/null || true)"
  if [ -z "$lines" ]; then
    printf '%s: (empty: %s)\n' "$1" "$2" >&2
  else
    printf '%s: last %s lines of %s:\n%s\n' "$1" "$DIAGNOSIS_LINES" "$2" "$lines" >&2
  fi
}

provider_lines() {  # $1 file: every provider-error line, verbatim, even past the tail window
  local lines
  [ -f "$1" ] || return 0
  # The first matches, not the last: the tail below already shows the most recent lines, so this is
  # what keeps a distinct root error that was followed by a retry storm.
  lines="$(grep -aiE -- "$PROVIDER_ERROR_RE" "$1" 2>/dev/null | head -n "$DIAGNOSIS_LINES" || true)"
  if [ -n "$lines" ]; then
    printf 'adversarial-pipeline: provider-error lines from %s:\n%s\n' "$1" "$lines" >&2
  fi
}

diagnose_phase() {  # $1 phase, $2 exit code, $3 reason (already captured), $4 report path when applicable
  local phase_name="$1" code="$2" reason="${3:-}" report="${4:-}" key
  key="$(state_key "$phase_name")"
  printf 'adversarial-pipeline: phase=%s%s exit=%s model=%s\n' "$phase_name" "$SHARD_LABEL" "$code" "${MODEL_LABEL:-not-supplied}" >&2
  if [ -n "$reason" ]; then
    printf 'adversarial-pipeline: phase=%s%s reason: %s\n' "$phase_name" "$SHARD_LABEL" "${reason#ERROR: }" >&2
  fi
  if [ -n "$report" ]; then
    emit_tail "adversarial-pipeline: report tail" "$report"
    return 0
  fi
  emit_tail "adversarial-pipeline: ${key}-agent.err" "$RUN_DIR/${key}-agent.err"
  provider_lines "$RUN_DIR/${key}-agent.err"
  emit_tail "adversarial-pipeline: ${key}-agent.log" "$RUN_DIR/${key}-agent.log"
}

fail_phase() {  # $1 exit code, $2 reason: a failed phase is never acceptable, not even by a later record
  local code="$1" reason="${2:-}" key
  key="$(state_key "$phase")"
  diagnose_phase "$phase" "$code" "$reason"
  rm -f -- "$(artifact_for "$phase").stamp" \
    "$RUN_DIR/$key.launch" "$RUN_DIR/$key.binding" "$RUN_DIR/$key.primary" \
    "$RUN_DIR/$key.reuse"
  exit "$code"
}

remove_probe_dir() {  # $1 directory: only a probe directory this function's caller made
  case "$1" in
    "$SCRATCH"/probe.*) rm -rf -- "$1" ;;
  esac
}

# The availability check: a caller-supplied probe template, run before the dossier is built and
# before any agent command. The script never resolves a model; it substitutes the id it was given.
# Its own --probe-timeout bounds it, and it never runs past the phase deadline shared with the agent.
availability_probe() {  # $1 phase, $2 phase deadline ($SECONDS at expiry): sets availability_state
  local phase_name="$1" deadline="$2" probedir out line tail_text provider_hit
  local remaining limit phase_bound=0
  if [ -z "$MODEL" ]; then
    fail_phase 20 "a probe is configured but no model was supplied; pass --model ID (or ADVERSARIAL_MODEL) so the probe has a model to check"
  fi
  remaining=$(( deadline - SECONDS ))
  limit="$PROBE_TIMEOUT"
  if [ "$remaining" -lt "$limit" ]; then limit="$remaining"; phase_bound=1; fi
  [ "$limit" -lt 0 ] && limit=0
  # {model} expands to the model's value through its environment variable, so no quoting of the id
  # can be lost in the substitution and any id (a space, an ampersand, a quote) stays one word.
  line="$(fill_template "$PROBE_CMD" model=ADVERSARIAL_PROBE_MODEL)" \
    || fail_phase 2 "the --probe-cmd template could not be filled (see the reason above)"
  probedir="$(mktemp -d -p "$SCRATCH" "probe.$phase_name.XXXXXX")" \
    || fail_phase 2 "could not create a probe directory under the run's scratch directory ($SCRATCH)"
  out="$RUN_DIR/$(state_key "$phase_name")-probe.log"
  : > "$out"
  # stdin is /dev/null, and the working directory is a fresh empty directory under the run's
  # scratch directory - never the checkout under review. The cd stands alone on its line, so a
  # failed cd stops the probe instead of guarding only the template's first command.
  line="cd -- $(printf '%q' "$probedir") || exit 1"$'\n'"${line}"
  availability_state="availability check: running"
  # The model reaches the probe through this variable, and {model} expands to it. Whether the
  # template actually exercises the provider is the template's job; this only guarantees the value
  # arrives as one word, whatever the id contains.
  ADVERSARIAL_PROBE_MODEL="$MODEL" \
    run_guarded "$line" "$limit" /dev/null "$out" --combined "$phase_name"
  tail_text="$(tail -n "$PROBE_TAIL_LINES" -- "$out" 2>/dev/null || true)"
  provider_hit="$(grep -aiE -- "$PROVIDER_ERROR_RE" "$out" 2>/dev/null | head -n 1 || true)"
  if [ "$RUN_TIMED_OUT" -eq 1 ]; then
    remove_probe_dir "$probedir"
    if [ "$phase_bound" -eq 1 ]; then
      fail_phase 19 "the ${TIMEOUT}s phase deadline (--timeout) expired while the availability check for model '$MODEL' was still running; the phase is a failure, not a clean one.
probe output tail:
${tail_text:-(no output)}"
    fi
    fail_phase 20 "the availability check for model '$MODEL' timed out after its --probe-timeout (${limit}s) and was killed with its process group.
probe output tail:
${tail_text:-(no output)}"
  fi
  if [ "$RUN_RC" -ne 0 ]; then
    remove_probe_dir "$probedir"
    fail_phase 20 "the availability check for model '$MODEL' failed with exit code ${RUN_RC}.
probe output tail:
${tail_text:-(no output)}"
  fi
  if [ -n "$provider_hit" ]; then
    remove_probe_dir "$probedir"
    fail_phase 20 "the availability check for model '$MODEL' reported a provider error with exit code 0.
probe output tail:
${tail_text:-(no output)}"
  fi
  remove_probe_dir "$probedir"
  rm -f -- "$out"   # a passing check leaves no product behind
  availability_state="availability check: probe ok"
}

emit_spec() {
  if [ -n "$SPEC_FILE" ]; then
    cat -- "$SPEC_FILE"
  else
    echo "(no story/acceptance-criteria file supplied - judge scope from the diff alone)"
  fi
}

# The path escape shared by the truncation marker, the size sidecar's `excluded` lines and the
# dossier's EXCLUDED rows, so all three show a path byte-identically. The marker and the sidecar quote a
# path only when it needs it; an EXCLUDED row always quotes (`force`). `read` returns 1 at the end of the
# here-document: that is how it ends, not a failure.
IFS= read -r -d '' PATH_ESCAPE_PY <<'PYEOF' || true
import os
import sys

ESCAPES = {7: b"\\a", 8: b"\\b", 9: b"\\t", 10: b"\\n", 11: b"\\v", 12: b"\\f", 13: b"\\r",
           34: b'\\"', 92: b"\\\\"}


def escape(path, force=False):
    """The path as the marker shows it: raw, unless it holds a quote, backslash or control byte
    (or `force` asks for the quoted form)."""
    if not force and not any(b in (34, 92, 127) or b < 32 for b in path):
        return path
    out = bytearray(b'"')
    for b in path:
        if b in ESCAPES:
            out += ESCAPES[b]
        elif b < 32 or b >= 127:
            out += b"\\%03o" % b
        else:
            out.append(b)
    return bytes(out + b'"')
PYEOF

# The size sidecar's whole record: argv is the dossier path and its `wc -c` output; stdin holds
# NUL-terminated path and reason pairs. Writes the `path=` line (the dossier's absolute path,
# escaped), the `bytes=` line and one `excluded <escaped path> reason=<reason>` line per pair. Any
# failure, a bad byte count or an unwritable stdout included, exits non-zero.
IFS= read -r -d '' SIDECAR_PY <<'PYEOF' || true
size = sys.argv[2].strip()
if not size.isdigit():
    sys.exit("not a byte count: %r" % sys.argv[2])
fields = sys.stdin.buffer.read().split(b"\0")[:-1]
out = sys.stdout.buffer
out.write(b"path=" + escape(os.path.abspath(os.fsencode(sys.argv[1]))) + b"\n")
out.write(b"bytes=" + size.encode() + b"\n")
for path, reason in zip(fields[0::2], fields[1::2]):
    out.write(b"excluded " + escape(path) + b" reason=" + reason + b"\n")
out.flush()
PYEOF

# The EXCLUDED rows of a dossier: stdin holds NUL-terminated path and reason pairs; each becomes one
# `"<escaped path>" | <reason>` line, the path always quoted.
IFS= read -r -d '' EXCLUDED_ROWS_PY <<'PYEOF' || true
fields = sys.stdin.buffer.read().split(b"\0")[:-1]
out = sys.stdout.buffer
for path, reason in zip(fields[0::2], fields[1::2]):
    out.write(escape(path, True) + b" | " + reason + b"\n")
out.flush()
PYEOF

# The per-file splitter: reads one `git diff` on stdin, cuts it at `diff --git` lines and applies the
# cap to each file's section (see "Embedded diff" in the header). It works on bytes, so a section at or
# below the cap leaves it unchanged. argv: the cap in bytes and the phase checkout's path.
IFS= read -r -d '' DIFF_CAP_PY <<'PYEOF' || true
cap = int(sys.argv[1])
checkout = os.fsencode(sys.argv[2])


def size(lines):
    return sum(len(line) for line in lines)


def line_prefix(lines, room):
    """The longest run of whole lines, from the start, that fits in `room` bytes."""
    kept, used = [], 0
    for line in lines:
        if used + len(line) > room:
            break
        kept.append(line)
        used += len(line)
    return kept


def unquote(token):
    """A git C-style quoted token (or an unquoted one) as raw bytes."""
    if not (len(token) >= 2 and token[:1] == b'"' and token[-1:] == b'"'):
        return token
    body, out, i = token[1:-1], bytearray(), 0
    simple = {v[1]: k for k, v in ESCAPES.items()}
    while i < len(body):
        byte = body[i]
        if byte != 92:
            out.append(byte)
            i += 1
        elif body[i + 1:i + 4].isdigit():
            out.append(int(body[i + 1:i + 4], 8) & 0xFF)
            i += 4
        else:   # a named escape; anything git does not emit is kept as the byte after the backslash
            nxt = body[i + 1:i + 2]
            out += bytes([simple.get(nxt[0], nxt[0])]) if nxt else b"\\"
            i += 2
    return bytes(out)


def split_git_line(rest):
    """The a/ and b/ sides of `diff --git <rest>`, raw and without their prefixes."""
    if rest[:1] == b'"':
        end = 1
        while end < len(rest) and rest[end:end + 1] != b'"':
            end += 2 if rest[end:end + 1] == b"\\" else 1
        a_tok, b_tok = rest[:end + 1], rest[end + 2:]
    elif rest[-1:] == b'"' and b' "b/' in rest:
        a_tok, _, b_tok = rest.rpartition(b' "b/')
        b_tok = b'"b/' + b_tok
    else:
        half = (len(rest) - 5) // 2   # `a/P b/P` with one P twice: unquoted paths are symmetric
        if len(rest) == 2 * half + 5 and rest[2 + half:5 + half] == b" b/":
            a_tok, b_tok = rest[:2 + half], rest[3 + half:]
        else:
            a_tok, _, b_tok = rest.partition(b" b/")
            b_tok = b"b/" + b_tok
    return unquote(a_tok)[2:], unquote(b_tok)[2:]


PATH_LINES = (b"rename to ", b"copy to ", b"deleted file mode")


def destination(header):
    """The marker's path from a section's `diff --git` line and its PATH_LINES header lines."""
    a_path, b_path = split_git_line(header[0][len(b"diff --git "):].rstrip(b"\n"))
    for line in header[1:]:
        for prefix in (b"rename to ", b"copy to "):
            if line.startswith(prefix):
                return unquote(line[len(prefix):].rstrip(b"\n"))
        if line.startswith(b"deleted file mode"):
            return a_path
    return b_path


def cap_lines(section):
    """The emitted lines of an over-cap section, given its whole lines up to the first that crosses
    the cap: every decision (whole hunks that fit, a clipped first hunk, a cut header) lies in them."""
    first = next((i for i, line in enumerate(section) if line.startswith(b"@@")), len(section))
    header, hunks = section[:first], []
    for line in section[first:]:
        if line.startswith(b"@@"):
            hunks.append([])
        hunks[-1].append(line)
    if size(header) > cap:
        return line_prefix(header, cap)
    kept = list(header)
    for n, hunk in enumerate(hunks):
        if size(kept) + size(hunk) <= cap:
            kept += hunk
        else:
            if n == 0:
                kept += line_prefix(hunk, cap - size(kept))
            break
    return kept


class Section:
    """One file's section, streamed: it holds at most its first cap + 1 bytes (in whole lines) and
    the few header lines the marker's path needs, then only counts."""

    def __init__(self, first_line):
        self.pending, self.total, self.shown = [], 0, None
        self.header, self.in_header = [first_line], True
        self.add(first_line)

    def add(self, line):
        self.total += len(line)
        if line.startswith(b"@@"):
            self.in_header = False
        elif self.in_header and line.startswith(PATH_LINES):
            self.header.append(line)
        if self.shown is None:
            self.pending.append(line)
            if self.total > cap:
                kept = cap_lines(self.pending)
                out.write(b"".join(kept))
                self.shown, self.pending = size(kept), None

    def finish(self):
        if self.shown is None:
            out.write(b"".join(self.pending))
            return
        out.write(b"<!-- TRUNCATED: " + escape(destination(self.header))
                  + b" (%d/%d bytes)" % (self.shown, self.total)
                  + b" - the full diff of this file is in your checkout at " + checkout + b" -->\n")


out = sys.stdout.buffer
section = None
for line in sys.stdin.buffer:   # binary-mode lines end at b"\n" only, so CR bytes stay in place
    if line.startswith(b"diff --git "):
        if section is not None:
            section.finish()
        section = Section(line)
    elif section is None:
        out.write(line)
    else:
        section.add(line)
if section is not None:
    section.finish()
out.flush()
PYEOF

cap_diff_sections() {  # $1 = the phase's checkout; stdin = one `git diff`, stdout = the capped diff
  python3 -I -c "$PATH_ESCAPE_PY$DIFF_CAP_PY" "$DIFF_CAP_BYTES" "$1"
}

# The size sidecar of a completed dossier write (see "Size sidecars" in the header). The excluded
# paths and reasons are the ones classify_exclusions set for this dossier; the arbitrate dossier
# runs no classification, so it lists none. The record is written whole to a temporary file of this
# invocation's own and renamed into place, so no partial sidecar is ever published and a failure
# removes only that temporary file, never a sidecar another write published. A sidecar that cannot
# be written is warned about on one line; it never fails the phase.
EXCL_PATHS=(); EXCL_REASONS=()
write_size_sidecar() {  # $1 = phase, $2 = the dossier just written
  local key side tmp="" bytes i
  key="$(state_key "$1")"; side="$RUN_DIR/$key.dossier"
  if ! {
    tmp="$(mktemp "$RUN_DIR/$key.dossier.tmp.XXXXXX")" &&
    bytes="$(LC_ALL=C wc -c < "$2")" &&
    for i in "${!EXCL_PATHS[@]}"; do printf '%s\0%s\0' "${EXCL_PATHS[$i]}" "${EXCL_REASONS[$i]}"; done \
      | python3 -I -c "$PATH_ESCAPE_PY$SIDECAR_PY" "$2" "$bytes" > "$tmp" &&
    mv -f -- "$tmp" "$side"
  } 2>/dev/null; then
    [ -z "$tmp" ] || rm -f -- "$tmp" 2>/dev/null || true
    printf 'WARNING: could not write the %s dossier size sidecar %q; the phase is unaffected.\n' "$1" "$side" >&2
    return 0
  fi
  write_dossier_sizes
}

# The size log's text (see "Size log" in the header), built from the sidecars present now into
# DOSSIER_SIZES_TEXT. A sidecar that is not a regular file, cannot be read, or carries no byte count
# of at most 18 digits (so three still sum without overflow) gives no size: that phase reads
# 'not run' and the rest of the log is still rebuilt.
DOSSIER_SIZES_TEXT=""
SIDE_BYTES=""
SIDE_EXCLUDED=()
sidecar_read() {  # $1 = a size sidecar path -> sets SIDE_BYTES and SIDE_EXCLUDED
  local line content
  SIDE_BYTES=""; SIDE_EXCLUDED=()
  if [ -f "$1" ] && content="$(cat -- "$1" 2>/dev/null)"; then
    while IFS= read -r line; do
      case "$line" in
        bytes=*) SIDE_BYTES="${line#bytes=}" ;;
        "excluded "*) SIDE_EXCLUDED+=("$line") ;;
      esac
    done <<< "$content"
  fi
}

dossier_sizes_text() {
  local p side bytes line total=0 complete=1 text="" k n
  for p in sweep hunt arbitrate; do
    if [ "$p" = "sweep" ] && [ "$NO_SWEEP" -eq 1 ]; then
      text+="sweep: absent (--no-sweep)"$'\n'
      continue
    fi
    if [ "$p" = "hunt" ] && plan_exists; then
      plan_read; n="$PLAN_N"
      for (( k=1; k <= n; k++ )); do
        side="$RUN_DIR/hunt.$k.dossier"
        sidecar_read "$side"; bytes="$SIDE_BYTES"
        if ! [[ "$bytes" =~ ^[0-9]{1,18}$ ]]; then
          text+="hunt.$k: not run"$'\n'
          complete=0
          continue
        fi
        text+="hunt.$k: $bytes bytes"$'\n'
        for line in "${SIDE_EXCLUDED[@]}"; do text+="$line"$'\n'; done
        total=$(( total + 10#$bytes ))
      done
      continue
    fi
    side="$RUN_DIR/$p.dossier"
    sidecar_read "$side"; bytes="$SIDE_BYTES"
    if ! [[ "$bytes" =~ ^[0-9]{1,18}$ ]]; then
      text+="$p: not run"$'\n'
      complete=0
      continue
    fi
    text+="$p: $bytes bytes"$'\n'
    for line in "${SIDE_EXCLUDED[@]}"; do text+="$line"$'\n'; done
    total=$(( total + 10#$bytes ))
  done
  if [ "$complete" -eq 1 ]; then text+="total: $total bytes"$'\n'; fi
  DOSSIER_SIZES_TEXT="$text"
}

# Rewrites the size log whole: a temporary file renamed into place, so no partial log is published.
# A log that cannot be written warns once per invocation and never changes an exit status or
# acceptance; `mv -T` refuses to move the record into a directory standing in the log's place.
DOSSIER_SIZES_WARNED=0
write_dossier_sizes() {
  local log="$RUN_DIR/dossier-sizes.md" tmp=""
  if ! {
    dossier_sizes_text &&
    tmp="$(mktemp "$log.tmp.XXXXXX")" &&
    printf '%s' "$DOSSIER_SIZES_TEXT" > "$tmp" &&
    mv -fT -- "$tmp" "$log"
  } 2>/dev/null; then
    [ -z "$tmp" ] || rm -f -- "$tmp" 2>/dev/null || true
    if [ "$DOSSIER_SIZES_WARNED" -eq 0 ]; then
      DOSSIER_SIZES_WARNED=1
      printf 'WARNING: could not write the dossier size log %q; the phase is unaffected.\n' "$log" >&2
    fi
  fi
  return 0
}

# Dossier diffs and diffstats run in a bare throwaway git dir over this repository's own object
# store, with the system and per-user attributes files off, so neither core.attributesFile, the
# system attributes file nor this clone's .git/info/attributes can hide a textual change from the
# reviewer, while the repository's committed .gitattributes still apply. The stat name and graph
# widths are pinned to git's own auto allocation, so a user's diff.statNameWidth or
# diff.statGraphWidth cannot change the blueprint. emit_context creates DIFF_GIT and removes it.
DIFF_GIT=""
DIFF_OBJECTS=""
pinned_diff() {  # the arguments of one git diff invocation
  # The host's global, system and command-scope config is dropped as well, so a diff driver a
  # committed attribute names cannot be defined as binary or given a textconv on one machine and not
  # another: the rendering depends on the reviewed content and the explicit pins only.
  env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_INDEX_FILE \
    -u GIT_CONFIG_PARAMETERS -u GIT_CONFIG_COUNT \
    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    GIT_OBJECT_DIRECTORY="$DIFF_OBJECTS" GIT_ATTR_NOSYSTEM=1 \
    git --git-dir="$DIFF_GIT" --attr-source="$HEAD_SHA" -c core.attributesFile=/dev/null \
    -c core.quotePath=true -c core.abbrev=7 -c core.bigFileThreshold=512m \
    -c diff.renameLimit=1000 -c diff.suppressBlankEmpty=false -c diff.orderFile=/dev/null \
    -c diff.statNameWidth=0 -c diff.statGraphWidth=0 "$@"
}

# The exclusion classifier's enumeration: the same isolated context, with exhaustive rename pairing.
pinned_enum() {  # the arguments of one git diff invocation
  pinned_diff -c diff.renameLimit=0 "$@"
}

# Every dossier names the phase's throwaway checkout and the base, so anything not embedded inline
# (for the arbiter, the whole diff) is readable there with `git diff <base SHA>...HEAD`. The diffstat
# and diff are taken at the pinned HEAD SHA, the commit the checkout holds, never the moving HEAD ref.
# The spec and phase reports may quote marker lines, so the header names the first ones as the run's.
emit_context() {  # $1 = the phase's checkout, $2 = 1 to embed the unified diff, 0 for the diffstat only
  echo "===== RUN (the first BASE:, HEAD: and CHECKOUT: lines below are this run's; read anything not embedded here in your checkout: git diff ${BASE_SHA}...HEAD) ====="
  echo "BASE: ${BASE} ${BASE_SHA}"
  if [ "${DELTA_ACTIVE:-0}" -eq 1 ]; then
    echo "STORY-BASE: ${STORY_BASE} ${STORY_BASE_SHA}"
    echo "DELTA-BASE: ${BASE} ${BASE_SHA}"
    echo "REVIEWED RANGE: ${BASE_SHA}...${HEAD_SHA} (the range this run reviewed; the story base is ${STORY_BASE_SHA})"
  fi
  echo "HEAD: ${HEAD_SHA}"
  echo "CHECKOUT: $1"
  echo
  local diffdir promisor filter_cfg
  diffdir="$(mktemp -d -p "$SCRATCH" diff.XXXXXX)"
  DIFF_OBJECTS="$(git rev-parse --path-format=absolute --git-path objects)"
  DIFF_GIT="$diffdir/objects.git"
  # A partial clone fetches promised blobs lazily; the isolated repository has no promisor of its
  # own, so materialize the range's objects through this repository first. A filtered clone may mark
  # only its remote as a promisor, so both forms count, and a materialization failure fails the
  # dossier write here rather than as an unreadable object later.
  promisor="$(git config --bool --get-regexp '^remote\..*\.promisor$' 2>/dev/null \
    | awk '$2 == "true" { print "true"; exit }' || true)"
  # A filtered remote may also be marked only by its filter, and git can still fetch from it.
  filter_cfg="$(git config --get-regexp '^remote\..*\.partialclonefilter$' 2>/dev/null || true)"
  if [ -n "$(git config --get extensions.partialClone 2>/dev/null || true)" ] \
    || [ "$promisor" = "true" ] || [ -n "$filter_cfg" ]; then
    git -c diff.orderFile=/dev/null -c diff.renameLimit=0 \
      diff --numstat --no-ext-diff --no-textconv "$BASE_SHA"..."$HEAD_SHA" > /dev/null
  fi
  env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_INDEX_FILE -u GIT_OBJECT_DIRECTORY \
    git init -q --bare --template= --object-format="$(git rev-parse --show-object-format)" \
      --initial-branch=dossier "$DIFF_GIT"
  echo "===== STORY / ACCEPTANCE CRITERIA (the scope reference: work outside it is out of scope, not a defect) ====="
  emit_spec
  echo
  echo "===== BLUEPRINT (diffstat and files, ${BASE}...HEAD) ====="
  pinned_diff diff --stat --no-ext-diff --no-color --src-prefix=a/ --dst-prefix=b/ --no-textconv \
    --find-renames --submodule=short --inter-hunk-context=0 --diff-algorithm=myers --no-indent-heuristic \
    --stat-width=80 "$BASE_SHA"..."$HEAD_SHA"
  if [ "$2" -eq 1 ]; then
    classify_exclusions
    if [ "${#EXCL_PATHS[@]}" -gt 0 ]; then
      echo
      echo "===== EXCLUDED (path | reason: generated, vendored or listed files; in the diffstat above, not in the diff below - read them in your checkout) ====="
      local i
      for i in "${!EXCL_PATHS[@]}"; do printf '%s\0%s\0' "${EXCL_PATHS[$i]}" "${EXCL_REASONS[$i]}"; done \
        | python3 -I -c "$PATH_ESCAPE_PY$EXCLUDED_ROWS_PY"
    fi
    echo
    echo "===== DIFF (${BASE}...HEAD) ====="
    # pipefail makes a failing `git diff` (or splitter) fail this pipeline, hence the dossier write.
    # The pinned options keep every section starting at a plain `diff --git a/... b/...` line.
    if [ "${#EXCL_PATHS[@]}" -eq 0 ]; then
      pinned_diff diff --no-ext-diff --find-renames --unified=1 --no-color --src-prefix=a/ --dst-prefix=b/ \
        --submodule=short --diff-algorithm=myers --no-indent-heuristic --no-textconv --inter-hunk-context=0 \
        "$BASE_SHA"..."$HEAD_SHA" | cap_diff_sections "$1"
    else
      emit_kept_diff | cap_diff_sections "$1"
    fi
  fi
  rm -rf -- "$diffdir"
}

# The embedded diff of the changes classify_exclusions kept, in diff order. Each kept path goes to git
# as an exact pathspec (exact_pathspec), in batches of at most 8192 characters, so a bulk change never
# exceeds the exec argument limit; a rename's two paths always share a batch, so the rename stays
# paired.
emit_kept_diff() {
  local -a spec=() entry=()
  local i p one size budget=8192 used=0
  for i in "${!KEPT_OLD[@]}"; do
    entry=(); size=0
    for p in "${KEPT_OLD[$i]}" "${KEPT_NEW[$i]}"; do
      if [ -z "$p" ]; then continue; fi
      exact_pathspec "$p" one
      entry+=("$one"); size=$((size + ${#one}))
    done
    if [ "${#spec[@]}" -gt 0 ] && [ $((used + size)) -gt "$budget" ]; then
      pinned_diff diff --no-ext-diff --find-renames --unified=1 --no-color --src-prefix=a/ --dst-prefix=b/ \
        --submodule=short --diff-algorithm=myers --no-indent-heuristic --no-textconv --inter-hunk-context=0 \
        "$BASE_SHA"..."$HEAD_SHA" -- "${spec[@]}"
      spec=(); used=0
    fi
    spec+=("${entry[@]}"); used=$((used + size))
  done
  if [ "${#spec[@]}" -gt 0 ]; then
    pinned_diff diff --no-ext-diff --find-renames --unified=1 --no-color --src-prefix=a/ --dst-prefix=b/ \
      --submodule=short --diff-algorithm=myers --no-indent-heuristic --no-textconv --inter-hunk-context=0 \
      "$BASE_SHA"..."$HEAD_SHA" -- "${spec[@]}"
  fi
}

# A pathspec matching exactly the path $1, never the paths under it: a plain or literal pathspec also
# matches a directory's contents, so a kept file replaced by a directory (or the reverse) would carry
# excluded files under its name. Glob magic with every glob character escaped, and the last character
# escaped too, so git cannot treat the pattern as a directory prefix. Sets the variable named by $2.
exact_pathspec() {  # $1 = path, $2 = variable to set
  local s="${1%?}" last="${1: -1}"
  s="${s//\\/\\\\}"; s="${s//\*/\\*}"; s="${s//\?/\\?}"; s="${s//\[/\\[}"
  printf -v "$2" ':(top,glob)%s\\%s' "$s" "$last"
}

# The two exclusion arms of the header's "Exclusion" paragraph, both read from HEAD_SHA. Changes are
# enumerated with rename detection, as the embedded diff shows them; a rename with either side
# excluded is excluded whole. Sets EXCL_PATHS and
# EXCL_REASONS, parallel and in diff order, and KEPT_OLD/KEPT_NEW, the kept changes in diff order
# (KEPT_NEW is empty unless the change is a rename). Attributes are checked in an empty bare git dir,
# made without templates and in this repository's object format, that reads this repository's
# object store, so neither the working tree, the repository's info/attributes, core.attributesFile,
# an init template nor the system attributes file can set them.
classify_exclusions() {
  EXCL_PATHS=(); EXCL_REASONS=(); KEPT_OLD=(); KEPT_NEW=()
  local tmp; tmp="$(mktemp -d -p "$SCRATCH" exclusions.XXXXXX)"
  # Enumerated through the same isolated context as the renderer, but with exhaustive rename pairing:
  # a bounded limit that git skips above lets a generated destination read as an addition, drop out of
  # the excluded set, and embed its content. The renderer keeps its own pinned policy, so an ordinary
  # diffstat is unchanged.
  pinned_enum diff --find-renames --name-status -z --no-ext-diff "$BASE_SHA"..."$HEAD_SHA" \
    > "$tmp/changes"
  local -a old=() new=() paths=() globs=()
  local status path other name value line
  while IFS= read -r -d '' status && IFS= read -r -d '' path; do
    other=""
    case "$status" in R*|C*) IFS= read -r -d '' other ;; esac
    old+=("$path"); new+=("$other"); paths+=("$path")
    if [ -n "$other" ]; then paths+=("$other"); fi
  done < "$tmp/changes"
  if [ "${#old[@]}" -eq 0 ]; then rm -rf -- "$tmp"; return 0; fi
  local objects format
  objects="$(git rev-parse --path-format=absolute --git-path objects)"
  format="$(git rev-parse --show-object-format)"
  if [ "$(git cat-file -t "${HEAD_SHA}:.adversarial-exclude" 2>/dev/null)" = "blob" ]; then
    git cat-file blob "${HEAD_SHA}:.adversarial-exclude" > "$tmp/list"
    while IFS= read -r line || [ -n "$line" ]; do
      line="${line#"${line%%[![:space:]]*}"}"
      line="${line%"${line##*[![:space:]]}"}"
      if [ -z "$line" ] || [ "${line:0:1}" = "#" ]; then continue; fi
      globs+=("${line#./}")
    done < "$tmp/list"
  fi
  # The repository's object store (GIT_OBJECT_DIRECTORY honoured) is handed over as the attrs dir's
  # own; every other variable that could point git back at this repository is dropped.
  env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_INDEX_FILE -u GIT_OBJECT_DIRECTORY \
    git init -q --bare --template= --object-format="$format" --initial-branch=attributes "$tmp/attr.git"
  printf '%s\0' "${paths[@]}" \
    | env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_INDEX_FILE \
        GIT_OBJECT_DIRECTORY="$objects" GIT_ATTR_NOSYSTEM=1 \
        git --git-dir="$tmp/attr.git" -c core.attributesFile=/dev/null \
        check-attr -z --stdin --source="$HEAD_SHA" linguist-generated linguist-vendored > "$tmp/attrs"
  local -A attr=()
  while IFS= read -r -d '' path && IFS= read -r -d '' name && IFS= read -r -d '' value; do
    if [ -z "${attr[$path]:-}" ] && { [ "$value" = "set" ] || [ "$value" = "true" ]; }; then
      attr[$path]="$name"
    fi
  done < "$tmp/attrs"
  rm -rf -- "$tmp"
  local -A why=()
  local reason glob
  for path in "${paths[@]}"; do
    reason="${attr[$path]:-}"
    if [ -z "$reason" ]; then
      for glob in "${globs[@]}"; do
        if [[ "${path#./}" == $glob ]]; then reason="glob:$glob"; break; fi
      done
    fi
    why[$path]="$reason"
  done
  # A rename's other side takes the excluded side's reason, so its hunks cannot carry the content back.
  local i
  for i in "${!old[@]}"; do
    reason="${why[${old[$i]}]}"
    if [ -n "${new[$i]}" ] && [ -z "$reason" ]; then reason="${why[${new[$i]}]}"; fi
    if [ -z "$reason" ]; then
      KEPT_OLD+=("${old[$i]}"); KEPT_NEW+=("${new[$i]}")
      continue
    fi
    for path in "${old[$i]}" "${new[$i]}"; do
      if [ -z "$path" ]; then continue; fi
      EXCL_PATHS+=("$path")
      if [ -n "${why[$path]}" ]; then EXCL_REASONS+=("${why[$path]}"); else EXCL_REASONS+=("$reason"); fi
    done
  done
}

# The review checklist items for this run's changed paths (see "Review checklist" in the header).
checklist_items() {
  local file=".agent-skills/review-checklist.txt" entry tmp line glob item path n=0
  local -a changed=()
  local -A seen=()
  # Read from the base, so a change cannot rewrite the checklist its own review runs against.
  entry="$(git ls-tree "$BASE_SHA" -- "$file")" \
    || die 22 "could not look up $file at the base $BASE_SHA."
  case "$entry" in
    "") return 0 ;;
    "100644 blob "* | "100755 blob "*) ;;
    *) die 22 "$file at the base $BASE_SHA is not a regular file." ;;
  esac
  tmp="$(mktemp -p "$RUN_DIR" checklist.XXXXXX)"
  # --ignore-submodules=none: a repository's diff.ignoreSubmodules must not hide a changed gitlink.
  if ! git diff --no-renames --ignore-submodules=none --name-only -z "$BASE_SHA"..."$HEAD_SHA" > "$tmp"; then
    rm -f -- "$tmp"; die 22 "could not list the paths changed in $BASE_SHA...$HEAD_SHA."
  fi
  while IFS= read -r -d '' path; do changed+=("$path"); done < "$tmp"
  # NUL becomes \001, which bash `read` keeps (it drops NUL silently), so the line can be skipped
  # with a warning; pipefail makes a failing `git cat-file` fail the pipeline.
  if ! git cat-file blob "${BASE_SHA}:${file}" | tr '\000' '\001' > "$tmp"; then
    rm -f -- "$tmp"; die 22 "could not read $file at the base $BASE_SHA."
  fi
  while IFS= read -r line || [ -n "$line" ]; do
    n=$(( n + 1 ))
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    if [ -z "$line" ] || [ "${line:0:1}" = "#" ]; then continue; fi
    case "$line" in *$'\001'*)
      echo "WARNING: $file line $n holds a NUL or \\001 byte; skipped." >&2; continue ;; esac
    glob="${line%% | *}"; glob="${glob%"${glob##*[![:space:]]}"}"
    item="${line#* | }"; item="${item#"${item%%[![:space:]]*}"}"
    case "$line" in *" | "*) ;; *) glob="" ;; esac
    if [ -z "$glob" ] || [ -z "$item" ]; then
      echo "WARNING: $file line $n is not '<bash glob> | <review item>'; skipped." >&2; continue
    fi
    if [ -n "${seen[$item]:-}" ]; then continue; fi
    for path in "${changed[@]}"; do
      if [[ "$path" == $glob ]]; then printf '%s\n' "$item"; seen[$item]=1; break; fi
    done
  done < "$tmp"
  rm -f -- "$tmp"
}

emit_prior() {  # $1 = phase, $2 = text when that phase is intentionally absent (--no-sweep)
  if accepted "$1"; then cat -- "$(artifact_for "$1")"; else echo "$2"; fi
}

# The arbitrate dossier lists the phases accepted for this head from an earlier run, so a verdict
# over a delta is read with the reused inputs and their producing runs in view. Nothing when none.
emit_reused_phases() {
  local p f ident prod any=0
  for p in sweep hunt; do
    f="$RUN_DIR/$p.reuse"
    [ -f "$f" ] || continue
    if [ "$any" -eq 0 ]; then
      echo
      echo "===== REUSED PHASES (accepted for this head from an earlier run; not re-launched) ====="
      any=1
    fi
    ident="$(sed -n 's/^identity=//p' "$f" | head -n 1)"
    prod="$(sed -n 's/^run=//p' "$f" | head -n 1)"
    printf 'reused %s %s from run %s (artifact sha256 %s)\n' \
      "$p" "$ident" "$prod" "$(sha_of "$(artifact_for "$p")")"
  done
}

# The prompt identity recorded in the accepted hunt's stamp - the stamp acceptance actually compared,
# never a separate mutable binding file. A sharded run keeps one stamp per shard; every shard is
# written from the same prompt, so the first stamp found is enough.
recorded_hunt_prompt_id() {
  local f
  for f in "$(artifact_for hunt).stamp" "$RUN_DIR"/phase2-hunt.[0-9]*.md.stamp; do
    if [ -f "$f" ]; then sed -n 's/^prompt=//p' -- "$f" | head -n 1; return 0; fi
  done
  return 0
}

# A hunt carries the budget only when its recorded prompt is this script's hunt prompt. With the
# prompt identity in the binding, a prompt change un-accepts the recorded hunt before this runs, so
# the fallback is the honest wording for a hunt whose binding cannot evidence the budget.
hunt_has_budget() {
  local recorded expected
  recorded="$(recorded_hunt_prompt_id)"
  [ -n "$recorded" ] || return 1
  expected="$(hunt_prompt_id "$(( 1 - NO_SWEEP ))")"
  [ "$recorded" = "$expected" ]
}

# The arbitrate dossier's one budget note (AC5). It claims the budget only when the recorded hunt
# evidences it; otherwise it says the hunt predates the budget and that its silence is unbounded.
hunt_budget_arbitrate_note() {
  local source
  if [ "$NO_SWEEP" -eq 0 ]; then
    source="the candidates in the sweep report"
  else
    source="the candidates it derived from the diff"
  fi
  if hunt_has_budget; then
    echo "Note: the recorded hunt ran under an exploration budget - at most ${HUNT_BUDGET_COMMANDS} shell commands per hunt invocation, verifying only ${source} plus defects those candidates directly point at, searching only path-scoped and reading only the diffstat's paths unless a candidate names another. A candidate it reports as NOT-REACHED (budget spent), or a rule it reports as NOT-REACHED, is omitted work, never coverage: credit only the checks the hunt report evidences, and read its silence as the bounded exploration this budget allows, not as full coverage."
  else
    echo "Note: the recorded hunt predates this exploration budget, so its prompt carried no command cap and no candidate-source rule. Its silence is not bounded exploration: treat an area it did not report on as unexplored, never as covered, and weigh that when reading its silence as coverage."
  fi
}

write_dossier() {  # $1 = phase, $2 = dossier path, $3 = the phase's checkout (exists already)
  local p="$1" out="$2" co="$3" items item kept dropped
  case "$p" in
    sweep)
      items="$(checklist_items)"
      {
        echo "You are a high-volume adversarial code reviewer doing a FAST FIRST-PASS SWEEP."
        echo "Output the structured candidate list, then the acceptance-rule probe table, and nothing else -"
        echo "no prose, no fixes, no plan. One candidate entry per line:"
        echo "- file:line | severity (Critical/High/Medium/Low) | one-line claim | the concrete failure scenario"
        echo "One probe line per acceptance rule, in the order the criteria state them:"
        echo "RULE <n> | PASSED or FAILED | the rule in one line | the command you ran | what you observed"
        echo "Cover: vulnerability vectors, logic flaws, breaking changes, API/contract mismatches, test gaps, code smells."
        echo "Be exhaustive; volume over precision, and mark speculation as such."
        echo "Do NOT modify any files: the checkout on the CHECKOUT: line below is read-only, for reading code"
        echo "the diff does not show. Never write secrets to files or command arguments."
        echo "The session's scratch directory is ${SESSION_SCRATCH:-$SCRATCH}; keep any artifact you create there."
        echo "The FIRST line of your report must be exactly 'REVIEW-RAN: yes' when you read the diff below; otherwise"
        echo "make it 'REVIEW-RAN: no - <reason>'. A report without that line is treated as a review that did not run."
        echo
        emit_rule_probes
        echo "Your checkout is read-only: change no file in it, but run every rule's command. A rule whose command"
        echo "writes a file is exercised against a copy of the reviewed checkout you make in your own directory"
        echo "under the session scratch directory, never against the checkout itself. Report FAILED only for a"
        echo "rule the reviewed head fails, with the command and what you observed; when a rule cannot be"
        echo "exercised at all, say that separately with the reason and repeat it as a candidate for the hunt."
        echo
        emit_context "$co" 1
        if [ -n "$items" ]; then
          echo
          echo "===== Review checklist (owner-approved items read from the base, for the paths this diff changes: check each one, report a miss as a candidate) ====="
          kept="" dropped=0   # every whole item that fits, in order; one that does not is left out
          while IFS= read -r item; do
            # The cap counts the items joined by newlines: no separator after the last one.
            if [ $(( ${#kept} + ${#item} )) -le "$CHECKLIST_CAP_CHARS" ]; then
              kept+="$item"$'\n'
            else
              dropped=1
            fi
          done <<< "$items"
          if [ -n "$kept" ]; then printf '%s' "$kept" | sed 's/^/- /'; fi
          if [ "$dropped" -eq 1 ]; then
            echo "[checklist truncated at $CHECKLIST_CAP_CHARS characters; 'checklist --base $BASE_SHA' prints every item]"
          fi
        fi
      } > "$out"
      ;;
    hunt)
      {
        hunt_prompt_text "$(( 1 - NO_SWEEP ))" "${SESSION_SCRATCH:-$SCRATCH}"
        echo
        hunt_candidates_header "$(( 1 - NO_SWEEP ))"
        if [ "$NO_SWEEP" -eq 0 ]; then
          emit_prior sweep "$(hunt_candidates_body 1)"
        else
          hunt_candidates_body 0
        fi
        echo
        emit_context "$co" 1
      } > "$out"
      ;;
    arbitrate)
      {
        echo "You are the ARBITER for an adversarial code review. You get the diffstat (not the diff), a raw"
        echo "candidate list from a cheap sweep (Phase 1), empirical execution results (Phase 2), and a"
        echo "read-only checkout of the head under review on the CHECKOUT: line below: read the diff there with"
        echo "'git diff ${BASE_SHA}...HEAD', and any file you need. Do not edit, commit or push in it."
        hunt_budget_arbitrate_note
        echo "1. Filter hallucinations, false positives and unexploitable edge cases. Weigh the EMPIRICAL"
        echo "   Phase-2 results over Phase-1 theory."
        echo "2. Surface cross-module logic inconsistencies, security bypasses and architectural regressions"
        echo "   the lower tiers missed."
        echo "3. Never invent findings to fill a section. Do not modify files. Never write secrets to files or command arguments."
        echo "The session's scratch directory is ${SESSION_SCRATCH:-$SCRATCH}; keep any artifact you create there."
        echo "4. Prefix a finding with 'pre-existing' (as the first words of its The bug text: 'pre-existing: ...') only when the defect is present at the merge base of BASE and HEAD (not at BASE itself) in code the diff neither changes nor newly calls, imports or exercises; this pre-PR gate has no review-of-record adjudicator yet, so you are the confirming seat here: confirm the tag yourself against the merge base, per the pre-existing rule in references/code-review.md (Handling findings), whose adjudicator re-confirms any such tag at the PR review of record."
        echo "5. Output the final report in EXACTLY this Markdown layout and nothing else, after one first line:"
        echo "   'REVIEW-RAN: yes' when you read the diffstat and both phase results below and this dossier"
        echo "   carries its CHECKOUT: line; otherwise 'REVIEW-RAN: no - <reason>'. A report without that"
        echo "   line is treated as a review that did not run."
        echo
        echo "### Critical vulnerabilities and breaking bugs"
        echo "(Only items validated by Phase-2 execution or confirmed by your reasoning.)"
        echo "* **File/Line:** path/to/file.ext:line"
        echo "* **The bug:** concise description."
        echo "* **Empirical evidence:** failing test log or exact logic trace."
        echo "* **Remediation:** suggested patch."
        echo
        echo "### Optimizations and code smells"
        echo "(Lower-priority cleanups, performance, architectural adjustments.)"
        echo
        echo "### Verified safe modules"
        echo "(The parts of the diff that were attacked and stood up, and the categories found clean.)"
        echo
        emit_context "$co" 0
        emit_reused_phases
        echo
        echo "===== PHASE 1 (sweep candidates) ====="
        if [ "$NO_SWEEP" -eq 0 ]; then
          emit_prior sweep "(sweep not configured)"
        else
          echo "(sweep not configured)"
        fi
        echo
        echo "===== PHASE 2 (empirical results) ====="
        emit_prior hunt "(no Phase-2 results)"
      } > "$out"
      ;;
  esac
}

make_checkout() {  # prints the path of a registered throwaway detached worktree at HEAD
  local container dir bounded="" rc=0 started add_cmd
  if [ -n "${CHECKOUT_DEADLINE:-}" ]; then
    bounded="$(( CHECKOUT_DEADLINE - SECONDS ))"
    [ "$bounded" -ge 1 ] || return 124   # 124 = the phase deadline left no time (timeout's own code)
  fi
  if [ -n "$SCRATCH" ]; then
    mkdir -p -- "$SCRATCH" || return 2
    container="$(mktemp -d -p "$SCRATCH" adversarial-checkout.XXXXXX)" || return 2
  else
    container="$(mktemp -d -t adversarial-checkout.XXXXXX)" || return 2
  fi
  [ -n "$container" ] && [ -d "$container" ] || return 2
  dir="$(abspath "$container/head-${HEAD_SHA:0:12}")"
  add_cmd="git worktree prune && git worktree add -q --detach $(printf '%q' "$dir") $(printf '%q' "$HEAD_SHA")"
  if [ -n "$bounded" ]; then
    # The checkout runs under the same guarded SIGKILL deadline as the agent, so it needs no
    # external timeout(1) and a hung git cannot outlive the phase.
    run_guarded "$add_cmd" "$bounded" /dev/null "$RUN_DIR/checkout.log" "$RUN_DIR/checkout.err" ""
    if [ "$RUN_TIMED_OUT" -eq 1 ]; then
      # Nothing else runs on this path: the phase deadline is spent, so the container is removed and
      # the registration is left for the next checkout's prune (which runs under its own budget).
      case "$container" in */adversarial-checkout.*) rm -rf -- "$container" ;; esac
      return 124
    fi
    rc="$RUN_RC"
  else
    bash -c "$add_cmd"
    rc=$?
  fi
  if [ "$rc" -ne 0 ]; then
    rmdir -- "$container" 2>/dev/null || true
    return "$rc"
  fi
  # Only a registered checkout may be handed out: 'cleanup' refuses any other path, so a checkout
  # whose registration failed is removed here rather than advertised.
  if ! printf '%s\n' "$dir" >> "$REGISTRY"; then
    echo "ERROR: could not register the throwaway checkout in $REGISTRY; it is removed." >&2
    git worktree remove --force -- "$dir" >/dev/null 2>&1 || rm -rf -- "$dir"
    git worktree prune >/dev/null 2>&1 || true
    rmdir -- "$container" 2>/dev/null || true
    return 2
  fi
  printf '%s\n' "$dir"
}

case "$cmd" in
  preflight)
    # The preflight is never reused: its acceptance is bound to the head tree, and diff equality
    # does not imply tree equality once the base moves. Its one reuse line makes that visible.
    record_reuse_line preflight "reuse: miss reason=no accepted run"
    # Omitted, the option resolves from the profile the skills load (no story key, so the team is
    # profile.tracker.team_key), and off when no profile exists. A profile that cannot be read stops
    # the run after the previous acceptance is discarded, so a failed resolution never leaves it standing.
    rm -f -- "$PHASE0.stamp"
    invalidate_downstream preflight
    if [ "$FULL_SUITE_SET" -eq 0 ]; then
      FULL_SUITE="$(python3 "$SCRIPT_DIR/resolve-full-suite.py" < /dev/null)" \
        || die 2 "--full-suite was omitted and could not be resolved from the profile (see above); pass --full-suite on|off or fix the profile."
      case "$FULL_SUITE" in
        on|off) ;;
        *) die 2 "--full-suite was omitted and the resolver printed $(printf '%q' "$FULL_SUITE"), not on or off." ;;
      esac
    fi
    status=0
    suite_ran=0
    EXPORT_ROOT=""
    # An interrupt or early abort must not leave the throwaway worktree registered in .git.
    # Only the script's own mktemp directory is removed, and only once git has emptied it.
    trap 'if [ -n "${EXPORT_ROOT:-}" ]; then git worktree remove --force "$EXPORT_ROOT/HEAD" >/dev/null 2>&1 || true; rmdir "$EXPORT_ROOT" 2>/dev/null || true; git worktree prune >/dev/null 2>&1 || true; fi' EXIT
    {
      echo "# Phase 0 - preflight (deterministic, no model)"
      echo
      echo "Base: ${BASE} (${BASE_SHA})"
      echo "Head: ${HEAD_SHA}"
      echo
      echo "## 1. Every intended file committed"
      # --untracked-files=all: plain --porcelain honours status.showUntrackedFiles=no and would hide the
      # untracked-but-intended file this check exists to catch. A failing git status is a FAIL, never "clean".
      if ! DIRTY="$(git status --porcelain --untracked-files=all 2>&1)"; then
        echo "FAIL - could not read the working-tree state, so it cannot be called clean:"
        echo '```'; printf '%s\n' "$DIRTY"; echo '```'
        status=1
      elif [ -z "$DIRTY" ]; then
        echo "PASS - the working tree is clean (untracked files included)."
      else
        echo "FAIL - uncommitted changes. A suite run against the working tree is not evidence that the"
        echo "committed branch passes; commit first."
        echo '```'; printf '%s\n' "$DIRTY"; echo '```'
        status=1
      fi
      echo
      if [ "$FULL_SUITE" = "off" ]; then
        echo "## 2. The suite (full-suite: off, not run)"
        echo "full-suite: off - the suite was not run; pass --full-suite on to run it."
        printf 'full-suite: off\n' > "$SUITE_LOG"
        echo "Suite log: $SUITE_LOG"
      elif [ -z "${TEST_CMD//[[:space:]]/}" ]; then
        echo "## 2. The suite, run in a clean checkout of HEAD"
        echo "SKIPPED - no test command, so NOTHING exercised the committed tree. This is INCOMPLETE, not a pass."
      else
        echo "## 2. The suite, run in a clean checkout of HEAD"
        # A detached worktree, not an archive export: it keeps git metadata, so tests that shell out to
        # git (ls-files, rev-parse) still work.
        if [ -n "$SCRATCH" ]; then
          mkdir -p -- "$SCRATCH"
          EXPORT_ROOT="$(mktemp -d -p "$SCRATCH" adversarial-preflight.XXXXXX)"
        else
          EXPORT_ROOT="$(mktemp -d -t adversarial-preflight.XXXXXX)"
        fi
        EXPORT="$EXPORT_ROOT/HEAD"
        if ! git worktree add -q --detach "$EXPORT" "$HEAD_SHA" 2>/dev/null; then
          echo "ERROR - could not create a throwaway worktree at HEAD (stale registration? run 'git worktree prune')."
          status=1
        else
          # The test dir must stay inside the checkout, or a green run elsewhere becomes a PASS for this head.
          RESOLVED_EXPORT="$(realpath -m "$EXPORT")"
          RESOLVED_CWD="$(realpath -m "$EXPORT${TEST_DIR:+/$TEST_DIR}")"
          SUITE_CWD=""
          case "$RESOLVED_CWD" in
            "$RESOLVED_EXPORT" | "$RESOLVED_EXPORT"/*) SUITE_CWD="$RESOLVED_CWD" ;;
            *) echo "ERROR - the test dir escapes the committed checkout ($RESOLVED_CWD); refusing to run."; status=1 ;;
          esac
          if [ -n "$SUITE_CWD" ]; then
            echo "Checkout: detached worktree at HEAD (committed content only)"
            echo "Command: ${TEST_CMD}${TEST_DIR:+   (in $TEST_DIR)}"
            echo "NOTE: the exit status is the LAST command's; chain a sequence with && ('false; echo ok' exits 0)."
            echo '```'
            # The suite's own failure is the expected one and is handled here; every other failure propagates.
            suite_rc=0
            SUITE_OUT="$(cd "$SUITE_CWD" && bash -c "$TEST_CMD" 2>&1 < /dev/null)" || suite_rc=$?
            printf '%s\n' "$SUITE_OUT" | tail -n 40
            echo '```'
            if [ "$suite_rc" -eq 0 ]; then
              echo "PASS - the committed tree passes its own suite."
              suite_ran=1
            else
              echo "FAIL - the committed tree does NOT pass its own suite (exit $suite_rc, see above)."
              status=1
            fi
            printf '%s\n' "$SUITE_OUT" > "$SUITE_LOG"
            echo "Full suite output: $SUITE_LOG"
          fi
        fi
      fi
      echo
      echo "## 3. python3, which the sweep and hunt dossiers need to cap the embedded diff"
      if python3 -I -c '' < /dev/null > /dev/null 2>&1; then
        echo "PASS - python3 runs."
      else
        echo "FAIL - python3 is not runnable here, so no sweep or hunt dossier could be written."
        status=1
      fi
      echo
      echo "## Verdict"
      if [ "$status" -ne 0 ]; then
        echo "FAIL - fix this before spending any model budget."
      elif [ "$suite_ran" -eq 1 ]; then
        echo "PASS - proceed to the sweep and the hunt."
      elif [ "$FULL_SUITE" = "off" ]; then
        echo "PASS (full-suite: off, the suite was not run) - proceed to the sweep and the hunt."
      else
        echo "INCOMPLETE - the tree is clean but the suite did not run. Re-run with a test command."
      fi
    } > "$PHASE0"
    cat -- "$PHASE0"
    echo "Phase 0 (preflight) -> $PHASE0" >&2
    if [ "$status" -ne 0 ]; then exit 1; fi
    if [ "$suite_ran" -eq 0 ] && [ "$FULL_SUITE" != "off" ]; then exit 3; fi
    stamp preflight
    exit 0
    ;;

  dossier)
    if [ -n "$PROBE_CMD" ]; then
      echo "note: the availability check runs in 'run' only; dossier does not probe the model" >&2
    fi
    if [ "$phase" = "hunt" ]; then shard_plan_validate; fi
    require_predecessors "$phase"
    init_scratch
    clear_phase_reuse "$phase"
    begin_phase "$phase"
    dossier="$SCRATCH/$(state_key "$phase")-dossier.md"
    # The phase's checkout exists before its dossier, which names it on its CHECKOUT: line.
    # A phase that fails before its dossier path reaches the caller never started: it leaves no
    # launch, binding, partial dossier or checkout behind (set -e included).
    unstart_phase() {
      local key; key="$(state_key "$phase")"
      rm -f -- "$dossier" "$RUN_DIR/$key.launch" "$RUN_DIR/$key.binding" "$RUN_DIR/$key.primary" \
        "$RUN_DIR/$key.dossier"
      write_dossier_sizes
    }
    checkout_rc=0
    checkout="$(make_checkout)" || checkout_rc=$?
    if [ "$checkout_rc" -ne 0 ]; then
      unstart_phase
      die "$checkout_rc" "could not create the throwaway checkout for the $phase phase (status $checkout_rc; see the error above)."
    fi
    # Until the dossier path is delivered on stdout, any exit removes that checkout and unregisters
    # it; on success, 'cleanup' removes it once the phase is recorded.
    DOSSIER_CHECKOUT="$checkout"
    trap 'rc=$?; trap - EXIT; [ "$rc" -ne 0 ] || rc=1
      echo "ERROR: could not write the $phase dossier (exit $rc); the phase never started, and its checkout is removed." >&2
      ( remove_checkout "$DOSSIER_CHECKOUT" ) >/dev/null || echo "WARNING: could not remove checkout $DOSSIER_CHECKOUT (see above)" >&2
      unstart_phase
      exit "$rc"' EXIT
    write_dossier "$phase" "$dossier" "$checkout"
    write_size_sidecar "$phase" "$dossier"
    bind_phase "$phase"
    echo "CHECKOUT: $checkout" >&2
    echo "Work only in that checkout (never the primary checkout); the $phase dossier names it too. Remove it with 'cleanup $checkout' once the phase is recorded." >&2
    shard_hint=""
    if [ "$phase" = "hunt" ]; then
      if [ "$SHARD_SET" -eq 1 ]; then
        shard_hint=" and the same --shard $SHARD_K/$SHARD_N (or the same ADVERSARIAL_SHARD)"
      else
        shard_hint=" and no --shard (this dossier recorded shard=none; clear ADVERSARIAL_SHARD too)"
      fi
    fi
    echo "Save the $phase report to $(artifact_for "$phase"), then run 'record $phase' with the same --base, --spec and --no-sweep${shard_hint}." >&2
    printf '%s\n' "$dossier"
    trap - EXIT
    ;;

  record)
    if [ -n "$PROBE_CMD" ]; then
      echo "note: the availability check runs in 'run' only; record does not probe the model" >&2
    fi
    if [ "$phase" = "hunt" ]; then shard_plan_validate; fi
    require_predecessors "$phase"
    rc_accept=0
    reason_file="$(mktemp -p "$RUN_DIR" record-reason.XXXXXX)" \
      || die 2 "could not create a status file in the run directory"
    accept_in_child "$phase" "" "$reason_file" || rc_accept=$?
    # shellcheck disable=SC2086 # the signal list is meant to split
    trap - $ARB_SIGNALS
    if [ "$rc_accept" -ne 0 ] && [ -n "$ACCEPT_SIGNAL" ]; then
      printf 'adversarial-pipeline: interrupted (exit %s); this phase is not accepted\n' "$ACCEPT_SIGNAL" >&2
      rc_accept="$ACCEPT_SIGNAL"
    elif [ -n "$ACCEPT_SIGNAL" ]; then
      printf 'adversarial-pipeline: interrupted (exit %s) after the phase was accepted; it stays accepted\n' "$ACCEPT_SIGNAL" >&2
    fi
    if [ "$rc_accept" -ne 0 ]; then
      diagnose_phase "$phase" "$rc_accept" "$(cat -- "$reason_file" 2>/dev/null || true)" "$(artifact_for "$phase")"
      rm -f -- "$reason_file"
      exit "$rc_accept"
    fi
    rm -f -- "$reason_file"
    echo "Phase $phase accepted -> $(artifact_for "$phase")" >&2
    ;;

  run)
    [ -n "$AGENT_CMD" ] || die 2 "--agent-cmd (or ADVERSARIAL_AGENT_CMD) is required; build it from the profile agent for this phase."
    fill_template "$AGENT_CMD" prompt_file=ADVERSARIAL_PROMPT_FILE output_file=ADVERSARIAL_OUTPUT_FILE \
      checkout=ADVERSARIAL_CHECKOUT > /dev/null || die 2 "--agent-cmd cannot be filled (see the reason above)"
    if [ "$phase" = "hunt" ]; then shard_plan_validate; fi
    PHASE_START=$SECONDS
    CHECKOUT_PATH=""
    COMPLETION_EMITTED=0
    install_run_signal_traps
    trap on_run_exit EXIT
    # Reuse covers the sweep and hunt model phases only. It is evaluated before begin_phase so a
    # reused phase writes no launch marker and enters through its own acceptance path; a miss prints
    # its one line and falls through to the normal launch. Preflight and arbitrate are never reused.
    clear_phase_reuse "$phase"
    # A sharded hunt invocation is not reusable either: its artifacts are a shard set, so it launches
    # fresh and prints no reuse line.
    if [ "$phase" = "sweep" ] || { [ "$phase" = "hunt" ] && [ "$SHARDED" -eq 0 ]; }; then
      if try_reuse "$phase"; then exit 0; fi
    elif [ "$phase" = "arbitrate" ]; then
      record_reuse_line "$phase" "reuse: miss reason=no accepted run"
    fi
    # From here the phase attempt is real, so every exit reports completion; a missing predecessor is
    # one of those failures, not a refusal before the attempt starts. The attempt first drops this
    # phase's own previous output, so a refused re-run can never leave an older report acceptable,
    # and only then checks its predecessors, so no launch, binding or plan is written for an attempt
    # that never starts. The primary-checkout baseline is taken before the probe, so a probe that
    # writes into the checkout cannot hide inside it, and stale logs go first: a diagnosis must never
    # show a previous attempt's streams as this attempt's.
    drop_own_output "$phase"
    require_predecessors "$phase"
    begin_phase "$phase"
    # A sharded hunt launches by design, so its one reuse line is a miss; it is written after the
    # plan exists, so a plan-write failure still reports only that failure.
    if [ "$phase" = "hunt" ] && [ "$SHARDED" -eq 1 ]; then
      record_reuse_line "$phase" "reuse: miss reason=no accepted run"
    fi
    bind_phase "$phase"
    out="$(artifact_for "$phase")"
    errlog="$RUN_DIR/$(state_key "$phase")-agent.err"
    agentlog="$RUN_DIR/$(state_key "$phase")-agent.log"
    rm -f -- "$errlog" "$agentlog"
    init_scratch
    dossier="$SCRATCH/$(state_key "$phase")-dossier.md"
    if [ "$SECONDS" -ge "$(( PHASE_START + TIMEOUT ))" ]; then
      fail_phase 19 "the $phase phase was killed by --timeout: the ${TIMEOUT}s phase deadline expired while preparing the run directory (model=$MODEL_LABEL); the phase is a failure, not a clean one."
    fi
    # One deadline for the whole phase, measured from its start: everything that runs under it,
    # the probe and the throwaway checkout included, shares the remaining budget.
    phase_deadline=$(( PHASE_START + TIMEOUT ))
    # The availability check runs before the dossier is built and before any agent command.
    if [ -n "$PROBE_CMD" ]; then
      availability_probe "$phase" "$phase_deadline"
      if primary_changed "$(state_key "$phase")"; then
        fail_phase 18 "the primary checkout ($ROOT) changed while the availability check for the $phase phase ran; this phase is not accepted. Inspect 'git status' there.$PRIMARY_CHANGES"
      fi
    fi
    printf 'adversarial-pipeline: phase=%s%s model=%s; %s\n' "$phase" "$SHARD_LABEL" "$MODEL_LABEL" "$availability_state" >&2
    # Every phase gets its own throwaway checkout; no agent ever runs in the primary checkout. It
    # exists before the dossier is written, because the dossier names it on its CHECKOUT: line.
    CHECKOUT_DEADLINE="$phase_deadline"
    checkout_rc=0
    checkout="$(make_checkout)" || checkout_rc=$?
    unset CHECKOUT_DEADLINE
    if [ "$checkout_rc" -eq 124 ]; then
      fail_phase 19 "the $phase phase was killed by --timeout: the ${TIMEOUT}s phase deadline expired while creating the throwaway checkout (model=$MODEL_LABEL); the phase is a failure, not a clean one."
    fi
    if [ "$checkout_rc" -ne 0 ]; then
      fail_phase "$checkout_rc" "could not create the throwaway checkout for the $phase phase (status $checkout_rc; see the error above); the phase never started."
    fi
    CHECKOUT_PATH="$checkout"
    # A failed write exits through on_run_exit (set -e), which reports it and removes the checkout.
    DOSSIER_PENDING=1
    write_dossier "$phase" "$dossier" "$checkout"
    DOSSIER_PENDING=0
    DOSSIER_WRITTEN=1
    # Each placeholder becomes a reference to the exported variable holding its value, so no path
    # is ever parsed as shell code, quoted or not in the template.
    fill_args=(prompt_file=ADVERSARIAL_PROMPT_FILE checkout=ADVERSARIAL_CHECKOUT)
    result_out="$out"
    if [[ "$AGENT_CMD" == *"{output_file}"* ]]; then
      fill_args+=(output_file=ADVERSARIAL_OUTPUT_FILE)
      result_out="$agentlog"
    fi
    line="$(fill_template "$AGENT_CMD" "${fill_args[@]}")" \
      || fail_phase 2 "the --agent-cmd template could not be filled (see the reason above)"
    remaining=$(( phase_deadline - SECONDS ))
    if [ "$remaining" -le 0 ]; then
      fail_phase 19 "the $phase phase was killed by --timeout: the ${TIMEOUT}s phase deadline expired before the agent command could start (model=$MODEL_LABEL); the phase is a failure, not a clean one, and nothing was substituted for it."
    fi
    export ADVERSARIAL_SESSION_SCRATCH="${SESSION_SCRATCH:-$SCRATCH}"
    export ADVERSARIAL_PROMPT_FILE="$dossier" ADVERSARIAL_CHECKOUT="$checkout"
    if [ "$result_out" = "$agentlog" ]; then export ADVERSARIAL_OUTPUT_FILE="$out"; else unset ADVERSARIAL_OUTPUT_FILE; fi
    # The cd stands alone on its line, so a failed cd stops the agent instead of guarding only the
    # template's first command and running the rest in the primary checkout.
    run_guarded "cd -- \"\$ADVERSARIAL_CHECKOUT\" || exit 1"$'\n'"${line}" "$remaining" "$dossier" "$result_out" "$errlog" "$phase"
    unset ADVERSARIAL_SESSION_SCRATCH ADVERSARIAL_PROMPT_FILE ADVERSARIAL_CHECKOUT ADVERSARIAL_OUTPUT_FILE
    if [[ "$AGENT_CMD" != *"{output_file}"* ]]; then
      cp -- "$out" "$agentlog" 2>/dev/null || true   # the agent's stdout is both the artifact and its log
    fi
    changed_note=""
    if primary_changed "$(state_key "$phase")"; then
      changed_note=" It also changed the primary checkout ($ROOT), which no later phase would accept.$PRIMARY_CHANGES"
    fi
    if [ "$RUN_TIMED_OUT" -eq 1 ]; then
      fail_phase 19 "the $phase phase was killed by --timeout: its whole process group received SIGKILL ${RUN_ELAPSED}s into the ${TIMEOUT}s deadline (model=$MODEL_LABEL); the phase is a failure, not a clean one, and nothing was substituted for it.${changed_note}"
    fi
    if [ "$RUN_RC" -ne 0 ]; then
      if [ "$RUN_RC" -ge 128 ]; then
        fail_phase 15 "the $phase agent command was killed by signal $((RUN_RC - 128)) (exit $RUN_RC, model=$MODEL_LABEL); this phase is failed, not clean, and nothing was substituted for it.${changed_note}"
      fi
      fail_phase 15 "the $phase agent command failed (exit $RUN_RC, model=$MODEL_LABEL); this phase is failed, not clean, and nothing was substituted for it.${changed_note}"
    fi
    if [ -n "$changed_note" ]; then
      fail_phase 18 "the primary checkout ($ROOT) changed while the $phase agent ran; this phase is not accepted. Inspect 'git status' there.$PRIMARY_CHANGES"
    fi
    rc_accept=0
    reason_file="$(mktemp -p "$RUN_DIR" accept-reason.XXXXXX)" \
      || fail_phase 2 "could not create a status file in the run directory"
    accept_in_child "$phase" "$errlog" "$reason_file" || rc_accept=$?
    if [ "$rc_accept" -eq 0 ]; then PHASE_ACCEPTED=1; fi
    install_run_signal_traps
    if [ "$rc_accept" -ne 0 ] && [ -n "$ACCEPT_SIGNAL" ]; then
      rm -f -- "$reason_file"
      on_signal "$ACCEPT_SIGNAL"
    elif [ -n "$ACCEPT_SIGNAL" ]; then
      printf 'adversarial-pipeline: interrupted (exit %s) after the phase was accepted; it stays accepted\n' "$ACCEPT_SIGNAL" >&2
    fi
    if [ "$rc_accept" -ne 0 ]; then
      fail_phase "$rc_accept" "$(cat -- "$reason_file" 2>/dev/null || true)"
    fi
    rm -f -- "$reason_file"
    echo "Phase $phase -> $out" >&2
    if [ "$phase" = "arbitrate" ]; then
      cat -- "$out" || {
        echo "ERROR: could not deliver the arbitration report (see the error above); the phase is accepted and stamped at $out, but its report did not reach stdout" >&2
        exit 1
      }
    fi
    ;;

  checkout) make_checkout || die 2 "could not create the throwaway checkout" ;;
  checklist) checklist_items ;;
  paths)
    printf 'run %s\npreflight %s\nsuite_log %s\nsweep %s\n' \
      "$RUN_DIR" "$PHASE0" "$SUITE_LOG" "$PHASE1"
    if plan_exists; then
      plan_read
      plan_k=1
      while IFS= read -r plan_path; do
        printf 'hunt.%s %s\n' "$plan_k" "$plan_path"
        plan_k=$(( plan_k + 1 ))
      done < <(plan_paths)
    else
      printf 'hunt %s\n' "$PHASE2"
    fi
    printf 'arbitrate %s\n' "$PHASE3"
    # The reuse hit and miss counts, and one line per phase accepted for this head from an earlier run.
    hits=0 misses=0
    for p in preflight sweep hunt arbitrate; do
      f="$RUN_DIR/$p.reuse-line"
      [ -f "$f" ] || continue
      case "$(head -n 1 -- "$f")" in
        "reuse: hit "*) hits=$(( hits + 1 )) ;;
        "reuse: miss "*) misses=$(( misses + 1 )) ;;
      esac
    done
    printf 'reuse_hits %s\nreuse_misses %s\n' "$hits" "$misses"
    for p in sweep hunt; do
      f="$RUN_DIR/$p.reuse"
      [ -f "$f" ] || continue
      ident="$(sed -n 's/^identity=//p' "$f" | head -n 1)"
      prod="$(sed -n 's/^run=//p' "$f" | head -n 1)"
      printf 'reused %s %s %s\n' "$p" "$ident" "$prod"
    done
    # The size log stays the final line, as it was before the reuse lines.
    printf 'dossier_sizes %s\n' "$RUN_DIR/dossier-sizes.md"
    ;;
esac
