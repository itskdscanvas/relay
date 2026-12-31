import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from relay.core.errors import RateLimited

log = structlog.stdlib.get_logger(__name__)

REDIS_COOLDOWN_SECONDS = 5
MAX_LOCAL_COUNTERS = 10_000


@dataclass(frozen=True, slots=True)
class RateLimit:
    name: str
    limit: int
    window_seconds: int


class RateLimiter:
    """Counts hits in fixed windows.

    Redis holds the counts so that every copy of the app shares them. While Redis is down each
    copy counts on its own: limits get looser, but they never disappear.
    """

    def __init__(self, redis: Redis, *, clock: Callable[[], float] = time.time) -> None:
        self._redis = redis
        self._clock = clock
        self._local: dict[str, tuple[int, float]] = {}
        self._skip_redis_until = 0.0

    async def hit(self, rule: RateLimit, identity: str) -> None:
        """Count one attempt, or raise RateLimited when the window is used up."""
        now = self._clock()
        window, elapsed = divmod(now, rule.window_seconds)
        # Hashed because the identity can be an email address.
        digest = hashlib.sha256(identity.encode()).hexdigest()[:32]
        key = f"ratelimit:{rule.name}:{digest}:{int(window)}"
        remaining = rule.window_seconds - elapsed

        if await self._count(key, rule.window_seconds, now, now + remaining) > rule.limit:
            raise RateLimited(retry_after=max(1, int(remaining + 0.999)))

    async def _count(self, key: str, ttl: int, now: float, expires_at: float) -> int:
        if now >= self._skip_redis_until:
            try:
                async with self._redis.pipeline(transaction=True) as pipeline:
                    pipeline.incr(key)
                    pipeline.expire(key, ttl)
                    count, _ = await pipeline.execute()
                    return int(count)
            except (RedisError, OSError, TimeoutError) as error:
                # Stop asking for a moment, so that requests do not queue up behind timeouts.
                self._skip_redis_until = now + REDIS_COOLDOWN_SECONDS
                log.warning("rate_limiter_using_local_counts", error=type(error).__name__)
        return self._count_locally(key, now, expires_at)

    def _count_locally(self, key: str, now: float, expires_at: float) -> int:
        if len(self._local) >= MAX_LOCAL_COUNTERS:
            self._local = {k: v for k, v in self._local.items() if v[1] > now}
            if len(self._local) >= MAX_LOCAL_COUNTERS:
                self._local.clear()
        count = self._local.get(key, (0, 0.0))[0] + 1
        self._local[key] = (count, expires_at)
        return count
