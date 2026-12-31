import asyncio
from collections.abc import Awaitable
from typing import Literal

import structlog
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

log = structlog.stdlib.get_logger(__name__)
router = APIRouter(tags=["operations"])

CHECK_TIMEOUT_SECONDS = 2


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    postgres: Literal["ok", "unavailable"]
    redis: Literal["ok", "degraded"]


async def _reachable(name: str, check: Awaitable[object]) -> bool:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await check
    except Exception as error:
        log.warning("dependency_unreachable", dependency=name, error=type(error).__name__)
        return False
    return True


@router.get("/healthz")
async def healthz() -> Liveness:
    """The process is running. Checks no dependencies."""
    return Liveness()


@router.get("/readyz", responses={503: {"model": Readiness}})
async def readyz(request: Request, response: Response) -> Readiness:
    """The app can serve traffic. Redis being down only degrades rate limiting."""
    postgres, redis = await asyncio.gather(
        _reachable("postgres", request.app.state.database.ping()),
        _reachable("redis", request.app.state.redis.ping()),
    )
    if not postgres:
        response.status_code = 503
    return Readiness(
        status="unavailable" if not postgres else "ok" if redis else "degraded",
        postgres="ok" if postgres else "unavailable",
        redis="ok" if redis else "degraded",
    )
