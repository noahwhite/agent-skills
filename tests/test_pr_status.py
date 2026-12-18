"""pr-status.sh reads the review of record from the PR reviews API, not from issue comments."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "engineering-workflow" / "scripts" / "pr-status.sh"
REVIEWS_HEADER = "=== PR reviews ==="
COMMENTS_HEADER = "=== PR issue comments ==="
HEAD = "0123456789abcdef0123456789abcdef01234567"

# A stand-in for gh: it serves canned JSON per endpoint, applies --jq with the real jq (per page for
# --paginate, like gh), logs argv, and fails on any endpoint the script should not call.
FAKE_GH = """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$GH_LOG"
filter=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  if [ "${args[i]}" = "--jq" ]; then filter="${args[i+1]}"; fi
done
if [ "$1" = "api" ]; then
  [ -z "${FAIL_API:-}" ] || { echo "gh: HTTP 500" >&2; exit 1; }
  [ "$2" = "--paginate" ] && [ "$3" = "--hostname" ] && [ "$5" = "repos/acme/widgets/pulls/7/reviews" ] || { echo "unexpected api call: $*" >&2; exit 3; }
  for ((p = 0; p < $(jq length "$FIXTURES/reviews.json"); p++)); do
    jq ".[$p]" "$FIXTURES/reviews.json" | jq -r "($filter) | if type == \\"string\\" then . else tojson end"
  done
  exit 0
elif [ "$1 $2" = "pr view" ]; then
  case "$*" in
    *--comments*--json*|*--json*--comments*) echo "specify only one of --comments or --json" >&2; exit 1 ;;
    *"--json comments"*) src="$FIXTURES/comments.json" ;;
    *"number,url --jq"*)
      [ -z "${FAIL_META:-}" ] || { echo "gh: no pull request found" >&2; exit 1; }
      echo "$META_LINE"
      exit 0 ;;
    *) src="$FIXTURES/pr.json" ;;
  esac
else
  echo "unexpected gh call: $*" >&2; exit 3
fi
if [ -n "$filter" ]; then
  jq -r "($filter) | if type == \\"string\\" then . else tojson end" "$src"
else
  cat "$src"
