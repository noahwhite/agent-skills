"""The shared run-metrics reference and the runtime usage map (SKL-44).

Each test pins an exact sentence or table-header fragment, so deleting the guarded phrase
from the source file fails the named test.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
METRICS = ROOT / "shared" / "metrics.md"


def metrics_text() -> str:
    assert METRICS.is_file(), "shared/metrics.md is missing"
    return METRICS.read_text()


def metrics_prose() -> str:
    """The file without its fenced blocks, so a rule moved into an example no longer counts."""
    return re.sub(r"```.*?```", "", metrics_text(), flags=re.S)


def template_block() -> str:
    text = metrics_text()
    assert text.count("```text") == 1, "expected exactly one summary template block"
    return text.split("```text", 1)[1].split("```", 1)[0]


def flat(text: str) -> str:
    """Join wrapped lines so a pinned sentence matches across a line break."""
    return " ".join(text.split())


def assert_states(text: str, phrase: str) -> None:
    assert flat(phrase) in flat(text), f"missing: {phrase}"


# A1: what is collected, per launch.
ROW_SCOPE = (
    "Record one row per subagent or command launch that the facilitator or coordinator itself "
    "spawns, including each re-launch and the tracker-write preflight where the skill has one."
)
ROUND_COUNTERS = "Round counters are not rows; they are listed separately under the extras below."
USAGE_SOURCE = (
    "What each runtime's usage report returns is in the \"Read a subagent's usage (duration, "
    "tokens, tool calls)\" row of `references/runtimes.md`, and for a shell-launched agent in its "
    "\"Usage from shell-launched agents\" rule."
)
FIELD_MARKERS = ["Role", "Runtime", "Model", "Effort", "Duration", "Start", "End", "Tokens", "Tool calls"]
ROW_FIELDS = [
    pytest.param("1. **Role:** the role the launch filled.", id="role"),
    pytest.param(
        "2. **Runtime:** the role's configured `runtime` value; for a `story-to-done` role, the "
        "session runtime it was launched on, since that skill's arguments set only model and effort.",
        id="runtime",
    ),
    pytest.param(
        "The runtime is recorded as a data value; this file names no runtime's tools or paths.",
        id="runtime-is-data",
    ),
    pytest.param("3. **Model:** the model the launch ran on.", id="model"),
    pytest.param(
        "4. **Effort:** the reasoning effort the launch ran at, or `not set` where the role has none.",
        id="effort-not-set",
    ),
    pytest.param(
        "5. **Duration:** the wall-clock duration the facilitator or coordinator measures from "
        "timestamps it takes immediately before the launch and after the launch returns; it is "
        "derived from those same two instants the `Start` and `End` fields record, with no "
        "separate measurement.",
        id="duration",
    ),
    pytest.param(
        "6. **Start:** the UTC instant taken immediately before the launch.",
        id="start",
    ),
    pytest.param(
        "7. **End:** the UTC instant taken when the launch returns.",
        id="end",
    ),
    pytest.param(
        "Each is a UTC timestamp in whole-second RFC 3339 form `YYYY-MM-DDTHH:MM:SSZ`, with no "
        "fractional seconds.",
        id="timestamp-form",
    ),
    pytest.param(
        "The metrics file keeps recording both as epoch seconds exactly as the existing `start` "
        "and `end` record forms write them, and the renderer converts each recorded instant to "
        "this form by truncating to whole seconds.",
        id="on-disk-epoch-seconds",
    ),
    pytest.param(
        "The `Start` and `End` cells are those instants shown to whole seconds, so Duration is "
        "never estimated from them.",
        id="cells-are-instants",
    ),
    pytest.param(
        "8. **Tokens:** the token count the runtime's usage report returns for that launch.",
        id="token-count",
    ),
    pytest.param(
        "9. **Tool calls:** the tool-call count the runtime's usage report returns for that launch.",
        id="tool-call-count",
    ),
    pytest.param(
        "A launch of a shell command that fills no configured role names what the command does as "
        "its role, records `command` as its runtime, and records `not set` for its model and effort; "
        "a spawned role, including one that runs a tracker-write preflight, records its own "
        "configured runtime, model, and effort.",
        id="command-launch-values",
    ),
]
FIGURE_RULES = [
    pytest.param(
        "Roles spawned inside a delegated role get no row; their usage counts only if the "
        "parent's figure is stated to include it.",
        id="nested-role-no-row",
    ),
    pytest.param(
        "A figure the runtime does not return is `not reported`; it is never estimated or inferred.",
        id="not-reported",
    ),
    pytest.param(
        "A figure the runtime returns only per step or per event, never as one figure for the "
        "launch, is `not reported`; summing the steps would infer it.",
        id="per-step-not-reported",
    ),
    pytest.param("A resumed role's figures are recorded as returned.", id="resumed-as-returned"),
    pytest.param(
        "A figure that is cumulative over earlier launches is marked `cumulative` in its row and "
        "is excluded from the run total unless the runtime separately reports a launch-scoped figure.",
        id="cumulative",
    ),
    pytest.param(
        "The elapsed wall-clock runs from the recorded `invocation_start`, the UTC timestamp taken "
        "with a command right after the todo list is created, once the `metrics` switch resolved on, "
        "to `invocation_end`, a UTC "
        "timestamp taken with a command immediately before the closing message or closing report, "
        "or, where the skill composes the summary before that message, immediately before the "
        "summary is composed.",
        id="total-elapsed",
    ),
    pytest.param(
        "A posted summary and the closing report therefore share one `invocation_end`, and the elapsed "
        "it reports excludes the post and its read-back.",
        id="total-elapsed-posted-summary",
    ),
    pytest.param(
        "Elapsed is computed from those two recorded timestamps only, never from file, directory, "
        "or log times, and is never estimated.",
        id="total-elapsed-recorded-only",
    ),
    pytest.param(
        "When `invocation_start` was not recorded, the elapsed wall-clock reads `not reported`.",
        id="total-elapsed-not-reported",
    ),
    pytest.param(
        "When `invocation_end` was not recorded, the elapsed wall-clock also reads `not reported`.",
        id="total-elapsed-no-end-not-reported",
    ),
    pytest.param(
        "Per figure (tokens and tool calls), the sum of the launch-scoped figures that were reported.",
        id="total-sum",
    ),
    pytest.param(
        "A per-figure total with no reported launch-scoped figure reads `not reported`, never `0`.",
        id="total-none-reported",
    ),
    pytest.param(
        "A total is labelled `partial`, with the count of launches not reported and the count "
        "excluded as `cumulative`, only when either count is non-zero.",
        id="partial-non-zero",
    ),
    pytest.param(
        "An invocation that performs no launch states `no launches`, the end state or stop reason, "
        "and `not applicable` for every per-figure total.",
        id="no-launches",
    ),
]
REFINEMENT_EXTRAS = [
    pytest.param("- **Accept rounds:** the number of accept rounds run.", id="accept-rounds"),
    pytest.param(
        "- **Pointing rounds:** one per blind value collection: Step 3, each split slice estimate under the Split "
        "rule, and each anchoring recovery re-run.",
        id="pointing-rounds",
    ),
    pytest.param(
        "- **Re-votes:** one per Step 4 re-vote.",
        id="re-votes",
    ),
    pytest.param("- **Anchoring events:** the number of anchoring events.", id="anchoring-events"),
    pytest.param(
        '- **Outcome:** one of: the recorded estimate; "refined, not pointed (<type>)" for an accepted Bug, '
        'Investigation or Spike; "not accepted" with the two-round cap for a Bug, an Investigation or a Spike; '
        "unpointed, which on the Step 4 residual "
        "variance rule is the variance stop that names the story and the derived values; split with the "
        "slice count, plus `needs input` for each slice that stopped unpointed; or the stop reason, including "
        "`needs input` on a denied tracker write, `missing valid value` on a Step 3 off-sequence stop, or the "
        "Step 4 unpointed variance stop.",
        id="outcome",
    ),
    pytest.param(
        "- **Denied tracker writes fallback:** whether the denied tracker writes fallback was used.",
        id="fallback-used",
    ),
]
STORY_TO_DONE_EXTRAS = [
    pytest.param("- **QA rounds:** the number of QA rounds.", id="qa-rounds"),
    pytest.param("- **Failed items:** the failed items per QA round.", id="failed-items"),
    pytest.param("- **Fix rounds:** the number of fix rounds.", id="fix-rounds"),
    pytest.param("- **PRs merged:** the number of PRs merged.", id="prs-merged"),
    pytest.param(
        "- **Start:** the state found at the start, and whether the implementation step ran.",
        id="start-state",
    ),
    pytest.param(
        "- **Time to deployment review:** from the invocation's start to the coordinator's "
        "read-back confirming `profile.tracker.states.in_deployment_review`; `not applicable` when "
        "the implementation step did not run or the story never reached that state.",
        id="time-to-deployment-review",
    ),
    pytest.param(
        "- **QA round durations:** each QA round's duration, which is its launch row's duration.",
        id="qa-round-duration",
    ),
    pytest.param("- **End state:** Done or the stop reason.", id="end-state"),
]
TEMPLATE_BLOCK = [
    pytest.param(
        "Run metrics: <skill> <story key> - <end state or stop reason>", id="heading-line"
    ),
    pytest.param(
        "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |",
        id="row-header",
    ),
    pytest.param("|---|---|---|---|---|---|---|---|---|", id="row-separator"),
    pytest.param(
        "| <role> | <runtime> | <model or not set> | <effort or not set> | <duration> | <start> "
        "| <end> | <tokens> | <tool calls> |",
        id="row-placeholder",
    ),
    pytest.param("<one line per extra of this skill: name: value>", id="extra-lines"),
    pytest.param("Totals", id="totals-heading"),
    pytest.param(
        "- Elapsed wall-clock: <elapsed> (<invocation_start> to <invocation_end>)", id="totals-elapsed"
    ),
    pytest.param("- Tokens: <sum> [partial: <n> not reported, <n> cumulative]", id="totals-tokens"),
    pytest.param(
        "- Tool calls: <sum> [partial: <n> not reported, <n> cumulative]", id="totals-tool-calls"
    ),
]
TEMPLATE_PLACEHOLDERS = {
    "<skill>", "<story key>", "<end state or stop reason>", "<role>", "<runtime>", "<model or not set>",
    "<effort or not set>", "<duration>", "<start>", "<end>", "<tokens>", "<tool calls>",
    "<one line per extra of this skill: name: value>", "<elapsed>", "<invocation_start>",
    "<invocation_end>", "<sum>", "<n>",
}
TEMPLATE_PROSE = [
    pytest.param(
        "The heading line names the skill, the story key, and the invocation's end state or stop "
        "reason.",
        id="template-heading-rule",
    ),
    pytest.param(
        "Each launch gets one table row with the fields in the order above; a figure cell holds "
        "the number, `not reported`, or the number followed by `cumulative`.",
        id="template-row-per-launch",
    ),
    pytest.param(
        "Rows are listed in launch order, so the n-th row for a role is that role's n-th launch.",
        id="template-launch-order",
    ),
    pytest.param(
        "An extra with one value per QA round lists the values on its one line in round order, "
        "as `round 1: <value>; round 2: <value>`, with a `;` inside a value written as `\\;`.",
        id="template-per-round-extra",
    ),
    pytest.param(
        "In a cell value, a `|` is written as `\\|` and a line break as a space.",
        id="template-cell-escaping",
    ),
    pytest.param(
        "When the elapsed wall-clock is `not reported`, a timestamp that was not recorded reads "
        "`not recorded` in its place.",
        id="template-elapsed-not-recorded",
    ),
    pytest.param(
        "The `Start` and `End` cells show the launch's recorded instants as whole-second UTC "
        "timestamps (`YYYY-MM-DDTHH:MM:SSZ`); each absent timestamp reads `not recorded`, never "
        "an estimate.",
        id="template-start-end-cells",
    ),
    pytest.param(
        "Each row carries only its own launch's `Start` and `End`: rows pair by row label, never "
        "by role, so a resumed launch neither inherits nor overwrites an earlier launch's "
        "timestamps and overlapping launches that finish in a different order from dispatch keep "
        "their own values.",
        id="template-row-label-pairing",
    ),
    pytest.param(
        "With no launches, the table is replaced by the line `no launches`, the elapsed wall-clock "
        "is still given, and each per-figure total reads `not applicable`.",
        id="template-no-launches",
    ),
]


NEVER_FROM_FILE_TIMES = (
    "Elapsed is computed from those two recorded timestamps only, never from file, directory, "
    "or log times, and is never estimated."
)


def test_run_totals_gives_elapsed_no_other_time_source():
    section = flat(metrics_prose().split("### Run totals", 1)[1].split("\n### ", 1)[0])
    assert flat(NEVER_FROM_FILE_TIMES) in section
    rest = section.replace(flat(NEVER_FROM_FILE_TIMES), "").lower()
    for source in ("file time", "file, directory", "directory time", "log time", "mtime", "modification time", "creation", "estimat", "infer"):
        assert source not in rest, f"Run totals names another elapsed source: {source}"


def test_one_row_per_launch_the_poster_spawns():
    assert_states(metrics_prose(), ROW_SCOPE)


def test_round_counters_are_listed_separately():
    assert_states(metrics_prose(), ROUND_COUNTERS)


def test_usage_source_names_the_row_and_the_shell_launched_rule():
    assert_states(metrics_prose(), USAGE_SOURCE)


@pytest.mark.parametrize("phrase", ROW_FIELDS)
def test_row_field(phrase):
    assert_states(metrics_prose(), phrase)


def test_row_fields_are_in_order():
    text = metrics_prose()
    positions = []
    for number, name in enumerate(FIELD_MARKERS, start=1):
        marker = f"{number}. **{name}:**"
        assert text.count(marker) == 1, f"expected exactly one {marker!r}"
        positions.append(text.index(marker))
    assert positions == sorted(positions)


@pytest.mark.parametrize("phrase", FIGURE_RULES)
def test_figure_rule(phrase):
    assert_states(metrics_prose(), phrase)


@pytest.mark.parametrize("phrase", REFINEMENT_EXTRAS)
def test_story_refinement_extra(phrase):
    assert_states(metrics_prose(), phrase)


@pytest.mark.parametrize("phrase", STORY_TO_DONE_EXTRAS)
def test_story_to_done_extra(phrase):
    assert_states(metrics_prose(), phrase)


@pytest.mark.parametrize("phrase", TEMPLATE_BLOCK)
def test_summary_template(phrase):
    assert phrase in template_block().splitlines(), f"missing template line: {phrase}"


def test_summary_template_lines_are_in_order():
    """TEMPLATE_BLOCK lists the template's lines in order; each appears once, in that order."""
    lines = template_block().splitlines()
    expected = [param.values[0] for param in TEMPLATE_BLOCK]
    assert [line for line in lines if line in expected] == expected


