"""Images and GitHub actions are named by digest or commit: the owner of a tag can move it."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
FILES = ("docker/app.Dockerfile", "docker-compose.yml", ".github/workflows/checks.yml")
REFERENCE = re.compile(r"^\W*(?:# syntax=|FROM |COPY --from=|image: |uses: )(\S+)", re.MULTILINE)
EXACT = re.compile(r"@(sha256:[0-9a-f]{64}|[0-9a-f]{40})$")
BUILT_HERE = {"runtime", "rca-app:local", "rca-app:test"}


@pytest.mark.parametrize("name", FILES)
def test_nothing_from_outside_is_named_by_tag_alone(name: str) -> None:
    path = ROOT / name
    if not path.exists():
        pytest.skip("the Docker test image does not hold this file")
    references = set(REFERENCE.findall(path.read_text(encoding="utf-8"))) - BUILT_HERE
    assert references
    assert [item for item in references if not EXACT.search(item)] == []
