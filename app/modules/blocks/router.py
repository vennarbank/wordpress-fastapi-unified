from __future__ import annotations

import html
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, get_optional_principal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hooks import apply_filters
from app.core.models import WPPost

router = APIRouter(prefix="/wp-json/wp/v2", tags=["blocks"])

DEFAULT_PATTERNS: list[dict[str, Any]] = [
    {
        "name": "core/hero-banner",
        "title": "Hero Banner",
        "content": "<!-- wp:heading --><h1>Welcome</h1><!-- /wp:heading -->",
        "categories": ["featured"],
    },
]


class BlockCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = ""
    status: str = Field(default="publish", pattern="^(publish|draft)$")


class BlockRenderRequest(BaseModel):
    attributes: dict[str, Any] = Field(default_factory=dict)
    context: str = "view"


def _serialize_block(post: WPPost) -> dict[str, Any]:
    return {
        "id": post.id,
        "slug": post.post_name,
        "status": post.post_status,
        "type": "wp_block",
        "title": {"raw": post.post_title},
        "content": {"raw": post.post_content},
    }


@router.get("/blocks")
def list_blocks(
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(WPPost).where(WPPost.post_type == "wp_block")
    if principal is None:
        stmt = stmt.where(WPPost.post_status == "publish")
    rows = db.execute(stmt.order_by(WPPost.id.desc())).scalars().all()
    return [_serialize_block(r) for r in rows]


@router.post("/blocks", status_code=201)
def create_block(
    body: BlockCreate,
    principal: AuthPrincipal = Depends(require_capability("edit_posts")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    slug = re.sub(r"[^a-z0-9-]+", "-", body.title.lower()).strip("-") or "block"
    post = WPPost(
        post_author=principal.user_id,
        post_title=body.title,
        post_name=slug,
        post_content=body.content,
        post_status=body.status,
        post_type="wp_block",
    )
    db.add(post)
    db.commit()
    db.refresh(post)
    return _serialize_block(post)


@router.get("/blocks/{block_id}")
def get_block(
    block_id: int,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(select(WPPost).where(WPPost.id == block_id, WPPost.post_type == "wp_block")).scalar_one_or_none()
    if post is None:
        raise WPError("rest_post_invalid_id", "Invalid block ID.", status=404)
    if post.post_status != "publish" and principal is None:
        raise WPError("rest_forbidden", "Sorry, you are not allowed to read this block.", status=401)
    return _serialize_block(post)


@router.get("/block-patterns/patterns")
def list_block_patterns() -> list[dict[str, Any]]:
    return DEFAULT_PATTERNS


@router.post("/block-renderer/{block_name:path}")
def render_block(
    block_name: str,
    body: BlockRenderRequest,
    _principal: AuthPrincipal = Depends(require_capability("edit_posts")),
) -> dict[str, str]:
    safe_name = html.escape(block_name)
    text = html.escape(str(body.attributes.get("content", "")))
    rendered = f'<div class="wp-block-{safe_name.replace("/", "-")}">{text}</div>'
    return {"rendered": apply_filters("render_block", rendered, block_name, body.attributes)}
