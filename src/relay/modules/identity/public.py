"""Everything other modules and the web layer may use from identity."""

from typing import Annotated

from fastapi import Depends, Request, Response

from relay.core.config import Settings
from relay.core.db import DbSession
from relay.core.errors import Forbidden, Unauthenticated
from relay.core.http import client_address
from relay.core.security import matches
from relay.modules.identity.repository import IdentityRepository
from relay.modules.identity.service import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    IdentityService,
    IssuedSession,
    Session,
    User,
)

__all__ = [
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "ClientAddress",
    "CurrentSession",
    "Identity",
    "IdentityService",
    "IssuedSession",
    "OptionalSession",
    "Session",
    "User",
    "check_csrf",
    "clear_session_cookie",
    "current_session",
    "session_token",
    "set_session_cookie",
]

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _identity(request: Request, db: DbSession) -> IdentityService:
    state = request.app.state
    return IdentityService(IdentityRepository(db), state.limiter, state.passwords, state.settings)


Identity = Annotated[IdentityService, Depends(_identity)]


def _client_address(request: Request) -> str:
    return client_address(request, request.app.state.settings.trusted_proxies)


ClientAddress = Annotated[str, Depends(_client_address)]


def _cookie_name(settings: Settings) -> str:
    # The __Host- prefix makes browsers insist on Secure and stops subdomains from setting it.
    return "__Host-session" if settings.is_production else "session"


def session_token(request: Request) -> str | None:
    return request.cookies.get(_cookie_name(request.app.state.settings))


def set_session_cookie(request: Request, response: Response, issued: IssuedSession) -> None:
    settings: Settings = request.app.state.settings
    response.set_cookie(
        _cookie_name(settings),
        issued.token,
        max_age=int(settings.session_lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


def clear_session_cookie(request: Request, response: Response) -> None:
    settings: Settings = request.app.state.settings
    response.delete_cookie(
        _cookie_name(settings),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


def check_csrf(session: Session, given: str | None) -> None:
    if not given or not matches(session.csrf_token, given):
        raise Forbidden("The CSRF token is missing or wrong.")


async def optional_session(request: Request, identity: Identity) -> Session | None:
    """The visitor's session, if any. Does not check CSRF, so only use it to read."""
    return await identity.authenticate(session_token(request))


async def current_session(request: Request, identity: Identity) -> Session:
    """Require a session, and a matching CSRF header on anything that may change state."""
    session = await identity.authenticate(session_token(request))
    if session is None:
        raise Unauthenticated("Sign in to continue.")
    if request.method not in SAFE_METHODS:
        check_csrf(session, request.headers.get(CSRF_HEADER))
    return session


OptionalSession = Annotated[Session | None, Depends(optional_session)]
CurrentSession = Annotated[Session, Depends(current_session)]
