"""Schema checks for the scrum master's profile keys under `tracker`."""

import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())


@pytest.mark.parametrize("key", ["velocity_window_cycles", "standup_aging_days"])
def test_the_tracker_key_is_a_positive_integer_defaulting_to_three(key: str) -> None:
    prop = SCHEMA["properties"]["tracker"]["properties"][key]
    assert prop["default"] == 3
    validator = jsonschema.Draft202012Validator(prop)
    validator.validate(1)
    for invalid in (0, -1, 1.5, "3", None):
        assert not validator.is_valid(invalid), invalid
