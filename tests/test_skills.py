"""Structural checks every skill must pass, on any runtime."""

import copy
import functools
import json
import os
import re
import subprocess
from pathlib import Path

import jsonschema
import yaml
from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent.parent
SKILLS = sorted(p.parent for p in (ROOT / "skills").glob("*/SKILL.md"))
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
EXAMPLE = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)
SPEC_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
EM_DASH = chr(0x2014)
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
# Any profile.<path>, quoted or not (code blocks cite keys bare). A CommonMark parser strips
# emphasis, links and escapes, and the whole literal token up to a real terminator is the
# reference, so a malformed key (`a..b`, `a/x`, `a[0]`, a typo or stray `*` or `]` suffix)
# fails schema resolution instead of matching a valid prefix. Outside inline code one
# sentence-final `.` is punctuation. profile.md and the other file names are not keys;
# profile.<path> is a placeholder. A trailing `.*` names a whole section and resolves only
# when that key is an object.
PROFILE_REF_RE = re.compile(
    r"(?<![\w./-])profile\.(?!(?:md|yaml|json)\b)(?!<)([^\s`'\"(),;:!?<>]+)"
)
MARKDOWN = MarkdownIt("commonmark")
# Block structure only. Inline parsing is most of a parse, and only a paragraph that carries the
# literal `profile.` can hold a reference, so only those are parsed inline.
BLOCKS = MarkdownIt("commonmark").disable("inline")


def profile_refs(text: str) -> list[str]:
    refs = []

    def scan(literal: str, is_code: bool) -> None:
        for ref in PROFILE_REF_RE.findall(literal):
            refs.append(ref if is_code else ref.removesuffix("."))

    def walk(tokens: list) -> None:
        for tok in tokens:
            if tok.children:
                walk(tok.children)  # inline content, and an image's alt text
            elif tok.type in ("text", "code_inline", "html_inline"):
                scan(tok.content, tok.type == "code_inline")

    env: dict = {}  # link reference definitions, found by the block pass and read by the inline one
    for block in BLOCKS.parse(text, env):
        if block.type == "inline":
            if "profile." in block.content:
                walk(MARKDOWN.parseInline(block.content, env)[0].children)
        elif block.content:
            scan(block.content, False)
    return refs


# Tool and path names of one runtime. Skill text names capabilities; shared/runtimes.md maps them.
RUNTIME_TERMS = re.compile(
    r"\b(TaskCreate|TaskUpdate|TodoWrite|todowrite|AskUserQuestion|subagent_type|CLAUDE_JOB_DIR)\b"
    r"|mcp__|~/\.claude/|\.opencode/"
)
# A hosted artifact store's host name is runtime detail too: the capability map names the host,
# and a skill names the capability and cites that map (SKL-63, AC7). The scan covers skill prose
# only, and exempts any file named runtimes.md on purpose: that map is where a host belongs.
# The list covers the stores a session publishes screenshots and files to; a name-based check can
# never be exhaustive, so a store outside it is a follow-up, not a gap in this rule's own intent.
HOSTED_STORE_HOSTS = re.compile(
    r"(?i)\b(?:claude|chatgpt)\.(?:ai|com)\b"
    r"|\b(?:gemini|copilot)\.(?:google|microsoft)\.com\b"
    r"|\b(?:drive|docs)\.google\.com\b"
    r"|\b(?:www\.)?(?:dropbox|box|notion|figma|imgur|wetransfer)\.(?:com|so|io)\b"
    r"|\b(?:1drv\.ms|onedrive\.live\.com|sharepoint\.com)\b"
    r"|\bs3\.amazonaws\.com\b"
)


@functools.cache
def matching_lines(pattern: re.Pattern, text: str) -> tuple[tuple[int, str], ...]:
    """(number, line) of each line the pattern matches; cached, because vendored copies share their text."""
    if not pattern.search(text):
        return ()
    return tuple((n, line) for n, line in enumerate(text.splitlines(), 1) if pattern.search(line))


