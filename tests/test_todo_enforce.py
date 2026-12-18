"""SKL-246: the todo enforcer hook for story-to-done and story-refinement main threads.

The payloads and transcript lines in tests/fixtures/todo_enforce/ are copied from the SKL-246 AC2
probe sessions; payloads.json records the Claude Code version they came from. Each test feeds the
enforcer one event at a time, as Claude Code does, against temporary state and task directories:
main() of the loaded source runs in this process with stdin, stdout, stderr and the environment
replaced, and one test runs a vendored copy as a real hook process.
SKL-265 adds the Stop report gate; its payloads are in stop-payloads.json, which records the Claude Code
version of its AC1 probe and marks each payload as copied from that probe or synthesized.
SKL-276 adds the update cadence; its payloads are in cadence-payloads.json, synthesized from the same
normalized PreToolUse schema, with the Claude Code version that schema came from.
"""

import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "shared" / "todo-enforce.py"
FIXTURES = ROOT / "tests" / "fixtures" / "todo_enforce"
FIXTURE = json.loads((FIXTURES / "payloads.json").read_text())
STOP_FIXTURE = json.loads((FIXTURES / "stop-payloads.json").read_text())
CADENCE_FIXTURE = json.loads((FIXTURES / "cadence-payloads.json").read_text())
PAYLOADS = {**FIXTURE["payloads"], **STOP_FIXTURE["payloads"], **CADENCE_FIXTURE["payloads"]}
SKILLS = ("story-to-done", "story-refinement")
EXEMPT = ("TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "ToolSearch", "Skill", "AskUserQuestion")
SESSION = "test-session"


def load_enforcer(source, name="todo_enforce_under_test"):
    """The enforcer as a module, from source text, so a test can also load a mutated copy."""
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    exec(compile(source, name + ".py", "exec"), module.__dict__)  # noqa: S102
    return module


ENFORCER = load_enforcer(SOURCE.read_text())


class ClosedStdout:
    """A stdout on a closed pipe: a short write is buffered, the failure shows at the flush."""

    def write(self, text):
        return len(text)

    def flush(self):
        raise BrokenPipeError("closed")


def test_the_fixtures_carry_no_home_paths_session_ids_or_account_details():
    text = "\n".join(p.read_text() for p in sorted(FIXTURES.iterdir()))
    assert "/home/" not in text and "/Users/" not in text
    assert "mcp__" not in text
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)
    assert not re.search(r"\ba[0-9a-f]{16}\b", text)
    assert "@" not in text


class Rig:
    def __init__(self, tmp_path, module=ENFORCER):
        self.module = module
        self.environ = {}
        self.state = tmp_path / "state"
        self.config = tmp_path / "config"
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.transcript = tmp_path / "transcript.jsonl"
        self.use_transcript("with-task-tools")

    def use_transcript(self, name):
        shutil.copyfile(FIXTURES / f"transcript-{name}.jsonl", self.transcript)

    def env(self):
        env = dict(HOME=str(self.home), XDG_STATE_HOME=str(self.state), CLAUDE_CONFIG_DIR=str(self.config))
        env.update(self.environ)
        return env

    def payload(self, name, **changes):
        data = copy.deepcopy(PAYLOADS[name]["payload"])
        data["session_id"] = SESSION
        data["transcript_path"] = str(self.transcript)
        data.update(changes)
        return data

    def raw(self, stdin, stdout=None):
        """One hook event: main() with stdin, stdout, stderr and the three directories replaced."""
        out, err = io.StringIO() if stdout is None else stdout, io.StringIO()
        with mock.patch.dict(os.environ, self.env()), mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main()
        return SimpleNamespace(
            returncode=code, stdout=out.getvalue() if stdout is None else "", stderr=err.getvalue())

    def state_file(self, name):
        return self.state / "agent-skills" / "todo-enforce" / SESSION / name

    def locking(self, monkeypatch, before_lock):
        """Replaces the enforcer's fcntl: before each lock is taken, before_lock(file name) runs, as
        another hook process would in that moment. Returns the (file name, operation) list."""
        real, taken = self.module.fcntl, []

        def flock(fh, operation):
            name = Path(fh.name).name
            if operation != real.LOCK_UN and not taken.count((name, operation)):
                taken.append((name, operation))
                before_lock(name)
            else:
                taken.append((name, operation))
            return real.flock(fh, operation)

        monkeypatch.setattr(self.module, "fcntl", SimpleNamespace(
            flock=flock, LOCK_EX=real.LOCK_EX, LOCK_NB=real.LOCK_NB, LOCK_UN=real.LOCK_UN))
        return taken

    def send(self, name, **changes):
        return self.raw(json.dumps(self.payload(name, **changes)))

    def task(self, task_id, status, subject="s"):
        folder = self.config / "tasks" / SESSION
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{task_id}.json").write_text(json.dumps({
            "id": task_id, "subject": subject, "description": "d", "status": status, "blocks": [], "blockedBy": [],
        }))

    def arm(self):
        assert_allowed(self.send("user_prompt_slash_story_to_done"))

    def tool(self, tool_name="Bash", **changes):
        if tool_name == "Bash":
            return self.send("main_pre_tool_use_bash", **changes)
        return self.send("main_pre_tool_use_bash", tool_name=tool_name, tool_input={}, **changes)

    def main_task(self, task_id, status, subject="s"):
        assert_allowed(self.send("main_task_created", task_id=task_id))
        self.task(task_id, status, subject)

    def report(self, text=None, name="stop_final_report", **changes):
        """A Stop whose last_assistant_message is text, by default a final report with the marker."""
        changes["last_assistant_message"] = REPORT if text is None else text
        return self.send(name, **changes)

    def subagent_task(self, task_id, status):
        assert_allowed(self.send("subagent_task_created", task_id=task_id))
        self.task(task_id, status)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def is_denied(res):
    if res.returncode != 0 or not res.stdout:
        return False
    out = json.loads(res.stdout)["hookSpecificOutput"]
    return out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"


def assert_allowed(res):
    assert (res.returncode, res.stdout) == (0, ""), res


def assert_denied(res, tool="Bash"):
    assert is_denied(res), res
    reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert tool in reason and "in_progress" in reason


def assert_refused(res, *fragments):
    assert (res.returncode, res.stdout) == (2, ""), res
    for fragment in fragments:
        assert fragment in res.stderr


# --- (a) sessions that loaded neither skill --------------------------------------------------


@pytest.mark.parametrize("prompt", ["user_prompt_plain", "user_prompt_agent_message"])
def test_a_session_that_loaded_neither_skill_is_never_denied(rig, prompt):
    assert_allowed(rig.send(prompt))
    assert_allowed(rig.tool())
    assert_allowed(rig.send("main_task_created"))
    rig.task("1", "pending")
    assert_allowed(rig.tool("Read"))
    assert_allowed(rig.send("main_task_completed"))
    assert not (rig.state / "agent-skills" / "todo-enforce" / SESSION / "armed").exists()


