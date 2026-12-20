from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import (
    AuthPrincipal,
    create_access_token,
    create_wp_nonce,
    require_principal,
    verify_password,
)
from app.core.config import get_settings
from app.core.db import get_db, init_db
from app.core.errors import WPError, register_wp_error_handlers
from app.core.hardening import RateLimitAndAuditMiddleware
from app.core.models import WPUser, WPUserMeta
from app.modules.blocks.router import router as blocks_router
from app.modules.customize.router import router as customize_router
from app.modules.media.router import router as media_router
from app.modules.menus.router import router as menus_router
from app.modules.pages.router import router as pages_router
from app.modules.rest_api.router import router as rest_api_router
from app.modules.runtime.router import router as runtime_router
from app.modules.search.router import router as search_router
from app.modules.settings.router import router as settings_router
from app.modules.taxonomies.router import router as taxonomies_router
from app.modules.themes.router import router as themes_router
from app.modules.users.router import router as users_router
from app.modules.widgets.router import router as widgets_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="WordPress FastAPI Unified",
    version="0.1.0",
    lifespan=lifespan,
)
register_wp_error_handlers(app)
app.add_middleware(RateLimitAndAuditMiddleware)
app.include_router(rest_api_router)
app.include_router(users_router)
app.include_router(media_router)
app.include_router(taxonomies_router)
app.include_router(pages_router)
app.include_router(menus_router)
app.include_router(settings_router)
app.include_router(search_router)
app.include_router(themes_router)
app.include_router(runtime_router)
app.include_router(widgets_router)
app.include_router(customize_router)
app.include_router(blocks_router)


class TokenRequest(BaseModel):
    username: str
    password: str


def _lookup_role(db: Session, user_id: int) -> str:
    row = db.execute(
        select(WPUserMeta.meta_value).where(
            WPUserMeta.user_id == user_id,
            WPUserMeta.meta_key == "wp_role",
        )
    ).scalar_one_or_none()
    return row or "subscriber"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "wordpress-fastapi-unified"}


@app.get("/wp-json/")
def wp_json_index() -> dict:
    settings = get_settings()
    return {
        "name": settings.wp_site_name,
        "home": settings.wp_home_url,
        "url": settings.wp_home_url,
        "namespaces": ["wp/v2"],
        "authentication": {
            "jwt_bearer": {"token_url": "/auth/token"},
            "cookie_nonce": {
                "login_url": "/wp-login.php",
                "nonce_header": "X-WP-Nonce",
                "nonce_query_param": "_wpnonce",
            },
        },
        "routes": {},
    }


@app.post("/auth/token")
def issue_jwt_token(body: TokenRequest, db: Session = Depends(get_db)) -> dict:
    """Issue a JWT Bearer token (API auth)."""
    user = db.execute(
        select(WPUser).where(WPUser.user_login == body.username)
    ).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.user_pass):
        raise WPError("rest_invalid_credentials", "Invalid username or password.", status=401)
    role = _lookup_role(db, user.id)
    token = create_access_token(user.id, user.user_login, role, token_type="access")
    return {
        "access_token": token,
        "token_type": "bearer",
        "user_id": user.id,
        "user_login": user.user_login,
        "role": role,
    }


@app.post("/wp-login.php")
def wp_cookie_login(
    response: Response,
    action: str = "login",
    log: str | None = Form(default=None),
    pwd: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """WordPress cookie + nonce compatibility login/logout endpoint."""
    settings = get_settings()
    if action == "logout":
        response.delete_cookie(key=settings.wp_cookie_name)
        return {"logged_out": True}
    if not log or not pwd:
        raise WPError("empty_credentials", "Username and password are required.", status=400)
    user = db.execute(select(WPUser).where(WPUser.user_login == log)).scalar_one_or_none()
    if user is None or not verify_password(pwd, user.user_pass):
        raise WPError("incorrect_password", "Invalid username or password.", status=401)
    role = _lookup_role(db, user.id)
    cookie_token = create_access_token(user.id, user.user_login, role, token_type="wp_cookie")
    nonce = create_wp_nonce(user.id, action="wp_rest")
    response.set_cookie(
        key=settings.wp_cookie_name,
        value=cookie_token,
        httponly=True,
        secure=settings.wp_cookie_secure,
        samesite="lax",
        max_age=settings.jwt_ttl_seconds,
    )
    return {
        "authenticated": True,
        "auth_method": "cookie",
        "user_id": user.id,
        "user_login": user.user_login,
        "role": role,
        "wp_rest_nonce": nonce,
    }


@app.get("/wp-json/wp/v2/users/me")
def get_me(principal: AuthPrincipal = Depends(require_principal)) -> dict:
    return {
        "id": principal.user_id,
        "username": principal.username,
        "role": principal.role,
        "auth_method": principal.auth_method,
    }


@app.post("/wp-json/wp/v2/parity/echo-mutation")
def echo_mutation(principal: AuthPrincipal = Depends(require_principal)) -> dict:
    """Smoke endpoint verifying mutating calls enforce X-WP-Nonce under cookie auth."""
    return {"ok": True, "auth_method": principal.auth_method, "user_id": principal.user_id}
