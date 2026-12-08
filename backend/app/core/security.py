import base64
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt
from cryptography.fernet import Fernet, InvalidToken
from passlib.context import CryptContext

from app.core.config import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(
    subject: str,
    role: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "scope": "access",
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    if payload.get("scope") not in (None, "access"):
        raise ValueError("Invalid token scope")
    return payload


def create_stream_token(subject: str, role: str, ttl_seconds: int = 60) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "scope": "sse_stream",
        "exp": now + timedelta(seconds=ttl_seconds),
        "iat": now,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_stream_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    if payload.get("scope") != "sse_stream":
        raise ValueError("Token is not scoped for SSE stream")
    return payload


def _get_fernet() -> Fernet:
    settings = get_settings()
    if settings.encryption_key and "change-me" not in settings.encryption_key:
        try:
            return Fernet(settings.encryption_key.encode("utf-8"))
        except Exception as exc:
            if settings.app_env == "production":
                raise RuntimeError("Invalid ENCRYPTION_KEY configured in production") from exc
    if settings.app_env == "production":
        raise RuntimeError("ENCRYPTION_KEY is mandatory in production and cannot fall back to SECRET_KEY")
    # Derive deterministic 32-byte Fernet key from secret_key for dev/test only
    digest = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Failed to decrypt stored credential") from exc


def validate_production_security() -> None:
    settings = get_settings()
    if settings.app_env == "production":
        if "dev-only" in settings.secret_key or "change-me" in settings.secret_key or len(settings.secret_key) < 32:
            raise RuntimeError("Insecure SECRET_KEY configured for production environment")
        if not settings.encryption_key or "change-me" in settings.encryption_key:
            raise RuntimeError("ENCRYPTION_KEY must be explicitly set to a valid Fernet key in production")
        Fernet(settings.encryption_key.encode("utf-8"))
