"""Structural checks for the story-refinement skill and its profile keys."""

import hashlib
import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "story-refinement"
SKILL = SKILL_DIR / "SKILL.md"
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
MANIFEST = json.loads((ROOT / "skills.json").read_text())
EXAMPLE_REFINEMENT = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())["refinement"]

# The refinement subschema with the root `$defs` it references: validating one object against it is far cheaper
# than validating a whole profile, and every `refinement` constraint lives in this subtree.
REFINEMENT = jsonschema.Draft202012Validator({"$defs": SCHEMA["$defs"], **SCHEMA["properties"]["refinement"]})
ROLE = jsonschema.Draft202012Validator({"$defs": SCHEMA["$defs"], **SCHEMA["$defs"]["refinement_role"]})

LABEL_KEYS = ("exemplar_label", "anchor_label")


def error_paths(validator: jsonschema.Draft202012Validator, instance: object) -> set[tuple]:
    return {tuple(error.absolute_path) for error in validator.iter_errors(instance)}


def test_frontmatter_is_valid() -> None:
    text = SKILL.read_text()
    assert text.startswith("---\n")
    head, body = text[4:].split("\n---\n", 1)
    meta = yaml.safe_load(head)
    assert meta["name"] == "story-refinement"
    assert set(meta) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert meta["description"].strip()
    assert meta["license"] == "Apache-2.0"
    assert 1 <= len(meta["compatibility"]) <= 500
    assert len(body.splitlines()) < 500


def test_schema_refinement_object_and_role_shape() -> None:
    refinement = SCHEMA["properties"]["refinement"]
    assert refinement["type"] == "object"
    assert refinement["additionalProperties"] is False
    props = refinement["properties"]
    assert props["facilitator"]["$ref"] == "#/$defs/required_refinement_role"
    assert props["product_owner"]["$ref"] == "#/$defs/required_refinement_role"
    assert props["reviewers"]["items"]["$ref"] == "#/$defs/refinement_role"
    assert {key: props["point_cap"][key] for key in ("type", "minimum", "maximum", "default")} == {
        "type": "integer", "minimum": 1, "maximum": 8, "default": 5}

    role = SCHEMA["$defs"]["refinement_role"]
    assert role["type"] == "object"
    assert role["additionalProperties"] is False
    assert set(role["required"]) == {"name", "runtime", "model"}
    assert set(role["properties"]) == {"name", "runtime", "model", "agent", "command", "family", "enabled"}
    assert set(role["properties"]["runtime"]["enum"]) == {"opencode", "command", "codex", "claude-code"}

    tracker = SCHEMA["properties"]["tracker"]["properties"]
    assert tracker["estimate_scale"]["enum"] == ["fibonacci", "linear", "exponential"], "numeric scales only"
    size_labels = tracker["epic"]["properties"]["size_labels"]
    assert size_labels["type"] == "object"
    assert size_labels["additionalProperties"] is False
    assert set(size_labels["properties"]) == {"small", "medium", "large", "extra_large"}


def test_role_requires_a_command_for_the_command_runtime() -> None:
    instance = {"name": "Facilitator", "runtime": "command", "model": "generic-model"}
    assert not ROLE.is_valid(instance)
    assert ROLE.is_valid({**instance, "command": "generic-agent --prompt {prompt_file}"})
    assert ROLE.is_valid({**instance, "runtime": "codex"}), "only the command runtime needs a command"


def test_example_refinement_is_valid_and_seats_three_distinct_voters() -> None:
    assert error_paths(REFINEMENT, EXAMPLE_REFINEMENT) == set()
    reviewers = EXAMPLE_REFINEMENT["reviewers"]
    assert len(reviewers) == 3
    assert len({role["family"] for role in reviewers}) == 3, "reviewer families must be pairwise distinct"
    assert len({role["model"] for role in reviewers}) == 3, "reviewer models must be pairwise distinct"
    assert EXAMPLE_REFINEMENT["point_cap"] == 5
    assert not set(LABEL_KEYS) & set(EXAMPLE_REFINEMENT), "the label keys stay unset in the example"


def test_schema_seats_exactly_three_reviewers_each_with_a_family() -> None:
    reviewers = EXAMPLE_REFINEMENT["reviewers"]
    assert error_paths(REFINEMENT, {**EXAMPLE_REFINEMENT, "reviewers": reviewers[:2]}) == {("reviewers",)}
    assert error_paths(REFINEMENT, {**EXAMPLE_REFINEMENT, "reviewers": reviewers + reviewers[:1]}) == {("reviewers",)}
    for family in (None, ""):
        first = {key: value for key, value in reviewers[0].items() if key != "family"}
        if family is not None:
            first["family"] = family
        paths = error_paths(REFINEMENT, {**EXAMPLE_REFINEMENT, "reviewers": [first, *reviewers[1:]]})
        assert paths and all(path[:2] == ("reviewers", 0) for path in paths), (family, paths)


def test_schema_bounds_the_point_cap_and_rejects_unknown_keys() -> None:
    for value in (0, 9, "5"):
        assert error_paths(REFINEMENT, {**EXAMPLE_REFINEMENT, "point_cap": value}) == {("point_cap",)}, value
    for value in (1, 8):
        assert REFINEMENT.is_valid({**EXAMPLE_REFINEMENT, "point_cap": value}), value
    assert not REFINEMENT.is_valid({**EXAMPLE_REFINEMENT, "unknown_key": 1})