def test_summary_template_uses_only_the_listed_placeholders():
    assert set(re.findall(r"<[^<>]+>", template_block())) == TEMPLATE_PLACEHOLDERS
    for placeholder in TEMPLATE_PLACEHOLDERS:
        assert not re.search(r"path|dir|scratch|session|file", placeholder), placeholder


@pytest.mark.parametrize("phrase", TEMPLATE_PROSE)
def test_summary_template_rule(phrase):
    assert_states(metrics_prose(), phrase)


# A2: independence and posting rules.
INDEPENDENCE_AND_POSTING = [
    pytest.param(
        "Collected figures live only in one metrics file in the session's one scratch directory "
        "(the Scratch files rule in `references/runtimes.md`).",
        id="scratch-location",
    ),
    pytest.param(
        "Every skill passes each voter, engineer, and QA only its own per-role or per-story "
        "subdirectory of that directory, never the directory itself and never another role's "
        "files, so that no voter is handed another voter's votes or inputs.",
        id="own-subdirectory-only",
    ),
    pytest.param(
        "The poster the consuming skill names writes the metrics file and posts the summary: the "
        "facilitator for `story-refinement`, the coordinator for `story-to-done`.",
        id="writer-and-poster",
    ),
    pytest.param("The metrics file is never named in any brief.", id="never-named-in-a-brief"),
    pytest.param(
        "No brief and no voter-visible record contains this invocation's metrics or another "
        "role's figures from this invocation, other than the summary comment this invocation "
        "posts at its end.",
        id="independence-exclusion",
    ),
    pytest.param(
        "A summary comment an earlier invocation posted on the story is not a breach.",
        id="earlier-summary-not-a-breach",
    ),
    pytest.param(
        "Subject to the ordering below, the summary is posted at the end of every invocation that "
        "reaches a permitted post, as one comment on the story, read back, and repeated in the "
        "closing report (the facilitator's closing message where the skill has no report).",
        id="posting-and-read-back",
    ),
    pytest.param(
        "A resumed run is a new invocation and posts its own comment, except a resume in the same "
        "session after the owner authorizes the denied tracker writes fallback, which is the same "
        "invocation.",
        id="resumed-run",
    ),
    pytest.param(
        "Whenever the invocation ends before a post is permitted, the totals and the stop reason "
        "go in the closing report and no post is attempted.",
        id="closing-report",
    ),
    pytest.param(
        "If the post is denied or unavailable, the summary goes in the closing report with the "
        "denied write named, and no other tool or server is tried.",
        id="denied-write",
    ),
    pytest.param(
        "While a tracker write is denied and the owner has not authorized the denied tracker "
        "writes fallback, no post is attempted.",
        id="fallback-condition",
    ),
    pytest.param(
        "The comment contains no secrets and no local or scratch paths.", id="no-path-no-secret"
    ),
    pytest.param("The template has no placeholder for a path.", id="template-no-path"),
    pytest.param(
        "The comment is posted only when no further voter round will run in this invocation, "
        "after the pointing, unpointed, or split record and every slice re-estimate.",
        id="refinement-order-after-record",
    ),
    pytest.param(
        "On a stop before the pointing, unpointed or split record exists (for a Bug, an Investigation or a "
        "Spike, before the refinement comment exists), the comment is posted only after the three Stage 1 "
        "voter inputs are recorded and every voter context launched in the round that stopped "
        "has finished or stopped.",
        id="refinement-order-early-stop",
    ),
    pytest.param(
        "The comment is never posted while an anchoring recovery, its Step 3 re-run, or any Step 4 re-vote "
        "that follows them, is still to run in this invocation.",
        id="refinement-order-anchoring",
    ),
    pytest.param(
        "The coordinator makes no tracker write other than its summary comment: the delegated "
        "engineer and QA make their own writes, and failed QA items reach the engineer in the "
        "hand-back brief, never as a coordinator tracker write.",
        id="story-to-done-only-tracker-write",
    ),
    pytest.param("The coordinator never sets the story state.", id="story-to-done-never-sets-state"),
]


