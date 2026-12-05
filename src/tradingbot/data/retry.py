"""Retry with exponential backoff."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from tradingbot.data.base import RateLimitError, TransientDataError

T = TypeVar("T")
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class BackoffPolicy:
    attempts: int = 5
    base_seconds: float = 1.0
    max_seconds: float = 60.0
    rate_limit_seconds: float = 30.0

    def delay(self, failure: int, error: Exception) -> float:
        """Seconds to wait after the ``failure``-th failure (counting from zero)."""
        delay = min(self.max_seconds, self.base_seconds * 2**failure)
        if isinstance(error, RateLimitError):
            delay = max(delay, self.rate_limit_seconds)
        return delay


async def call_with_backoff(
    operation: Callable[[], Awaitable[T]],
    policy: BackoffPolicy,
    sleep: Sleep = asyncio.sleep,
) -> T:
    """Run ``operation``, retrying transient errors. The last error is re-raised."""
    for failure in range(policy.attempts - 1):
        try:
            return await operation()
        except TransientDataError as error:
            await sleep(policy.delay(failure, error))
    return await operation()
