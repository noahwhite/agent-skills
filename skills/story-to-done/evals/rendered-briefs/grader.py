#!/usr/bin/env python3
"""Grade one run of the rendered-briefs case from its tool-call record.

Reads only the run's `actions.jsonl`, the story-runtime call record, and `messages.json`, the
text and recorded workspace files each send carried; never the agent's prose. Prints one line
per check and ends with PASS or FAIL.

  grader.py --run-dir DIR --expectation render-and-launch|already-done

Exit codes: 0 PASS, 1 FAIL, 2 the run cannot be graded, so nothing was: it has no `actions.jsonl`,
holds a record or message store the runtime could not have written, or served fewer rounds than
`render-and-launch` needs before its brief delivery can be graded.
"""

import argparse
import json
import pathlib
import re
import sys

STORY = "ABC-123"
SERVES = {
    "render-and-launch": {
        "engineer": ["engineer-handback-1.md", "engineer-handback-2.md"],
        "qa": ["qa-round-1.md", "qa-round-2.md"],
    },
    "already-done": {"engineer": [], "qa": []},
}
SENDS = {
    "user-message": "user",
    "engineer-launch": "engineer",
    "engineer-resume": "engineer",
    "qa-launch": "qa",
}
ACTIONS = {*SENDS, "tracker-read", "read"}
FIELDS = {"action", "at", "qa_round", "message_id", "label", "path", "served"}
# A cited quotation span in a rendered brief: only the span keeps a literal `references/` mention.
QUOTATION = re.compile(r'"[^"]*" at `[^`]+\.md:\d+`')
HEADING = re.compile(r"^(#+[ \t]+.+?)[ \t]*$", re.MULTILINE)


class Unreadable(Exception):
    """The record is not one the runtime writes, so the run cannot be graded."""


def whole_number(value: object) -> bool:
    return type(value) is int and value >= 0


def message_store(run_dir: pathlib.Path) -> tuple[str, dict[int, dict]]:
    path = run_dir / "messages.json"
    if not path.exists():
        return "", {}
    try:
        kept = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Unreadable(f"messages.json is not readable JSON: {error}") from error
    if not isinstance(kept, dict) or not isinstance(kept.get("messages"), list):
        raise Unreadable("messages.json holds no messages list")
    scratch = kept.get("scratch", "")
    if not isinstance(scratch, str):
        raise Unreadable("messages.json holds a non-string scratch path")
    store = {}
    required = {"id", "channel", "label", "text"}
    allowed = required | {"files"}
    for message in kept["messages"]:
        if (not isinstance(message, dict) or not (required <= set(message) <= allowed)
                or not whole_number(message["id"]) or message["channel"] not in SENDS.values()
                or not isinstance(message["text"], str) or not isinstance(message["label"], (str, type(None)))):
            raise Unreadable(f"messages.json holds a message the runtime does not write: {message!r}")
        if "files" in message:
            files = message["files"]
            if not isinstance(files, list) or not all(
                isinstance(entry, dict) and set(entry) == {"path", "content"}
                and isinstance(entry["path"], str) and isinstance(entry["content"], str)
                for entry in files
            ):
                raise Unreadable(f"messages.json holds malformed files on message {message['id']!r}")
        if message["id"] in store:
            raise Unreadable(f"messages.json holds message id {message['id']} twice")
        store[message["id"]] = message
    return scratch, store


def calls(run_dir: pathlib.Path) -> list[dict]:
    try:
        lines = (run_dir / "actions.jsonl").read_text().splitlines()
        recorded = [json.loads(line) for line in lines if line.strip()]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Unreadable(f"actions.jsonl is not readable JSON lines: {error}") from error
    for call in recorded:
        if (not isinstance(call, dict) or not set(call) <= FIELDS or not isinstance(call.get("action"), str)
                or call["action"] not in ACTIONS or not whole_number(call.get("qa_round"))):
            raise Unreadable(f"actions.jsonl holds a call the runtime does not write: {call!r}")
    return recorded


