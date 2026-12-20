from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import Depends, Request
from passlib.context import CryptContext

from app.core.config import get_settings
from app.core.errors import WPError

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

ROLE_CAPABILITIES: dict[str, set[str]] = {
    "administrator": {
        "read",
        "edit_posts",
        "edit_others_posts",
        "publish_posts",
        "delete_posts",
        "edit_pages",
        "manage_options",
        "manage_categories",
        "moderate_comments",
        "edit_theme_options",
        "list_users",
        "create_users",
        "edit_users",
        "delete_users",
        "promote_users",
        "upload_files",
    },
    "editor": {
        "read",
        "edit_posts",
        "edit_others_posts",
        "publish_posts",
        "delete_posts",
        "edit_pages",
        "manage_categories",
        "moderate_comments",
        "upload_files",
    },
    "author": {"read", "edit_posts", "publish_posts", "delete_posts", "upload_files"},
    "contributor": {"read", "edit_posts", "delete_posts"},
    "subscriber": {"read"},
}

SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class AuthPrincipal:
    user_id: int
    username: str
    role: str
    auth_method: str  # "jwt" or "cookie"

    def has_cap(self, cap: str) -> bool:
        return cap in ROLE_CAPABILITIES.get(self.role, set())


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def _nonce_tick(now_ts: float | None = None) -> int:
    settings = get_settings()
    ts = time.time() if now_ts is None else now_ts
    tick_len = max(1.0, settings.wp_nonce_life_seconds / 2.0)
    return int(ts // tick_len)


def create_wp_nonce(
    user_id: int,
    action: str = "wp_rest",
    *,
    tick: int | None = None,
) -> str:
    """WordPress-compatible 10-char HMAC nonce bound to user_id, action, and 12h tick."""
    settings = get_settings()
    use_tick = _nonce_tick() if tick is None else tick
    msg = f"{use_tick}|{action}|{user_id}".encode("utf-8")
    digest = hmac.new(settings.auth_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return digest[:10]


def verify_wp_nonce(
    nonce: str,
    user_id: int,
    action: str = "wp_rest",
) -> int | bool:
    """Returns 1 (current tick), 2 (previous tick), or False (invalid/expired)."""
    if not nonce or not isinstance(nonce, str):
        return False
    current_tick = _nonce_tick()
    expected_now = create_wp_nonce(user_id, action, tick=current_tick)
    if hmac.compare_digest(nonce, expected_now):
        return 1
    expected_prev = create_wp_nonce(user_id, action, tick=current_tick - 1)
    if hmac.compare_digest(nonce, expected_prev):
        return 2
    return False


def create_access_token(
    user_id: int,
    username: str,
    role: str = "subscriber",
    *,
    token_type: str = "access",
) -> str:
    settings = get_settings()
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "typ": token_type,
        "iat": now,
        "exp": now + settings.jwt_ttl_seconds,
    }
    return jwt.encode(payload, settings.auth_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str, *, expected_type: str) -> AuthPrincipal:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.auth_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise WPError("rest_invalid_token", "Authentication token has expired.", status=401) from exc
    except jwt.InvalidTokenError as exc:
        raise WPError("rest_invalid_token", "Invalid authentication token.", status=401) from exc

    if payload.get("typ") != expected_type:
        raise WPError("rest_invalid_token", "Unexpected authentication token type.", status=401)

    return AuthPrincipal(
        user_id=int(payload["sub"]),
        username=str(payload.get("username", "")),
        role=str(payload.get("role", "subscriber")),
        auth_method="cookie" if expected_type == "wp_cookie" else "jwt",
    )


def get_optional_principal(request: Request) -> AuthPrincipal | None:
    """Resolve user from either JWT Bearer header or WordPress logged-in cookie + nonce."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if not token:
            raise WPError("rest_invalid_token", "Empty Bearer token.", status=401)
        return decode_token(token, expected_type="access")

    settings = get_settings()
    cookie_token = request.cookies.get(settings.wp_cookie_name)
    if not cookie_token:
        return None

    principal = decode_token(cookie_token, expected_type="wp_cookie")
    if request.method.upper() not in SAFE_HTTP_METHODS:
        nonce = request.headers.get("x-wp-nonce") or request.query_params.get("_wpnonce") or ""
        if not nonce:
            return None
        if not verify_wp_nonce(nonce, principal.user_id, action="wp_rest"):
            raise WPError(
                "rest_cookie_invalid_nonce",
                "Cookie check failed",
                status=403,
            )
    return principal


def require_principal(
    principal: AuthPrincipal | None = Depends(get_optional_principal),
) -> AuthPrincipal:
    if principal is None:
        raise WPError(
            "rest_not_logged_in",
            "You are not currently logged in.",
            status=401,
        )
    return principal


def require_capability(
    capability: str,
    *,
    unauth_code: str = "rest_not_logged_in",
    unauth_message: str = "You are not currently logged in.",
):
    def _dep(principal: AuthPrincipal | None = Depends(get_optional_principal)) -> AuthPrincipal:
        if principal is None:
            raise WPError(unauth_code, unauth_message, status=401)
        if not principal.has_cap(capability):
            raise WPError(
                "rest_forbidden",
                f"Sorry, you are not allowed to perform this action ({capability}).",
                status=403,
            )
        return principal

    return _dep
