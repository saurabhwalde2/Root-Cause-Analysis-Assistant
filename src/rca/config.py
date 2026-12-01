"""Settings, read from config/rca.env (tunables, committed) then .env (secrets, ignored).

Values in .env override config/rca.env; real environment variables override both.
"""

from functools import lru_cache

from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """A required setting is missing."""


class Settings(BaseSettings):
    """Every setting the application reads; secrets are SecretStr and read through require()."""

    model_config = SettingsConfigDict(
        env_file=("config/rca.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- secrets (no defaults; read through require()) ---
    gemini_api_key: SecretStr | None = None
    postgres_password: SecretStr | None = None
    rca_app_password: SecretStr | None = None
    rca_agent_ro_password: SecretStr | None = None
    rca_eval_password: SecretStr | None = None
    pseudonym_secret: SecretStr | None = None

    # --- models and quota (from AI Studio; never hard-coded elsewhere) ---
    llm_model_default: str = "gemini-3.5-flash-lite"
    llm_model_quality: str = "gemini-3.8-flash"
    llm_model_fallback: str = "gemini-3.1-flash-lite"
    llm_rpm: int = 15
    llm_rpd: int = 500
    llm_rpm_target_fraction: float = 0.8
    llm_rpd_stop_fraction: float = 0.9
    llm_timeout_s: int = 30
    llm_max_calls_per_run: int = 5
    llm_max_tokens_per_run: int = 25_000
    llm_max_input_tokens: int = 8_000
    llm_output_allowance_tokens: int = 2_000
    llm_cache_enabled: bool = True
    llm_log_payloads: bool = False

    # --- run control ---
    run_deadline_s: int = 180
    run_orphan_grace_s: int = 60  # a run still 'running' this long past its deadline is dead
    run_workers: int = 2  # analyses the API runs at once; more wait in its queue
    review_confidence: float = 0.6

    # --- incident window ---
    window_before_min: int = 30
    window_after_min: int = 10
    window_widen_min: int = 30
    window_max_hours: int = 6
    change_lookback_min: int = 30

    # --- correlation ---
    latency_anomaly_k: float = 3.0
    baseline_lookback_min: int = 120
    skew_tolerance_ms: int = 50

    # --- retrieval ---
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_dim: int = 384
    embed_cache_dir: str = ".cache/fastembed"
    chunk_max_chars: int = 1200
    chunk_overlap: int = 150
    rag_candidates: int = 20
    rag_top_k: int = 5
    rag_max_chunks_per_doc: int = 2
    rag_relevance_threshold: float = 0.80
    rrf_k: int = 60
    rrf_code_boost: float = 0.02
    rrf_known_issue_bonus: float = 0.005
    hnsw_ef_search: int = 100

    # --- tools ---
    tool_max_calls_per_turn: int = 3

    # --- database ---
    postgres_db: str = "rca"
    postgres_user: str = "rca_owner"
    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_wait_s: float = 5.0  # longest wait for a pooled connection before PoolTimeout (503)
    db_pool_size: int = 5  # connections per pool: rca_app and rca_agent_ro each
    checkpoint_pool_size: int = 4  # connections for the LangGraph checkpointer

    # --- app ---
    log_level: str = "INFO"

    def require(self, name: str) -> str:
        """Return the plain value of secret `name`, or raise ConfigError if it is unset."""
        value = getattr(self, name)
        if value is None or not value.get_secret_value():
            raise ConfigError(f"{name.upper()} is not set (see .env.example)")
        return value.get_secret_value()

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
    """Return the process-wide settings (read once)."""
    return Settings()