@pytest.mark.parametrize("phrase", INDEPENDENCE_AND_POSTING)
def test_independence_and_posting_rule(phrase):
    assert_states(metrics_prose(), phrase)


# SKL-240: the per-launch timestamps follow the independence rule.
START_END_INDEPENDENCE = (
    "The per-launch `Start` and `End` timestamps live only in the metrics file and the posted "
    "summary, and appear in no brief of any role (voter, reviewer, engineer, QA or other "
    "subagent)."
)


def test_independence_section_covers_the_per_launch_timestamps():
    section = metrics_prose().split("## Independence", 1)[1].split("\n## ", 1)[0]
    assert_states(section, START_END_INDEPENDENCE)


# SKL-240: every vendored copy of the metrics reference is regenerated, never hand-edited.
VENDORED_METRICS = [
    ROOT / "skills" / "adversarial-review-pipeline" / "references" / "metrics.md",
    ROOT / "skills" / "story-refinement" / "references" / "metrics.md",
    ROOT / "skills" / "story-to-done" / "references" / "metrics.md",
]


def test_every_vendored_metrics_copy_is_the_header_plus_the_source():
    header = (
        "<!-- GENERATED from shared/metrics.md by scripts/vendor_shared.py. "
        "Edit the source, then rerun the script. -->\n\n"
    )
    for copy in VENDORED_METRICS:
        assert copy.is_file(), f"missing vendored copy, run scripts/vendor_shared.py: {copy}"
        assert copy.read_text() == header + metrics_text(), f"stale vendored copy: {copy}"


