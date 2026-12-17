"""Authentication (JWT), roles and a simple per-user rate limiter."""

import hashlib
import hmac
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer

from .config import Settings, get_settings

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")
_SALT = os.urandom(16)


def _hash(password: str) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), _SALT, 200_000)


@lru_cache
def _user_table(raw: str) -> dict[str, tuple[bytes, str]]:
    table: dict[str, tuple[bytes, str]] = {}
    for entry in raw.split(","):
        parts = entry.strip().split(":")
        if len(parts) == 3:
            email, password, role = parts
            table[email.lower()] = (_hash(password), role if role in {"admin", "user"} else "user")
    return table


def authenticate(email: str, password: str, settings: Settings) -> dict[str, str] | None:
    record = _user_table(settings.demo_users).get(email.strip().lower())
    candidate = _hash(password)
    if not record or not hmac.compare_digest(record[0], candidate):
        return None
    return {"email": email.strip().lower(), "role": record[1]}


def create_token(user: dict[str, str], settings: Settings) -> str:
    payload = {
        "sub": user["email"],
        "role": user["role"],
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def current_user(
    token: Annotated[str, Depends(oauth2_scheme)], settings: Annotated[Settings, Depends(get_settings)]
) -> dict[str, str]:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    email, role = str(payload.get("sub", "")), str(payload.get("role", ""))
    if not email or role not in {"admin", "user"}:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    return {"email": email, "role": role}


CurrentUser = Annotated[dict[str, str], Depends(current_user)]


class RateLimiter:
    """Sliding-window limiter, in memory. Use Redis for multi-instance deployments."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window: float = 60.0) -> None:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests. Please wait a minute.")
        hits.append(now)


limiter = RateLimiter()


def rate_limited(
    request: Request, user: CurrentUser, settings: Annotated[Settings, Depends(get_settings)]
) -> dict[str, str]:
    limiter.check(f"{user['email']}:{request.url.path}", settings.rate_limit_per_minute)
    return user


RateLimitedUser = Annotated[dict[str, str], Depends(rate_limited)]
