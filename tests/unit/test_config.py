from ipaddress import ip_network

import pytest
from pydantic import ValidationError

from relay.core.config import Environment, Settings

STRONG = "x" * 32
STRONG_DATABASE_URL = "postgresql+asyncpg://relay:a-real-password@db:5432/relay"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def set_production(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> None:
    values = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": STRONG,
        "DATABASE_URL": STRONG_DATABASE_URL,
        "METRICS_TOKEN": STRONG,
    } | overrides
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_development_starts_with_defaults() -> None:
    assert Settings().environment is Environment.DEVELOPMENT


def test_production_starts_with_real_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    set_production(monkeypatch)
    assert Settings().is_production


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SECRET_KEY", "dev-only-secret-key-change-me"),
        ("SECRET_KEY", "short"),
        ("DATABASE_URL", "postgresql+asyncpg://relay:relay@db:5432/relay"),
        ("DATABASE_URL", "postgresql+asyncpg://relay@db:5432/relay"),
        ("METRICS_TOKEN", ""),
    ],
)
def test_production_refuses_weak_secrets(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    set_production(monkeypatch, **{name: value})
    with pytest.raises(ValidationError, match=name):
        Settings()


def test_settings_errors_do_not_print_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    set_production(monkeypatch, METRICS_TOKEN="hunter2")
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "hunter2" not in str(error.value)
    assert "a-real-password" not in str(error.value)


def test_trusted_proxies_are_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.0/8, 192.168.1.1")
    assert Settings().trusted_proxies == (ip_network("10.0.0.0/8"), ip_network("192.168.1.1/32"))
