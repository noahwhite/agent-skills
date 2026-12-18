"""The shared run-metrics reference (SKL-44): its vendored copies, its index row and its template table.

The reference is prose for the session that records a run; these checks cover only what a machine
can hold it to. The record commands it documents are executed in tests/test_pipeline_metrics.py.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
METRICS = ROOT / "shared" / "metrics.md"
README = ROOT / "shared" / "README.md"
HEADER = (
    "<!-- GENERATED from shared/metrics.md by scripts/vendor_shared.py. "
    "Edit the source, then rerun the script. -->\n\n"
)


def test_every_vendored_metrics_copy_is_the_header_plus_the_source():
    source = METRICS.read_text()
    composing = sorted(
        skill for skill, capabilities in json.loads((ROOT / "skills.json").read_text())["skills"].items()
        if "metrics" in capabilities
    )
    assert composing, "skills.json lists no skill that composes metrics"
    copies = {ROOT / "skills" / skill / "references" / "metrics.md" for skill in composing}
    copies |= set((ROOT / "skills").glob("*/references/metrics.md"))
    for copy in sorted(copies):
        assert copy.is_file(), f"missing vendored copy, run scripts/vendor_shared.py: {copy}"
        assert copy.read_text() == HEADER + source, f"stale vendored copy: {copy}"


def test_the_shared_index_lists_metrics_once_in_its_files_table():
    lines = README.read_text().splitlines()
    start = lines.index("| File | Capability |")
    table = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        table.append(line)
    rows = [line for line in table if line.startswith("| `metrics.md` |")]
    assert len(rows) == 1, rows
    cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", rows[0])[1:-1]]
    assert len(cells) == 2 and cells[1], rows[0]


def test_the_summary_template_is_one_block_holding_one_well_formed_table():
    text = METRICS.read_text()
    assert text.count("```text") == 1, "expected exactly one summary template block"
    block = text.split("```text", 1)[1].split("```", 1)[0]
    table = [line for line in block.splitlines() if line.startswith("|")]
    assert len(table) == 3, table
    header, separator, row = ([cell.strip() for cell in line.split("|")[1:-1]] for line in table)
    assert len(header) == len(separator) == len(row) and all(header), table
    assert set(separator) == {"---"}, separator
    # One distinct placeholder per column, so a filled row cannot put a value in the wrong cell.
    assert all(re.fullmatch(r"<[^<>|]+>", cell) for cell in row) and len(set(row)) == len(row), row
