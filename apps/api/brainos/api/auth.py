"""Single-account auth: one password (hash in .env) -> signed, expiring session token.

Token format: `<user_id>.<expires_unix>.<hmac-sha256>` signed with SESSION_SECRET. Stateless,
so changing SESSION_SECRET logs every session out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import time
import uuid
from collections import deque
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from brainos.config import Settings
from brainos.db.models import User
from brainos.memory.write import NoOwnerError, get_owner
from brainos.security import verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str


class LoginResponse(BaseModel):
    token: str
    expires_at: int


def _sign(secret: str, payload: str) -> str:
    mac = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def issue_token(settings: Settings, user_id: uuid.UUID, now: float | None = None) -> LoginResponse:
    assert settings.session_secret is not None
    expires = int((now or time.time()) + settings.session_ttl_hours * 3600)
    payload = f"{user_id}.{expires}"
    return LoginResponse(
        token=f"{payload}.{_sign(settings.session_secret.get_secret_value(), payload)}",
        expires_at=expires,
    )


def verify_token(settings: Settings, token: str, now: float | None = None) -> uuid.UUID | None:
    if settings.session_secret is None:
        return None
    try:
        user_part, expires_part, signature = token.split(".")
        user_id, expires = uuid.UUID(user_part), int(expires_part)
    except ValueError:
        return None
    expected = _sign(settings.session_secret.get_secret_value(), f"{user_part}.{expires_part}")
    if not hmac.compare_digest(expected, signature) or expires < (now or time.time()):
        return None
    return user_id


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


class LoginThrottle:
    """Caps failed logins in a sliding window. In memory: the API runs as one process."""

    def __init__(
        self,
        max_failures: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self.clock = clock
        self._failures: deque[float] = deque()

    @classmethod
    def from_settings(cls, settings: Settings) -> LoginThrottle:
        return cls(settings.login_max_failures, settings.login_window_minutes * 60)

    def retry_after(self) -> int | None:
        """Seconds until another attempt is allowed, or None if one is allowed now."""
        now = self.clock()
        while self._failures and self._failures[0] <= now - self.window:
            self._failures.popleft()
        if len(self._failures) < self.max_failures:
            return None
        return max(1, math.ceil(self._failures[0] + self.window - now))

    def failed(self) -> None:
        self._failures.append(self.clock())


def auth_configured(settings: Settings) -> bool:
    return settings.web_password_hash is not None and settings.session_secret is not None


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest, request: Request) -> LoginResponse:
    settings = _settings(request)
    if not auth_configured(settings):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Auth is not configured: set WEB_PASSWORD_HASH and SESSION_SECRET in .env",
        )
    assert settings.web_password_hash is not None
    throttle: LoginThrottle = request.app.state.login_throttle
    wait = throttle.retry_after()
    if wait is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed logins. Try again in {math.ceil(wait / 60)} min.",
            headers={"Retry-After": str(wait)},
        )
    if not verify_password(body.password, settings.web_password_hash.get_secret_value()):
        throttle.failed()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password")
    async with request.app.state.db.sessionmaker() as session:
        try:
            owner = await get_owner(session)
        except NoOwnerError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return issue_token(settings, owner.id)


async def current_user(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> User:
    settings = _settings(request)
    token = (authorization or "").removeprefix("Bearer ").strip()
    if (
        token
        and settings.service_token is not None
        and hmac.compare_digest(token.encode(), settings.service_token.get_secret_value().encode())
    ):
        # Trusted service (the Telegram bot): acts as the owner.
        async with request.app.state.db.sessionmaker() as session:
            try:
                return await get_owner(session)
            except NoOwnerError as exc:
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    user_id = verify_token(settings, token) if token else None
    if user_id is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )
    async with request.app.state.db.sessionmaker() as session:
        user: User | None = await session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