# A3: registered in the shared index only.
README = ROOT / "shared" / "README.md"
README_ROW_START = "| `metrics.md` |"
README_ROW_DESCRIPTION = (
    "Run metrics: what a run collects - one row per launch carrying Role, Runtime, Model, Effort, "
    "Duration, Start, End, Tokens and Tool calls, where `Start` is taken immediately before the "
    "launch and `End` immediately after it returns, each a whole-second UTC timestamp - the "
    "summary template, and the independence and posting rules."
)
README_INTRO = "A capability listed here may wait for a later slice to compose it."


def files_table() -> list[str]:
    lines = README.read_text().splitlines()
    start = lines.index("| File | Capability |")
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return lines[start:end]


def test_shared_readme_lists_metrics():
    assert README.read_text().count(README_ROW_START) == 1, "expected exactly one metrics row"
    rows = [line for line in files_table() if line.startswith(README_ROW_START)]
    assert len(rows) == 1, "the metrics row is not in the Files table"
    assert rows[0].count("|") == 3 and rows[0].split("|")[2].strip() == README_ROW_DESCRIPTION, rows[0]


def test_shared_readme_intro_allows_an_uncomposed_capability():
    assert_states(README.read_text(), README_INTRO)


# A4: the runtime usage map.
RUNTIMES = ROOT / "shared" / "runtimes.md"
USAGE_ROW = "| Read a subagent's usage (duration, tokens, tool calls) |"
USAGE_BULLET = "- **Usage from shell-launched agents.**"
SCRATCH_BULLET = "- **Scratch files.**"
OTHER_AGENTS = (
    "Pass every other subagent and shell-launched agent you start the session's directory or a "
    "directory inside it."
)
EXAMPLE_HANDOFF = (
    "# per session. Pass each voter, engineer, or QA only its own subdirectory of the printed path,\n"
    "  # and every other subagent and shell-launched agent the printed path or a directory inside it."
)
RULES_HEADING = "## Rules that follow from the map\n"
OWN_SUBDIRECTORY = (
    "A skill passes each voter, engineer, or QA only its own subdirectory of the session "
    "directory, never the session directory itself and never another role's files, so that no "
    "voter is handed another voter's votes or inputs."
)
V1_INTRO = (
    "OpenCode V1 guidance is legacy, untested; a V1 observation recorded with its version in a "
    "cell is an observation, not V1 guidance."
)


