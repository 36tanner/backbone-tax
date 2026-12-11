"""In-memory rate limits: enough for one server process. Several workers each keep their own count."""

from __future__ import annotations

import time
from collections import deque

MAX_KEYS = 20_000


class Limiter:
    """At most `limit` hits per `window` seconds for each key (a sliding window)."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= MAX_KEYS:  # forget the stalest keys rather than grow without bound
                for k in sorted(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0)[: MAX_KEYS // 10]:
                    del self._hits[k]
            hits = self._hits[key] = deque()
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        return hits

    def allow(self, key: str) -> bool:
        """Count a hit; False (and not counted) when the key is over its limit."""
        now = time.monotonic()
        hits = self._recent(key, now)
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True

    def blocked(self, key: str) -> bool:
        """Over the limit right now, without counting a hit."""
        return len(self._recent(key, time.monotonic())) >= self.limit

    def retry_after(self, key: str) -> int:
        hits = self._hits.get(key)
        if not hits:
            return 0
        return max(1, int(hits[0] + self.window - time.monotonic()) + 1)

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)
