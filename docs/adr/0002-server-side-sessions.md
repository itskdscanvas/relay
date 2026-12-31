# 2. Keep sessions on the server

**Status:** accepted, December 2026

## Context

Browsers need to stay signed in, and signing out has to work immediately.

## Decision

Put a random 256-bit token in an `HttpOnly`, `SameSite=Lax` cookie and store only its SHA-256 hash in Postgres. Don't use JWTs.

## Trade-off

Revoking a session is one update and takes effect on the next request. A leaked database doesn't contain usable tokens. In return, every signed-in request costs one indexed query, and cookies need CSRF protection.

A fast hash is safe here because the token is random. Passwords are not, so they use Argon2id.

## Time to change when

- the session lookup shows up in latency or database load: cache it in Redis for a few seconds, and accept that sign-out takes that long to spread
- other services need to verify users without calling this one: issue them short-lived signed tokens, and keep the browser session as it is
