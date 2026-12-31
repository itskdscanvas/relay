"""Reading browser forms, and CSRF protection for visitors who have no session yet."""

from fastapi import Request, Response

from relay.core.config import Settings
from relay.core.security import matches, new_token, sign

FORM_COOKIE_MAX_AGE = 24 * 3600


def _cookie_name(settings: Settings) -> str:
    return "__Host-form" if settings.is_production else "form"


class FormGuard:
    """Ties the login and registration forms to the browser that loaded them.

    The browser holds a random value in a cookie and the form holds its signature. Another site
    can neither read the cookie nor produce the signature.
    """

    def __init__(self, request: Request) -> None:
        self._settings: Settings = request.app.state.settings
        self._existing = request.cookies.get(_cookie_name(self._settings))
        self._nonce = self._existing or new_token()

    @property
    def token(self) -> str:
        return sign(self._settings.secret_key.get_secret_value(), "form-csrf", self._nonce)

    def accepts(self, given: str) -> bool:
        return self._existing is not None and matches(self.token, given)

    def remember(self, response: Response) -> None:
        response.set_cookie(
            _cookie_name(self._settings),
            self._nonce,
            max_age=FORM_COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=self._settings.is_production,
            path="/",
        )


async def read_form(request: Request) -> dict[str, str]:
    """The text fields of a form. Uploads and repeated fields are ignored."""
    form = await request.form()
    return {name: value for name, value in form.items() if isinstance(value, str)}