fi
"""

REVIEWS = [
    {
        "user": {"login": "record-author"},
        "state": "COMMENTED",
        "commit_id": HEAD,
        "submitted_at": "2026-10-22T18:00:00Z",
        "html_url": "https://github.com/acme/widgets/pull/7#pullrequestreview-11",
        "body": f"Review of record {HEAD}\nReviewer: Codex\nAdjudicator: Opus",
    },
    {
        "user": {"login": "other"},
        "state": "APPROVED",
        "commit_id": HEAD,
        "submitted_at": "2026-10-22T18:05:00Z",
        "html_url": "https://github.com/acme/widgets/pull/7#pullrequestreview-12",
        "body": "",
    },
]
COMMENTS = {
    "comments": [
        {
            "author": {"login": "record-author"},
            "body": "CI note, not a review",
            "createdAt": "2026-10-22T17:00:00Z",
            "url": "https://github.com/acme/widgets/pull/7#issuecomment-5",
        }
    ]
}
PR = {"number": 7, "url": "https://github.com/acme/widgets/pull/7", "state": "OPEN"}
META = "7 https://github.com/acme/widgets/pull/7"


REVIEWS_CALL = "api --paginate --hostname {host} repos/acme/widgets/pulls/7/reviews"


@pytest.fixture(scope="module")
def consumer(tmp_path_factory) -> Path:
    """A consumer repository the script only reads; shared by every test of this module."""
    if shutil.which("jq") is None:
        if os.environ.get("CI"):
            pytest.fail("jq is required to apply the --jq filters and must be installed in CI")
        pytest.skip("jq is required to apply the --jq filters")
    root = tmp_path_factory.mktemp("pr-status")
    repo = root / "consumer"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    gh = root / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    return repo


@pytest.fixture
def run(consumer, tmp_path):
    def go(reviews=REVIEWS, fail_api=False, fail_meta=False, meta=META, comments=COMMENTS):
        fixtures = tmp_path / f"fixtures-{len(list(tmp_path.iterdir()))}"
        fixtures.mkdir()
        log = fixtures / "gh.log"
        pages = reviews if reviews and isinstance(reviews[0], list) else [reviews]
        (fixtures / "reviews.json").write_text(json.dumps(pages))
        (fixtures / "comments.json").write_text(json.dumps(comments))
        (fixtures / "pr.json").write_text(json.dumps(PR))
        log.write_text("")
        env = {
            **os.environ,
            "PATH": f"{consumer.parent / 'bin'}:{os.environ['PATH']}",
            "FIXTURES": str(fixtures),
            "GH_LOG": str(log),
            "META_LINE": meta,
        }
        if fail_api:
            env["FAIL_API"] = "1"
        if fail_meta:
            env["FAIL_META"] = "1"
        done = subprocess.run(
            ["bash", str(SCRIPT)], cwd=consumer, env=env, capture_output=True, text=True, timeout=120
        )
        return done, log.read_text().splitlines()

    return go


def split_sections(stdout: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in stdout.splitlines():
        if line.startswith("=== "):
            current = line
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return sections


def rows(done, header: str) -> list[dict]:
    return [json.loads(ln) for ln in split_sections(done.stdout)[header] if ln.strip()]


def test_reviews_come_from_the_reviews_api_and_issue_comments_keep_their_own_section(run) -> None:
    done, log = run()
    assert done.returncode == 0, done.stderr
    assert list(split_sections(done.stdout)) == [REVIEWS_HEADER, COMMENTS_HEADER]
    reviews = rows(done, REVIEWS_HEADER)
    assert reviews[0] == {
        "author": "record-author",
        "state": "COMMENTED",
        "commit_id": HEAD,
        "submitted_at": "2026-10-22T18:00:00Z",
        "html_url": "https://github.com/acme/widgets/pull/7#pullrequestreview-11",
        "body": REVIEWS[0]["body"],
    }
    assert [r["author"] for r in reviews] == ["record-author", "other"]
    comment = COMMENTS["comments"][0]
    assert rows(done, COMMENTS_HEADER) == [
        {"author": "record-author", "body": comment["body"], "createdAt": comment["createdAt"], "url": comment["url"]}
    ]
    # The log holds one entry per gh call, and a --jq filter spreads over further lines.
    calls = [ln.split(" --jq ")[0] for ln in log if ln.startswith(("api ", "pr view "))]
    assert [ln for ln in calls if ln.startswith("api ")] == [REVIEWS_CALL.format(host="github.com")]
    # Real gh rejects --comments with --json, so the comments are read with --json alone.
    assert [ln for ln in calls if "comments" in ln] == ["pr view --json comments"]


def test_no_reviews_and_no_comments_print_two_empty_sections(run) -> None:
    done, _ = run(reviews=[], comments={"comments": []})
    assert done.returncode == 0, done.stderr
    assert rows(done, REVIEWS_HEADER) == [] and rows(done, COMMENTS_HEADER) == []


def test_reviews_api_failure_fails_the_script_before_the_comments(run) -> None:
    done, _ = run(fail_api=True)
    assert done.returncode != 0
    assert COMMENTS_HEADER not in done.stdout


def test_every_page_is_listed_from_the_host_of_a_pr_url_with_a_trailing_slash(run) -> None:
    second = {**REVIEWS[1], "user": {"login": "third"}, "html_url": "https://ghe.example.com/acme/widgets/pull/7#pullrequestreview-13"}
    done, log = run(reviews=[REVIEWS, [second]], meta="7 https://ghe.example.com/acme/widgets/pull/7/")
    assert done.returncode == 0, done.stderr
    assert [r["author"] for r in rows(done, REVIEWS_HEADER)] == ["record-author", "other", "third"]
    assert any(ln.startswith(REVIEWS_CALL.format(host="ghe.example.com") + " ") for ln in log), log


# One case per part of the metadata the script parses: nothing, the number, the /pull/ path, and
# a number that differs from the URL's.
UNPARSEABLE_META = [
    "",
    "x https://github.com/acme/widgets/pull/7",
    "7 https://github.com/acme/widgets/issues/7",
    "7 https://github.com/acme/widgets/pull/8",
]


def test_unreadable_or_unparseable_pr_metadata_fails_closed(run) -> None:
    cases = [{"meta": meta} for meta in UNPARSEABLE_META] + [{"fail_meta": True}]
    for case in cases:
        done, log = run(**case)
        assert done.returncode == 12, (case, done.stderr)
        assert not any(ln.startswith("api ") for ln in log), case
        assert REVIEWS_HEADER not in done.stdout, case
