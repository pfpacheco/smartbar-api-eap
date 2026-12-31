"""Redis 7 key-value cache & idempotency store with in-memory fallback."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import RedisError


class CacheAdapter(Protocol):
    """Protocol for key-value cache, session state, and idempotency storage."""

    def get_json(self, key: str) -> Any | None: ...
    def set_json(self, key: str, value: Any, ttl_seconds: int) -> None: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def get_idempotency(self, idempotency_key: str) -> dict[str, Any] | None: ...
    def set_idempotency(
        self,
        idempotency_key: str,
        response: dict[str, Any],
        ttl_seconds: int = 86400,
    ) -> None: ...
    def allow_rate_limit(
        self,
        scope: str,
        identifier: str,
        limit: int,
        window_seconds: int = 60,
    ) -> bool: ...
    def ping(self) -> bool: ...


class InMemoryCacheAdapter:
    """Thread-safe in-memory cache implementing spec.yml Redis keyspace contracts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[Any, float]] = {}
        self._idemp: dict[str, tuple[dict[str, Any], float]] = {}
        self._rates: dict[str, list[float]] = {}

    def get_json(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return json.loads(json.dumps(value))

    def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        expires_at = time.monotonic() + max(1, ttl_seconds)
        with self._lock:
            self._store[key] = (json.loads(json.dumps(value, default=str)), expires_at)

    def delete(self, key: str) -> None:
        with self._lock:
            self._store.pop(key, None)

    def delete_prefix(self, prefix: str) -> None:
        with self._lock:
            for key in [k for k in self._store if k.startswith(prefix)]:
                self._store.pop(key, None)

    def get_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        key = f"idemp:{idempotency_key}"
        now = time.monotonic()
        with self._lock:
            entry = self._idemp.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if now >= expires_at:
                self._idemp.pop(key, None)
                return None
            parsed: dict[str, Any] = json.loads(json.dumps(value))
            return parsed

    def set_idempotency(
        self,
        idempotency_key: str,
        response: dict[str, Any],
        ttl_seconds: int = 86400,
    ) -> None:
        key = f"idemp:{idempotency_key}"
        expires_at = time.monotonic() + max(1, ttl_seconds)
        with self._lock:
            self._idemp[key] = (json.loads(json.dumps(response, default=str)), expires_at)

    def allow_rate_limit(
        self,
        scope: str,
        identifier: str,
        limit: int,
        window_seconds: int = 60,
    ) -> bool:
        key = f"ratelimit:{scope}:{identifier}"
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            hits = [ts for ts in self._rates.get(key, []) if ts > cutoff]
            if len(hits) >= limit:
                self._rates[key] = hits
                return False
            hits.append(now)
            self._rates[key] = hits
            return True

    @staticmethod
    def ping() -> bool:
        return True


class RedisCacheAdapter:
    """Redis 7 adapter separating LRU cache keys from noeviction idempotency store."""

    def __init__(self, cache_url: str, idempotency_url: str) -> None:
        self._cache: Redis = Redis.from_url(cache_url, decode_responses=True)
        self._idemp: Redis = Redis.from_url(idempotency_url, decode_responses=True)

    def get_json(self, key: str) -> Any | None:
        raw = self._cache.get(key)
        if not isinstance(raw, str):
            return None
        return json.loads(raw)

    def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        self._cache.setex(key, max(1, ttl_seconds), json.dumps(value, default=str))

    def delete(self, key: str) -> None:
        self._cache.delete(key)

    def delete_prefix(self, prefix: str) -> None:
        cursor = 0
        pattern = f"{prefix}*"
        while True:
            result = self._cache.scan(cursor=cursor, match=pattern, count=100)
            cursor, keys = result
            if keys:
                self._cache.delete(*keys)
            if cursor == 0:
                break

    def get_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        raw = self._idemp.get(f"idemp:{idempotency_key}")
        if not isinstance(raw, str):
            return None
        parsed: dict[str, Any] = json.loads(raw)
        return parsed

    def set_idempotency(
        self,
        idempotency_key: str,
        response: dict[str, Any],
        ttl_seconds: int = 86400,
    ) -> None:
        self._idemp.setex(
            f"idemp:{idempotency_key}",
            max(1, ttl_seconds),
            json.dumps(response, default=str),
        )

    def allow_rate_limit(
        self,
        scope: str,
        identifier: str,
        limit: int,
        window_seconds: int = 60,
    ) -> bool:
        key = f"ratelimit:{scope}:{identifier}"
        now_ms = int(time.time() * 1000)
        window_start = now_ms - (window_seconds * 1000)
        pipe = self._cache.pipeline()
        pipe.zremrangebyscore(key, 0, window_start)
        pipe.zcard(key)
        _, count = pipe.execute()
        if int(count) >= limit:
            return False
        pipe = self._cache.pipeline()
        pipe.zadd(key, {f"{now_ms}:{count}": now_ms})
        pipe.expire(key, window_seconds)
        pipe.execute()
        return True

    def ping(self) -> bool:
        try:
            return bool(self._cache.ping()) and bool(self._idemp.ping())
        except RedisError, OSError:
            return False
