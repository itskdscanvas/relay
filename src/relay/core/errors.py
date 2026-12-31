"""Errors that services raise. Nothing here knows about HTTP frameworks."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    message: str


class AppError(Exception):
    """An expected failure that is safe to describe to the caller."""

    status = 500
    code = "internal-error"

    def __init__(self, detail: str, *, errors: Sequence[FieldError] = ()) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = tuple(errors)

    @property
    def headers(self) -> Mapping[str, str]:
        return {}


class ValidationFailed(AppError):
    status = 422
    code = "validation-failed"

    def __init__(self, *errors: FieldError) -> None:
        super().__init__("Some fields need your attention.", errors=errors)


class Unauthenticated(AppError):
    status = 401
    code = "unauthenticated"

    @property
    def headers(self) -> Mapping[str, str]:
        return {"WWW-Authenticate": "Bearer"}


class Forbidden(AppError):
    status = 403
    code = "forbidden"


class NotFound(AppError):
    status = 404
    code = "not-found"


class Conflict(AppError):
    status = 409
    code = "conflict"


class PayloadTooLarge(AppError):
    status = 413
    code = "payload-too-large"


class RateLimited(AppError):
    status = 429
    code = "rate-limited"

    def __init__(self, retry_after: int) -> None:
        minutes = -(-retry_after // 60)
        wait = f"{minutes} minutes" if minutes > 1 else "a minute"
        super().__init__(f"Too many attempts. Try again in {wait}.")
        self.retry_after = retry_after

    @property
    def headers(self) -> Mapping[str, str]:
        return {"Retry-After": str(self.retry_after)}
