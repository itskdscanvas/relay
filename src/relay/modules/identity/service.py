from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from email_validator import EmailNotValidError, validate_email

from relay.core.config import Settings
from relay.core.errors import Conflict, FieldError, Unauthenticated, ValidationFailed
from relay.core.ratelimit import RateLimit, RateLimiter
from relay.core.security import PasswordHasher, hash_token, new_token, sign
from relay.modules.identity.repository import IdentityRepository

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
MAX_EMAIL_LENGTH = 254


@dataclass(frozen=True, slots=True)
class User:
    id: UUID
    email: str


@dataclass(frozen=True, slots=True)
class Session:
    user: User
    expires_at: datetime
    csrf_token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new session. This is the only time the raw token exists on the server."""

    session: Session
    token: str = field(repr=False)


class EmailTaken(Conflict):
    code = "email-taken"

    def __init__(self) -> None:
        message = "An account with this email already exists."
        super().__init__(message, errors=[FieldError("email", message)])


class InvalidCredentials(Unauthenticated):
    code = "invalid-credentials"

    def __init__(self) -> None:
        super().__init__("Email or password is incorrect.")


class IdentityService:
    def __init__(
        self,
        repository: IdentityRepository,
        limiter: RateLimiter,
        passwords: PasswordHasher,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._limiter = limiter
        self._passwords = passwords
        self._secret = settings.secret_key.get_secret_value()
        self._lifetime = settings.session_lifetime
        self._register_per_ip = RateLimit(
            "register-ip", settings.registrations_per_ip_per_hour, 3600
        )
        self._login_per_ip = RateLimit("login-ip", settings.login_attempts_per_ip_per_minute, 60)
        self._login_per_account = RateLimit(
            "login-account", settings.login_attempts_per_account_per_quarter_hour, 900
        )

    async def register(
        self, *, email: str, password: str, confirmation: str, address: str
    ) -> IssuedSession:
        """Create an account and sign it in."""
        normalised = _normalise_email(email)
        errors = []
        if normalised is None:
            errors.append(FieldError("email", "Enter a valid email address."))
        if len(password) < MIN_PASSWORD_LENGTH:
            errors.append(FieldError("password", f"Use at least {MIN_PASSWORD_LENGTH} characters."))
        elif len(password) > MAX_PASSWORD_LENGTH:
            errors.append(FieldError("password", f"Use at most {MAX_PASSWORD_LENGTH} characters."))
        elif password != confirmation:
            errors.append(FieldError("password_confirmation", "The passwords do not match."))
        if errors or normalised is None:
            raise ValidationFailed(*errors)

        await self._limiter.hit(self._register_per_ip, address)
        password_hash = await self._passwords.hash(password)
        user_id = await self._repository.add_user(normalised, password_hash)
        if user_id is None:
            raise EmailTaken
        issued = await self._issue_session(User(user_id, normalised))
        await self._repository.commit()
        return issued

    async def login(
        self, *, email: str, password: str, address: str, previous_token: str | None = None
    ) -> IssuedSession:
        """Check credentials and start a new session, replacing the browser's previous one."""
        errors = []
        if not email.strip():
            errors.append(FieldError("email", "Enter your email address."))
        if not password:
            errors.append(FieldError("password", "Enter your password."))
        if errors:
            raise ValidationFailed(*errors)

        known_format = _normalise_email(email)
        account = known_format or email.strip().lower()[:MAX_EMAIL_LENGTH]
        await self._limiter.hit(self._login_per_ip, address)
        await self._limiter.hit(self._login_per_account, account)

        user = await self._repository.find_user(known_format) if known_format else None
        # Give the connection back: hashing is slow on purpose and may have to wait its turn.
        await self._repository.commit()

        # Runs for unknown accounts too, so that both failures take the same time.
        password_hash = user.password_hash if user else None
        matched = await self._passwords.verify(password_hash, password[:MAX_PASSWORD_LENGTH])
        if user is None or not matched or len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidCredentials

        if self._passwords.needs_rehash(user.password_hash):
            await self._repository.set_password_hash(user.id, await self._passwords.hash(password))
        now = datetime.now(UTC)
        await self._repository.delete_expired_sessions(user.id, now)
        if previous_token:
            await self._repository.revoke_session(hash_token(previous_token), now)
        issued = await self._issue_session(User(user.id, user.email))
        await self._repository.commit()
        return issued

    async def authenticate(self, token: str | None) -> Session | None:
        """Return the session behind a token, unless it expired or was revoked."""
        if not token:
            return None
        found = await self._repository.find_active_session(hash_token(token), datetime.now(UTC))
        if found is None:
            return None
        row, user = found
        return Session(User(user.id, user.email), row.expires_at, self._csrf_token(token))

    async def logout(self, token: str) -> None:
        await self._repository.revoke_session(hash_token(token), datetime.now(UTC))
        await self._repository.commit()

    async def _issue_session(self, user: User) -> IssuedSession:
        token = new_token()
        expires_at = datetime.now(UTC) + self._lifetime
        await self._repository.add_session(user.id, hash_token(token), expires_at)
        return IssuedSession(Session(user, expires_at, self._csrf_token(token)), token)

    def _csrf_token(self, session_token: str) -> str:
        return sign(self._secret, "session-csrf", session_token)


def _normalise_email(email: str) -> str | None:
    try:
        result = validate_email(email.strip(), allow_smtputf8=False, check_deliverability=False)
    except EmailNotValidError:
        return None
    # International domains are stored in their ASCII form, so one address has one spelling.
    return (result.ascii_email or result.normalized).lower()
