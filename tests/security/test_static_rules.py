"""RULES 2 and 7, checked on the source text: confined framework imports, no string-built SQL."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCES = sorted([*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")])
# f"...", f'...', f"""...""" and f'''...''' whose text starts with a SQL keyword.
SQL_FSTRING = re.compile(
    r"""f(?:\"\"\"|'''|"|')\s*(SELECT|INSERT|UPDATE|DELETE|SET|WITH|CREATE|DROP)\b""", re.I
)
SQL_FORMAT = re.compile(
    r"""["'](SELECT|INSERT|UPDATE|DELETE)\b[^"']*["']\s*(%\s|\.format\()""", re.I
)


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_string_built_sql(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert not SQL_FSTRING.search(text), f"f-string SQL in {path.name}"
    assert not SQL_FORMAT.search(text), f"%-formatted or .format() SQL in {path.name}"


def test_genai_imported_only_by_the_client() -> None:
    users = [
        p.name
        for p in SOURCES
        if re.search(r"^\s*(from|import) google", p.read_text(encoding="utf-8"), re.M)
        and p.name not in ("gemini_client.py", "smoke_gemini.py")
    ]
    assert users == []


def test_langgraph_imported_only_by_orchestration() -> None:
    users = [
        str(p.relative_to(ROOT))
        for p in SOURCES
        if re.search(r"^\s*(from|import) langgraph", p.read_text(encoding="utf-8"), re.M)
        and "orchestration" not in p.parts
    ]
    assert users == []
