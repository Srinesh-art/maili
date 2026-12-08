import hashlib
import hmac
import secrets
import time
from typing import Optional

import redis.asyncio as aioredis

from app.core.config import get_settings

OAUTH_STATE_TTL_SECONDS = 600


class OAuthStateStore:
    """
    Single-use, time-limited, HMAC-signed OAuth CSRF state store.
    Uses Redis when available and falls back to an in-process TTL dict for local/test.
    """

    def __init__(self) -> None:
        self._local_store: dict[str, tuple[str, float]] = {}

    def _sign(self, provider: str, nonce: str) -> str:
        settings = get_settings()
        msg = f"{provider}:{nonce}".encode("utf-8")
        return hmac.new(settings.secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:24]

    def _get_redis(self) -> Optional[aioredis.Redis]:
        settings = get_settings()
        if not settings.redis_url or settings.app_env == "test":
            return None
        return aioredis.from_url(settings.redis_url, decode_responses=True)

    async def issue_state(self, provider: str, user_id: str) -> str:
        settings = get_settings()
        nonce = secrets.token_urlsafe(24)
        sig = self._sign(provider, nonce)
        state = f"{nonce}.{sig}"
        key = f"oauth_state:{provider}:{nonce}"

        client = self._get_redis()
        if client is not None:
            try:
                await client.setex(key, OAUTH_STATE_TTL_SECONDS, user_id)
                await client.aclose()
                return state
            except Exception as exc:
                if settings.app_env in ("production", "staging"):
                    raise RuntimeError("Redis unavailable for OAuth state storage") from exc
        elif settings.app_env in ("production", "staging"):
            raise RuntimeError("Redis is required for OAuth state storage in production")

        # Local fallback permitted ONLY in development/test
        self._local_store[key] = (user_id, time.time() + OAUTH_STATE_TTL_SECONDS)
        return state

    async def consume_state(self, provider: str, state: str) -> Optional[str]:
        settings = get_settings()
        if not state or "." not in state:
            return None
        nonce, sig = state.split(".", 1)
        expected_sig = self._sign(provider, nonce)
        if not hmac.compare_digest(sig, expected_sig):
            return None

        key = f"oauth_state:{provider}:{nonce}"
        client = self._get_redis()
        if client is not None:
            try:
                user_id = await client.getdel(key)
                await client.aclose()
                return user_id
            except Exception:
                # Fail closed in production/staging if Redis is unavailable
                if settings.app_env in ("production", "staging"):
                    return None
        elif settings.app_env in ("production", "staging"):
            return None

        entry = self._local_store.pop(key, None)
        if not entry:
            return None
        user_id, expires_at = entry
        if time.time() > expires_at:
            return None
        return user_id


oauth_state_store = OAuthStateStore()