def capability_table() -> list[str]:
    lines = RUNTIMES.read_text().splitlines()
    start = lines.index("| Capability | Claude Code | OpenCode (version-qualified) |")
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return lines[start:end]


def usage_row() -> str:
    assert RUNTIMES.read_text().count(USAGE_ROW) == 1, "expected exactly one usage row"
    rows = [line for line in capability_table() if line.startswith(USAGE_ROW)]
    assert len(rows) == 1, "the usage row is not in the capability table"
    return rows[0]


def rules_section() -> str:
    text = RUNTIMES.read_text()
    assert text.count(RULES_HEADING) == 1, RULES_HEADING
    rest = text[text.index(RULES_HEADING) + len(RULES_HEADING):]
    return rest[:rest.find("\n## ")] if "\n## " in rest else rest


def rule_bullet(start: str) -> str:
    assert RUNTIMES.read_text().count(start) == 1, f"expected exactly one {start!r} bullet"
    text = rules_section()
    assert start in text, f"{start!r} is not under {RULES_HEADING.strip()!r}"
    rest = text[text.index(start):]
    end = len(rest)
    for marker in ("\n- **", "\n## "):
        found = rest.find(marker, 1)
        if found != -1:
            end = min(end, found)
    return rest[:end]


def usage_bullet() -> str:
    return rule_bullet(USAGE_BULLET)