def hosted_store_offenders(texts: dict[Path, str]) -> list[str]:
    """Lines of the given Markdown texts that name a hosted artifact store, runtimes maps aside."""
    return [
        f"{md}:{n}: names a hosted-evidence store host"
        for md, text in texts.items()
        if md.name != "runtimes.md"
        for n, _ in matching_lines(HOSTED_STORE_HOSTS, text)
    ]


# A backticked token naming a Markdown file, bare (`name.md`) or prefixed
# (`references/name.md`), inside a bundle's references must be a file of that bundle.
# This catches an installed skill that instructs its agent to consult a local reference
# file that was never vendored in (the C27/H01 arbitration finding: six runtimes.md
# copies pointed at todo-tracking.md without carrying that file).
REF_TOKEN_RE = re.compile(r"`(?:references/)?([a-z][a-z0-9-]*\.md)`")


def split_frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text()
    assert text.startswith("---\n"), f"{path} must start with YAML frontmatter"
    head, body = text[4:].split("\n---\n", 1)
    return yaml.safe_load(head), body


# Directories that are not part of this checkout's own content: version control, the virtualenv,
# tool caches, dependencies and other checkouts nested under .claude/worktrees.
PRUNED_DIRS = {".git", ".venv", ".pytest_cache", ".ruff_cache", "__pycache__", "node_modules"}
TEXT_SUFFIXES = {".md", ".py", ".json", ".yaml", ".yml", ".sh", ".js", ".txt", ".toml"}


@functools.cache
def repo_texts() -> dict[Path, str]:
    """Every text file of the checkout, read once per process. Treat the result as read-only."""
    texts = {}
    for directory, subdirs, names in os.walk(ROOT):
        nested_checkouts = Path(directory).name == ".claude"
        subdirs[:] = sorted(
            d for d in subdirs if d not in PRUNED_DIRS and not (nested_checkouts and d == "worktrees")
        )
        for name in sorted(names):
            path = Path(directory, name)
            if path.suffix in TEXT_SUFFIXES and path.is_file():
                texts[path] = path.read_text(errors="ignore")
    return texts


def md_texts() -> dict[Path, str]:
    return {path: text for path, text in repo_texts().items() if path.suffix == ".md"}


@functools.cache
def texts_by_skill() -> dict[Path, dict[Path, str]]:
    grouped: dict[Path, dict[Path, str]] = {skill: {} for skill in SKILLS}
    for path, text in repo_texts().items():
        parts = path.relative_to(ROOT).parts
        if len(parts) > 2 and parts[0] == "skills" and ROOT / "skills" / parts[1] in grouped:
            grouped[ROOT / "skills" / parts[1]][path] = text
    return grouped


def skill_texts(skill: Path, suffixes=(".md",)) -> dict[Path, str]:
    return {p: t for p, t in texts_by_skill()[skill].items() if p.suffix in suffixes}


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def test_the_walk_finds_the_skills_and_their_references():
    """Not vacuous: every skill's SKILL.md and vendored references are in what the checks below read."""
    assert SKILLS
    texts = md_texts()
    for skill in SKILLS:
        assert skill / "SKILL.md" in texts, skill
        assert any(p.parent == skill / "references" for p in texts), skill


def test_frontmatter_follows_spec():
    for skill in SKILLS:
        meta, body = split_frontmatter(skill / "SKILL.md")
        assert set(meta) <= SPEC_KEYS, f"{skill.name}: non-spec keys: {set(meta) - SPEC_KEYS}"
        assert NAME_RE.match(meta["name"]) and len(meta["name"]) <= 64, skill.name
        assert meta["name"] == skill.name, "name must match the directory"
        assert 1 <= len(meta["description"]) <= 1024, skill.name
        assert meta.get("license") == "Apache-2.0", skill.name
        if "compatibility" in meta:
            assert 1 <= len(meta["compatibility"]) <= 500, skill.name
        if "metadata" in meta:
            assert all(isinstance(k, str) and isinstance(v, str) for k, v in meta["metadata"].items()), skill.name
        assert len(body.splitlines()) < 500, f"{skill.name}: keep SKILL.md under 500 lines; move detail to references/"


