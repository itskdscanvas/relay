import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import text

from relay.core.config import Environment, Settings
from relay.core.db import Database
from relay.core.security import PasswordHasher
from tests.integration.conftest import PASSWORD, Member

AUTH = "/api/v1/auth"


async def register(client: AsyncClient, **overrides: str) -> Response:
    body = {"email": "ada@example.com", "password": PASSWORD, "password_confirmation": PASSWORD}
    return await client.post(f"{AUTH}/register", json=body | overrides)


async def login(
    client: AsyncClient, email: str = "ada@example.com", password: str = PASSWORD, **headers: str
) -> Response:
    return await client.post(
        f"{AUTH}/login", json={"email": email, "password": password}, headers=headers
    )


def field_errors(response: Response) -> list[str]:
    return [error["field"] for error in response.json()["errors"]]


async def query(app: FastAPI, sql: str, **values: object) -> list[tuple[object, ...]]:
    database: Database = app.state.database
    async with database.session() as session:
        result = await session.execute(text(sql), values)
        rows = [tuple(row) for row in result] if result.returns_rows else []  # type: ignore[attr-defined]
        await session.commit()
        return rows


class TestRegister:
    async def test_signs_the_new_user_in(self, client: AsyncClient) -> None:
        response = await register(client, email="  Ada@Example.COM ")
        assert response.status_code == 201
        assert response.json()["user"]["email"] == "ada@example.com"
        assert (await client.get(f"{AUTH}/me")).json()["user"]["email"] == "ada@example.com"

    async def test_duplicate_email_is_refused_whatever_its_case(self, client: AsyncClient) -> None:
        await register(client)
        response = await register(client, email="ADA@example.com")
        assert response.status_code == 409
        assert response.json()["code"] == "email-taken"
        assert field_errors(response) == ["email"]

    @pytest.mark.parametrize(
        ("overrides", "field"),
        [
            ({"email": "not-an-email"}, "email"),
            ({"email": "ad\x00a@example.com"}, "email"),
            ({"email": "a" * 300 + "@example.com"}, "email"),
            ({"password": "short", "password_confirmation": "short"}, "password"),
            ({"password": "x" * 129, "password_confirmation": "x" * 129}, "password"),
            ({"password_confirmation": "something else"}, "password_confirmation"),
        ],
    )
    async def test_invalid_input(
        self, client: AsyncClient, overrides: dict[str, str], field: str
    ) -> None:
        response = await register(client, **overrides)
        assert response.status_code == 422
        assert field_errors(response) == [field]

    @pytest.mark.parametrize("length", [12, 128])
    async def test_password_length_limits_are_inclusive(
        self, client: AsyncClient, length: int
    ) -> None:
        password = "x" * length
        response = await register(client, password=password, password_confirmation=password)
        assert response.status_code == 201

    async def test_only_hashes_are_stored(self, app: FastAPI, client: AsyncClient) -> None:
        await register(client)
        token = client.cookies["session"]
        rows = await query(
            app, "SELECT password_hash, token_hash FROM identity_users, identity_sessions"
        )
        password_hash, token_hash = rows[0]
        assert str(password_hash).startswith("$argon2id$")
        assert token.encode() not in bytes(token_hash)  # type: ignore[call-overload]
        assert len(bytes(token_hash)) == 32  # type: ignore[call-overload]


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        ("login", {"email": "\ud800", "password": PASSWORD}, "email"),
        ("login", {"email": "ada@example.com", "password": "\ud800"}, "password"),
        (
            "register",
            {
                "email": "ada@example.com",
                "password": PASSWORD + "\ud800",
                "password_confirmation": PASSWORD,
            },
            "password",
        ),
    ],
)
async def test_broken_unicode_is_refused(
    client: AsyncClient, path: str, body: dict[str, str], field: str
) -> None:
    # Sent as raw bytes, because the client's own encoder refuses to produce this.
    response = await client.post(
        f"{AUTH}/{path}", content=json.dumps(body), headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    assert field_errors(response) == [field]


class TestLogin:
    async def test_unknown_email_and_wrong_password_look_the_same(
        self, ada: Member, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checked: list[str] = []
        original = PasswordHasher._verify

        def spy(self: PasswordHasher, password_hash: str, password: str) -> bool:
            checked.append(password_hash)
            return original(self, password_hash, password)

        monkeypatch.setattr(PasswordHasher, "_verify", spy)
        wrong = await login(ada.client, password="not the password")
        unknown = await login(ada.client, email="nobody@example.com")

        assert wrong.status_code == unknown.status_code == 401
        same = {"status", "title", "detail", "code", "errors", "type"}
        assert {k: wrong.json()[k] for k in same} == {k: unknown.json()[k] for k in same}
        # Both paths did one Argon2 verification with identical costs.
        assert len(checked) == 2
        assert checked[0].split("$")[:4] == checked[1].split("$")[:4]

    @pytest.mark.parametrize("email", ["nobody", "a\x00b@example.com", "ü@example.com"])
    async def test_impossible_emails_are_just_wrong(self, client: AsyncClient, email: str) -> None:
        assert (await login(client, email=email)).status_code == 401

    async def test_overlong_password_is_just_wrong(self, ada: Member) -> None:
        assert (await login(ada.client, password=PASSWORD + "x" * 200)).status_code == 401

    async def test_issues_a_new_token_and_revokes_the_old_one(self, ada: Member) -> None:
        old = ada.client.cookies["session"]
        assert (await login(ada.client)).status_code == 200
        assert ada.client.cookies["session"] != old

        ada.client.cookies.clear()
        response = await ada.client.get(f"{AUTH}/me", headers={"cookie": f"session={old}"})
        assert response.status_code == 401

    async def test_other_sites_cannot_sign_a_visitor_in(self, ada: Member) -> None:
        response = await login(ada.client, origin="https://evil.example")
        assert response.status_code == 403


class TestSession:
    async def test_cookie_attributes(self, client: AsyncClient) -> None:
        cookie = (await register(client)).headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Secure" not in cookie

    async def test_missing_and_made_up_tokens_are_refused(self, client: AsyncClient) -> None:
        assert (await client.get(f"{AUTH}/me")).status_code == 401
        response = await client.get(f"{AUTH}/me", headers={"cookie": "session=made-up"})
        assert response.status_code == 401
        assert response.json()["code"] == "unauthenticated"

    async def test_expired_session_is_refused(self, app: FastAPI, ada: Member) -> None:
        await query(
            app,
            "UPDATE identity_sessions SET expires_at = :past",
            past=datetime.now(UTC) - timedelta(seconds=1),
        )
        assert (await ada.client.get(f"{AUTH}/me")).status_code == 401

    async def test_logout_revokes_the_session_on_the_server(self, ada: Member) -> None:
        token = ada.client.cookies["session"]
        response = await ada.client.post(f"{AUTH}/logout", headers=ada.csrf)
        assert response.status_code == 204
        assert "session" not in ada.client.cookies
        replay = await ada.client.get(f"{AUTH}/me", headers={"cookie": f"session={token}"})
        assert replay.status_code == 401


class TestProductionCookies:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"environment": Environment.PRODUCTION})

    async def test_are_secure_and_host_bound(self, client: AsyncClient) -> None:
        client.base_url = "https://relay.example"
        created = await register(client)
        cookie = created.headers["set-cookie"]
        assert cookie.startswith("__Host-session=")
        assert {"HttpOnly", "Secure", "Path=/", "SameSite=lax"} <= set(cookie.split("; "))
        assert "Domain" not in cookie
        assert (await client.get(f"{AUTH}/me")).status_code == 200

        csrf = {"X-CSRF-Token": created.json()["csrf_token"]}
        assert (await client.post(f"{AUTH}/logout", headers=csrf)).status_code == 204
        assert not client.cookies


