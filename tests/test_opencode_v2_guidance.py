"""The OpenCode configuration examples in the runtime map are copied into real config files."""

import json
import re
from pathlib import Path

RUNTIMES = Path(__file__).resolve().parent.parent / "shared" / "runtimes.md"


def test_every_json_example_in_the_runtime_map_parses() -> None:
    blocks = re.findall(r"^```json\n(.*?)^```$", RUNTIMES.read_text(), re.MULTILINE | re.DOTALL)
    assert blocks, "shared/runtimes.md carries no JSON example"
    for block in blocks:
        assert isinstance(json.loads(block), dict), block
