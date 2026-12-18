"""Schema checks for the cleanup skill's profile key, `cleanup.regenerable_dirs`.

The skill deletes every ignored directory whose name the profile declares, so the schema is the
guard that keeps a path, a glob or a repository directory out of that list.
"""

import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text(encoding="utf-8"))
CLEANUP = jsonschema.Draft202012Validator(SCHEMA["properties"]["cleanup"])

ACCEPTED = [{}, {"regenerable_dirs": []}, {"regenerable_dirs": ["dist", ".astro", ".lighthouseci"]}, {"regenerable_dirs": [".venv"]}]

REJECTED_NAMES = ["a/b", "*", "?", "[", "", ".", "..", ".git", "dist\n", "dist\r", "di\x00st"]
REJECTED = [
    *({"regenerable_dirs": [name]} for name in REJECTED_NAMES),
    {"regenerable_dirs": "dist"},
    {"regenerable_dirs": [1]},
    {"regenerable_dirs": [], "unknown": True},
]


def test_the_cleanup_object_is_optional_and_accepts_bare_directory_names() -> None:
    assert "cleanup" not in SCHEMA["required"]
    for value in ACCEPTED:
        CLEANUP.validate(value)


@pytest.mark.parametrize("value", REJECTED, ids=repr)
def test_the_schema_rejects_an_unsafe_or_malformed_cleanup_value(value) -> None:
    assert not CLEANUP.is_valid(value)


def test_each_regenerable_dirs_item_is_declared_a_string() -> None:
    # A `pattern` is vacuously true for a non-string, so the `not` predicate alone already rejects `[1]`;
    # pin the declared item type directly so dropping it cannot go unnoticed.
    assert SCHEMA["properties"]["cleanup"]["properties"]["regenerable_dirs"]["items"]["type"] == "string"