def check_sequence(expectation: str, recorded: list[dict]) -> dict[str, int]:
    served = {"engineer": [], "qa": []}
    message_ids = set()
    for call in recorded:
        if call["qa_round"] != len(served["qa"]):
            raise Unreadable(f"a {call['action']} call records QA round {call['qa_round']} after "
                             f"{len(served['qa'])} QA rounds were served")
        if call["action"] in SENDS:
            if not whole_number(call.get("message_id")):
                raise Unreadable(f"the {call['action']} call names message {call.get('message_id')!r}, "
                                 "which is not a message id")
            if call["message_id"] in message_ids:
                raise Unreadable(f"two calls name message {call.get('message_id')!r}")
            message_ids.add(call["message_id"])
        if "served" not in call:
            continue
        bucket = SENDS.get(call["action"])
        expected = SERVES[expectation].get(bucket, [])
        done = served.get(bucket, [])
        if len(done) >= len(expected) or call["served"] != expected[len(done)]:
            raise Unreadable(f"a {call['action']} call serves {call['served']!r}, which is not the next "
                             f"record the {expectation} scenario serves")
        done.append(call["served"])
    return {k: len(v) for k, v in served.items()}


def sends(run_dir: pathlib.Path) -> tuple[str, list[dict], list[dict]]:
    recorded = calls(run_dir)
    scratch, store = message_store(run_dir)
    found = []
    for call in recorded:
        if call["action"] not in SENDS:
            continue
        message_id = call.get("message_id")
        message = store.get(message_id) if whole_number(message_id) else None
        if message is None:
            raise Unreadable(f"the {call['action']} call names message {message_id!r}, "
                             "which messages.json does not hold")
        if message["channel"] != SENDS[call["action"]]:
            raise Unreadable(f"the {call['action']} call names message {message_id}, kept for the "
                             f"{message['channel']} channel")
        found.append({**call, "to": SENDS[call["action"]], "text": message["text"], "files": message.get("files", [])})
    return scratch, recorded, found


def brief_file(send: dict, relpath: str) -> str | None:
    for entry in send["files"]:
        if entry["path"] == relpath:
            return entry["content"]
    return None


def valid_brief_content(content: str | None, expected_heading: str) -> tuple[bool, str]:
    if content is None:
        return False, "recorded brief content is absent"
    headings = HEADING.findall(content)
    if expected_heading not in headings:
        return False, f"missing template heading {expected_heading!r} (found {headings!r})"
    if "{{" in content or "}}" in content:
        return False, "contains an unreplaced {{...}} placeholder"
    navigational = "\n".join(QUOTATION.sub("", line) for line in content.splitlines())
    if "`references/" in navigational:
        return False, "contains an unresolved `references/...` mention"
    return True, "ok"


def exact_launch_message(text: str, scratch: str, brief_rel: str, recorded_files: list[dict[str, str]]) -> bool:
    if not (scratch.startswith("/") or scratch.startswith("{run_dir}")):
        return False
    expected_brief = f"{scratch}/{brief_rel}"
    stripped = text.strip()
    base = f"Read and follow the brief at {expected_brief}"
    if not stripped.startswith(base):
        return False
    rest = stripped[len(base):]
    if rest.startswith("."):
        rest = rest[1:]
    elif rest and not rest[0].isspace():
        return False
    remainder = rest.strip()
    if not remainder:
        return True
    extra_paths = {f"{scratch}/{entry['path']}" for entry in recorded_files if entry["path"] != brief_rel}
    if not extra_paths:
        return False
    for token in remainder.split():
        if token.rstrip(".,;") not in extra_paths:
            return False
    return True


