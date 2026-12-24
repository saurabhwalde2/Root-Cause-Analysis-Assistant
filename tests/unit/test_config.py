"""Configuration rules: no secrets in config/rca.env, every tunable is a real setting."""

import re
from pathlib import Path

import pytest
import yaml
from pydantic import SecretStr, ValidationError

from rca.config import ConfigError, Settings, get_settings
from rca.schemas.state import Budget
from rca.services.deps import build_deps, llm_configured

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


@pytest.mark.parametrize("name", ["India", "../etc", ""])
def test_an_unknown_time_zone_is_refused(name: str) -> None:
    with pytest.raises(ValidationError, match="time zone name"):
        Settings(_env_file=None, display_timezone=name)


def test_require_raises_for_missing_secret() -> None:
    s = Settings(_env_file=None, gemini_api_key=None)
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        s.require("gemini_api_key")


def test_dsn_quotes_awkward_passwords() -> None:
    s = Settings(_env_file=None, rca_app_password=SecretStr("p@ss word'x"))
    dsn = s.dsn("app")
    assert "user=rca_app" in dsn
    assert "p@ss word" in dsn


def test_the_switch_turns_the_model_off_even_with_a_key() -> None:
    with_key = Settings(_env_file=None, gemini_api_key=SecretStr("k"))
    assert llm_configured(with_key)
    assert not llm_configured(with_key.model_copy(update={"llm_enabled": False}))


def test_the_real_data_copy_loads_its_own_off_switch() -> None:
    real_env = (ROOT / "config" / "real.env").read_text(encoding="utf-8").splitlines()
    assert "LLM_ENABLED=false" in real_env
    assert "API_ENV_FILE=config/real.env" in real_env
    compose = ROOT / "docker-compose.yml"
    if not compose.exists():
        pytest.skip("docker-compose.yml is not in the Docker image")
    # An env_file value cannot be overridden from the shell, unlike a ${VARIABLE}.
    api = compose.read_text(encoding="utf-8").split("\n  api:\n")[1].split("\n  ui:\n")[0]
    assert 'env_file: [config/rca.env, "${API_ENV_FILE:-config/rca.env}"]' in api
    assert "LLM_ENABLED:" not in api  # `environment` would win over both files


def test_config_file_and_code_defaults_agree_on_the_limits() -> None:
    from_file = Settings(_env_file=ROOT / "config" / "rca.env")
    for name in (
        "api_post_per_min",
        "run_queue_max",
        "runs_per_user_per_day",
        "llm_max_tokens_per_run",
        "llm_rpd_stop_fraction",
        "llm_rpd_warn_fraction",
        "llm_pause_after_failures",
        "llm_pause_s",
        "llm_model_backup",
        "llm_backup_rpm",
        "llm_backup_rpd",
        "llm_backup_max_input_tokens",
    ):
        assert getattr(from_file, name) == Settings.model_fields[name].default, name
    assert from_file.llm_max_tokens_per_run == Budget().max_tokens == 18_000


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("review_confidence", 0),  # would switch off review of unsure reports
        ("review_confidence", 0.59),
        ("review_confidence", 6),
        ("review_confidence", "nan"),
        ("llm_rpm", 0),  # divided by zero
        ("llm_rpd", 0),
        ("llm_rpm_target_fraction", 0),
        ("llm_rpd_stop_fraction", 5),  # would allow five times the daily limit
        ("run_workers", 0),
        ("run_deadline_s", 0),
        ("run_queue_max", -1),
        ("window_max_hours", 0),
        ("window_before_min", 400),  # more than the log tools read, so every run would fail
        ("change_lookback_min", 0),  # an empty window, which the log tools refuse
        ("change_lookback_min", 361),  # more than they read
        ("rag_top_k", 11),  # more than one search result holds
        ("hnsw_ef_search", 1001),  # more than pgvector takes
        ("chunk_overlap", 1200),
        ("rag_relevance_threshold", 0),
        ("db_pool_size", 0),
        ("db_port", 0),
    ],
)
def test_settings_that_would_break_or_weaken_the_app_are_refused(name: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{name: value})


def test_values_that_are_meant_to_be_allowed_still_are() -> None:
    allowed = {
        "review_confidence": 0.9,
        "llm_pause_after_failures": 0,  # off
        "api_post_per_min": 0,  # off
        "run_queue_max": 0,  # takes no new runs
        "window_after_min": 0,
        "change_lookback_min": 360,
        "rag_top_k": 10,
        "hnsw_ef_search": 1000,
    }
    settings = Settings(_env_file=None, **allowed)
    assert {name: getattr(settings, name) for name in allowed} == allowed


def test_a_bad_setting_is_named_without_showing_any_value(monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_CONFIDENCE", "0.123")
    monkeypatch.setenv("WINDOW_BEFORE_MIN", "400")
    monkeypatch.setenv("RCA_APP_PASSWORD", "hidden-value")
    get_settings.cache_clear()
    try:
        with pytest.raises(ConfigError, match="REVIEW_CONFIDENCE") as failed:
            get_settings()
        monkeypatch.delenv("REVIEW_CONFIDENCE")
        with pytest.raises(ConfigError, match="WINDOW_BEFORE_MIN") as window:
            get_settings()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    for text in (str(failed.value), str(window.value)):
        assert "hidden-value" not in text and "0.123" not in text
    assert failed.value.__suppress_context__


def test_example_values_are_refused_as_secrets() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    values = dict(line.split("#")[0].strip().split("=", 1) for line in lines if "=" in line[:40])
    # Given directly: in Docker, real passwords in the environment would win over the file.
    example = Settings(_env_file=None, **{name.lower(): value for name, value in values.items()})
    secrets = [n for n, f in Settings.model_fields.items() if f.annotation == (SecretStr | None)]
    for name in secrets:
        with pytest.raises(ConfigError, match=name.upper()) as refused:
            example.require(name)
        assert getattr(example, name).get_secret_value() not in str(refused.value)


def test_the_app_does_not_start_with_the_example_masking_secret() -> None:
    settings = Settings(
        _env_file=None,
        llm_enabled=False,  # the real-data copy: nothing else reads the secret at startup
        pseudonym_secret=SecretStr("change-me-to-a-long-random-string"),
        rca_app_password=SecretStr("p"),
        db_port=1,
    )
    with pytest.raises(ConfigError, match="PSEUDONYM_SECRET"):
        build_deps(settings)


def test_the_github_checks_do_not_use_the_example_passwords() -> None:
    workflow = ROOT / ".github" / "workflows" / "checks.yml"
    if not workflow.exists():
        pytest.skip("the workflow is not in the Docker image")
    # With them no database test could run.
    assert "s/change-me-/ci-only-/" in workflow.read_text(encoding="utf-8")


def test_the_github_checks_fail_without_the_database() -> None:
    workflow = ROOT / ".github" / "workflows" / "checks.yml"
    if not workflow.exists():
        pytest.skip("the workflow is not in the Docker image")
    steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["checks"]["steps"]
    pytest_step = next(step for step in steps if "pytest" in step.get("run", ""))
    assert pytest_step["env"] == {"REQUIRE_DB": "1"}  # read by db_available in conftest.py