class TestCsrf:
    @pytest.mark.parametrize("headers", [{}, {"X-CSRF-Token": "wrong"}])
    async def test_state_changes_need_the_token(self, ada: Member, headers: dict[str, str]) -> None:
        response = await ada.client.post(f"{AUTH}/logout", headers=headers)
        assert response.status_code == 403
        assert (await ada.client.get(f"{AUTH}/me")).status_code == 200

    async def test_another_users_token_does_not_work(self, ada: Member, grace: Member) -> None:
        response = await ada.client.post(f"{AUTH}/logout", headers=grace.csrf)
        assert response.status_code == 403


class TestRateLimits:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(
            update={
                "login_attempts_per_ip_per_minute": 4,
                "login_attempts_per_account_per_quarter_hour": 2,
                "registrations_per_ip_per_hour": 2,
            }
        )

    async def test_login_is_limited_per_account(self, client: AsyncClient) -> None:
        for _ in range(2):
            assert (await login(client, email="ada@example.com")).status_code == 401
        blocked = await login(client, email="ADA@example.com")
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0
        assert (await login(client, email="other@example.com")).status_code == 401

    async def test_login_is_limited_per_address(self, client: AsyncClient) -> None:
        for number in range(4):
            assert (await login(client, email=f"user{number}@example.com")).status_code == 401
        assert (await login(client, email="user9@example.com")).status_code == 429

    async def test_registration_is_limited_per_address(self, client: AsyncClient) -> None:
        for number in range(2):
            assert (await register(client, email=f"u{number}@example.com")).status_code == 201
        assert (await register(client, email="u9@example.com")).status_code == 429


class TestLogs:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"log_level": "DEBUG"})

    async def test_secrets_never_reach_the_logs(
        self, client: AsyncClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        created = await register(client)
        await register(client)
        await login(client, password="a wrong password")

        logs = json.dumps([record.getMessage() for record in caplog.records])
        secrets = [
            PASSWORD,
            "a wrong password",
            "$argon2id$",
            client.cookies["session"],
            created.json()["csrf_token"],
        ]
        assert "/api/v1/auth/login" in logs
        assert not [secret for secret in secrets if secret in logs]