@pytest.mark.parametrize("skill", ["persona-staff-engineer", "story-to-done-extra"])
def test_loading_another_skill_does_not_arm(rig, skill):
    assert_allowed(rig.send("main_pre_tool_use_skill_story_to_done", tool_input={"skill": skill}))
    assert_allowed(rig.send("user_prompt_slash_story_to_done", prompt=f"/{skill} X-1"))
    assert_allowed(rig.tool())


# --- (b) arming through each AC2 activation signal --------------------------------------------


@pytest.mark.parametrize("skill", SKILLS)
@pytest.mark.parametrize("signal", ["slash-typed prompt", "Skill tool call"])
def test_each_activation_signal_arms_the_session(rig, signal, skill):
    assert_allowed(rig.tool())
    if signal == "slash-typed prompt":
        assert_allowed(rig.send("user_prompt_slash_story_to_done", prompt=f"/{skill} PROBE-0"))
    else:
        assert_allowed(rig.send("main_pre_tool_use_skill_story_to_done", tool_input={"skill": skill, "args": "X-1"}))
    assert_denied(rig.tool())


def test_a_bare_slash_command_arms_the_session(rig):
    assert_allowed(rig.send("user_prompt_slash_story_to_done", prompt="/story-refinement"))
    assert_denied(rig.tool())


def test_a_subagent_loading_the_skill_does_not_arm_the_main_thread(rig):
    assert_allowed(rig.send("subagent_pre_tool_use_bash", tool_name="Skill", tool_input={"skill": "story-to-done"}))
    assert_allowed(rig.tool())


# --- (c) the main thread needs a main-owned in_progress task ----------------------------------


def deny_without_any_task(rig):
    rig.arm()
    return is_denied(rig.tool())


def deny_with_a_pending_main_task(rig):
    rig.arm()
    rig.main_task("1", "pending")
    return is_denied(rig.tool("Read"))


def test_an_armed_session_with_no_task_denies_a_tool_call(rig):
    rig.arm()
    assert not (rig.config / "tasks").exists()
    res = rig.tool()
    assert_denied(res)
    assert "TaskCreated hook" in res.stderr
    assert "TaskCreated hook" in json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    rig.main_task("1", "pending")
    res = rig.tool()
    assert_denied(res)
    assert "TaskCreated" not in res.stdout