def test_scratch_files_rule_passes_each_role_only_its_own_subdirectory():
    assert_states(rule_bullet(SCRATCH_BULLET), OWN_SUBDIRECTORY)


def test_scratch_files_rule_no_longer_passes_the_session_directory():
    # Join wrapped lines of the shell example's comments so a rewrapped sentence is still found.
    bullet = flat(re.sub(r"\n\s*#\s*", " ", rule_bullet(SCRATCH_BULLET))).lower()
    for removed in (
        "pass the session's directory to every subagent",
        "pass the printed path to every subagent",
    ):
        assert removed not in bullet, removed
    # Any rewording that hands the session directory to every subagent, agent, or voter.
    handoff = re.compile(
        r"\b(?:pass|hand|give)\w*\s+(?:the\s+)?(?:session(?:'s)?\s+(?:scratch\s+)?directory|printed\s+path)"
        r"\s+to\s+(?:every|each|all)\s+(?!other\b)\w*\s*(?:subagent|agent|voter|engineer|qa)"
    )
    assert not handoff.search(bullet), handoff.search(bullet)


def test_scratch_files_rule_passes_every_other_agent_the_session_directory():
    assert_states(rule_bullet(SCRATCH_BULLET), OTHER_AGENTS)


def test_scratch_files_example_hands_each_role_only_its_own_subdirectory():
    assert EXAMPLE_HANDOFF in rule_bullet(SCRATCH_BULLET)


def test_runtime_map_intro_separates_v1_observations_from_v1_guidance():
    assert_states(RUNTIMES.read_text().split("\n|", 1)[0], V1_INTRO)


def row_cells(row: str) -> list[str]:
    """The cells of a Markdown table row, split on unescaped pipes."""
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", row)[1:-1]]


def test_runtime_map_has_one_usage_row_with_two_cells():
    cells = row_cells(usage_row())
    assert len(cells) == 3 and all(cells), "the row needs a Claude Code cell and an OpenCode cell"


def test_usage_row_claude_code_cell_is_version_qualified():
    claude_cell = row_cells(usage_row())[1]
    assert_states(claude_cell, "Observed on 2.1.312:")
    for field in ("`subagent_tokens`", "`tool_uses`", "`duration_ms`"):
        assert field in claude_cell, f"the Claude Code observation lost {field}"


def test_usage_row_opencode_cell_names_each_version_line():
    opencode_cell = row_cells(usage_row())[2]
    assert_states(opencode_cell, "V2 `opencode run`, observed on v2.2.0")
    assert_states(opencode_cell, "V1 (legacy, not V2 guidance), observed on 1.19.3:")
    for field in ("`step_finish`", "`part.tokens`", "`tool_use`", "`timestamp`"):
        assert field in opencode_cell, f"the OpenCode V1 observation lost {field}"


# SKL-132: OpenCode V2 `opencode run` usage comes from the session export.
def test_usage_row_no_longer_marks_v2_opencode_run_not_observed():
    opencode_cell = flat(row_cells(usage_row())[2])
    assert "V2 (2.1.2): `not observed`" not in opencode_cell
    v2_run = opencode_cell.split("V2 `opencode run`", 1)[1].split(". V2 `subagent`", 1)[0]
    assert "not observed" not in v2_run, v2_run


