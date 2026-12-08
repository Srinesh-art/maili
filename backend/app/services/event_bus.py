import asyncio
import json
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Optional

import redis.asyncio as aioredis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

REDIS_CHANNEL = "aicraise:events"


class EventBus:
    """
    Cross-process EventBus backed by Redis Pub/Sub with in-memory fallback.
    Broadcasts minimal non-confidential metadata to authenticated SSE clients.
    """

    def __init__(self) -> None:
        self._subscribers: dict[asyncio.Queue[dict[str, Any]], str] = {}
        self._seen_event_ids: deque[str] = deque(maxlen=500)
        self._listener_task: Optional[asyncio.Task] = None
        self._redis_override: Optional[aioredis.Redis] = None
        self._stopping = False

    def set_redis_client(self, client: Optional[aioredis.Redis]) -> None:
        """Allow injecting a Redis/FakeRedis client for testing."""
        self._redis_override = client

    def _get_redis(self) -> Optional[aioredis.Redis]:
        if self._redis_override is not None:
            return self._redis_override
        settings = get_settings()
        if not settings.redis_url or settings.app_env == "test":
            return None
        return aioredis.from_url(settings.redis_url, decode_responses=True)

    def _dispatch_local(self, event: dict[str, Any]) -> None:
        event_id = event.get("event_id")
        if event_id:
            if event_id in self._seen_event_ids:
                return
            self._seen_event_ids.append(event_id)

        dead: list[asyncio.Queue[dict[str, Any]]] = []
        owner_user_id = (event.get("data") or {}).get("owner_user_id")
        for q, subscriber_user_id in list(self._subscribers.items()):
            if not owner_user_id or owner_user_id != subscriber_user_id:
                continue
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.pop(q, None)

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "event_id": uuid.uuid4().hex,
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
        client = self._get_redis()
        if client is not None:
            try:
                await client.publish(REDIS_CHANNEL, json.dumps(event))
                if self._redis_override is None:
                    await client.aclose()
                # If listener is not running (e.g. unit test without lifespan), also dispatch locally
                if self._listener_task is None or self._listener_task.done():
                    self._dispatch_local(event)
                return
            except Exception as exc:
                logger.warning("redis_publish_failed_fallback_local", error=str(exc))

        self._dispatch_local(event)

    async def start_listener(self) -> None:
        if self._listener_task and not self._listener_task.done():
            return
        self._stopping = False
        self._listener_task = asyncio.create_task(self._redis_listener_loop())

    async def stop_listener(self) -> None:
        self._stopping = True
        if self._listener_task and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
        self._listener_task = None

    async def _redis_listener_loop(self) -> None:
        backoff = 1
        while not self._stopping:
            client = self._get_redis()
            if client is None:
                return
            pubsub = client.pubsub()
            try:
                await pubsub.subscribe(REDIS_CHANNEL)
                backoff = 1
                async for message in pubsub.listen():
                    if self._stopping:
                        break
                    if message.get("type") == "message":
                        raw = message.get("data")
                        if isinstance(raw, str):
                            event = json.loads(raw)
                            self._dispatch_local(event)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("redis_pubsub_disconnected", error=str(exc), retry_in=backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                try:
                    await pubsub.unsubscribe(REDIS_CHANNEL)
                    await pubsub.aclose()
                    if self._redis_override is None:
                        await client.aclose()
                except Exception:
                    pass

    async def subscribe(self, user_id: str) -> AsyncGenerator[str, None]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers[q] = user_id
        try:
            yield f"event: connected\ndata: {json.dumps({'status': 'connected'})}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"event: {event['event']}\ndata: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.pop(q, None)


event_bus = EventBus()