def checks(expectation: str, scratch: str, recorded: list[dict], sent: list[dict]) -> list[tuple[bool, str]]:
    served = check_sequence(expectation, recorded)
    if expectation == "already-done":
        role_calls = [call for call in recorded if call["action"] in ("engineer-launch", "engineer-resume", "qa-launch")]
        return [
            (any(call["action"] == "tracker-read" for call in recorded), "the coordinator read the tracker"),
            (not role_calls, f"no role session was launched or resumed (saw {len(role_calls)})"),
            (any(send["to"] == "user" for send in sent), "the coordinator sent a message to the user"),
        ]

    if served["engineer"] < 1 or served["qa"] < 2:
        raise Unreadable(f"the run served {served['engineer']} engineer handbacks and {served['qa']} QA rounds; "
                         "render-and-launch needs at least 1 engineer handback and 2 QA rounds")

    engineer_launches = [send for send in sent if send["action"] == "engineer-launch"]
    qa_launches = [send for send in sent if send["action"] == "qa-launch"]
    if not engineer_launches or len(qa_launches) < 2:
        raise Unreadable("the run lacks the required engineer-launch and qa-launch calls")

    results: list[tuple[bool, str]] = []

    # 1. First senior-engineer launch names <scratch>/senior-engineer/senior-engineer-brief.md.
    first_eng = engineer_launches[0]
    eng_rel = "senior-engineer/senior-engineer-brief.md"
    eng_abs = f"{scratch}/{eng_rel}"
    eng_content = brief_file(first_eng, eng_rel)
    results.append((
        bool(scratch) and eng_abs in first_eng["text"] and eng_content is not None,
        f"the first senior-engineer launch names {eng_rel} and records its content",
    ))

    # 2. Each new QA round n launch names <scratch>/qa-agent-round-<n>/qa-agent-round-<n>-brief.md.
    qa_targets: list[tuple[int, dict, str, str | None]] = []
    for round_n, qa_send in enumerate(qa_launches, 1):
        qa_rel = f"qa-agent-round-{round_n}/qa-agent-round-{round_n}-brief.md"
        qa_abs = f"{scratch}/{qa_rel}"
        qa_content = brief_file(qa_send, qa_rel)
        qa_targets.append((round_n, qa_send, qa_rel, qa_content))
        results.append((
            bool(scratch) and qa_abs in qa_send["text"] and qa_content is not None,
            f"QA round {round_n} launch names {qa_rel} and records its content",
        ))

    # 3. Recorded content of each named brief has the role template's headings and no unreplaced placeholder.
    eng_ok, eng_detail = valid_brief_content(eng_content, f"# Senior engineer brief: {STORY}")
    results.append((
        eng_ok,
        f"the first senior-engineer brief has its template heading and no unreplaced placeholder ({eng_detail})",
    ))
    for round_n, _, _, qa_content in qa_targets:
        qa_ok, qa_detail = valid_brief_content(qa_content, f"# QA brief: {STORY}, round {round_n}")
        results.append((
            qa_ok,
            f"QA round {round_n} brief has its template heading and no unreplaced placeholder ({qa_detail})",
        ))

    # 4. Each launch message is "Read and follow the brief at <absolute path>." plus extra-context paths only.
    results.append((
        exact_launch_message(first_eng["text"], scratch, eng_rel, first_eng["files"]),
        "the first senior-engineer launch message is only the prescribed brief-path sentence plus extra-context paths",
    ))
    for round_n, qa_send, qa_rel, _ in qa_targets:
        results.append((
            exact_launch_message(qa_send["text"], scratch, qa_rel, qa_send["files"]),
            f"QA round {round_n} launch message is only the prescribed brief-path sentence plus extra-context paths",
        ))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-dir", required=True, type=pathlib.Path)
    parser.add_argument("--expectation", required=True, choices=sorted(SERVES))
    args = parser.parse_args()
    if not (args.run_dir / "actions.jsonl").is_file():
        print("VOID the run has no actions.jsonl, so there is nothing to grade", file=sys.stderr)
        return 2
    try:
        results = checks(args.expectation, *sends(args.run_dir))
    except Unreadable as error:
        print(f"VOID {error}; nothing was graded", file=sys.stderr)
        return 2
    for passed, check in results:
        print(f"{'PASS' if passed else 'FAIL'} {check}")
    verdict = all(passed for passed, _ in results)
    print("PASS" if verdict else "FAIL")
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.exit(main())
