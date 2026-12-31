from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from relay.core.errors import AppError
from relay.core.http import local_path
from relay.core.problems import request_id
from relay.modules.identity import public as identity
from relay.modules.telemetry import public as telemetry
from relay.web.forms import FormGuard, read_form

HERE = Path(__file__).parent
HOME = "/app"

ERROR_PAGES = {
    403: ("That didn't go through", "The page may have expired. Go back, reload it and try again."),
    404: ("Page not found", "There is nothing at this address."),
    500: ("Something went wrong", "The problem is on our side. Please try again in a moment."),
}

router = APIRouter(include_in_schema=False)
static_files = StaticFiles(directory=HERE / "static")
templates = Jinja2Templates(
    directory=HERE / "templates",
    context_processors=[lambda request: {"app_name": request.app.state.settings.app_name}],
)


async def render_error(request: Request, status: int) -> Response:
    fallback = ERROR_PAGES[500] if status >= 500 else ("That didn't work", "Please try again.")
    heading, message = ERROR_PAGES.get(status, fallback)
    context = {"heading": heading, "message": message, "request_id": request_id(request)}
    return templates.TemplateResponse(request, "error.html", context, status_code=status)


def _see_other(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def _auth_page(
    request: Request,
    template: str,
    guard: FormGuard,
    *,
    target: str,
    email: str = "",
    error: AppError | None = None,
) -> Response:
    """Render a form. On errors the email is kept and the passwords are not."""
    field_errors = {e.field: e.message for e in error.errors} if error else {}
    context = {
        "csrf_token": guard.token,
        "email": email,
        "errors": field_errors,
        "form_error": error.detail if error and not field_errors else None,
        "min_password_length": identity.MIN_PASSWORD_LENGTH,
        "next": target if target != HOME else "",
        "next_query": f"?{urlencode({'next': target})}" if target != HOME else "",
    }
    response = templates.TemplateResponse(
        request,
        template,
        context,
        status_code=error.status if error else 200,
        headers={k: v for k, v in error.headers.items() if k == "Retry-After"} if error else None,
    )
    guard.remember(response)
    return response


class ExpiredForm(AppError):
    status = 403
    code = "expired-form"

    def __init__(self) -> None:
        super().__init__("This page expired before you sent it. Please try again.")


@router.get("/")
async def index(session: identity.OptionalSession) -> Response:
    return _see_other(HOME if session else "/login")


@router.get("/register")
async def register_page(
    request: Request, session: identity.OptionalSession, next: str = ""
) -> Response:
    target = local_path(next, HOME)
    if session:
        return _see_other(target)
    return _auth_page(request, "register.html", FormGuard(request), target=target)


@router.post("/register")
async def register(
    request: Request, service: identity.Identity, address: identity.ClientAddress
) -> Response:
    form = await read_form(request)
    guard = FormGuard(request)
    email = form.get("email", "")
    target = local_path(form.get("next"), HOME)
    try:
        if not guard.accepts(form.get("csrf_token", "")):
            raise ExpiredForm
        issued = await service.register(
            email=email,
            password=form.get("password", ""),
            confirmation=form.get("password_confirmation", ""),
            address=address,
        )
    except AppError as error:
        return _auth_page(request, "register.html", guard, target=target, email=email, error=error)
    response = _see_other(target)
    identity.set_session_cookie(request, response, issued)
    return response


@router.get("/login")
async def login_page(
    request: Request, session: identity.OptionalSession, next: str = ""
) -> Response:
    target = local_path(next, HOME)
    if session:
        return _see_other(target)
    return _auth_page(request, "login.html", FormGuard(request), target=target)


@router.post("/login")
async def login(
    request: Request, service: identity.Identity, address: identity.ClientAddress
) -> Response:
    form = await read_form(request)
    guard = FormGuard(request)
    email = form.get("email", "")
    target = local_path(form.get("next"), HOME)
    try:
        if not guard.accepts(form.get("csrf_token", "")):
            raise ExpiredForm
        issued = await service.login(
            email=email,
            password=form.get("password", ""),
            address=address,
            previous_token=identity.session_token(request),
        )
    except AppError as error:
        return _auth_page(request, "login.html", guard, target=target, email=email, error=error)
    response = _see_other(target)
    identity.set_session_cookie(request, response, issued)
    return response


@router.post("/logout")
async def logout(
    request: Request, service: identity.Identity, session: identity.OptionalSession
) -> Response:
    if session:
        form = await read_form(request)
        identity.check_csrf(session, form.get("csrf_token"))
        await service.logout(identity.session_token(request) or "")
    response = _see_other("/login")
    identity.clear_session_cookie(request, response)
    return response


@router.get(HOME)
async def home(
    request: Request, session: identity.OptionalSession, events: telemetry.Telemetry
) -> Response:
    if session is None:
        return _see_other("/login")
    context = {
        "email": session.user.email,
        "csrf_token": session.csrf_token,
        "event_count": await events.count_last_day(session.user.id),
    }
    return templates.TemplateResponse(request, "app.html", context)
