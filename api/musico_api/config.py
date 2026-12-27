from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from musico_api.providers.api_secrets import sanitize_api_secret


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    cors_origins: str = "http://localhost:5173"
    database_url: str | None = None
    db_rls_role: str | None = "authenticated"
    sqlite_fallback: bool = False
    sqlite_path: str = "data/musicly.sqlite"
    auth_mode: str = "auto"  # auto | supabase | guest | cursor
    guest_jwt_secret: str | None = None
    frontend_dist_dir: str | None = None
    cursor_app_id: str | None = None
    cursor_app_identity_issuer: str | None = None

    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_jwt_secret: str | None = None
    supabase_jwt_audience: str = "authenticated"
    supabase_jwks_url: str | None = None
    supabase_storage_bucket: str = "musico-audio"
    signed_url_expiry_seconds: int = 300
    local_storage_dir: str = "/tmp/musico-storage"

    # AI providers & rate limits
    daily_generation_limit: int = 20
    llm_provider: str = "auto"  # auto | openai | gemini | mock | disabled
    openai_api_key: str | None = None
    # Optional OpenAI org/project headers (some multi-org / legacy keys need these).
    openai_org_id: str | None = None
    openai_project_id: str | None = None
    # Cheap / high-volume calls (melody, chords, key tests). Verified ID:
    # https://developers.openai.com/api/docs/models/gpt-6-luna
    openai_model: str = "gpt-6-luna"
    # Stronger structured-JSON beat/fill model. Verified ID:
    # https://developers.openai.com/api/docs/models/gpt-6.2-sol
    # (rejects reasoning_effort=none|minimal; beat/fill payload uses "low".)
    # On Render free tier this can exceed short read timeouts; we retry once, then
    # fall back to OPENAI_MODEL / OPENAI_FALLBACK_MODEL before Gemini.
    openai_beat_model: str = "gpt-6.2-sol"
    # Used when the configured model is missing / not permitted / times out.
    openai_fallback_model: str = "gpt-4.1-mini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # Default for cheap OpenAI/Gemini calls (melody/chords/status pings).
    external_request_timeout_s: float = 20.0
    # Longer read budget for OpenAI beat/fill (reasoning + strict JSON).
    openai_beat_timeout_s: float = 35.0
    # Melody / chord OpenAI calls.
    openai_llm_timeout_s: float = 25.0
    # Wall-clock budget for OpenAI→Gemini before skipping to rule-based (Render-safe).
    llm_chain_budget_s: float = 50.0
    llm_temperature: float = 0.7
    # Full-song multi-part JSON needs headroom beyond reasoning tokens on Sol.
    # PR #35's 2048 cap often left finish_reason=length with empty content.
    llm_max_output_tokens_beat: int = 6144
    llm_max_output_tokens_melody: int = 1024

    # Stereo music / loops & song-structure audio generation
    # (Suno via self-hosted suno-api / Lyria 3.5 / ElevenLabs)
    music_provider: str = "auto"  # auto | suno | lyria | elevenlabs | disabled
    # Deployed gcui-art/suno-api base URL only — NEVER put SUNO_COOKIE here.
    suno_api_base_url: str | None = None
    # Optional shared-secret header for a reverse-proxy / lock in front of suno-api.
    suno_api_key: str | None = None
    suno_model: str = "chirp-v3-5"
    suno_poll_timeout_s: float = 90.0
    suno_poll_interval_s: float = 3.0
    lyria_api_key: str | None = None
    lyria_model: str = "lyria-3.5"
    lyria_clip_model: str = "lyria-3-clip-preview"
    elevenlabs_api_key: str | None = None
    elevenlabs_music_model: str = "music_v2_5"
    music_request_timeout_s: float = 60.0
    max_music_response_bytes: int = 12 * 1024 * 1024

    # GPU job guardrails — disabled until owner provides key & explicit budget cap
    enable_paid_gpu: bool = False
    enable_musicgen: bool = False
    monthly_gpu_budget_usd: float = 0.0
    max_job_retries: int = 3

    # Optional strict issuer check (e.g. https://<ref>.supabase.co/auth/v1)
    supabase_jwt_issuer: str | None = None

    # Abuse protection (in-memory, per process)
    rate_limit_enabled: bool = True
    rate_limit_ip_per_minute: int = 600
    rate_limit_user_per_minute: int = 300
    rate_limit_expensive_per_minute: int = 20
    # Number of reverse proxies in front of the API that append to X-Forwarded-For.
    trusted_proxy_hops: int = 1
    max_request_body_bytes: int = 4 * 1024 * 1024
    max_upload_body_bytes: int = 21 * 1024 * 1024
    db_statement_timeout_ms: int = 15000

    # Observability
    log_level: str = "INFO"
    log_format: str = "json"  # json | text
    sentry_dsn: str | None = None
    sentry_traces_sample_rate: float = 0.0
    audit_db_enabled: bool = True
    audit_db_max_events_per_minute: int = 120
    audit_retention_days: int = 90
    audit_ip_salt: str | None = None
    enable_api_docs: bool | None = None

    # Admin usage endpoint (comma-separated). If ADMIN_USER_IDS is set it must also match.
    admin_emails: str = ""
    admin_user_ids: str = ""

    @field_validator(
        "openai_api_key",
        "gemini_api_key",
        "lyria_api_key",
        "elevenlabs_api_key",
        "suno_api_key",
        mode="before",
    )
    @classmethod
    def _sanitize_optional_secret(cls, value: object) -> object:
        cleaned, _report = sanitize_api_secret(value)
        return cleaned

    @field_validator(
        "openai_org_id",
        "openai_project_id",
        mode="before",
    )
    @classmethod
    def _sanitize_optional_header_id(cls, value: object) -> object:
        cleaned, _report = sanitize_api_secret(value)
        return cleaned

    @field_validator("suno_api_base_url", mode="before")
    @classmethod
    def _normalize_suno_base_url(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip().strip("'\"")
            if not stripped:
                return None
            return stripped.rstrip("/")
        return value

    @field_validator(
        "openai_model",
        "openai_beat_model",
        "openai_fallback_model",
        "gemini_model",
        "lyria_model",
        "lyria_clip_model",
        "elevenlabs_music_model",
        "suno_model",
        mode="before",
    )
    @classmethod
    def _strip_model_id(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().strip("'\"")
            if stripped:
                return stripped
        return value

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned == "disabled":
                return "mock"
            return cleaned or "auto"
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def api_docs_enabled(self) -> bool:
        if self.enable_api_docs is not None:
            return self.enable_api_docs
        return not self.is_production

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

    @property
    def admin_user_id_set(self) -> set[str]:
        return {u.strip().lower() for u in self.admin_user_ids.split(",") if u.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def sqlalchemy_database_url(self) -> str:
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is not configured.")
        url = self.database_url
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def is_sqlite(self) -> bool:
        url = (self.database_url or "").strip().lower()
        return url.startswith("sqlite:")

    @property
    def resolved_jwks_url(self) -> str | None:
        if self.supabase_jwks_url:
            return self.supabase_jwks_url
        if self.supabase_url:
            return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
        return None


def default_sqlite_url(path: str | None = None) -> str:
    raw = (path or "data/musicly.sqlite").strip() or "data/musicly.sqlite"
    if raw.startswith("sqlite:"):
        return raw
    resolved = Path(raw).expanduser()
    if not resolved.is_absolute():
        resolved = Path.cwd() / resolved
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return "sqlite:///" + str(resolved)


def apply_runtime_defaults(settings: Settings) -> Settings:
    """Fill publish/local defaults without changing explicit test Settings objects."""
    import os
    import secrets

    updates: dict[str, object] = {}
    database_url = (settings.database_url or "").strip() or None
    if not database_url:
        for key in ("DATABASE_URL", "DATABASE_URL_UNPOOLED", "POSTGRES_URL"):
            candidate = (os.environ.get(key) or "").strip()
            if candidate:
                database_url = candidate
                break
    if not database_url:
        updates["database_url"] = default_sqlite_url(settings.sqlite_path)
        updates["db_rls_role"] = None
        updates["audit_db_enabled"] = False
        updates["sqlite_fallback"] = True
    elif database_url != settings.database_url:
        updates["database_url"] = database_url

    cursor_app_id = (
        settings.cursor_app_id or (os.environ.get("CURSOR_APP_ID") or "").strip() or None
    )
    if not settings.guest_jwt_secret and not cursor_app_id:
        updates["guest_jwt_secret"] = secrets.token_urlsafe(32)
    cursor_issuer = (
        settings.cursor_app_identity_issuer
        or (os.environ.get("CURSOR_APP_IDENTITY_ISSUER") or "").strip()
        or None
    )
    if cursor_app_id:
        updates["cursor_app_id"] = cursor_app_id
    if cursor_issuer:
        updates["cursor_app_identity_issuer"] = cursor_issuer

    if not settings.frontend_dist_dir:
        repo_root = Path(__file__).resolve().parents[2]
        dist = repo_root / "web" / "dist"
        if dist.is_dir():
            updates["frontend_dist_dir"] = str(dist)

    if updates:
        return settings.model_copy(update=updates)
    return settings


@lru_cache
def get_settings() -> Settings:
    return apply_runtime_defaults(Settings())
