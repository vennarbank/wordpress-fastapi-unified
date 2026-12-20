from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.auth import (
    ROLE_CAPABILITIES,
    AuthPrincipal,
    get_optional_principal,
    hash_password,
    require_capability,
    require_principal,
)
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hooks import apply_filters, do_action
from app.core.models import WPPost, WPUser, WPUserMeta
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2/users", tags=["users"])


class UserCreate(BaseModel):
    username: str = Field(..., min_length=1, max_length=60)
    email: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=1)
    name: str | None = None
    roles: list[str] = Field(default_factory=lambda: ["subscriber"])
    url: str = ""
    description: str = ""


class UserUpdate(BaseModel):
    email: str | None = None
    password: str | None = None
    name: str | None = None
    roles: list[str] | None = None
    url: str | None = None
    description: str | None = None


def _get_user_role(db: Session, user_id: int) -> str:
    meta = db.execute(
        select(WPUserMeta).where(
            WPUserMeta.user_id == user_id,
            WPUserMeta.meta_key == "wp_capabilities",
        )
    ).scalar_one_or_none()
    if meta and meta.meta_value in ROLE_CAPABILITIES:
        return meta.meta_value
    return "subscriber"


def _serialize_user(db: Session, user: WPUser, *, include_private: bool = False) -> dict[str, Any]:
    role = _get_user_role(db, user.id)
    data: dict[str, Any] = {
        "id": user.id,
        "name": user.display_name or user.user_login,
        "url": user.user_url or "",
        "description": "",
        "link": f"/author/{user.user_nicename}/",
        "slug": user.user_nicename,
        "roles": [role],
    }
    if include_private:
        data["username"] = user.user_login
        data["email"] = user.user_email
        data["capabilities"] = {cap: True for cap in sorted(ROLE_CAPABILITIES.get(role, set()))}
    return apply_filters("rest_prepare_user", data, user)


