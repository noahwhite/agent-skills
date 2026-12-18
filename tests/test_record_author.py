"""SKL-35 AC3: the optional `review.record_author` profile key pins the review-of-record author."""

import copy
import json
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
EXAMPLE = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)

ACCEPTED = ["octocat", "devin-ai-integration[bot]", "a-bot9"]
# A non-string, the empty string, and logins GitHub cannot issue.
REJECTED = [123, True, ["x"], None, "", "-octocat", "octocat-", "octo cat", "octocat.", "-bad[bot]", "x" * 46]


def valid(value) -> bool:
    profile = copy.deepcopy(EXAMPLE)
    profile["review"]["record_author"] = value
    return VALIDATOR.is_valid(profile)


def test_record_author_is_optional_and_takes_only_a_user_or_bot_login() -> None:
    assert "record_author" not in EXAMPLE["review"]
    assert VALIDATOR.is_valid(EXAMPLE)
    assert [login for login in ACCEPTED if not valid(login)] == []
    assert [value for value in REJECTED if valid(value)] == []
