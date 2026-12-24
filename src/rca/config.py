"""Settings, read from config/rca.env (tunables, committed) then .env (secrets, ignored).

Values in .env override config/rca.env; real environment variables override both.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from rca.schemas.knowledge import MAX_HITS
from rca.schemas.tools import MAX_WINDOW_HOURS

AtLeastOne = Annotated[int, Field(ge=1)]
ZeroOrMore = Annotated[int, Field(ge=0)]
Share = Annotated[float, Field(gt=0, le=1)]
EXAMPLE_VALUES = ("change-me", "replace-me")  # how the secrets in .env.example start


class ConfigError(RuntimeError):
    """A required setting is missing, still the example value, or out of range."""


@dataclass(frozen=True)
class ModelLimits:
    """One model's limits: requests a minute, requests a day, input tokens a prompt."""

    rpm: int
    rpd: int
    max_input_tokens: int


class Settings(BaseSettings):
    """Every setting the application reads; secrets are SecretStr and read through require()."""

    model_config = SettingsConfigDict(
        env_file=("config/rca.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # an error about two settings would print the passwords too
    )

    # --- secrets (no defaults; read through require()) ---
    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None  # only for llm_model_backup
    tavily_api_key: SecretStr | None = None  # only for web_search_enabled
    postgres_password: SecretStr | None = None
    rca_app_password: SecretStr | None = None
    rca_agent_ro_password: SecretStr | None = None
    rca_eval_password: SecretStr | None = None
    pseudonym_secret: SecretStr | None = None

    # --- models and quota (from AI Studio; never hard-coded elsewhere) ---
    llm_enabled: bool = True  # false: evidence-only reports, even with a key set
    llm_model_default: str = "gemini-3.5-flash-lite"
    llm_model_fallback: str = "gemini-3.1-flash-lite"
    llm_rpm: AtLeastOne = 15
    llm_rpd: AtLeastOne = 500
    llm_rpm_target_fraction: Share = 0.8
    llm_rpd_warn_fraction: Share = 0.4
    llm_rpd_stop_fraction: Share = 0.9
    llm_pause_after_failures: ZeroOrMore = 5  # in a row, per model; 0 turns the pause off
    llm_pause_s: ZeroOrMore = 300
    llm_timeout_s: AtLeastOne = 30
    # A Groq model, asked only when both Gemini models could not answer; empty = no backup.
    llm_model_backup: str = ""
    llm_backup_rpm: AtLeastOne = 10
    llm_backup_rpd: AtLeastOne = 100
    llm_backup_max_input_tokens: AtLeastOne = 6_000
    llm_max_calls_per_run: AtLeastOne = 5
    llm_max_tokens_per_run: AtLeastOne = 18_000
    llm_max_input_tokens: AtLeastOne = 8_000
    llm_output_allowance_tokens: ZeroOrMore = 2_000
    llm_cache_enabled: bool = True
    llm_log_payloads: bool = False

    # --- web search for unknown causes (Tavily, which may keep the words it is sent) ---
    web_search_enabled: bool = False
    web_search_per_day: ZeroOrMore = 30  # for all analyses together; 0 = none
    web_search_timeout_s: AtLeastOne = 10

    # --- run control ---
    run_deadline_s: AtLeastOne = 180
    run_orphan_grace_s: ZeroOrMore = 60  # a run still 'running' this long past its deadline is dead
    run_workers: AtLeastOne = 2  # analyses the API runs at once; more wait in its queue
    run_queue_max: ZeroOrMore = 5  # runs queued or running at once; past this POST /analyze is 429
    runs_per_user_per_day: ZeroOrMore = 20  # analyses one person may start; 0 = no limit
    # Reports under this go to a person. It can be raised, not lowered.
    review_confidence: Annotated[float, Field(ge=0.6, le=1)] = 0.6

    # --- incident window ---
    window_before_min: ZeroOrMore = 30
    window_after_min: ZeroOrMore = 10
    window_widen_min: ZeroOrMore = 30
    window_max_hours: AtLeastOne = 6
    # At least a minute, and no more than the log tools read.
    change_lookback_min: Annotated[int, Field(ge=1, le=MAX_WINDOW_HOURS * 60)] = 30

    # --- correlation ---
    latency_anomaly_k: Annotated[float, Field(ge=1)] = 3.0
    baseline_lookback_min: AtLeastOne = 120
    skew_tolerance_ms: ZeroOrMore = 50

    # --- retrieval ---
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_dim: AtLeastOne = 384
    embed_cache_dir: str = ".cache/fastembed"
    chunk_max_chars: AtLeastOne = 1200
    chunk_overlap: ZeroOrMore = 150
    rag_candidates: AtLeastOne = 20
    rag_top_k: Annotated[int, Field(ge=1, le=MAX_HITS)] = 5
    rag_max_chunks_per_doc: AtLeastOne = 2
    rag_relevance_threshold: Share = 0.80
    rrf_k: AtLeastOne = 60
    rrf_code_boost: Annotated[float, Field(ge=0)] = 0.02
    rrf_known_issue_bonus: Annotated[float, Field(ge=0)] = 0.005
    hnsw_ef_search: Annotated[int, Field(ge=1, le=1000)] = 100  # pgvector takes up to 1000
    # Learned documents (from approved fixes) are searched; evaluation turns this off.
    rag_include_learned: bool = True

    # --- tools ---
    tool_max_calls_per_turn: ZeroOrMore = 3

    # --- database ---
    postgres_db: str = "rca"
    postgres_user: str = "rca_owner"
    db_host: str = "127.0.0.1"
    db_port: Annotated[int, Field(ge=1, le=65535)] = 5433
    db_wait_s: Annotated[float, Field(gt=0)] = (
        5.0  # longest wait for a pooled connection before PoolTimeout (503)
    )
    db_pool_size: AtLeastOne = 5  # connections per pool: rca_app and rca_agent_ro each
    checkpoint_pool_size: AtLeastOne = 4  # connections for the LangGraph checkpointer

    # --- app ---
    log_level: str = "INFO"
    display_timezone: str = "Asia/Kolkata"  # of the times on the page and the dashboard's days
    api_post_per_min: ZeroOrMore = 10  # POST requests per signed-in user per minute; 0 = no limit

    @field_validator("display_timezone")
    @classmethod
    def _known_time_zone(cls, name: str) -> str:
        """Refuse a time zone Python does not know."""
        try:
            ZoneInfo(name)
        except (KeyError, ValueError, OSError):  # unknown, malformed, or a folder's name
            raise ValueError("must be a time zone name such as Asia/Kolkata or UTC") from None
        return name

    @model_validator(mode="after")
    def _fit_together(self) -> Self:
        """Refuse values that are fine alone but cannot work together."""
        if not 0 < self.window_before_min + self.window_after_min <= MAX_WINDOW_HOURS * 60:
            raise ValueError(
                "WINDOW_BEFORE_MIN + WINDOW_AFTER_MIN must be from 1 to "
                f"{MAX_WINDOW_HOURS * 60} minutes, the most the log tools read"
            )
        if self.chunk_overlap >= self.chunk_max_chars:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_MAX_CHARS")
        if self.llm_model_backup in (self.llm_model_default, self.llm_model_fallback):
            raise ValueError("LLM_MODEL_BACKUP must be another provider's model, not a Gemini one")
        return self

    def model_limits(self, model: str) -> ModelLimits:
        """The limits of `model`: the backup provider's own, or Gemini's."""
        if self.llm_model_backup and model == self.llm_model_backup:
            return ModelLimits(
                self.llm_backup_rpm, self.llm_backup_rpd, self.llm_backup_max_input_tokens
            )
        return ModelLimits(self.llm_rpm, self.llm_rpd, self.llm_max_input_tokens)

    def require(self, name: str) -> str:
        """Return the plain value of secret `name`.

        Raises ConfigError if it is unset or still an example value, which anyone can read.
        """
        secret = getattr(self, name)
        value = secret.get_secret_value() if secret else ""
        if not value or value.startswith(EXAMPLE_VALUES):
            raise ConfigError(
                f"{name.upper()} is not set, or still has its example value: set it in .env"
            )
        return value

    def dsn(self, role: str) -> str:
        """Return a libpq connection string for `role` (owner, app, agent_ro or eval)."""
        users = {
            "owner": (self.postgres_user, "postgres_password"),
            "app": ("rca_app", "rca_app_password"),
            "agent_ro": ("rca_agent_ro", "rca_agent_ro_password"),
            "eval": ("rca_eval", "rca_eval_password"),
        }
        user, secret = users[role]
        return make_conninfo(
            host=self.db_host,
            port=self.db_port,
            dbname=self.postgres_db,
            user=user,
            password=self.require(secret),
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings (read once); ConfigError names each one out of range."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = "; ".join(
            ": ".join([*(str(part).upper() for part in error["loc"]), error["msg"]])
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise ConfigError(f"settings cannot be used: {problems}") from None
