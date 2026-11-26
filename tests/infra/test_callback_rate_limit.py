"""Callback tap budget: shared Redis counter with a per-process fallback."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from aiogram.types import CallbackQuery, User
from redis.exceptions import RedisError

from app.middlewares.rate_limit import CALLBACK_LIMIT, CallbackRateLimitMiddleware

USER = 7
WINDOW = 3600  # one bucket for the whole test: no wall-clock boundary flake


class _Pipeline:
    def __init__(self, store: dict[str, int]) -> None:
        self._store = store
        self._ops: list[tuple[str, str, int]] = []

    async def __aenter__(self) -> _Pipeline:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def incr(self, key: str) -> _Pipeline:
        self._ops.append(("incr", key, 1))
        return self

    def expire(self, key: str, ttl: int) -> _Pipeline:
        self._ops.append(("expire", key, ttl))
        return self

    async def execute(self) -> list[object]:
        results: list[object] = []
        for op, key, value in self._ops:
            if op == "incr":
                self._store[key] = self._store.get(key, 0) + value
                results.append(self._store[key])
            else:
                results.append(True)
        return results


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, int] = {}
        self.expires: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> _Pipeline:
        assert transaction is True
        return _Pipeline(self.data)


class _BrokenRedis(_Redis):
    def pipeline(self, transaction: bool = True) -> _Pipeline:
        raise RedisError("connection refused")


def _query(user_id: int = USER) -> CallbackQuery:
    return CallbackQuery(
        id=str(user_id),
        from_user=User(id=user_id, is_bot=False, first_name="U"),
        chat_instance="ci",
        data="b1:menu",
    )


async def _tap(middleware: CallbackRateLimitMiddleware, query: CallbackQuery) -> bool:
    handled: list[int] = []

    async def handler(_event: object, _data: object) -> str:
        handled.append(1)
        return "ok"

    await middleware(handler, query, {})
    return bool(handled)


async def test_redis_counter_drops_the_overflowing_taps(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    middleware = CallbackRateLimitMiddleware(_Redis(), window=WINDOW)  # type: ignore[arg-type]
    query = _query()

    allowed = [await _tap(middleware, query) for _ in range(CALLBACK_LIMIT)]
    assert all(allowed)
    assert not await _tap(middleware, query)
    answer.assert_awaited()  # the dropped tap still stops its spinner


async def test_memory_fallback_limits_while_redis_is_down() -> None:
    middleware = CallbackRateLimitMiddleware(_BrokenRedis(), window=WINDOW)  # type: ignore[arg-type]
    query = _query()

    allowed = [await _tap(middleware, query) for _ in range(CALLBACK_LIMIT)]
    assert all(allowed)
    assert not await _tap(middleware, query)


async def test_memory_fallback_limits_without_redis_configured() -> None:
    middleware = CallbackRateLimitMiddleware(None, limit=2, window=WINDOW)
    query = _query()

    assert await _tap(middleware, query)
    assert await _tap(middleware, query)
    assert not await _tap(middleware, query)


async def test_each_user_has_their_own_budget() -> None:
    middleware = CallbackRateLimitMiddleware(None, limit=1, window=WINDOW)

    assert await _tap(middleware, _query(USER))
    assert not await _tap(middleware, _query(USER))
    assert await _tap(middleware, _query(USER + 1))