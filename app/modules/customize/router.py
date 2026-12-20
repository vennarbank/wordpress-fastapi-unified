from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPOption, WPPost

router = APIRouter(prefix="/wp-json/wp/v2/customize", tags=["customize"])

THEME_MODS_OPTION = "theme_mods_default"


class ChangesetCreate(BaseModel):
    changeset_uuid: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    status: str = Field(default="auto-draft", pattern="^(auto-draft|draft|publish)$")


def _load_theme_mods(db: Session) -> dict[str, Any]:
    row = db.execute(select(WPOption).where(WPOption.option_name == THEME_MODS_OPTION)).scalar_one_or_none()
    return json.loads(row.option_value) if row and row.option_value else {}


def _save_theme_mods(db: Session, mods: dict[str, Any]) -> None:
    row = db.execute(select(WPOption).where(WPOption.option_name == THEME_MODS_OPTION)).scalar_one_or_none()
    encoded = json.dumps(mods)
    if row is None:
        db.add(WPOption(option_name=THEME_MODS_OPTION, option_value=encoded))
    else:
        row.option_value = encoded
    db.commit()


@router.get("/settings")
def get_customizer_settings(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return {"settings": _load_theme_mods(db)}


@router.post("/changesets", status_code=201)
def create_changeset(
    body: ChangesetCreate,
    principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cs_uuid = body.changeset_uuid or str(uuid.uuid4())
    try:
        uuid.UUID(cs_uuid)
    except ValueError as exc:
        raise WPError("invalid_customize_changeset_uuid", "Invalid changeset UUID.", status=400) from exc

    post = WPPost(
        post_author=principal.user_id,
        post_title=cs_uuid,
        post_name=cs_uuid,
        post_content=json.dumps(body.settings),
        post_status=body.status,
        post_type="customize_changeset",
    )
    db.add(post)
    db.commit()
    db.refresh(post)
    if body.status == "publish":
        mods = _load_theme_mods(db)
        mods.update(body.settings)
        _save_theme_mods(db, mods)
    return {
        "id": post.id,
        "uuid": cs_uuid,
        "status": post.post_status,
        "settings": body.settings,
    }


@router.get("/changesets/{cs_uuid}")
def get_changeset(
    cs_uuid: str,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(
        select(WPPost).where(WPPost.post_type == "customize_changeset", WPPost.post_name == cs_uuid)
    ).scalar_one_or_none()
    if post is None:
        raise WPError("rest_changeset_not_found", "Changeset not found.", status=404)
    return {
        "id": post.id,
        "uuid": post.post_name,
        "status": post.post_status,
        "settings": json.loads(post.post_content or "{}"),
    }
