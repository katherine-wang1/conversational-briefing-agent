"""Process settings from the environment (names match .env.example). Never logged."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    app_mode: Literal["live", "replay"] = "live"
    public_base_url: str = ""  # e.g. https://briefing.up.railway.app (for ws_url); derived if empty
    # Demo day (app/common/clock.py, scripts/demo_day.py): the app lives on this shipped day. Set by
    # `./scripts/dev.sh --demo`; empty = the real date. No newsroom runs are scheduled while it is set.
    demo_at: str = ""

    # database
    database_url: str = "postgresql://app_rw:app_rw@localhost:5432/briefing"
    database_admin_url: str = ""  # app_admin; admin routes are disabled if empty
    db_pool_min: int = 1
    db_pool_max: int = 10

    # auth
    supabase_url: str = ""
    supabase_jwks_url: str = ""
    supabase_jwt_audience: str = "authenticated"
    supabase_jwt_secret: str = ""  # legacy HS256 projects only
    supabase_service_role_key: str = ""  # storage + auth-user deletion (server only)
    dev_auth_bypass: bool = False  # accepts "Bearer dev:<uuid>[:<email>]"; refused when app_env=prod

    # tools
    search_provider: Literal["tavily", "exa", "brave", "anthropic", ""] = ""
    search_api_key: str = ""  # tavily | exa | brave; SEARCH_PROVIDER=anthropic uses ANTHROPIC_API_KEY
    archive_path: str = "eval/data/archive.sqlite"
    # Google News link -> publisher URL resolutions (app/sources/google_news.py); "" = in memory only
    google_news_cache_path: str = "var/cache/google_news_urls.json"

    # Anthropic (direct SDK, server tools): `anthropic` search provider + Claude news-agent reference arm
    # ANTHROPIC_API_KEY, else CLAUDE_API_KEY (Claude Code cloud sessions don't pass ANTHROPIC_API_KEY through)
    anthropic_api_key: str = Field(
        default="", validation_alias=AliasChoices("anthropic_api_key", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY")
    )
    anthropic_search_model: str = "claude-sonnet-5-5"  # exact model id, no date suffix
    anthropic_search_max_uses: int = 3  # web searches per `search` call
    anthropic_search_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"

    # Event Registry / newsapi.ai (headline source type `eventregistry`; docs/sources/eventregistry.md)
    event_registry_api_key: str = ""

    # speech
    tts_provider: Literal["openai", "openrouter_audio", "fake", ""] = ""
    tts_api_key: str = ""
    tts_base_url: str = "https://api.openai.com/v1"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "alloy"
    # openrouter_audio: OpenRouter chat model with audio output; uses OPENROUTER_API_KEY
    tts_openrouter_model: str = "openai/gpt-audio-mini"
    openrouter_api_key: str = ""
    stt_provider: Literal["groq", "openai", "fake", ""] = ""
    stt_api_key: str = ""
    stt_base_url: str = "https://api.groq.com/openai/v1"
    stt_model: str = "whisper-large-v3-turbo"

    # audio storage: "local" (dev; served under /media) or "supabase" (bucket brief-audio)
    audio_storage: Literal["local", "supabase"] = "local"
    audio_local_dir: str = "var/audio"
    audio_bucket: str = "brief-audio"

    # jobs
    worker_concurrency: int = 4
    worker_poll_s: float = 1.0
    agent_ports: Literal["auto", "real", "stub"] = "auto"
    voice_model: Literal["auto", "fake"] = "auto"  # fake = rule-based CorpusEchoModel (dev only)
    trace_dir: str = ""  # if set, agent run traces are written here as JSON (trace_uri on the row)
    credit_openrouter_usd: float = 200.0
    credit_tinker_usd: float = 100.0

    # api
    rate_limit_per_min: int = 60
    cors_origins: list[str] = Field(default_factory=list)

    @property
    def jwks_url(self) -> str:
        if self.supabase_jwks_url:
            return self.supabase_jwks_url
        if self.supabase_url:
            return self.supabase_url.rstrip("/") + "/auth/v1/.well-known/jwks.json"
        return ""

    @property
    def dev_bypass_enabled(self) -> bool:
        return self.dev_auth_bypass and self.app_env != "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()