@router.get("")
def list_users(
    response: Response,
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    _principal: AuthPrincipal = Depends(require_capability("list_users")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    total = db.execute(select(func.count()).select_from(WPUser)).scalar_one()
    offset = (page - 1) * per_page
    rows = (
        db.execute(select(WPUser).order_by(WPUser.id.asc()).offset(offset).limit(per_page))
        .scalars()
        .all()
    )
    apply_wp_pagination_headers(response, total=total, page=page, per_page=per_page, base_url="/wp-json/wp/v2/users")
    include_private = True
    return [_serialize_user(db, u, include_private=include_private) for u in rows]


@router.post("", status_code=201)
def create_user(
    body: UserCreate,
    _principal: AuthPrincipal = Depends(
        require_capability(
            "create_users",
            unauth_code="rest_cannot_create_user",
            unauth_message="Sorry, you are not allowed to create new users.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    existing_login = db.execute(select(WPUser).where(WPUser.user_login == body.username)).scalar_one_or_none()
    if existing_login is not None:
        raise WPError("existing_user_login", "Sorry, that username already exists!", status=400)

    existing_email = db.execute(select(WPUser).where(WPUser.user_email == body.email)).scalar_one_or_none()
    if existing_email is not None:
        raise WPError("existing_user_email", "Sorry, that email address is already used!", status=400)

    role = body.roles[0] if body.roles else "subscriber"
    if role not in ROLE_CAPABILITIES:
        raise WPError("rest_user_invalid_role", f"Invalid role: {role}", status=400)

    nicename = body.username.lower().replace(" ", "-")[:50]
    user = WPUser(
        user_login=body.username,
        user_pass=hash_password(body.password),
        user_nicename=nicename,
        user_email=body.email,
        user_url=body.url,
        user_registered=datetime.now(timezone.utc),
        display_name=body.name or body.username,
    )
    db.add(user)
    db.flush()
    db.add(WPUserMeta(user_id=user.id, meta_key="wp_capabilities", meta_value=role))
    db.commit()
    db.refresh(user)
    do_action("user_register", user.id)
    return _serialize_user(db, user, include_private=True)


@router.get("/me")
def get_me(
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = db.get(WPUser, principal.user_id)
    if user is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)
    data = _serialize_user(db, user, include_private=True)
    data["auth_method"] = principal.auth_method
    return data


@router.post("/me")
@router.patch("/me")
def update_me(
    body: UserUpdate,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _update_user_record(db, principal.user_id, body, principal)


@router.get("/{user_id}")
def get_user(
    user_id: int,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = db.get(WPUser, user_id)
    if user is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)
    include_private = principal is not None and (principal.user_id == user_id or principal.has_cap("list_users"))
    return _serialize_user(db, user, include_private=include_private)


@router.post("/{user_id}")
@router.patch("/{user_id}")
def update_user(
    user_id: int,
    body: UserUpdate,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if principal.user_id != user_id and not principal.has_cap("edit_users"):
        raise WPError("rest_cannot_edit", "Sorry, you are not allowed to edit this user.", status=403)
    return _update_user_record(db, user_id, body, principal)


def _update_user_record(
    db: Session,
    user_id: int,
    body: UserUpdate,
    principal: AuthPrincipal,
) -> dict[str, Any]:
    user = db.get(WPUser, user_id)
    if user is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)

    if body.email is not None:
        dup = db.execute(
            select(WPUser).where(WPUser.user_email == body.email, WPUser.id != user_id)
        ).scalar_one_or_none()
        if dup is not None:
            raise WPError("existing_user_email", "Sorry, that email address is already used!", status=400)
        user.user_email = body.email
    if body.password is not None:
        user.user_pass = hash_password(body.password)
    if body.name is not None:
        user.display_name = body.name
    if body.url is not None:
        user.user_url = body.url
    if body.roles is not None:
        if not principal.has_cap("promote_users"):
            raise WPError("rest_cannot_edit_roles", "Sorry, you are not allowed to give users that role.", status=403)
        role = body.roles[0] if body.roles else "subscriber"
        if role not in ROLE_CAPABILITIES:
            raise WPError("rest_user_invalid_role", f"Invalid role: {role}", status=400)
        meta = db.execute(
            select(WPUserMeta).where(
                WPUserMeta.user_id == user_id,
                WPUserMeta.meta_key == "wp_capabilities",
            )
        ).scalar_one_or_none()
        if meta is None:
            db.add(WPUserMeta(user_id=user_id, meta_key="wp_capabilities", meta_value=role))
        else:
            meta.meta_value = role

    db.commit()
    db.refresh(user)
    do_action("profile_update", user.id)
    data = _serialize_user(db, user, include_private=True)
    data["auth_method"] = principal.auth_method
    return data


@router.delete("/{user_id}")
def delete_user(
    user_id: int,
    force: bool = Query(False),
    reassign: int | None = Query(None),
    principal: AuthPrincipal = Depends(
        require_capability(
            "delete_users",
            unauth_code="rest_cannot_delete",
            unauth_message="Sorry, you are not allowed to delete this user.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not force:
        raise WPError("rest_trash_not_supported", "Users do not support trashing. Set 'force=true' to delete.", status=501)
    user = db.get(WPUser, user_id)
    if user is None:
        raise WPError("rest_user_invalid_id", "Invalid user ID.", status=404)
    if user_id == principal.user_id:
        raise WPError("rest_cannot_delete", "Sorry, you are not allowed to delete your own user.", status=400)

    previous = _serialize_user(db, user, include_private=True)
    if reassign is not None:
        if db.get(WPUser, reassign) is None:
            raise WPError("rest_user_invalid_reassign", "Invalid reassign user ID.", status=400)
        db.execute(update(WPPost).where(WPPost.post_author == user_id).values(post_author=reassign))

    db.query(WPUserMeta).filter(WPUserMeta.user_id == user_id).delete()
    db.delete(user)
    db.commit()
    do_action("deleted_user", user_id, reassign)
    return {"deleted": True, "previous": previous}
