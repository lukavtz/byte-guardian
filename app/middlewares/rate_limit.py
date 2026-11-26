from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, TelegramObject
from redis.asyncio import Redis

logger = logging.getLogger(__name__)

PRIVATE_LIMIT = 1
GROUP_LIMIT = 20
CALLBACK_LIMIT = 30
CALLBACK_WINDOW = 10
CALLBACK_NAMESPACE = "rl:callback"
MAX_LOCAL = 10_000


class RateLimitMiddleware(BaseMiddleware):
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis
        if redis is None:
            logger.warning("rate limiting disabled: REDIS_URL is not set")

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        message = event if isinstance(event, Message) else None
        if message is None or self.redis is None:
            return await handler(event, data)
        now = time.time()
        if message.chat.type == ChatType.PRIVATE:
            key = f"rl:private:{message.chat.id}:{int(now)}"
            limit = PRIVATE_LIMIT
            ttl = 1
        else:
            key = f"rl:group:{message.chat.id}:{int(now // 60)}"
            limit = GROUP_LIMIT
            ttl = 60
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, ttl)
                count, _ = await pipe.execute()
        except Exception:
            logger.warning("rate limiting unavailable; allowing message")
            return await handler(event, data)
        if int(count) > limit:
            logger.info("rate limit hit for chat %s", message.chat.id)
            return None
        return await handler(event, data)


class CallbackRateLimitMiddleware(BaseMiddleware):
    """30 taps per 10 s per user: a tap flood must not fan out to handlers."""

    def __init__(
        self,
        redis: Redis | None,
        *,
        limit: int = CALLBACK_LIMIT,
        window: int = CALLBACK_WINDOW,
    ) -> None:
        self.redis = redis
        self.limit = limit
        self.window = window
        self._local: dict[tuple[int, int], int] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, CallbackQuery) or event.from_user is None:
            return await handler(event, data)
        if await self._allowed(event.from_user.id, time.time()):
            return await handler(event, data)
        logger.info("callback rate limit hit for user %s", event.from_user.id)
        # The dropped tap still gets an answer, or the client spinner never stops.
        try:
            await event.answer()
        except Exception:
            logger.debug("callback answer failed", exc_info=True)
        return None

    async def _allowed(self, user_id: int, now: float) -> bool:
        bucket = int(now // self.window)
        if self.redis is not None:
            key = f"{CALLBACK_NAMESPACE}:{user_id}:{bucket}"
            try:
                async with self.redis.pipeline(transaction=True) as pipe:
                    pipe.incr(key)
                    pipe.expire(key, self.window)
                    count, _ = await pipe.execute()
            except Exception:
                logger.warning("callback rate limiting unavailable; using memory")
            else:
                return int(count) <= self.limit
        # ponytail: per-process counter; the Redis path above is the shared budget.
        used = self._local[(user_id, bucket)] = self._local.get((user_id, bucket), 0) + 1
        if len(self._local) > MAX_LOCAL:
            self._local = {key: count for key, count in self._local.items() if key[1] == bucket}
        return used <= self.limit