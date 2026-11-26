"""In-memory idempotency cache — a single-process stand-in for Redis `SET key NX EX`.

Contract:
  * claim(hash) is True for the first caller, False for every caller after
    (within the TTL window).
  * It is atomic: if 100 threads call claim(hash) at the same instant,
    exactly one gets True.

This is what defeats the "three bridges upload the same packet at once" storm.
"""

from __future__ import annotations

import threading
import time


class IdempotencyCache:
    EVICT_EVERY_SECONDS = 60

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = ttl_seconds
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._last_evict = time.monotonic()

    def claim(self, packet_hash: str) -> bool:
        now = time.monotonic()
        with self._lock:  # check-and-set happens as one indivisible step
            self._maybe_evict(now)
            if packet_hash in self._seen:
                return False
            self._seen[packet_hash] = now
            return True

    def _maybe_evict(self, now: float) -> None:
        """Drop expired entries so the cache does not grow forever."""
        if now - self._last_evict < self.EVICT_EVERY_SECONDS:
            return
        cutoff = now - self._ttl
        self._seen = {h: t for h, t in self._seen.items() if t >= cutoff}
        self._last_evict = now

    def size(self) -> int:
        with self._lock:
            return len(self._seen)

    def clear(self) -> None:
        with self._lock:
            self._seen.clear()
