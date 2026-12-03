from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str | None = None
    worker_poll_interval_seconds: float = 2.0
    worker_log_level: str = "INFO"
    log_format: str = "json"  # json | text
    sentry_dsn: str | None = None
    sentry_traces_sample_rate: float = 0.0
    # Jobs stuck in `running` longer than this (worker crash/restart) are marked failed.
    stale_job_timeout_minutes: int = 30

    # Storage (mirrors API storage settings)
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_storage_bucket: str = "musico-audio"
    local_storage_dir: str = "/tmp/musico-storage"

    # GPU provider settings & strict budget guardrails
    stem_provider: str = "mock"  # mock | replicate
    audio_to_midi_provider: str = "mock"  # mock | basic_pitch
    enable_paid_gpu: bool = False
    enable_musicgen: bool = False
    monthly_gpu_budget_usd: float = 0.0
    replicate_api_token: str | None = None
    replicate_demucs_version: str = (
        "25a173108cff36ef9f80f854c162d01df9e6528be175794b81158fa03836d953"
    )
    replicate_musicgen_version: str = (
        "671ac645ce5e552cc63a54a2bbff63fcf798043055d2dac5fc9e36a837eedcfb"
    )
    external_request_timeout_s: float = 30.0


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