def test_links_stay_inside_the_skill_and_resolve():
    problems = []
    for skill in SKILLS:
        for md, text in skill_texts(skill).items():
            for target in LINK_RE.findall(text):
                if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                    continue
                resolved = (md.parent / target.split("#", 1)[0]).resolve()
                if not resolved.is_relative_to(skill.resolve()):
                    problems.append(f"{rel(md)}: {target} leaves the skill")
                elif not resolved.exists():
                    problems.append(f"{rel(md)}: {target} does not exist")
    assert not problems, "\n".join(problems)


HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*$", re.MULTILINE)
ANCHOR_LINK_RE = re.compile(r"\]\(([^)\s#]*)#([^)\s]+)\)")
FENCED_RE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)


@functools.cache
def anchors(text: str) -> frozenset[str]:
    """The heading anchors of a Markdown text, slugged the way GitHub does."""
    slugs = set()
    for heading in HEADING_RE.findall(FENCED_RE.sub("", text)):
        plain = re.sub(r"[`*]", "", heading).lower()
        slugs.add(re.sub(r"[^\w\- ]", "", plain).replace(" ", "-"))
    return frozenset(slugs)


def test_heading_anchor_links_resolve():
    texts = md_texts()
    problems, checked = [], 0
    for md, text in texts.items():
        if not (md.is_relative_to(ROOT / "skills") or md.is_relative_to(ROOT / "shared")):
            continue
        if not ANCHOR_LINK_RE.search(text):
            continue
        for target, anchor in ANCHOR_LINK_RE.findall(FENCED_RE.sub("", text)):
            if re.match(r"^[a-z]+:", target):
                continue
            home = (md.parent / target).resolve() if target else md
            checked += 1
            if home.suffix == ".md" and anchor not in anchors(texts.get(home, "")):
                problems.append(f"{rel(md)}: #{anchor} is no heading of {home.name}")
    assert checked, "no anchor link found; the scan is broken"
    assert not problems, "\n".join(problems)


# A quotation cited as `"<wording>" at `<path>.md:<line>`` must sit on the line it names.
CITATION_RE = re.compile(r'"([^"]+)" at `([^`\s]+\.md):(\d+)`')


def test_quoted_line_citations_carry_their_quotation():
    texts = md_texts()
    problems, checked = [], 0
    for md, text in texts.items():
        if not (md.is_relative_to(ROOT / "skills") or md.is_relative_to(ROOT / "shared")):
            continue
        for quote, path, number in CITATION_RE.findall(" ".join(text.split())) if '" at `' in text else ():
            checked += 1
            lines = texts.get(ROOT / path, "").splitlines()
            if not 1 <= int(number) <= len(lines) or quote not in lines[int(number) - 1]:
                problems.append(f"{rel(md)}: {path}:{number} does not carry {quote!r}")
    assert checked, "no quoted line citation found; the scan is broken"
    assert not problems, "\n".join(problems)


def test_no_runtime_specific_terms():
    exempt = {ROOT / "shared" / "runtimes.md", ROOT / "README.md"}
    offenders = []
    for md, text in md_texts().items():
        # .opencode/ holds one runtime's own configuration, so it names that runtime's paths.
        if md in exempt or md.name == "runtimes.md" or md.is_relative_to(ROOT / ".opencode"):
            continue
        offenders += [f"{rel(md)}:{n}: {line.strip()}" for n, line in matching_lines(RUNTIME_TERMS, text)]
    assert not offenders, "\n".join(offenders)


def test_no_skill_file_names_a_hosted_store_host():
    prose = {Path(rel(md)): text for skill in SKILLS for md, text in skill_texts(skill).items()}
    assert not hosted_store_offenders(prose)