OPENCODE_ROW_FACTS = [
    pytest.param(
        "V2 `opencode run`, observed on v2.2.0 (the discovery pin above, the version in "
        "`.opencode-version` at the root of the agent-skills repository, is not necessarily the "
        "version this was observed on):",
        id="observation-version-not-discovery-pin",
    ),
    pytest.param("`opencode session export <session id>`", id="export-command"),
    pytest.param(
        "Tokens is `.info.tokens` `input` + `output` + `reasoning`, with `cache.read` and "
        "`cache.write` excluded",
        id="token-fields-cache-excluded",
    ),
    pytest.param(
        "Tool calls is the count of `type: \"tool\"` parts in the `content[]` of "
        "`type: \"assistant\"` messages, each part counted once",
        id="tool-part-count",
    ),
    pytest.param(
        "both figures cover the top-level session only, and child and subagent sessions are excluded",
        id="top-level-only",
    ),
    pytest.param(
        "the session id comes from the procedure in the \"Usage from shell-launched agents\" rule",
        id="session-id-procedure",
    ),
    pytest.param("V2 `subagent` tool launches: `not observed`, not run.", id="v2-subagent-not-observed"),
    pytest.param(
        "its `--format json` notes are legacy and are not a V2 usage source", id="v1-format-json-legacy"
    ),
]


@pytest.mark.parametrize("phrase", OPENCODE_ROW_FACTS)
def test_usage_row_opencode_cell_records_the_v2_export(phrase):
    assert_states(row_cells(usage_row())[2], phrase)


AC4_DEFAULT_FORMAT = "A metrics-on launch runs in the default output format, with no `--format json`."
AC4_NO_STREAM_EVENTS = (
    "No Tokens or Tool calls figure is derived from `step_finish` or other stream events: on "
    "v2.2.0 the stream emitted one `step_finish` for a session of two model steps, so summing "
    "it undercounts."
)
OPENCODE_BULLET_FACTS = [
    pytest.param(
        "For `runtime: command` launches whose command invokes `opencode run` on OpenCode V2, "
        "observed on v2.2.0, usage comes from the launch's session export, never from its output.",
        id="scope",
    ),
    pytest.param(AC4_DEFAULT_FORMAT, id="ac4-default-format"),
    pytest.param(AC4_NO_STREAM_EVENTS, id="ac4-no-stream-events"),
    pytest.param(
        "The session key is a launch-unique `--title`: a title no other session carries, which "
        "`story-refinement` fills through a role command's `{session_title}` placeholder.",
        id="ac2-key",
    ),
    pytest.param(
        "A launcher that does not fill the placeholder gives its launches no launch-unique title, so "
        "their usage is `not reported`.",
        id="ac2-unfilled-placeholder",
    ),
    pytest.param(
        "Metrics-on launches that this repository's skills control omit `--standalone`, so the "
        "session stays in the shared background service where the lookup below resolves it, and "
        "never use `--continue`.",
        id="ac11-no-standalone-no-continue",
    ),
    pytest.param(
        "A consumer profile's own OpenCode voter wrapper that passes `--standalone` is outside this "
        "repository and is not changed by it.",
        id="ac11-consumer-wrapper",
    ),
    pytest.param(
        "After the launch exits successfully, its session id is the id of the one entry of "
        "`opencode session list --format json --max-count 1000`, run from the launch's working "
        "directory, whose `title` equals the launch's title.",
        id="ac2-lookup",
    ),
    pytest.param(
        "Zero or more than one match records `not reported` for both cells; the newest session, or "
        "a session no other launch has claimed, is never taken in its place.",
        id="ac2-exactly-one",
    ),
    pytest.param(
        "An empty title matches no session, so it also records `not reported` for both cells.",
        id="ac10-empty-title",
    ),
    pytest.param(
        "Two concurrent launches in one project each resolve their own session, because their titles "
        "differ.",
        id="ac2-concurrent",
    ),
    pytest.param(
        "On v2.2.0, output of `opencode session` written to a pipe or a command substitution stopped "
        "at 262144 bytes, so a longer export did not parse; the list and the export are therefore "
        "written to files in a directory of their own inside the launch's scratch directory, never "
        "read through a pipe, and the directory is removed once the figures are read.",
        id="ac1-files-not-pipes",
    ),
    pytest.param(
        "Tokens is `.info.tokens` `input` + `output` + `reasoning` of the export, and Tool calls is "
        "the count of `type: \"tool\"` parts in the `content[]` of `type: \"assistant\"` messages, "
        "each part counted once.",
        id="ac1-formula",
    ),
    pytest.param(
        "Cache read and cache write (`.info.tokens.cache`) are excluded from Tokens.",
        id="ac1-cache-excluded",
    ),
    pytest.param(
        "The figures cover the top-level session only: a child or subagent session the launch spawns "
        "is a separate session, absent from the list, and its usage is excluded; the spawn itself is "
        "one tool part of the parent.",
        id="ac1-top-level-only",
    ),
    pytest.param(
        "A launch that resumes a session by explicit id (`-s <session id>`) exports that id in place "
        "of the lookup, and both figures are marked `cumulative`: the export covers the whole "
        "session, and v2.2.0 names no launch-scoped figure, since per-message `tokens` are per step.",
        id="ac3-resume-cumulative",
    ),
    pytest.param(
        "A list or an export that fails (on v2.2.0 an unknown id exits 1 with `Session not found`) "
        "or does not parse, or a missing session id, records `not reported` for both cells, and an "
        "absent field, or, for the tool count, an export with no messages or an assistant message "
        "without a `content` array, records `not reported` for its own cell; the launch counts toward the "
        "`partial` label of each affected total, and a cell never reads `0` and never carries "
        "another session's figure.",
        id="ac10-failure",
    ),
    pytest.param(
        "The list and the export read the launch's usage after its end timestamp is taken, so they "
        "are not part of its Duration.",
        id="reads-outside-duration",
    ),
    pytest.param(
        "Only the two derived figures are recorded; the raw export, prompts and tool output are never "
        "written to the summary, the story or the repository, and the export file exists only in the "
        "scratch directory until the figures are read.",
        id="ac12-privacy",
    ),
    pytest.param(
        "For any other `runtime: command` program, arbitrary `command` programs have no common usage "
        "contract.",
        id="other-commands",
    ),
]


