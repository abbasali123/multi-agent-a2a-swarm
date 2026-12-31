from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM. Without a key every agent and both supervisors use deterministic offline models.
    openai_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    demo_mode: bool = False

    # Where the supervisor looks for agents (comma separated base URLs). Agent cards are fetched from them.
    agent_urls: str = (
        "http://localhost:9101,http://localhost:9102,http://localhost:9103,http://localhost:9104"
    )
    peer_timeout_s: float = 20.0
    peer_retries: int = 1
    breaker_threshold: int = 3  # consecutive failures before a peer is skipped
    breaker_cooldown_s: float = 30.0
    max_agents_per_run: int = 4

    # Agent service identity (used by `swarm agent <name>`).
    public_url: str = (
        ""  # the URL other services use to reach this agent; defaults to localhost:<port>
    )

    db_path: str = "data/swarm.db"
    api_key: SecretStr | None = None
    cors_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

    @field_validator("openai_api_key", "api_key", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if v in ("", None) else v

    @property
    def use_real_llm(self) -> bool:
        return self.openai_api_key is not None and not self.demo_mode

    @property
    def urls(self) -> list[str]:
        return [u.strip().rstrip("/") for u in self.agent_urls.split(",") if u.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
