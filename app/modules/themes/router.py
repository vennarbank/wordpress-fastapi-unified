from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPPost

router = APIRouter(prefix="/wp-json/wp/v2", tags=["themes"])

BUILTIN_THEMES: dict[str, dict[str, Any]] = {
    "twentytwentyfive": {
        "stylesheet": "twentytwentyfive",
        "template": "twentytwentyfive",
        "name": {"raw": "Twenty Twenty-Five", "rendered": "Twenty Twenty-Five"},
        "version": "1.0",
        "status": "active",
        "is_block_theme": True,
    }
}


class TemplateCreate(BaseModel):
    slug: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    content: str = ""
    theme: str = "twentytwentyfive"


class GlobalStylesUpdate(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
    styles: dict[str, Any] = Field(default_factory=dict)


@router.get("/themes")
def list_themes(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
) -> list[dict[str, Any]]:
    return list(BUILTIN_THEMES.values())


@router.get("/themes/{stylesheet}")
def get_theme(
    stylesheet: str,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
) -> dict[str, Any]:
    if stylesheet not in BUILTIN_THEMES:
        raise WPError("rest_theme_not_found", "Theme not found.", status=404)
    return BUILTIN_THEMES[stylesheet]


@router.get("/templates")
def list_templates(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(select(WPPost).where(WPPost.post_type == "wp_template").order_by(WPPost.id.asc())).scalars().all()
    return [
        {
            "id": f"twentytwentyfive//{r.post_name}",
            "wp_id": r.id,
            "slug": r.post_name,
            "title": {"rendered": r.post_title},
            "content": {"raw": r.post_content},
            "status": r.post_status,
            "type": "wp_template",
        }
        for r in rows
    ]


@router.post("/templates", status_code=201)
def create_template(
    body: TemplateCreate,
    principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    tpl = WPPost(
        post_author=principal.user_id,
        post_date=now,
        post_date_gmt=now,
        post_content=body.content,
        post_title=body.title,
        post_excerpt="",
        post_status="publish",
        post_name=body.slug,
        post_modified=now,
        post_modified_gmt=now,
        post_type="wp_template",
    )
    db.add(tpl)
    db.commit()
    db.refresh(tpl)
    return {
        "id": f"{body.theme}//{tpl.post_name}",
        "wp_id": tpl.id,
        "slug": tpl.post_name,
        "title": {"rendered": tpl.post_title},
        "content": {"raw": tpl.post_content},
        "status": tpl.post_status,
        "type": "wp_template",
    }


@router.get("/template-parts")
def list_template_parts(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(select(WPPost).where(WPPost.post_type == "wp_template_part").order_by(WPPost.id.asc())).scalars().all()
    return [
        {
            "id": f"twentytwentyfive//{r.post_name}",
            "wp_id": r.id,
            "slug": r.post_name,
            "title": {"rendered": r.post_title},
            "content": {"raw": r.post_content},
            "type": "wp_template_part",
        }
        for r in rows
    ]


@router.get("/global-styles/{styles_id}")
def get_global_styles(
    styles_id: int,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(WPPost, styles_id)
    if row is None or row.post_type != "wp_global_styles":
        return {"id": styles_id, "settings": {}, "styles": {}}
    payload = json.loads(row.post_content or "{}")
    return {"id": row.id, "settings": payload.get("settings", {}), "styles": payload.get("styles", {})}


@router.post("/global-styles/{styles_id}")
@router.patch("/global-styles/{styles_id}")
def update_global_styles(
    styles_id: int,
    body: GlobalStylesUpdate,
    principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    row = db.get(WPPost, styles_id)
    payload = json.dumps({"settings": body.settings, "styles": body.styles})
    if row is None or row.post_type != "wp_global_styles":
        row = WPPost(
            post_author=principal.user_id,
            post_date=now,
            post_date_gmt=now,
            post_content=payload,
            post_title="Custom Styles",
            post_excerpt="",
            post_status="publish",
            post_name="wp-global-styles-twentytwentyfive",
            post_modified=now,
            post_modified_gmt=now,
            post_type="wp_global_styles",
        )
        db.add(row)
    else:
        row.post_content = payload
        row.post_modified = now
        row.post_modified_gmt = now
    db.commit()
    db.refresh(row)
    return {"id": row.id, "settings": body.settings, "styles": body.styles}
