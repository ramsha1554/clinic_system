import asyncio
import math
import time
from collections import deque
from collections.abc import Callable

from app.core.errors import AppError


class InMemoryRateLimiter:
    """Sliding-window limiter. Process-local: one instance per worker process."""

    def __init__(
        self,
        max_attempts: int,
        window_seconds: int,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if max_attempts <= 0 or window_seconds <= 0:
            raise ValueError("rate limit settings must be positive")
        self._max_attempts = max_attempts
        self._window_seconds = float(window_seconds)
        self._clock = clock or time.monotonic
        self._attempts: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def hit(self, key: str) -> None:
        async with self._lock:
            now = self._clock()
            cutoff = now - self._window_seconds
            attempts = self._attempts.setdefault(key, deque())
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= self._max_attempts:
                retry_after = max(1, math.ceil(attempts[0] + self._window_seconds - now))
                raise AppError(
                    429,
                    "rate_limited",
                    "Too many login attempts. Try again later.",
                    headers={"Retry-After": str(retry_after)},
                )
            attempts.append(now)
            if len(self._attempts) > 10_000:
                self._prune(cutoff)

    async def reset(self, key: str) -> None:
        async with self._lock:
            self._attempts.pop(key, None)

    def _prune(self, cutoff: float) -> None:
        stale = [
            key
            for key, attempts in self._attempts.items()
            if not attempts or attempts[-1] <= cutoff
        ]
        for key in stale:
            del self._attempts[key]
