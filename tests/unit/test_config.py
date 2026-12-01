"""Configuration rules: no secrets in config/rca.env, every tunable is a real setting."""

import re
from pathlib import Path

import pytest
from pydantic import SecretStr

from rca.config import ConfigError, Settings

ROOT = Path(__file__).resolve().parents[2]
# Names that hold secrets. "_TOKEN$" catches BEARER_TOKEN but not budgets like MAX_TOKENS.
SECRET_KEY = re.compile(r"(PASSWORD|SECRET|API_KEY|_TOKEN$)", re.IGNORECASE)


def _keys(path: Path) -> list[str]:
    """The setting names in an env file, comments and blanks skipped."""
    keys = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            keys.append(line.split("=", 1)[0].strip())
    return keys


def test_committed_config_has_no_secrets() -> None:
    leaked = [k for k in _keys(ROOT / "config" / "rca.env") if SECRET_KEY.search(k)]
    assert not leaked, f"secrets belong in .env, not config/rca.env: {leaked}"


def test_env_example_covers_every_secret_field() -> None:
    example = set(_keys(ROOT / ".env.example"))
    secret_fields = [
        name.upper()
        for name, field in Settings.model_fields.items()
        if field.annotation == (SecretStr | None)
    ]
    missing = [f for f in secret_fields if f not in example]
    assert not missing, f".env.example is missing {missing}"


def test_tunables_in_config_file_are_real_settings() -> None:
    known = {name.upper() for name in Settings.model_fields}
    unknown = [k for k in _keys(ROOT / "config" / "rca.env") if k not in known]
    assert not unknown, f"config/rca.env sets keys Settings does not read: {unknown}"


def test_require_raises_for_missing_secret() -> None:
    s = Settings(_env_file=None, gemini_api_key=None)
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        s.require("gemini_api_key")


def test_dsn_quotes_awkward_passwords() -> None:
    s = Settings(_env_file=None, rca_app_password=SecretStr("p@ss word'x"))
    dsn = s.dsn("app")
    assert "user=rca_app" in dsn
    assert "p@ss word" in dsn
