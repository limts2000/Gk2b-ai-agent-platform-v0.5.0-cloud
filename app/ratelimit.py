"""Thread-safe sliding-window rate limiter with bounded memory."""
from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindowLimiter:
    """Per-key request counter over a rolling window.

    ``hit`` returns ``(allowed, used_in_window, retry_after_seconds)``.
    Memory is bounded: when more than ``max_keys`` keys are tracked, keys
    with no activity inside the window are evicted, and if that is not
    enough the least recently active keys are dropped.
    """

    def __init__(self, window: float = 60.0, max_keys: int = 50_000):
        self.window = window
        self.max_keys = max_keys
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, now: float | None = None) -> tuple[bool, int, int]:
        now = time.time() if now is None else now
        with self._lock:
            dq = self._hits.get(key)
            if dq is None:
                if len(self._hits) >= self.max_keys:
                    self._evict(now)
                dq = self._hits[key] = deque()
            while dq and now - dq[0] >= self.window:
                dq.popleft()
            if len(dq) >= limit:
                retry = max(1, int(self.window - (now - dq[0])) + 1)
                return False, len(dq), retry
            dq.append(now)
            return True, len(dq), 0

    def _evict(self, now: float) -> None:
        stale = [k for k, dq in self._hits.items() if not dq or now - dq[-1] >= self.window]
        for k in stale:
            del self._hits[k]
        if len(self._hits) >= self.max_keys:
            # Still full of active keys: drop the oldest 10 %.
            ordered = sorted(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0)
            for k in ordered[: max(1, self.max_keys // 10)]:
                del self._hits[k]

    def size(self) -> int:
        with self._lock:
            return len(self._hits)