def test_hosted_store_check_catches_hosts_and_exempts_the_capability_map():
    for host in ("claude.ai", "https://chatgpt.com/share/1", "gemini.google.com", "copilot.microsoft.com",
                 "drive.google.com", "docs.google.com", "www.dropbox.com/s/x", "imgur.com/a/x", "notion.so/page",
                 "1drv.ms/u/x"):
        assert HOSTED_STORE_HOSTS.search(f"see {host} for it"), host
    for text in ("a profile model such as claude-sonnet-4-5", "see https://opencode.ai/v2/docs/agents",
                 "a profile stores values, not pages", "open skills/cleanup/SKILL.md"):
        assert not HOSTED_STORE_HOSTS.search(text), text
    texts = {
        Path("demo/SKILL.md"): "Fine.\nDownload it from claude.ai.\n",
        Path("demo/references/runtimes.md"): "| Hosted evidence | reachable on claude.ai |\n",
    }
    assert hosted_store_offenders(texts) == ["demo/SKILL.md:2: names a hosted-evidence store host"]


def deref(node: dict) -> dict:
    # A `$ref`, or an `allOf` of exactly one `$ref` (how `required_agent` extends `agent`), names
    # the definition that holds the node's properties. A definition seen twice is a cycle: no node.
    seen: set[str] = set()
    while True:
        if "$ref" in node:
            name = node["$ref"].split("/")[-1]
            if name in seen:
                return {}
            seen.add(name)
            node = SCHEMA["$defs"][name]
        elif "properties" not in node and [list(s) for s in node.get("allOf", [])] == [["$ref"]]:
            node = node["allOf"][0]
        else:
            return node


def schema_node(path: str) -> dict | None:
    node = SCHEMA
    for part in path.split("."):
        is_array = part.endswith("[]")
        key = part.removesuffix("[]")
        node = deref(node)
        props = node.get("properties", {})
        if key in props:
            node = props[key]
        elif isinstance(node.get("additionalProperties"), dict):
            node = node["additionalProperties"]
        else:
            return None
        if is_array:
            if node.get("type") != "array":
                return None
            node = node["items"]
        node = deref(node)
    return node


def resolve_schema_path(path: str) -> bool:
    if path.endswith(".*"):
        node = schema_node(path.removesuffix(".*"))
        return node is not None and (
            "properties" in node or isinstance(node.get("additionalProperties"), dict)
        )
    return schema_node(path) is not None