def test_an_armed_session_with_a_pending_main_task_denies_and_allows_once_it_is_in_progress(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_denied(rig.tool("Read"), "Read")
    rig.task("1", "in_progress")
    assert_allowed(rig.tool("Read"))
    rig.task("1", "completed")
    assert_denied(rig.tool("Read"), "Read")


def test_a_main_task_with_no_task_file_does_not_count(rig):
    rig.arm()
    assert_allowed(rig.send("main_task_created", task_id="7"))
    res = rig.tool()
    assert_denied(res)
    assert "has a task file under" in res.stderr


@pytest.mark.parametrize("tool", EXEMPT)
def test_the_task_tools_and_skill_loading_are_never_denied(rig, tool):
    rig.arm()
    assert_allowed(rig.tool(tool))


def test_the_probe_task_tool_calls_pass_while_nothing_is_in_progress(rig):
    rig.arm()
    for name in ("main_pre_tool_use_tool_search", "main_pre_tool_use_task_create", "main_pre_tool_use_task_update"):
        assert_allowed(rig.send(name))


# --- (d) a subagent's in_progress task does not satisfy the main thread -----------------------


def deny_with_only_a_subagent_task_in_progress(rig):
    rig.arm()
    rig.subagent_task("2", "in_progress")
    return is_denied(rig.tool())


def test_a_subagent_owned_in_progress_task_does_not_satisfy_the_main_thread(rig):
    rig.arm()
    rig.subagent_task("2", "in_progress")
    assert_denied(rig.tool())
    rig.main_task("1", "in_progress")
    assert_allowed(rig.tool())


def test_a_task_created_before_the_session_was_armed_is_main_owned(rig):
    rig.main_task("1", "in_progress")
    rig.arm()
    assert_allowed(rig.tool())
    rig.task("1", "pending")
    assert_refused(rig.send("main_task_completed", task_id="1"), "task 1", "pending")


# --- (e) subagent tool calls -------------------------------------------------------------------


def test_a_subagent_tool_call_passes_in_an_armed_session_with_no_task(rig):
    rig.arm()
    assert_denied(rig.tool())
    assert_allowed(rig.send("subagent_pre_tool_use_bash"))


# --- (f) main-thread completion needs in_progress first ---------------------------------------


def refuse_main_completion_of_a_pending_task(rig):
    rig.arm()
    rig.main_task("1", "pending")
    return rig.send("main_task_completed", task_id="1").returncode == 2


def test_the_main_thread_cannot_complete_a_pending_task(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_refused(rig.send("main_task_completed", task_id="1"), "task 1", "pending", "in_progress")


def test_the_main_thread_completes_an_in_progress_task(rig):
    rig.arm()
    rig.main_task("1", "in_progress")
    assert_allowed(rig.send("main_task_completed", task_id="1"))


def test_main_completion_of_a_task_the_enforcer_did_not_record_is_checked(rig):
    rig.arm()
    rig.task("9", "pending")
    assert_refused(rig.send("main_task_completed", task_id="9"), "task 9", "pending")
    rig.task("9", "in_progress")
    assert_allowed(rig.send("main_task_completed", task_id="9"))
    rig.task("8", "pending")
    assert_allowed(rig.send("subagent_task_completed", task_id="8"))


# --- (g) a subagent cannot complete a main-owned task -----------------------------------------


def refuse_subagent_completion_of_a_main_task(rig):
    rig.arm()
    rig.main_task("1", "in_progress")
    return rig.send("subagent_task_completed", task_id="1").returncode == 2


def test_a_subagent_cannot_complete_a_main_owned_task(rig):
    rig.arm()
    rig.main_task("1", "in_progress")
    assert_refused(rig.send("subagent_task_completed", task_id="1"), "task 1", "main thread")


def test_a_subagent_completes_its_own_task(rig):
    rig.arm()
    rig.subagent_task("2", "pending")
    assert_allowed(rig.send("subagent_task_completed", task_id="2"))


# --- (h) sessions without the task tools -------------------------------------------------------


def test_an_armed_session_without_the_task_tools_is_never_denied(rig):
    rig.use_transcript("without-task-tools")
    rig.arm()
    assert_allowed(rig.tool())
    assert_allowed(rig.send("main_pre_tool_use_skill_story_to_done"))
    assert_allowed(rig.tool("Read"))


def test_an_armed_session_without_the_task_tools_never_refuses_a_completion(rig):
    rig.use_transcript("without-task-tools")
    rig.arm()
    rig.main_task("1", "pending")
    assert_allowed(rig.send("main_task_completed", task_id="1"))
    assert_allowed(rig.send("subagent_task_completed", task_id="1"))


def test_task_tools_removed_later_in_the_transcript_count_as_absent(rig):
    with rig.transcript.open("a") as fh:
        fh.write(json.dumps({"type": "attachment", "attachment": {
            "type": "deferred_tools_delta", "addedNames": [], "removedNames": ["TaskCreate"], "readdedNames": []}}) + "\n")
    rig.arm()
    assert_allowed(rig.tool())


def remove_task_tools_delta():
    return json.dumps({"type": "attachment", "attachment": {
        "type": "deferred_tools_delta", "addedNames": [], "removedNames": ["TaskCreate"], "readdedNames": []}}) + "\n"


def test_the_transcript_is_read_only_past_what_an_earlier_call_read(rig):
    rig.arm()
    assert_denied(rig.tool())
    size = rig.transcript.stat().st_size
    rig.transcript.write_text("x" * (size - 1) + "\n")
    assert_denied(rig.tool())
    with rig.transcript.open("a") as fh:
        fh.write(remove_task_tools_delta())
    assert_allowed(rig.tool())


def test_a_transcript_shorter_than_what_was_read_is_read_again(rig):
    rig.arm()
    assert_denied(rig.tool())
    rig.use_transcript("without-task-tools")
    rig.transcript.write_text(rig.transcript.read_text()[:40] + "\n")
    assert_allowed(rig.tool())


def test_a_partly_written_last_line_is_read_once_complete(rig):
    rig.use_transcript("without-task-tools")
    rig.arm()
    assert_allowed(rig.tool())
    line = (FIXTURES / "transcript-with-task-tools.jsonl").read_text()
    with rig.transcript.open("a") as fh:
        fh.write(line[:-20])
    assert_allowed(rig.tool())
    with rig.transcript.open("a") as fh:
        fh.write(line[-20:])
    assert_denied(rig.tool())


def test_a_quoted_delta_that_is_not_an_attachment_does_not_count(rig):
    rig.use_transcript("without-task-tools")
    with rig.transcript.open("a") as fh:
        fh.write(json.dumps({"type": "user", "message": {"content": json.dumps(
            {"type": "attachment", "attachment": {"type": "deferred_tools_delta", "addedNames": ["TaskCreate"]}})}}) + "\n")
    rig.arm()
    assert_allowed(rig.tool())


@pytest.mark.parametrize("transcript", ["missing", "", None])
def test_an_unreadable_transcript_counts_as_no_task_tools(rig, transcript):
    rig.arm()
    path = str(rig.transcript.parent / "absent.jsonl") if transcript == "missing" else transcript
    res = rig.tool(transcript_path=path)
    assert_allowed(res)
    if transcript == "missing":
        assert "transcript unreadable" in res.stderr


# --- (i) fail open ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "stdin",
    ["", "not json", "[]", "null", json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash"}),
     json.dumps({"hook_event_name": "PreToolUse", "session_id": "../escape", "tool_name": "Bash"}),
     json.dumps({"hook_event_name": "PreToolUse", "session_id": 7, "tool_name": "Bash"}),
     json.dumps({"hook_event_name": "PreToolUse", "session_id": SESSION}),
     json.dumps({"hook_event_name": "PreToolUse", "session_id": SESSION, "tool_name": "Bash", "agent_id": ""})],
    ids=["empty", "not-json", "list", "null", "no-session", "path-session", "number-session", "no-tool",
         "empty-agent"],
)
def test_a_malformed_payload_exits_zero_and_logs(rig, stdin):
    rig.arm()
    res = rig.raw(stdin)
    assert_allowed(res)
    assert "todo-enforce" in res.stderr


def test_an_unknown_event_is_ignored(rig):
    rig.arm()
    assert_allowed(rig.send("main_pre_tool_use_bash", hook_event_name="Notification"))


def test_unwritable_state_exits_zero(tmp_path):
    rig = Rig(tmp_path)
    rig.state.write_text("a file where the state directory should be")
    res = rig.send("user_prompt_slash_story_to_done")
    assert_allowed(res)
    assert "todo-enforce" in res.stderr
    assert_allowed(rig.tool())


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unwritable_owners_directory_after_arming_does_not_deny(rig):
    rig.arm()
    owners = rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners"
    owners.mkdir()
    owners.chmod(0o500)
    try:
        res = rig.send("main_task_created", task_id="1")
        assert_allowed(res)
        assert "todo-enforce" in res.stderr
        rig.task("1", "in_progress")
        res = rig.tool()
        assert_allowed(res)
        assert "unwritable" in res.stderr
    finally:
        owners.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unwritable_owners_directory_with_a_recorded_task_does_not_deny(rig):
    rig.arm()
    rig.main_task("1", "completed")
    owners = rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners"
    owners.chmod(0o500)
    try:
        assert_allowed(rig.send("main_task_created", task_id="2"))
        rig.task("2", "in_progress")
        res = rig.tool()
        assert_allowed(res)
        assert "unwritable" in res.stderr
    finally:
        owners.chmod(0o700)


@pytest.mark.parametrize("content", ["{broken", "[]"], ids=["not-json", "not-an-object"])
def test_an_unreadable_main_task_file_allows_tool_calls_and_refuses_its_completion(rig, content):
    rig.arm()
    rig.main_task("1", "pending")
    (rig.config / "tasks" / SESSION / "1.json").write_text(content)
    res = rig.tool()
    assert_allowed(res)
    assert "task 1 file unreadable" in res.stderr
    res = rig.send("main_task_completed", task_id="1")
    assert_refused(res, "task 1", "could not be read")


def test_an_unreadable_main_task_file_beside_a_readable_pending_one_allows(rig):
    rig.arm()
    rig.main_task("1", "pending")
    rig.main_task("2", "pending")
    (rig.config / "tasks" / SESSION / "1.json").write_text("{broken")
    res = rig.tool()
    assert_allowed(res)
    assert "task 1 file unreadable" in res.stderr


def test_completing_a_main_task_with_no_task_file_is_refused(rig):
    rig.arm()
    assert_allowed(rig.send("main_task_created", task_id="7"))
    assert_refused(rig.send("main_task_completed", task_id="7"), "task 7", "could not be read")


def test_an_owner_file_with_a_trailing_newline_still_reads_as_main(rig):
    rig.arm()
    rig.main_task("1", "pending")
    owner = rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners" / "1"
    owner.write_text("main\n")
    assert_refused(rig.send("main_task_completed", task_id="1"), "task 1", "pending")


def refuse_main_completion_of_an_unreadable_task(rig):
    rig.arm()
    rig.main_task("1", "pending")
    (rig.config / "tasks" / SESSION / "1.json").write_text("{broken")
    return rig.send("main_task_completed", task_id="1").returncode == 2


@pytest.mark.parametrize("task_id", ["../1", "", None])
def test_an_unsafe_task_id_exits_zero(rig, task_id):
    rig.arm()
    payload = {} if task_id is None else {"task_id": task_id}
    created = rig.payload("main_task_created", **payload)
    completed = rig.payload("main_task_completed", **payload)
    if task_id is None:
        del created["task_id"], completed["task_id"]
    for res in (rig.raw(json.dumps(created)), rig.raw(json.dumps(completed))):
        assert_allowed(res)
        assert "todo-enforce" in res.stderr
    owners = rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners"
    assert not owners.exists() or not any(owners.iterdir())


@pytest.mark.parametrize("agent_id", ["", 7, None], ids=["empty", "number", "null"])
def test_a_task_created_without_a_usable_agent_id_is_main_owned(rig, agent_id):
    rig.arm()
    res = rig.send("subagent_task_created", task_id="2", agent_id=agent_id)
    assert_allowed(res)
    assert ("agent_id" in res.stderr) == (agent_id is not None)
    assert (rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners" / "2").read_text() == "main"
    rig.task("2", "in_progress")
    assert_allowed(rig.tool())


def test_a_tilde_in_the_state_root_is_expanded(rig):
    rig.environ["XDG_STATE_HOME"] = "~/state"
    assert_allowed(rig.send("user_prompt_slash_story_to_done"))
    assert (rig.home / "state" / "agent-skills" / "todo-enforce" / SESSION / "armed").is_file()


# --- SKL-265: the Stop report gate --------------------------------------------------------------

REPORT = "Final report.\nreport: final"
REPORT_BLOCK_LIMIT = 3


def is_blocked(res):
    if res.returncode != 0 or not res.stdout:
        return False
    return json.loads(res.stdout)["decision"] == "block"


def assert_blocked(res, *items):
    assert is_blocked(res), res
    reason = json.loads(res.stdout)["reason"]
    for item in items:
        assert item in reason, (item, reason)
    return reason


def block_a_report_with_an_open_item(rig):
    rig.arm()
    rig.main_task("1", "pending")
    return is_blocked(rig.report())


def allow_the_report_after_the_block_limit(rig):
    rig.arm()
    rig.main_task("1", "pending")
    blocked = [is_blocked(rig.report()) for _ in range(REPORT_BLOCK_LIMIT + 1)]
    return blocked == [True] * REPORT_BLOCK_LIMIT + [False]


def allow_a_report_whose_only_item_is_completed(rig):
    rig.arm()
    rig.main_task("1", "completed")
    return not is_blocked(rig.report())


# (a)
def test_a_report_with_an_open_item_not_named_as_not_done_is_blocked(rig):
    rig.arm()
    rig.main_task("1", "pending", "Write the tests")
    rig.main_task("2", "in_progress", "Open the PR")
    rig.main_task("3", "completed", "Read the story")
    rig.subagent_task("4", "pending")
    reason = assert_blocked(rig.report(), "#1 Write the tests", "#2 Open the PR", "not done")
    assert "#3" not in reason and "#4" not in reason
    assert_blocked(rig.send("stop_final_report_with_trailing_lines"), "#1 Write the tests")


def test_an_open_item_without_a_subject_is_listed_with_a_placeholder(rig):
    rig.arm()
    rig.main_task("1", "pending", "")
    assert_blocked(rig.report(), "#1 (no subject)")


def test_an_open_item_subject_is_listed_on_one_line(rig):
    rig.arm()
    rig.main_task("1", "pending", "Write\nthe  tests")
    assert_blocked(rig.report(), "#1 Write the tests")


# (b)
def test_a_report_naming_every_open_item_as_not_done_is_allowed(rig):
    rig.arm()
    rig.main_task("1", "pending")
    rig.main_task("2", "in_progress")
    rig.main_task("3", "completed")
    assert_blocked(rig.report("#1 not done: the owner runs it.\n" + REPORT), "#2 s")
    assert_allowed(rig.report("- #1 not done: the owner runs it.\n- Task #2 is NOT DONE, CI is red.\n" + REPORT))


# (c)
@pytest.mark.parametrize("text", [
    None, "Status: report: final, metrics: on", "- report: final", "`report: final`", "**report: final**",
    "report: finally", "Report: final", "metrics: on",
], ids=["fixtures", "inline", "list-marker", "backticks", "emphasis", "longer-word", "capitalised", "metrics-line"])
def test_a_stop_without_the_report_signal_is_allowed(rig, text):
    rig.arm()
    rig.main_task("1", "pending")
    if text is None:
        for name in ("stop_final_report", "stop_pause_on_background_work", "stop_question_to_the_owner",
                     "stop_needs_input"):
            assert_allowed(rig.send(name))
        assert_blocked(rig.report(), "#1")
    else:
        assert_allowed(rig.report("Final report.\n" + text))


def test_the_report_signal_allows_trailing_whitespace(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report("Final report.\nreport: final  \n"), "#1")


# (d)
def test_the_gate_blocks_at_most_three_consecutive_times(rig):
    rig.arm()
    rig.main_task("1", "pending")
    for _ in range(3):
        assert_blocked(rig.report(), "#1")
    res = rig.report()
    assert_allowed(res)
    assert "REPORT_BLOCK_LIMIT" in res.stderr and "3" in res.stderr
    assert_blocked(rig.report(), "#1")


def test_an_allowed_stop_resets_the_block_count(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report())
    assert_blocked(rig.report())
    assert_allowed(rig.send("stop_question_to_the_owner"))
    for _ in range(3):
        assert_blocked(rig.report())
    assert_allowed(rig.report())


def test_a_main_thread_prompt_resets_the_block_count(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report())
    assert_blocked(rig.report())
    assert_allowed(rig.send("user_prompt_plain"))
    for _ in range(3):
        assert_blocked(rig.report())
    assert_allowed(rig.report())


def test_a_subagent_prompt_does_not_reset_the_block_count(rig):
    rig.arm()
    rig.main_task("1", "pending")
    for _ in range(3):
        assert_blocked(rig.report())
    assert_allowed(rig.send("user_prompt_plain", agent_id="sub-1"))
    assert_allowed(rig.report())


def test_a_stop_carrying_agent_id_is_an_allowed_stop_and_resets_the_block_count(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report())
    assert_blocked(rig.report())
    assert_allowed(rig.send("stop_with_agent_id", last_assistant_message=REPORT))
    for _ in range(3):
        assert_blocked(rig.report())
    assert_allowed(rig.report())


def test_overlapping_stops_count_their_blocks_one_at_a_time(rig, monkeypatch):
    """Another Stop takes the third block just before this one gets the count's lock: this one must
    read the count only once it holds the lock, exclusively, so it is the allowed fourth."""
    rig.arm()
    rig.main_task("1", "pending")

    def another_stop_blocks_three_times(name):
        if name == "report-blocks.lock":
            rig.state_file("report-blocks").write_text("3")

    taken = rig.locking(monkeypatch, another_stop_blocks_three_times)
    res = rig.report()
    assert_allowed(res)
    assert "REPORT_BLOCK_LIMIT" in res.stderr
    assert taken[0] == ("report-blocks.lock", ENFORCER.fcntl.LOCK_EX)


def test_a_main_thread_prompt_resets_the_block_count_under_the_lock(rig, monkeypatch):
    rig.arm()
    rig.main_task("1", "pending")
    for _ in range(3):
        assert_blocked(rig.report())
    seen = []
    taken = rig.locking(monkeypatch, lambda name: seen.append(rig.state_file("report-blocks").read_text()))
    assert_allowed(rig.send("user_prompt_plain"))
    assert taken[0] == ("report-blocks.lock", ENFORCER.fcntl.LOCK_EX)
    assert seen == ["3"], "the count is still there until the lock is held"
    assert not rig.state_file("report-blocks").exists()


def test_a_stop_with_a_malformed_agent_id_is_an_allowed_stop_and_resets_the_block_count(rig):
    rig.arm()
    rig.main_task("1", "pending")
    for _ in range(3):
        assert_blocked(rig.report())
    res = rig.report(agent_id="")
    assert_allowed(res)
    assert "allowing the stop" in res.stderr
    assert_blocked(rig.report(), "#1")


# (e)
def test_a_stop_carrying_agent_id_is_allowed(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_allowed(rig.send("stop_with_agent_id", last_assistant_message=REPORT))


# (f)
def test_an_unarmed_session_is_never_blocked(rig):
    rig.main_task("1", "pending")
    assert_allowed(rig.report())
    assert not (rig.state / "agent-skills" / "todo-enforce" / SESSION / "armed").exists()


def test_an_armed_session_without_the_task_tools_is_never_blocked(rig):
    rig.use_transcript("without-task-tools")
    rig.arm()
    rig.main_task("1", "pending")
    assert_allowed(rig.report())


# (g)
@pytest.mark.parametrize("change", [
    {"last_assistant_message": None}, {"last_assistant_message": 7}, {"agent_id": ""}, {"session_id": "../x"},
], ids=["missing-text", "number-text", "empty-agent", "path-session"])
def test_a_malformed_stop_payload_is_allowed_with_a_stderr_line(rig, change):
    rig.arm()
    rig.main_task("1", "pending")
    payload = rig.payload("stop_final_report", **change)
    if change.get("last_assistant_message", "") is None:
        del payload["last_assistant_message"]
    res = rig.raw(json.dumps(payload))
    assert_allowed(res)
    assert "todo-enforce" in res.stderr


@pytest.mark.parametrize("content", ["{broken", "[]"], ids=["not-json", "not-an-object"])
def test_an_unreadable_main_task_file_allows_the_report_with_a_stderr_line(rig, content):
    rig.arm()
    rig.main_task("1", "pending")
    rig.main_task("2", "pending")
    (rig.config / "tasks" / SESSION / "1.json").write_text(content)
    res = rig.report()
    assert_allowed(res)
    assert "task 1 file unreadable" in res.stderr


@pytest.mark.parametrize("content", ["three", "{}"])
def test_unreadable_gate_state_allows_the_report_with_a_stderr_line(rig, content):
    rig.arm()
    rig.main_task("1", "pending")
    (rig.state / "agent-skills" / "todo-enforce" / SESSION / "report-blocks").write_text(content)
    res = rig.report()
    assert_allowed(res)
    assert "report gate state is unreadable" in res.stderr
    for _ in range(3):
        assert_blocked(rig.report())
    assert_allowed(rig.report())


@pytest.mark.parametrize("stored, blocks_left", [("-5", 3), ("7", 0)])
def test_an_out_of_range_block_count_is_clamped_with_a_stderr_line(rig, stored, blocks_left):
    rig.arm()
    rig.main_task("1", "pending")
    (rig.state / "agent-skills" / "todo-enforce" / SESSION / "report-blocks").write_text(stored)
    results = [rig.report() for _ in range(blocks_left + 1)]
    assert "clamped" in results[0].stderr
    assert [is_blocked(res) for res in results] == [True] * blocks_left + [False]


def test_a_block_that_cannot_be_written_is_not_counted(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report())
    res = rig.raw(json.dumps(rig.payload("stop_final_report", last_assistant_message=REPORT)), stdout=ClosedStdout())
    assert res.returncode == 0
    assert "could not be written" in res.stderr
    assert not rig.state_file("report-blocks").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_unwritable_gate_state_allows_the_report_with_a_stderr_line(rig):
    rig.arm()
    rig.main_task("1", "pending")
    state = rig.state / "agent-skills" / "todo-enforce" / SESSION
    state.chmod(0o500)
    try:
        res = rig.report()
        assert_allowed(res)
        assert "todo-enforce" in res.stderr
    finally:
        state.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unreadable_state_directory_allows_the_report_with_a_stderr_line(rig):
    rig.arm()
    rig.main_task("1", "pending")
    state = rig.state / "agent-skills" / "todo-enforce" / SESSION
    state.chmod(0o000)
    try:
        res = rig.report()
        assert_allowed(res)
        assert "the state is unreadable" in res.stderr
    finally:
        state.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_unreadable_owner_records_allow_the_report_with_a_stderr_line(rig):
    rig.arm()
    rig.main_task("1", "pending")
    owners = rig.state / "agent-skills" / "todo-enforce" / SESSION / "owners"
    owners.chmod(0o000)
    try:
        res = rig.report()
        assert_allowed(res)
        assert "allowing the stop" in res.stderr
    finally:
        owners.chmod(0o700)


def test_a_report_with_no_owner_record_is_allowed_with_a_stderr_line(rig):
    rig.arm()
    rig.task("1", "pending")
    res = rig.report()
    assert_allowed(res)
    assert "no main-created task is recorded" in res.stderr


# (h)
def test_a_not_done_line_names_only_the_exact_task_id(rig, tmp_path):
    rig.arm()
    rig.main_task("1", "completed")
    rig.main_task("12", "pending", "Twelfth")
    assert_blocked(rig.report("#1 not done\n" + REPORT), "#12 Twelfth")
    assert_allowed(rig.report("#12 not done\n" + REPORT))
    (tmp_path / "longer-id").mkdir()
    assert block_an_open_item_when_only_a_longer_id_is_named(Rig(tmp_path / "longer-id"))
    for longer in ("1-2", "1_2", "1a"):
        (tmp_path / longer).mkdir()
        assert block_an_open_item_when_only_an_id_extending_it_is_named(Rig(tmp_path / longer), longer)


def block_an_open_item_when_only_a_longer_id_is_named(rig):
    rig.arm()
    rig.main_task("1", "pending", "First")
    rig.main_task("12", "completed")
    res = rig.report("#12 not done\n" + REPORT)
    return is_blocked(res) and "#1 First" in json.loads(res.stdout)["reason"]


def block_an_open_item_when_only_an_id_extending_it_is_named(rig, longer="1-2"):
    rig.arm()
    rig.main_task("1", "pending", "First")
    rig.main_task(longer, "pending", "Second")
    res = rig.report("#%s not done: x\n%s" % (longer, REPORT))
    return is_blocked(res) and json.loads(res.stdout)["reason"].count("#1 First") == 1 and (
        "#%s Second" % longer not in json.loads(res.stdout)["reason"])


def allow_a_report_naming_its_open_item(rig):
    rig.arm()
    rig.main_task("1", "pending")
    return not is_blocked(rig.report("#1 not done: the owner runs it.\n" + REPORT))


def allow_a_report_stop_carrying_agent_id(rig):
    rig.arm()
    rig.main_task("1", "pending")
    return not is_blocked(rig.send("stop_with_agent_id", last_assistant_message=REPORT))


def test_a_bare_task_id_without_not_done_does_not_name_it(rig):
    rig.arm()
    rig.main_task("1", "pending")
    assert_blocked(rig.report("Task #1 is waiting on the owner, see PR #1.\n" + REPORT), "#1 s")
    assert_blocked(rig.report("x#1 not done\n" + REPORT), "#1 s")


# (i)
def test_a_main_task_with_no_task_file_is_not_open(rig):
    rig.arm()
    assert_allowed(rig.send("main_task_created", task_id="7"))
    assert_allowed(rig.report())


# (j)
def test_stop_hook_active_does_not_suppress_a_block(rig):
    rig.arm()
    rig.main_task("1", "pending")
    for _ in range(3):
        assert_blocked(rig.report(name="stop_after_a_block"), "#1")
    assert_allowed(rig.report(name="stop_after_a_block"))


# --- SKL-276: the update cadence -----------------------------------------------------------------

CADENCE_LIMIT = 15


def cadence_file(rig):
    return rig.state / "agent-skills" / "todo-enforce" / SESSION / "cadence"


def cadence_count(rig):
    path = cadence_file(rig)
    return int(path.read_text()) if path.exists() else 0


def set_cadence(rig, text):
    cadence_file(rig).write_text(str(text))


def read_call(rig, **changes):
    return rig.send("cadence_main_pre_tool_use_read", **changes)


def cadence_reason(res):
    """The deny reason when res is an update cadence denial, else None."""
    if not is_denied(res):
        return None
    reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    return reason if "CADENCE_LIMIT" in reason else None


def assert_cadence_denied(res, tool="Read"):
    reason = cadence_reason(res)
    assert reason is not None, res
    assert tool in reason and str(CADENCE_LIMIT) in reason
    assert "TaskUpdate" in reason
    return reason


def armed_with_a_task_in_progress(rig):
    rig.arm()
    rig.main_task("1", "in_progress")


# (a)
def test_the_cadence_allows_call_15_and_denies_call_16(rig):
    armed_with_a_task_in_progress(rig)
    for call in range(1, CADENCE_LIMIT + 1):
        assert_allowed(read_call(rig))
        assert cadence_count(rig) == call
    assert_cadence_denied(read_call(rig))
    assert cadence_count(rig) == CADENCE_LIMIT


def deny_call_16_after_15_allowed(rig):
    armed_with_a_task_in_progress(rig)
    allowed = [not is_denied(read_call(rig)) for _ in range(CADENCE_LIMIT)]
    return all(allowed) and cadence_reason(read_call(rig)) is not None


# (b)
@pytest.mark.parametrize("update", ["cadence_main_pre_tool_use_task_update", "cadence_main_pre_tool_use_task_create"])
def test_a_main_thread_list_update_resets_the_count(rig, update):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    assert_cadence_denied(read_call(rig))
    assert_allowed(rig.send(update))
    assert cadence_count(rig) == 0
    assert_allowed(read_call(rig))
    assert cadence_count(rig) == 1


def allow_after_a_list_update_resets_the_cadence(rig):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    assert_allowed(rig.send("cadence_main_pre_tool_use_task_update"))
    return not is_denied(read_call(rig))


# (c)
def test_another_exempt_tool_neither_counts_nor_resets(rig):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, 3)
    assert_allowed(rig.send("cadence_main_pre_tool_use_task_list"))
    assert_allowed(rig.send("main_pre_tool_use_tool_search"))
    assert cadence_count(rig) == 3
    set_cadence(rig, CADENCE_LIMIT)
    assert_allowed(rig.send("cadence_main_pre_tool_use_task_list"))
    assert cadence_count(rig) == CADENCE_LIMIT
    assert_cadence_denied(read_call(rig))


# (d)
def test_a_subagent_call_neither_counts_resets_nor_is_denied(rig):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, 3)
    assert_allowed(rig.send("cadence_subagent_pre_tool_use_read"))
    assert cadence_count(rig) == 3
    set_cadence(rig, CADENCE_LIMIT)
    assert_allowed(rig.send("cadence_subagent_pre_tool_use_read"))
    assert_allowed(rig.send("cadence_subagent_pre_tool_use_task_update"))
    assert cadence_count(rig) == CADENCE_LIMIT
    assert_cadence_denied(read_call(rig))


# (e)
def test_an_unarmed_session_is_never_denied_by_the_cadence(rig):
    rig.main_task("1", "in_progress")
    for _ in range(CADENCE_LIMIT + 1):
        assert_allowed(read_call(rig))
    assert not cadence_file(rig).exists()


def test_an_armed_session_without_the_task_tools_is_never_denied_by_the_cadence(rig):
    rig.use_transcript("without-task-tools")
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    assert_allowed(read_call(rig))
    assert cadence_count(rig) == CADENCE_LIMIT


# (f)
@pytest.mark.parametrize("change", [{"agent_id": ""}, {"tool_name": None}], ids=["empty-agent", "no-tool"])
def test_a_malformed_payload_leaves_the_count_unchanged(rig, change):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    res = read_call(rig, **change)
    assert_allowed(res)
    assert "todo-enforce" in res.stderr
    assert cadence_count(rig) == CADENCE_LIMIT


@pytest.mark.parametrize("stored", ["five", "", "-1", "1.5"])
def test_an_unparseable_count_allows_with_a_stderr_line_and_is_left_unchanged(rig, stored):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, stored)
    res = read_call(rig)
    assert_allowed(res)
    assert "update cadence count" in res.stderr
    assert cadence_file(rig).read_text() == stored


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_an_unreadable_count_allows_with_a_stderr_line_and_is_left_unchanged(rig):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    cadence_file(rig).chmod(0o000)
    try:
        res = read_call(rig)
        assert_allowed(res)
        assert "update cadence count" in res.stderr
    finally:
        cadence_file(rig).chmod(0o600)
    assert cadence_count(rig) == CADENCE_LIMIT


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
@pytest.mark.parametrize("stored", [5, CADENCE_LIMIT])
def test_an_unwritable_count_allows_with_a_stderr_line_and_is_left_unchanged(rig, stored):
    armed_with_a_task_in_progress(rig)
    assert_allowed(read_call(rig))
    set_cadence(rig, stored)
    state = cadence_file(rig).parent
    state.chmod(0o500)
    try:
        res = read_call(rig)
        assert_allowed(res)
        assert "update cadence count" in res.stderr
    finally:
        state.chmod(0o700)
    assert cadence_count(rig) == stored


