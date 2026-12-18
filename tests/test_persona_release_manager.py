"""Schema checks for the release manager's profile keys, `release.versioning` and `release.notes`."""

import json
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
RELEASE = jsonschema.Draft202012Validator(SCHEMA["properties"]["release"])


def test_release_profile_contract() -> None:
    assert "release" not in SCHEMA["required"]
    RELEASE.validate({})
    for versioning in ("semver", "calver"):
        for notes in ("github-release", "tracker-comment"):
            RELEASE.validate({"versioning": versioning, "notes": notes})
    for invalid in ({"versioning": "date"}, {"notes": "changelog"}, {"versioning": "semver", "channel": "beta"}, []):
        assert not RELEASE.is_valid(invalid), invalid