def test_profile_ref_regex_captures_whole_token():
    cases = {
        "`profile.git.integration_branchTypo`": "git.integration_branchTypo",
        "use profile.git.integration_branch-x here": "git.integration_branch-x",
        "Target profile.git.integration_branch.": "git.integration_branch",
        "see profile.md and profile.yaml": None,
        "cite profile.<path> here": None,
        "profile.git.integration_branch..bad": "git.integration_branch..bad",
        "profile.git..integration_branch": "git..integration_branch",
        "profile.environments[0].url": "environments[0].url",
        "[profile.git.integration_branch](guide.md)": "git.integration_branch",
        "*profile.git.integration_branch*": "git.integration_branch",
        "**profile.git.integration_branch**": "git.integration_branch",
        "[profile.environments[].preauthorized](x)": "environments[].preauthorized",
        "profile.git.x]y": "git.x]y",
        "profile.git.integration_branch/x": "git.integration_branch/x",
        "profile.git.integration_branch\u00e9": "git.integration_branch\u00e9",
        "`profile.environments[].preauthorized`": "environments[].preauthorized",
        "each `profile.review.*` role": "review.*",
        "each profile.review.* role": "review.*",
        "``profile.git.integration_branch*``": "git.integration_branch*",
        "`` `profile.git.integration_branch*` ``": "git.integration_branch*",
        "`profile.git.integration_branch.*`": "git.integration_branch.*",
        "profile.git.integration_branch.*[docs](guide.md)": "git.integration_branch.*",
        "profile.review.*[docs](guide.md)": "review.*",
        "see profile.review.*.": "review.*",
        "profile.review.*[0].name": "review.*[0].name",
        "*profile.git.integration_branch*.": "git.integration_branch",
        "[*profile.git.integration_branch*](guide.md)": "git.integration_branch",
        "profile.git.integration_branch..": "git.integration_branch.",
        "profile.git.integration_branch]]": "git.integration_branch]]",
        "profile.git.integration_branch[0](": "git.integration_branch[0]",
        "profile.git.integration_branch*": "git.integration_branch*",
        "\\[[profile.git.integration_branch]]": "git.integration_branch]]",
        "**bold** profile.git.integration_branch**": "git.integration_branch**",
        "profile.git.integration_branch[docs](guide(v2).md)": "git.integration_branch",
        "[profile.git.integration_branch](guide.md \"Guide\")": "git.integration_branch",
        "![profile.git.integration_branchTypo](icon.svg)": "git.integration_branchTypo",
        "![`profile.git.integration_branch.`](icon.svg)": "git.integration_branch.",
        "`profile.git.integration_branch*Typo`": "git.integration_branch*Typo",
        "`profile.git.integration_branch*`": "git.integration_branch*",
        "`profile.git.integration_branch.`": "git.integration_branch.",
        "**profile.git.integration_branch**[docs](guide.md)": "git.integration_branch",
        "profile.git.integration_branch*Typo": "git.integration_branch*Typo",
        "```bash profile.git.integration_branch": None,
    }
    for text, want in cases.items():
        got = profile_refs(text)
        assert got == ([want] if want else []), (text, got)
    for bad in ["git.integration_branchTypo", "git.integration_branch-x", "git.integration_branch..bad",
                "git..integration_branch", "environments[0].url", "git.x]y", "git.integration_branch/x",
                "git.integration_branch\u00e9", "git.integration_branch*Typo",
                "git.integration_branch*", "git.integration_branch.", "git.integration_branch.*",
                "review.*[0].name", "git.integration_branch]]", "git.integration_branch[0]",
                "git.integration_branch*"]:
        assert not resolve_schema_path(bad), bad
    assert resolve_schema_path("environments[].preauthorized")
    assert resolve_schema_path("review.*")


# The header scripts/vendor_shared.py puts on a vendored copy; without it the copy is its source's text.
GENERATED_PREFIX = {
    md.name: f"<!-- GENERATED from shared/{md.name} by scripts/vendor_shared.py. Edit the source, then rerun the script. -->\n\n"
    for md in (ROOT / "shared").glob("*.md")
}


def test_profile_references_exist_in_schema():
    missing = []
    refs_of: dict[str, list[str]] = {}  # vendored copies share their text, so each text is parsed once
    for md, text in md_texts().items():
        # Closed-story QA evidence is a frozen record: it names the keys of its day and is not rewritten.
        if md.is_relative_to(ROOT / "docs" / "qa-evidence") or not PROFILE_REF_RE.search(text):
            continue
        text = text.removeprefix(GENERATED_PREFIX.get(md.name, ""))
        if text not in refs_of:
            refs_of[text] = profile_refs(text)
        for ref in refs_of[text]:
            if ref.startswith("extra"):
                missing.append(f"{rel(md)}: base text must not read profile.extra")
            elif not resolve_schema_path(ref):
                missing.append(f"{rel(md)}: profile.{ref}")
    assert refs_of, "no Markdown file cites a profile key; the walk is broken"
    assert not missing, "\n".join(missing)


# Keys the skills stop on when unset, so a profile copied from the example must set them.
REQUIRED_EXAMPLE_KEYS = ("hunter", "arbiter")
AGENT_FIELDS = ("name", "runtime", "model")


