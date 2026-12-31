"""The pages, used the way a browser without JavaScript would."""

import re

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from relay.core.config import Settings
from tests.conftest import BASE_URL
from tests.integration.conftest import PASSWORD, Member

EMAIL = "ada@example.com"
VALID = {"email": EMAIL, "password": PASSWORD, "password_confirmation": PASSWORD}


def hidden(page: str, name: str) -> str:
    found = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert found, f"no {name} field"
    return found[1]


async def submit(client: AsyncClient, path: str, fields: dict[str, str]) -> Response:
    page = await client.get(path)
    data = {"csrf_token": hidden(page.text, "csrf_token")} | fields
    return await client.post(path.partition("?")[0], data=data)


async def test_register_sign_out_and_sign_in_again(client: AsyncClient) -> None:
    assert (await client.get("/")).headers["location"] == "/login"
    assert (await client.get("/app")).headers["location"] == "/login"

    registered = await submit(client, "/register", VALID)
    assert (registered.status_code, registered.headers["location"]) == (303, "/app")
    home = await client.get("/app")
    assert EMAIL in home.text
    assert (await client.get("/login")).headers["location"] == "/app"

    signed_out = await client.post("/logout", data={"csrf_token": hidden(home.text, "csrf_token")})
    assert signed_out.headers["location"] == "/login"
    assert (await client.get("/app")).status_code == 303

    signed_in = await submit(client, "/login", {"email": EMAIL, "password": PASSWORD})
    assert signed_in.headers["location"] == "/app"
    assert (await client.get("/app")).status_code == 200


async def test_field_errors_are_tied_to_their_field(client: AsyncClient) -> None:
    response = await submit(client, "/register", VALID | {"password": "short"})
    assert response.status_code == 422
    tag = re.search(r'<input id="password"[^>]*>', response.text)
    assert tag
    assert 'aria-invalid="true"' in tag[0]
    assert 'aria-describedby="password-error"' in tag[0]
    assert 'id="password-error"' in response.text


async def test_errors_keep_the_email_but_never_the_password(client: AsyncClient) -> None:
    response = await submit(client, "/login", {"email": EMAIL, "password": "wrong password!"})
    assert response.status_code == 401
    assert 'role="alert"' in response.text
    assert f'value="{EMAIL}"' in response.text
    assert "wrong password!" not in response.text


async def test_submitted_email_is_escaped(client: AsyncClient) -> None:
    response = await submit(client, "/login", {"email": '"><script>x</script>', "password": "p"})
    assert "<script>x" not in response.text


async def test_taken_email_is_shown_on_the_email_field(ada: Member, app: FastAPI) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as visitor:
        response = await submit(visitor, "/register", VALID)
    assert response.status_code == 409
    assert 'id="email-error"' in response.text


@pytest.mark.parametrize("path", ["/login", "/register"])
async def test_forms_reject_a_missing_or_foreign_token(client: AsyncClient, path: str) -> None:
    without_cookie = await client.post(path, data=VALID | {"csrf_token": "x"})
    assert without_cookie.status_code == 403
    await client.get(path)
    wrong_token = await client.post(path, data=VALID | {"csrf_token": "x"})
    assert wrong_token.status_code == 403
    assert "session" not in client.cookies


async def test_sign_out_needs_the_token(ada: Member) -> None:
    response = await ada.client.post("/logout", data={}, headers={"accept": "text/html"})
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert (await ada.client.get("/app")).status_code == 200


@pytest.mark.parametrize(
    ("target", "expected"),
    [("/app?tab=1", "/app?tab=1"), ("//evil.example", "/app"), ("https://evil.example", "/app")],
)
async def test_redirect_after_sign_in_stays_local(
    ada: Member, client: AsyncClient, target: str, expected: str
) -> None:
    client.cookies.clear()
    page = await client.get("/login", params={"next": target})
    # Send the raw target, as an attacker who edits the form would.
    response = await client.post(
        "/login",
        data={
            "csrf_token": hidden(page.text, "csrf_token"),
            "next": target,
            "email": EMAIL,
            "password": PASSWORD,
        },
    )
    assert (response.status_code, response.headers["location"]) == (303, expected)


async def test_unknown_pages_are_html_for_browsers(client: AsyncClient) -> None:
    response = await client.get("/nope", headers={"accept": "text/html"})
    assert response.status_code == 404
    assert "Page not found" in response.text
    assert response.headers["x-request-id"] in response.text


async def test_static_files_are_served(client: AsyncClient) -> None:
    for path in ("css/app.css", "js/forms.js", "fonts/geist.woff2", "fonts/OFL.txt"):
        assert (await client.get(f"/static/{path}")).status_code == 200


class TestRateLimit:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"login_attempts_per_ip_per_minute": 1})

    async def test_shows_when_to_try_again(self, client: AsyncClient) -> None:
        fields = {"email": EMAIL, "password": "wrong password!"}
        await submit(client, "/login", fields)
        response = await submit(client, "/login", fields)
        assert response.status_code == 429
        assert "Try again in a minute" in response.text


class TestRenaming:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"app_name": "Baton"})

    async def test_one_setting_renames_the_product(self, client: AsyncClient) -> None:
        page = (await client.get("/login")).text
        assert "Baton" in page
        assert "Relay" not in page