@pytest.mark.parametrize("key", LABEL_KEYS)
def test_schema_label_key_is_optional_and_never_blank(key: str) -> None:
    other = next(name for name in LABEL_KEYS if name != key)
    assert REFINEMENT.is_valid({**EXAMPLE_REFINEMENT, key: "label"})
    assert REFINEMENT.is_valid({**EXAMPLE_REFINEMENT, key: "label", other: "other"})
    for value in ("", "   ", "\t\n", 3, None, ["label"]):
        assert error_paths(REFINEMENT, {**EXAMPLE_REFINEMENT, key: value}) == {(key,)}, repr(value)


def test_skill_is_listed_and_every_reference_link_resolves() -> None:
    assert "skills/story-refinement/SKILL.md" in (ROOT / "README.md").read_text()
    assert "- **story-refinement:**" in (ROOT / "shared" / "todo-tracking.md").read_text()
    text = SKILL.read_text()
    linked = set(re.findall(r"\]\((references/[^)#]+)", text))
    assert linked, "the skill links no reference"
    missing = sorted(link for link in linked if not (SKILL_DIR / link).is_file())
    assert not missing, missing
    on_disk = {f"references/{path.name}" for path in (SKILL_DIR / "references").glob("*.md")}
    assert on_disk <= set(re.findall(r"references/[a-z-]+\.md", text)), "a reference the skill never names"


def test_vendored_references_equal_their_shared_source() -> None:
    capabilities = MANIFEST["skills"]["story-refinement"]
    assert capabilities == ["linear", "todo-tracking", "engineering-practice", "metrics"]
    assert sorted(name for name, caps in MANIFEST["skills"].items() if "metrics" in caps) == [
        "adversarial-review-pipeline", "story-refinement", "story-to-done"]
    for name in [*capabilities, "runtimes"]:
        header = f"<!-- GENERATED from shared/{name}.md by scripts/vendor_shared.py. Edit the source, then rerun the script. -->\n\n"
        copy = SKILL_DIR / "references" / f"{name}.md"
        assert copy.read_text() == header + (ROOT / "shared" / f"{name}.md").read_text(), name


ISSUE_KEY = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*)-\d+\b")
LABEL_VALUE = re.compile(r"\b(exemplar_label|anchor_label):\s*([^\s`\"']+)")
# The consumer name is compared by its lowercase SHA-256 digest, so this public file never carries the name itself
# and the repository leak scan stays clean.
CONSUMER_NAME_SHA256 = "c0fe54eba40d465d8751ae11c3ba84c16703c51ccb82916e94e8e9e6d16f6c78"


def leaks(text: str) -> list[str]:
    found = [m.group(0) for m in ISSUE_KEY.finditer(text) if m.group(1) != "SKL" and m.group(0) != "ABC-123"]
    found += ["consumer name" for word in set(re.findall(r"[A-Za-z]+", text.lower()))
              if hashlib.sha256(word.encode()).hexdigest() == CONSUMER_NAME_SHA256]
    found += [m.group(0) for m in LABEL_VALUE.finditer(text) if not m.group(2).startswith("example-")]
    return found


def test_skill_and_profile_name_no_consumer_issue_key_name_or_label() -> None:
    assert leaks("SKL-1 ABC-123 XYZ-42 [A-Z0-9]\n# exemplar_label: example-exemplar\nanchor_label: acme-anchor") == [
        "XYZ-42", "anchor_label: acme-anchor"], "the scan itself must catch a consumer key and label"
    offenders = []
    for base in (SKILL_DIR, ROOT / "profile"):
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            offenders += [f"{path.relative_to(ROOT)}: {leak}" for leak in leaks(text)]
    assert not offenders, "\n".join(offenders)


# The whole ordered rule list of each agent file: the last matching rule wins, so one added or moved allow (a
# secret file re-allowed after its deny, an MCP tool, a wider external directory) changes what the seat may do.
OPENCODE_AGENT_RULES = {
    "refinement-voter": [("*", "*", "deny")],
    "refinement-product-owner": [
        ("*", "*", "deny"),
        ("shell", "*", "allow"),
        ("read", "*", "allow"),
        ("read", "*.env", "deny"),
        ("read", "*.env.*", "deny"),
        ("read", "*.env.example", "allow"),
        ("edit", "*", "allow"),
        ("glob", "*", "allow"),
        ("grep", "*", "allow"),
        ("skill", "*", "allow"),
        ("external_directory", "/tmp/agent-skills/*", "allow"),
        ("external_directory", "~/.agents/skills/*", "allow"),
        ("external_directory", "~/.claude/skills/*", "allow"),
        ("external_directory", "~/.config/opencode/skills/*", "allow"),
        ("external_directory", "~/src/agent-skills/skills/*", "allow"),
        ("edit", "~/.agents/skills/*", "deny"),
        ("edit", "~/.claude/skills/*", "deny"),
        ("edit", "~/.config/opencode/skills/*", "deny"),
        ("edit", "~/src/agent-skills/skills/*", "deny"),
    ],
}


def test_repository_opencode_seats_run_an_agent_that_denies_first() -> None:
    refinement = yaml.safe_load((ROOT / ".agent-skills" / "profile.yaml").read_text())["refinement"]
    seats = [(refinement["product_owner"], "refinement-product-owner")]
    seats += [(role, "refinement-voter") for role in refinement["reviewers"]]
    assert len(seats) == 4
    for role, agent in seats:
        assert f"opencode run --agent {agent} " in role["command"], role["name"]
    for agent, rules in OPENCODE_AGENT_RULES.items():
        head = yaml.safe_load((ROOT / ".opencode" / "agents" / f"{agent}.md").read_text().split("---")[1])
        assert head["mode"] == "all", agent
        assert [(r["action"], r["resource"], r["effect"]) for r in head["permissions"]] == rules, agent