def test_example_profile_sets_the_required_pre_pr_seats():
    pre_pr = EXAMPLE["review"]["pre_pr"]
    for key in REQUIRED_EXAMPLE_KEYS:
        assert schema_node(f"review.pre_pr.{key}") is not None, key
        seat = pre_pr.get(key)
        assert isinstance(seat, dict), f"profile/example.yaml does not set review.pre_pr.{key}"
        for field in AGENT_FIELDS:
            assert isinstance(seat.get(field), str) and seat[field], f"review.pre_pr.{key}.{field}"
    names = [pre_pr[key]["name"] for key in REQUIRED_EXAMPLE_KEYS]
    assert len(set(names)) == len(names), names


def mutated_example(mutate) -> dict:
    example = copy.deepcopy(EXAMPLE)
    mutate(example)
    return example


def test_schema_accepts_the_example_without_its_optional_sections():
    assert not list(VALIDATOR.iter_errors(EXAMPLE))
    removals = {
        "review.pre_pr": lambda e: e["review"].pop("pre_pr"),
        "review.optional_reviewers": lambda e: e["review"].pop("optional_reviewers"),
        **{
            f"review.pre_pr.{key}": lambda e, key=key: e["review"]["pre_pr"].pop(key)
            for key in ("sweeper", "simplicity_reviewer", "fixer")
        },
    }
    for label, remove in removals.items():
        assert not list(VALIDATOR.iter_errors(mutated_example(remove))), label


def test_schema_rejects_unknown_keys_and_preauthorized_production():
    def typo(example):
        example["git"]["integration_brnach"] = "develop"

    def preauthorize(example):
        next(e for e in example["environments"] if e.get("production"))["preauthorized"] = True

    for mutate in (typo, preauthorize):
        assert list(VALIDATOR.iter_errors(mutated_example(mutate))), mutate.__name__


def test_no_em_dash():
    offenders = [rel(path) for path, text in repo_texts().items() if EM_DASH in text]
    assert not offenders, offenders


def test_every_mentioned_reference_exists():
    missing = sorted(
        {
            f"{rel(md)} mentions {ref}"
            for skill in SKILLS
            for md, text in skill_texts(skill, (".md", ".sh", ".js", ".json")).items()
            for ref in re.findall(r"references/[a-z0-9-]+\.md", text)
            if not (skill / ref).is_file()
        }
    )
    assert not missing, "\n".join(missing)


def test_reference_mentions_in_bundles_resolve_to_local_files():
    offenders = []
    for skill in SKILLS:
        references = skill / "references"
        local = {p.name for p in references.glob("*.md")} | {"SKILL.md"}
        for md in sorted(references.glob("*.md")):
            for n, line in enumerate(md.read_text().splitlines(), 1):
                for token in REF_TOKEN_RE.findall(line):
                    if token not in local:
                        offenders.append(
                            f"{md.relative_to(ROOT)}:{n}: {token} has no local file in this bundle")
    assert not offenders, "\n".join(offenders)


# The British spelling, assembled so this file does not contain it.
BRITISH_ARTIFACT = "arte" + "fact"
# Closed-story QA evidence is a frozen record and is not rewritten. The dossier-size baseline is
# the byte-exact output of the pipeline script at 21f0265, whose prompt used the British spelling;
# rewriting it would change the bytes the SKL-242 ceiling is measured against.
SPELLING_EXEMPT = ("docs/qa-evidence/", "tests/fixtures/dossier_size/baseline-arbitrate.txt")


def test_house_spelling_is_artifact_everywhere_tracked():
    """SKL-152: the house spelling is "artifact"; no tracked file outside frozen QA evidence uses the British one."""
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode().split("\0")
    offenders = []
    for name in filter(None, tracked):
        if name.startswith(SPELLING_EXEMPT) or not (ROOT / name).is_file():
            continue
        try:
            text = (ROOT / name).read_text()
        except UnicodeDecodeError:
            continue
        offenders += [f"{name}:{n}" for n, line in enumerate(text.splitlines(), 1) if BRITISH_ARTIFACT in line.lower()]
    assert not offenders, "use 'artifact', not the British spelling:\n" + "\n".join(offenders)