@pytest.mark.parametrize("phrase", OPENCODE_BULLET_FACTS)
def test_usage_bullet_records_the_opencode_v2_procedure(phrase):
    assert_states(usage_bullet(), phrase)


def test_usage_bullet_never_sums_stream_events_for_opencode_v2():
    """AC4: outside the two prohibitions, no run output format or stream event is named.

    `opencode session list --format json` is the lookup's own listing format, not a run's.
    """
    bullet = flat(usage_bullet())
    for sentence in (AC4_DEFAULT_FORMAT, AC4_NO_STREAM_EVENTS):
        assert flat(sentence) in bullet, "the AC4 prohibition is missing"
        bullet = bullet.replace(flat(sentence), "")
    bullet = bullet.replace("session list --format json", "")
    for token in ("--format json", "--format=json", "step_finish", "stream event", "tool_use", "event stream"):
        assert token not in bullet, f"{token} appears outside its prohibition"


def test_usage_bullet_drops_the_old_command_contract_sentence():
    assert "For `runtime: command`, arbitrary" not in flat(usage_bullet())


# SKL-132 AC6: a session-level total is one figure for the launch.
SESSION_TOTAL_RULES = [
    pytest.param(
        "A figure the runtime reports as one total for the launch's whole session, such as a "
        "session-level export total read after the launch, is one figure for the launch: the "
        "per-step `not reported` rule above does not apply to it, and it enters the run total once "
        "per launch.",
        id="session-total-one-figure",
    ),
    pytest.param(
        "A resumed launch's session-level total also covers the earlier launches of that session, "
        "so it is `cumulative` under the rule below.",
        id="resumed-session-total-cumulative",
    ),
]


@pytest.mark.parametrize("phrase", SESSION_TOTAL_RULES)
def test_session_level_total_rule(phrase):
    figures = metrics_prose().split("### Figures", 1)[1].split("\n### ", 1)[0]
    assert_states(figures, phrase)


def test_session_level_total_rule_sits_between_the_per_step_and_cumulative_rules():
    figures = flat(metrics_prose().split("### Figures", 1)[1].split("\n### ", 1)[0])
    per_step = figures.index("summing the steps would infer it.")
    session = figures.index("is one figure for the launch:")
    cumulative = figures.index("A figure that is cumulative over earlier launches")
    assert per_step < session < cumulative


def test_usage_bullet_states_codex_observations_with_version():
    assert_states(usage_bullet(), "For `runtime: codex`, observed on codex-cli 0.163.0:")
    for field in ("`tokens used`", "`turn.completed`", "`usage`", "`command_execution`"):
        assert field in usage_bullet(), f"the codex observation lost {field}"


def test_usage_bullet_marks_other_codex_versions_not_observed():
    assert_states(usage_bullet(), "Any other codex version is `not observed` until it is run.")


def test_usage_bullet_distinguishes_not_observed_from_not_reported():
    assert_states(
        usage_bullet(),
        "`not observed` means the runtime or version line was not run; `not reported` means it "
        "ran and returned no figure.",
    )


def test_usage_row_and_bullet_name_the_metrics_reference_in_prose_only():
    for text in (usage_row(), usage_bullet()):
        assert "metrics.md" not in text, text
        assert "the run metrics reference" in text.lower(), text
