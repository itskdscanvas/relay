from fastapi import APIRouter, Depends, Request, Response

from relay.core.http import refuse_cross_site
from relay.core.problems import PROBLEM_RESPONSES
from relay.modules.identity.public import (
    ClientAddress,
    CurrentSession,
    Identity,
    clear_session_cookie,
    session_token,
    set_session_cookie,
)
from relay.modules.identity.schemas import LoginRequest, RegisterRequest, SessionOut, UserOut
from relay.modules.identity.service import Session

router = APIRouter(prefix="/api/v1/auth", tags=["auth"], responses=PROBLEM_RESPONSES)


def _describe(session: Session) -> SessionOut:
    return SessionOut(
        user=UserOut(id=session.user.id, email=session.user.email),
        expires_at=session.expires_at,
        csrf_token=session.csrf_token,
    )


@router.post("/register", status_code=201, dependencies=[Depends(refuse_cross_site)])
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    identity: Identity,
    address: ClientAddress,
) -> SessionOut:
    issued = await identity.register(
        email=body.email,
        password=body.password.get_secret_value(),
        confirmation=body.password_confirmation.get_secret_value(),
        address=address,
    )
    set_session_cookie(request, response, issued)
    return _describe(issued.session)


@router.post("/login", dependencies=[Depends(refuse_cross_site)])
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    identity: Identity,
    address: ClientAddress,
) -> SessionOut:
    issued = await identity.login(
        email=body.email,
        password=body.password.get_secret_value(),
        address=address,
        previous_token=session_token(request),
    )
    set_session_cookie(request, response, issued)
    return _describe(issued.session)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, identity: Identity, _session: CurrentSession
) -> None:
    await identity.logout(session_token(request) or "")
    clear_session_cookie(request, response)


@router.get("/me")
async def me(session: CurrentSession) -> SessionOut:
    return _describe(session)
