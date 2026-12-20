from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, hash_password, require_capability, require_principal
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hardening import object_cache
from app.core.models import WPOption, WPUser, WPUserMeta

router = APIRouter(prefix="/wp-json", tags=["settings"])

DEFAULT_SETTINGS: dict[str, Any] = {
    "title": "WordPress Unified",
    "description": "Just another WordPress site",
    "url": "http://localhost:18080",
    "email": "admin@example.com",
    "timezone": "UTC",
    "date_format": "F j, Y",
    "time_format": "g:i a",
    "start_of_week": 1,
    "language": "en_US",
    "use_smilies": True,
    "default_category": 1,
    "default_post_format": "0",
    "posts_per_page": 10,
    "default_ping_status": "open",
    "default_comment_status": "open",
}

OPTION_MAP = {
    "title": "blogname",
    "description": "blogdescription",
    "url": "siteurl",
    "email": "admin_email",
    "timezone": "timezone_string",
    "date_format": "date_format",
    "time_format": "time_format",
    "start_of_week": "start_of_week",
    "language": "WPLANG",
    "posts_per_page": "posts_per_page",
    "default_ping_status": "default_ping_status",
    "default_comment_status": "default_comment_status",
}


class SettingsUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    email: str | None = None
    timezone: str | None = None
    date_format: str | None = None
    time_format: str | None = None
    start_of_week: int | None = None
    language: str | None = None
    posts_per_page: int | None = Field(default=None, ge=1, le=100)


class AppPasswordCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    app_id: str = ""


def _read_settings(db: Session) -> dict[str, Any]:
    cached = object_cache.get("site_settings", group="options")
    if cached is not None:
        return dict(cached)
    result = dict(DEFAULT_SETTINGS)
    rows = db.execute(select(WPOption).where(WPOption.option_name.in_(list(OPTION_MAP.values())))).scalars().all()
    by_name = {r.option_name: r.option_value for r in rows}
    for key, opt_name in OPTION_MAP.items():
        if opt_name in by_name:
            raw = by_name[opt_name]
            if isinstance(DEFAULT_SETTINGS[key], int):
                try:
                    result[key] = int(raw)
                except ValueError:
                    pass
            else:
                result[key] = raw
    object_cache.set("site_settings", result, group="options", expire=60)
    return result


@router.get("/wp/v2/settings")
def get_settings_endpoint(
    _principal: AuthPrincipal = Depends(require_capability("manage_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _read_settings(db)


@router.post("/wp/v2/settings")
@router.patch("/wp/v2/settings")
def update_settings_endpoint(
    body: SettingsUpdate,
    _principal: AuthPrincipal = Depends(require_capability("manage_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    updates = body.model_dump(exclude_none=True)
    for key, val in updates.items():
        opt_name = OPTION_MAP.get(key)
        if not opt_name:
            continue
        row = db.execute(select(WPOption).where(WPOption.option_name == opt_name)).scalar_one_or_none()
        if row is None:
            db.add(WPOption(option_name=opt_name, option_value=str(val), autoload="yes"))
        else:
            row.option_value = str(val)
    db.commit()
    object_cache.delete("site_settings", group="options")
    return _read_settings(db)


@router.get("/wp/v2/users/{user_id}/application-passwords")
def list_application_passwords(
    user_id: int,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    if principal.user_id != user_id and not principal.has_cap("edit_users"):
        raise WPError("rest_cannot_list_application_passwords", "Sorry, you are not allowed to list application passwords.", status=403)
    if db.get(WPUser, user_id) is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)
    meta = db.execute(
        select(WPUserMeta).where(WPUserMeta.user_id == user_id, WPUserMeta.meta_key == "_application_passwords")
    ).scalar_one_or_none()
    if not meta or not meta.meta_value:
        return []
    items = json.loads(meta.meta_value)
    return [{k: v for k, v in item.items() if k != "password_hash"} for item in items]


@router.post("/wp/v2/users/{user_id}/application-passwords", status_code=201)
def create_application_password(
    user_id: int,
    body: AppPasswordCreate,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if principal.user_id != user_id and not principal.has_cap("edit_users"):
        raise WPError("rest_cannot_create_application_password", "Sorry, you are not allowed to create application passwords.", status=403)
    if db.get(WPUser, user_id) is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)
    raw_secret = secrets.token_urlsafe(18)
    entry = {
        "uuid": str(uuid.uuid4()),
        "app_id": body.app_id,
        "name": body.name,
        "password_hash": hash_password(raw_secret),
        "created": datetime.now(timezone.utc).isoformat(),
        "last_used": None,
        "last_ip": None,
    }
    meta = db.execute(
        select(WPUserMeta).where(WPUserMeta.user_id == user_id, WPUserMeta.meta_key == "_application_passwords")
    ).scalar_one_or_none()
    items = json.loads(meta.meta_value) if (meta and meta.meta_value) else []
    items.append(entry)
    if meta is None:
        db.add(WPUserMeta(user_id=user_id, meta_key="_application_passwords", meta_value=json.dumps(items)))
    else:
        meta.meta_value = json.dumps(items)
    db.commit()
    resp = {k: v for k, v in entry.items() if k != "password_hash"}
    resp["password"] = raw_secret
    return resp


@router.delete("/wp/v2/users/{user_id}/application-passwords/{app_uuid}")
def delete_application_password(
    user_id: int,
    app_uuid: str,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if principal.user_id != user_id and not principal.has_cap("edit_users"):
        raise WPError("rest_cannot_delete_application_password", "Sorry, you are not allowed to delete application passwords.", status=403)
    meta = db.execute(
        select(WPUserMeta).where(WPUserMeta.user_id == user_id, WPUserMeta.meta_key == "_application_passwords")
    ).scalar_one_or_none()
    items = json.loads(meta.meta_value) if (meta and meta.meta_value) else []
    remaining = [i for i in items if i.get("uuid") != app_uuid]
    if len(remaining) == len(items):
        raise WPError("rest_application_password_not_found", "Application password not found.", status=404)
    meta.meta_value = json.dumps(remaining)
    db.commit()
    return {"deleted": True, "previous": {"uuid": app_uuid}}


@router.get("/wp-site-health/v1/tests/background-updates")
def site_health_background_updates(
    _principal: AuthPrincipal = Depends(require_capability("manage_options")),
) -> dict[str, Any]:
    return {
        "label": "Background updates are working",
        "status": "good",
        "badge": {"label": "Security", "color": "blue"},
        "description": "<p>Background updates ensure that WordPress can auto-update if a security update is released.</p>",
        "test": "background_updates",
    }
