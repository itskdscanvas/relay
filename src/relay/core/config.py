from datetime import timedelta
from enum import StrEnum
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_SECRET_KEY = "dev-only-secret-key-change-me"  # noqa: S105
DEFAULT_DATABASE_PASSWORD = "relay"  # noqa: S105
MIN_SECRET_LENGTH = 32

IPNetwork = IPv4Network | IPv6Network


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Every setting the app reads. Values come from environment variables only."""

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    app_name: str = Field(default="Relay", min_length=1, max_length=40)
    environment: Environment = Environment.DEVELOPMENT
    log_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")
    host: str = "127.0.0.1"
    port: int = 8000

    secret_key: SecretStr = SecretStr(DEFAULT_SECRET_KEY)
    database_url: SecretStr = SecretStr(
        f"postgresql+asyncpg://relay:{DEFAULT_DATABASE_PASSWORD}@localhost:5432/relay"
    )
    database_pool_size: int = Field(default=10, ge=1)
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    metrics_token: SecretStr | None = None

    # Forwarded client addresses are only believed when the request comes from one of these.
    trusted_proxies: Annotated[tuple[IPNetwork, ...], NoDecode] = ()

    session_lifetime_days: int = Field(default=14, ge=1, le=365)

    max_body_bytes: int = Field(default=1_048_576, ge=1024)
    max_event_properties_bytes: int = Field(default=8192, ge=2)

    login_attempts_per_ip_per_minute: int = Field(default=20, ge=1)
    login_attempts_per_account_per_quarter_hour: int = Field(default=10, ge=1)
    registrations_per_ip_per_hour: int = Field(default=20, ge=1)
    ingest_requests_per_owner_per_minute: int = Field(default=600, ge=1)

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def session_lifetime(self) -> timedelta:
        return timedelta(days=self.session_lifetime_days)

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _split_networks(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(ip_network(part.strip()) for part in value.split(",") if part.strip())
        return value

    @field_validator("metrics_token", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def _refuse_weak_production_secrets(self) -> Self:
        if not self.is_production:
            return self

        problems = []
        secret_key = self.secret_key.get_secret_value()
        if secret_key == DEFAULT_SECRET_KEY or len(secret_key) < MIN_SECRET_LENGTH:
            problems.append(f"SECRET_KEY must be set to at least {MIN_SECRET_LENGTH} characters")
        password = urlsplit(self.database_url.get_secret_value()).password
        if not password or password == DEFAULT_DATABASE_PASSWORD:
            problems.append("DATABASE_URL must contain a password that is not the default")
        token = self.metrics_token.get_secret_value() if self.metrics_token else ""
        if len(token) < MIN_SECRET_LENGTH:
            problems.append(f"METRICS_TOKEN must be set to at least {MIN_SECRET_LENGTH} characters")
        if problems:
            raise ValueError("; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
