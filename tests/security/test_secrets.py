"""No secret is committed, and .env stays out of git and out of the Docker build context."""

import re
import shutil
import subprocess  # read-only git queries
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_-]{35}")
GROQ_KEY = re.compile(r"gsk_[0-9A-Za-z]{40,}")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
ASSIGNED_SECRET = re.compile(
    r"^\s*(GEMINI_API_KEY|GROQ_API_KEY|POSTGRES_PASSWORD|RCA_\w+_PASSWORD|PSEUDONYM_SECRET)\s*=\s*(\S+)",
    re.MULTILINE,
)
PLACEHOLDERS = ("replace-me", "change-me")


def _tracked_files() -> list[Path]:
    """Files git tracks; skips outside a git checkout."""
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout (not available inside the Docker image)")
    listing = subprocess.run(  # fixed arguments
        [git, "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode()
    return [ROOT / name for name in listing.split("\0") if name]


def _text(path: Path) -> str:
    """A file's text, or '' for binary or deleted files."""
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        return ""  # binary files (images) and files deleted in the working tree


def test_env_file_is_not_tracked() -> None:
    names = {path.relative_to(ROOT).as_posix() for path in _tracked_files()}
    assert ".env" not in names
    assert ".env.example" in names


def test_env_file_is_ignored_by_git_and_docker() -> None:
    if not (ROOT / ".gitignore").exists():
        pytest.skip("needs a git checkout (not available inside the Docker image)")
    assert ".env" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()


def test_no_key_or_private_key_in_tracked_files() -> None:
    for path in _tracked_files():
        text = _text(path)
        has_key = bool(GOOGLE_KEY.search(text) or GROQ_KEY.search(text))
        assert not has_key, path  # a match in the assert would print the key
        assert not PRIVATE_KEY.search(text), path


def test_secret_assignments_in_tracked_files_are_placeholders() -> None:
    for path in _tracked_files():
        for name, value in ASSIGNED_SECRET.findall(_text(path)):
            value = value.strip("\"'")
            # "${": compose interpolation from .env. Kept out of the assert, which prints values.
            harmless = value.startswith(("${", *PLACEHOLDERS))
            assert harmless, f"{path}: {name}"