def test_a_lock_not_acquired_within_two_seconds_allows_with_a_stderr_line(rig, monkeypatch):
    """Another holder keeps the count's lock; the enforcer's clock is replaced, so the two seconds
    it waits pass without waiting."""
    fcntl = pytest.importorskip("fcntl")
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    clock = SimpleNamespace(now=100.0, slept=0.0)

    def sleep(seconds):
        assert 0 < seconds <= 0.5, "polls, never one long sleep"
        clock.now += seconds
        clock.slept += seconds

    monkeypatch.setattr(ENFORCER, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    real = ENFORCER.fcntl

    def flock(fh, operation):
        # A blocking request would wait on the held lock for ever, and hang this run.
        assert operation & real.LOCK_NB, "the count's lock is requested without LOCK_NB"
        return real.flock(fh, operation)

    monkeypatch.setattr(ENFORCER, "fcntl", SimpleNamespace(
        flock=flock, LOCK_EX=real.LOCK_EX, LOCK_NB=real.LOCK_NB, LOCK_UN=real.LOCK_UN))
    with open(str(cadence_file(rig)) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        res = read_call(rig)
    assert_allowed(res)
    assert "lock not acquired" in res.stderr
    assert 2 <= clock.slept < 3
    assert cadence_count(rig) == CADENCE_LIMIT
    assert_cadence_denied(read_call(rig)), "with the lock free again the count is enforced"


# (g)
def test_a_call_the_in_progress_check_denies_is_not_counted_and_gets_its_reason(rig):
    rig.arm()
    rig.main_task("1", "pending")
    set_cadence(rig, 3)
    res = read_call(rig)
    assert_denied(res, "Read")
    assert cadence_reason(res) is None
    assert cadence_count(rig) == 3
    set_cadence(rig, CADENCE_LIMIT)
    res = read_call(rig)
    assert_denied(res, "Read")
    assert cadence_reason(res) is None


# (h)
def test_calls_before_arming_are_not_counted(rig):
    rig.main_task("1", "in_progress")
    for _ in range(CADENCE_LIMIT + 1):
        assert_allowed(read_call(rig))
    rig.arm()
    assert cadence_count(rig) == 0
    for _ in range(CADENCE_LIMIT):
        assert_allowed(read_call(rig))
    assert_cadence_denied(read_call(rig))


# (i)
@pytest.mark.parametrize("start", [0, CADENCE_LIMIT - 1])
def test_two_concurrent_calls_count_one_at_a_time(rig, monkeypatch, start):
    """A second call runs to its end just before the first gets the count's lock. The first must
    read the count only under the lock: from 0 both count, from 14 only one takes the last slot."""
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, start)
    second = []

    def another_call(name):
        if name == "cadence.lock" and not second:
            second.append(None)
            second[0] = read_call(rig)

    taken = rig.locking(monkeypatch, another_call)
    first = read_call(rig)
    assert_allowed(second[0])
    assert taken[0] == ("cadence.lock", ENFORCER.fcntl.LOCK_EX | ENFORCER.fcntl.LOCK_NB)
    if start == 0:
        assert_allowed(first)
        assert cadence_count(rig) == 2
    else:
        assert_cadence_denied(first)
        assert cadence_count(rig) == CADENCE_LIMIT


# (j)
def test_the_denial_persists_until_a_main_thread_task_update(rig):
    armed_with_a_task_in_progress(rig)
    set_cadence(rig, CADENCE_LIMIT)
    first = assert_cadence_denied(read_call(rig))
    assert assert_cadence_denied(read_call(rig)) == first
    assert_allowed(rig.send("cadence_subagent_pre_tool_use_task_update"))
    assert assert_cadence_denied(read_call(rig)) == first
    assert_allowed(rig.send("cadence_main_pre_tool_use_task_update"))
    assert_allowed(read_call(rig))


# (k)
def test_with_no_task_in_progress_and_no_in_progress_denial_call_16_is_denied_by_the_cadence(rig):
    rig.arm()
    rig.main_task("1", "pending")
    (rig.config / "tasks" / SESSION / "1.json").write_text("{broken")
    for _ in range(CADENCE_LIMIT):
        assert_allowed(read_call(rig))
    assert_cadence_denied(read_call(rig))


# --- mutation proof: removing each deny or refuse branch fails its test ---------------------------

BRANCHES = {
    "deny without a main in_progress task": (
        "    return deny(reason)\n",
        [deny_without_any_task, deny_with_a_pending_main_task, deny_with_only_a_subagent_task_in_progress],
    ),
    "only main-owned tasks count": (
        "or owner_of(session, task) != MAIN:",
        [deny_with_only_a_subagent_task_in_progress],
    ),
    "refuse a subagent completing a main task": (
        "        return refuse(SUBAGENT_COMPLETES_MAIN.format(task=task))\n",
        [refuse_subagent_completion_of_a_main_task],
    ),
    "refuse completing a task that is not in_progress": (
        "        return refuse(NOT_IN_PROGRESS.format(task=task, status=status))\n",
        [refuse_main_completion_of_a_pending_task],
    ),
    "refuse completing a task whose file is unreadable": (
        "        return refuse(UNREADABLE.format(task=task, error=error))\n",
        [refuse_main_completion_of_an_unreadable_task],
    ),
    "block a report with an open item not named as not done": (
        "    return block(reason)\n",
        [block_a_report_with_an_open_item],
    ),
    "allow a report once the gate blocked REPORT_BLOCK_LIMIT times": (
        "            if blocks < REPORT_BLOCK_LIMIT:\n",
        [allow_the_report_after_the_block_limit],
    ),
    "only a pending or in_progress task is open": (
        "        if data.get(\"status\") in OPEN:\n",
        [allow_a_report_whose_only_item_is_completed],
    ),
    "a not done line with the #<id> names the item": (
        "    return any(\"not done\" in line.lower() and mention.search(line) for line in lines)\n",
        [allow_a_report_naming_its_open_item],
    ),
    "#<id> is not followed by an id character": (
        "#%s(?![0-9A-Za-z_-])\"",
        [block_an_open_item_when_only_a_longer_id_is_named, block_an_open_item_when_only_an_id_extending_it_is_named],
    ),
    "a Stop carrying agent_id is not gated": (
        "    if agent_of(payload) is not None or not is_armed(session):\n",
        [allow_a_report_stop_carrying_agent_id],
    ),
    "deny once CADENCE_LIMIT calls were allowed since the last list update": (
        "        return deny(CADENCE_EXCEEDED.format(tool=tool, limit=CADENCE_LIMIT))\n",
        [deny_call_16_after_15_allowed],
    ),
    "each allowed call is counted": (
        "            write_cadence(session, count if exceeded else count + 1)\n",
        [deny_call_16_after_15_allowed],
    ),
    "a main-thread list update resets the count": (
        "            reset_cadence(session)\n",
        [allow_after_a_list_update_resets_the_cadence],
    ),
}
NEUTRAL = {
    "    return deny(reason)\n": "    return 0\n",
    "or owner_of(session, task) != MAIN:": "or owner_of(session, task) is None:",
    "        return refuse(SUBAGENT_COMPLETES_MAIN.format(task=task))\n": "        pass\n",
    "        return refuse(NOT_IN_PROGRESS.format(task=task, status=status))\n": "        return 0\n",
    "        return refuse(UNREADABLE.format(task=task, error=error))\n": "        return 0\n",
    "    return block(reason)\n": "    return 0\n",
    "            if blocks < REPORT_BLOCK_LIMIT:\n": "            if True:\n",
    "        if data.get(\"status\") in OPEN:\n": "        if True:\n",
    "    return any(\"not done\" in line.lower() and mention.search(line) for line in lines)\n": "    return False\n",
    "#%s(?![0-9A-Za-z_-])\"": "#%s\"",
    "    if agent_of(payload) is not None or not is_armed(session):\n": "    if not is_armed(session):\n",
    "        return deny(CADENCE_EXCEEDED.format(tool=tool, limit=CADENCE_LIMIT))\n": "        return 0\n",
    "            write_cadence(session, count if exceeded else count + 1)\n": "            write_cadence(session, count)\n",
    "            reset_cadence(session)\n": "            pass\n",
}


@pytest.mark.parametrize("branch", BRANCHES)
def test_each_deny_or_refuse_branch_is_needed(tmp_path, branch):
    snippet, scenarios = BRANCHES[branch]
    source = SOURCE.read_text()
    assert source.count(snippet) == 1, branch
    mutant = load_enforcer(source.replace(snippet, NEUTRAL[snippet]), "todo_enforce_mutant")
    for i, scenario in enumerate(scenarios):
        real, mutated = tmp_path / f"real-{i}", tmp_path / f"mutant-{i}"
        real.mkdir()
        mutated.mkdir()
        assert scenario(Rig(real)), scenario.__name__
        assert not scenario(Rig(mutated, module=mutant)), scenario.__name__


# --- vendoring (AC8) ---------------------------------------------------------------------------

HEADER = (
    b"# GENERATED from shared/todo-enforce.py by scripts/vendor_shared.py. "
    b"Edit the source, then rerun the script.\n"
)
COPIES = [ROOT / "skills" / skill / "scripts" / "todo-enforce.py" for skill in SKILLS]


def test_the_manifest_vendors_the_enforcer_into_both_skills_only():
    executables = json.loads((ROOT / "skills.json").read_text())["executables"]
    assert sorted(s for s, names in executables.items() if "todo-enforce.py" in names) == sorted(SKILLS)
    assert sorted(ROOT.glob("skills/*/scripts/todo-enforce.py")) == sorted(COPIES)


@pytest.mark.parametrize("copy_path", COPIES, ids=SKILLS)
def test_each_copy_is_the_header_plus_the_source_and_not_executable(copy_path):
    assert copy_path.read_bytes() == HEADER + SOURCE.read_bytes()
    assert not copy_path.stat().st_mode & 0o111


def test_a_vendored_copy_runs_as_a_hook_process(tmp_path):
    """The one test that starts the hook as Claude Code does: a process per event, the payload on
    stdin, the decision on stdout, the refusal as exit status 2."""
    rig = Rig(tmp_path)
    env = {k: v for k, v in os.environ.items() if k not in ("XDG_STATE_HOME", "CLAUDE_CONFIG_DIR")}
    env.update(rig.env())

    def hook(name, **changes):
        return subprocess.run(
            [sys.executable, "-I", str(COPIES[0])], input=json.dumps(rig.payload(name, **changes)),
            env=env, capture_output=True, text=True, timeout=30,
        )

    assert_allowed(hook("user_prompt_slash_story_to_done"))
    assert_denied(hook("main_pre_tool_use_bash"))
    assert_allowed(hook("main_task_created", task_id="1"))
    rig.task("1", "pending")
    assert_refused(hook("main_task_completed", task_id="1"), "task 1")
    assert_blocked(hook("stop_final_report", last_assistant_message=REPORT), "#1")
    rig.task("1", "in_progress")
    assert_allowed(hook("main_pre_tool_use_bash"))


def test_no_skill_frontmatter_has_a_hooks_key():
    for skill_md in sorted((ROOT / "skills").glob("*/SKILL.md")):
        front = skill_md.read_text().split("---", 2)[1]
        assert "hooks" not in yaml.safe_load(front), skill_md


# --- the README settings block (AC10) ----------------------------------------------------------


def test_the_readme_block_registers_the_enforcer_for_the_five_events():
    readme = (ROOT / "README.md").read_text()
    section = readme.split("### Todo enforcer hook (Claude Code)", 1)[1].split("\n## ", 1)[0]
    block = json.loads(section.split("```json\n", 1)[1].split("\n```", 1)[0])
    hooks = block["hooks"]
    assert set(hooks) == set(ENFORCER.HANDLERS)
    assert hooks["PreToolUse"][0]["matcher"] == "*"
    assert "matcher" not in hooks["Stop"][0]
    for event, entries in hooks.items():
        (entry,) = entries
        (hook,) = entry["hooks"]
        assert hook["type"] == "command", event
        assert hook["command"] == "python3 ~/.claude/skills/story-to-done/scripts/todo-enforce.py", event
    assert (ROOT / "skills" / "story-to-done" / "scripts" / "todo-enforce.py").is_file()
