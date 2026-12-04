"""Single-family login and signed HTTP-only session cookies."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import APIRouter, Cookie, HTTPException, Response, status
from passlib.context import CryptContext
from pydantic import BaseModel

from .config import FAMILY_PASSWORD, FAMILY_PASSWORD_HASH, HTTPS_ONLY_COOKIES, JWT_SECRET

router = APIRouter(prefix="/auth", tags=["authentication"])
COOKIE_NAME = "family_archive_session"
SESSION_SECONDS = 12 * 60 * 60

password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class LoginRequest(BaseModel):
    password: str


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii") + b"=" * (-len(value) % 4))


def create_session() -> str:
    payload = _b64(json.dumps({"sub": "family", "exp": int(time.time()) + SESSION_SECONDS}, separators=(",", ":")).encode())
    signature = hmac.new(JWT_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    return f"{payload}.{_b64(signature)}"


def verify_session(token: str | None) -> dict[str, Any]:
    if not token or "." not in token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    payload, signature = token.rsplit(".", 1)
    try:
        expected = hmac.new(JWT_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
        supplied = _b64_decode(signature)
        if not hmac.compare_digest(expected, supplied):
            raise ValueError
        data = json.loads(_b64_decode(payload))
        if data.get("sub") != "family" or int(data.get("exp", 0)) < int(time.time()):
            raise ValueError
        return data
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")


def verify_family_password(candidate: str) -> bool:
    if FAMILY_PASSWORD_HASH:
        try:
            return password_context.verify(candidate, FAMILY_PASSWORD_HASH)
        except (ValueError, TypeError):
            return False
    if not FAMILY_PASSWORD:
        return False
    return hmac.compare_digest(candidate, FAMILY_PASSWORD)


@router.post("/login")
def login(payload: LoginRequest, response: Response) -> dict:
    from .config import validate_auth_config

    try:
        validate_auth_config()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if not FAMILY_PASSWORD and not FAMILY_PASSWORD_HASH:
        raise HTTPException(status_code=503, detail="Family login password is not configured")
    if not verify_family_password(payload.password):
        raise HTTPException(status_code=401, detail="Invalid password")
    session = create_session()
    response.set_cookie(
        COOKIE_NAME,
        session,
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=HTTPS_ONLY_COOKIES,
        samesite="lax",
        path="/",
    )
    return {"status": "ok"}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"status": "ok"}


@router.get("/session")
def session_status(family_archive_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict:
    verify_session(family_archive_session)
    return {"authenticated": True}
