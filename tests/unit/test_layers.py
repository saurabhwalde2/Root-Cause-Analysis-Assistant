"""Architecture rules from RULES.md 1-2, checked by reading imports (no code is executed)."""

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "rca"

# 1 = interface (top) ... 5 = infrastructure (bottom). 0 = contracts, importable by everyone.
# A module may import its own layer or any layer with a larger number.
LAYER_BY_PREFIX: list[tuple[str, int]] = [
    ("rca.schemas", 0),
    ("rca.taxonomy", 0),
    ("rca.errors", 0),
    ("rca.api", 1),
    ("rca.ui", 1),
    ("rca.data_gen", 1),
    ("rca.importing", 1),
    ("rca.eval", 1),
    ("rca.services", 2),
    ("rca.orchestration", 2),
    ("rca.agents", 3),
    ("rca.tools", 4),
    ("rca.rag.retriever", 4),
    ("rca.rag.ingest", 4),
    ("rca.rag.chunking", 4),
    ("rca.rag.learned", 4),
    ("rca.llm.gateway", 4),
    ("rca.privacy", 4),
    ("rca.security", 4),
    ("rca.db", 5),
    ("rca.llm.gemini_client", 5),
    ("rca.llm.groq_client", 5),
    ("rca.llm.cache", 5),
    ("rca.llm.rate_limiter", 5),
    ("rca.rag.embedder", 5),
    ("rca.web", 5),
    ("rca.config", 5),
    ("rca.log_format", 5),
]
_STDLIB = set(sys.stdlib_module_names)


def layer_of(module: str) -> int | None:
    """The layer of a module, or None if it has none."""
    for prefix, layer in LAYER_BY_PREFIX:
        if module == prefix or module.startswith(prefix + "."):
            return layer
    return None


def module_name(path: Path) -> str:
    """The dotted module name of a file under src/rca."""
    rel = path.relative_to(SRC.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imported_modules(path: Path) -> list[str]:
    """Every rca module a file imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


SOURCE_FILES = sorted(SRC.rglob("*.py"))


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_no_upward_imports(path: Path) -> None:
    me = layer_of(module_name(path))
    if me is None:
        return
    for imp in imported_modules(path):
        if not imp.startswith("rca"):
            continue
        other = layer_of(imp)
        if other is None or other == 0:
            continue
        assert me != 0, f"contracts module {path.name} imports {imp}"
        assert other >= me, f"{module_name(path)} (layer {me}) imports {imp} (layer {other})"


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_contracts_import_only_pydantic_and_stdlib(path: Path) -> None:
    if layer_of(module_name(path)) != 0:
        return
    for imp in imported_modules(path):
        root = imp.split(".")[0]
        assert root in {"pydantic", "rca"} or root in _STDLIB, f"{path.name} imports {imp}"


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_framework_imports_are_confined(path: Path) -> None:
    mod = module_name(path)
    for imp in imported_modules(path):
        if imp.startswith("google.genai") or imp == "google":
            assert mod == "rca.llm.gemini_client", f"{mod} imports {imp}"
        if imp.startswith("langgraph"):
            assert mod.startswith("rca.orchestration"), f"{mod} imports {imp}"


def test_every_package_module_has_a_layer() -> None:
    unmapped = [
        module_name(p)
        for p in SOURCE_FILES
        if layer_of(module_name(p)) is None and p.name != "__init__.py" and p.parent != SRC
    ]
    assert not unmapped, f"add these modules to LAYER_BY_PREFIX: {unmapped}"
