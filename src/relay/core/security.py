import asyncio
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher as Argon2
from argon2.exceptions import InvalidHashError, VerificationError

# Each hash uses 64 MiB, so an unbounded burst of logins could exhaust memory.
MAX_CONCURRENT_HASHES = 4


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> bytes:
    """Fast hashing is enough here: tokens are 256 random bits, unlike passwords."""
    return hashlib.sha256(token.encode()).digest()


def sign(secret: str, purpose: str, value: str) -> str:
    return hmac.new(secret.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def matches(expected: str, given: str) -> bool:
    return hmac.compare_digest(expected.encode(), given.encode(errors="replace"))


class PasswordHasher:
    """Argon2id, kept off the event loop. Costs default to the library's recommendation."""

    def __init__(self, argon2: Argon2 | None = None) -> None:
        self._argon2 = argon2 or Argon2()
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_HASHES)
        self._dummy_hash = self._argon2.hash(new_token())

    async def hash(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self._argon2.hash, password)

    async def verify(self, password_hash: str | None, password: str) -> bool:
        """Check a password. Without a hash, do the same work anyway and fail."""
        async with self._slots:
            matched = await asyncio.to_thread(
                self._verify, password_hash or self._dummy_hash, password
            )
        return matched and password_hash is not None

    def needs_rehash(self, password_hash: str) -> bool:
        return self._argon2.check_needs_rehash(password_hash)

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon2.verify(password_hash, password)
        except VerificationError, InvalidHashError:
            return False
