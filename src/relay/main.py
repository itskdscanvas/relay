"""App factory and wiring. Business rules live in the modules."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from relay.core import health, metrics
from relay.core.config import Settings, get_settings
from relay.core.db import Database
from relay.core.logging import configure_logging
from relay.core.middleware import (
    BodyLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from relay.core.problems import install_error_handlers
from relay.core.ratelimit import RateLimiter
from relay.core.redis import create_redis
from relay.core.security import PasswordHasher
from relay.modules.identity.api import router as identity_router
from relay.modules.telemetry.api import router as telemetry_router
from relay.web.routes import render_error, static_files
from relay.web.routes import router as web_router

DOCS_PATH = "/api/docs"


def create_app(
    settings: Settings | None = None, *, passwords: PasswordHasher | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, include_exception_messages=not settings.is_production)

    database = Database(
        settings.database_url.get_secret_value(), pool_size=settings.database_pool_size
    )
    redis = create_redis(settings.redis_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await redis.aclose()
        await database.close()

    docs_path = None if settings.is_production else DOCS_PATH
    app = FastAPI(
        title=settings.app_name,
        docs_url=docs_path,
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.redis = redis
    app.state.metrics = metrics.Metrics()
    app.state.limiter = RateLimiter(redis)
    app.state.passwords = passwords or PasswordHasher()

    install_error_handlers(app, render_error)
    app.include_router(health.router)
    app.include_router(metrics.router)
    app.include_router(identity_router)
    app.include_router(telemetry_router)
    app.include_router(web_router)
    app.mount("/static", static_files, name="static")

    # The last one added runs first, so even an unexpected error gets the security headers.
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(
        RequestContextMiddleware,
        on_unexpected_error=app.state.on_unexpected_error,
        metrics=app.state.metrics,
    )
    app.add_middleware(
        SecurityHeadersMiddleware, https_only=settings.is_production, docs_path=docs_path
    )
    return app
