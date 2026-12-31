import pytest

from relay.core.errors import RateLimited
from relay.core.ratelimit import RateLimit, RateLimiter
from relay.core.redis import create_redis

RULE = RateLimit("login", limit=2, window_seconds=60)


class Clock:
    now = 1_000_020.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def limiter(clock: Clock) -> RateLimiter:
    return RateLimiter(create_redis("redis://localhost:1/0"), clock=clock)


async def test_limits_still_apply_without_redis(limiter: RateLimiter) -> None:
    await limiter.hit(RULE, "a")
    await limiter.hit(RULE, "a")
    with pytest.raises(RateLimited) as error:
        await limiter.hit(RULE, "a")
    assert 0 < error.value.retry_after <= 60
    await limiter.hit(RULE, "b")


async def test_a_new_window_starts_from_zero(limiter: RateLimiter, clock: Clock) -> None:
    await limiter.hit(RULE, "a")
    await limiter.hit(RULE, "a")
    clock.now += 60
    await limiter.hit(RULE, "a")


async def test_falling_back_logs_one_warning_per_cooldown(
    limiter: RateLimiter, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    await limiter.hit(RULE, "a")
    await limiter.hit(RULE, "a")
    assert len(caplog.records) == 1
    clock.now += 60
    await limiter.hit(RULE, "a")
    assert len(caplog.records) == 2
