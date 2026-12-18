"""Schema checks for the architect's profile key, `decisions.dir`."""

import json
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
DECISIONS = jsonschema.Draft202012Validator(SCHEMA["properties"]["decisions"])


def test_decisions_is_optional_and_requires_a_string_dir_when_set() -> None:
    minimal = {"version": 1, "project": {"name": "Example"}}
    profile = jsonschema.Draft202012Validator(SCHEMA)
    profile.validate(minimal)
    assert not profile.is_valid({**minimal, "unknown_key": 1}), "the profile root accepts an unknown key"
    DECISIONS.validate({"dir": "docs/decisions"})
    for invalid in ({}, {"dir": 1}, {"dir": "docs/decisions", "format": "adr"}, "docs/decisions"):
        assert not DECISIONS.is_valid(invalid), invalid
