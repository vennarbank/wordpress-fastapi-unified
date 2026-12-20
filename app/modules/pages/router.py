from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, get_optional_principal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hooks import apply_filters, do_action
from app.core.models import WPPost
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2", tags=["pages"])

BUILTIN_POST_TYPES: dict[str, dict[str, Any]] = {
    "post": {"name": "Posts", "slug": "post", "hierarchical": False, "rest_base": "posts", "rest_namespace": "wp/v2"},
    "page": {"name": "Pages", "slug": "page", "hierarchical": True, "rest_base": "pages", "rest_namespace": "wp/v2"},
    "attachment": {"name": "Media", "slug": "attachment", "hierarchical": False, "rest_base": "media", "rest_namespace": "wp/v2"},
    "wp_block": {"name": "Patterns", "slug": "wp_block", "hierarchical": False, "rest_base": "blocks", "rest_namespace": "wp/v2"},
    "nav_menu_item": {"name": "Navigation Menu Items", "slug": "nav_menu_item", "hierarchical": False, "rest_base": "menu-items", "rest_namespace": "wp/v2"},
}

BUILTIN_STATUSES: dict[str, dict[str, Any]] = {
    "publish": {"name": "Published", "public": True, "queryable": True, "slug": "publish"},
    "future": {"name": "Scheduled", "public": False, "queryable": False, "slug": "future"},
    "draft": {"name": "Draft", "public": False, "queryable": False, "slug": "draft"},
    "pending": {"name": "Pending", "public": False, "queryable": False, "slug": "pending"},
    "private": {"name": "Private", "public": False, "queryable": False, "slug": "private"},
}


class PageCreate(BaseModel):
    title: str = Field(..., min_length=1)
    content: str = ""
    excerpt: str = ""
    status: str = "draft"
    slug: str | None = None
    parent: int = 0
    menu_order: int = 0


class PageUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    excerpt: str | None = None
    status: str | None = None
    slug: str | None = None
    parent: int | None = None
    menu_order: int | None = None


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return s or "page"


def _serialize_page(post: WPPost) -> dict[str, Any]:
    data = {
        "id": post.id,
        "date": post.post_date.isoformat() if post.post_date else "",
        "slug": post.post_name,
        "status": post.post_status,
        "type": "page",
        "link": f"/?page_id={post.id}",
        "title": {"rendered": post.post_title},
        "content": {"rendered": post.post_content, "protected": False},
        "excerpt": {"rendered": post.post_excerpt, "protected": False},
        "author": post.post_author,
        "parent": post.post_parent,
        "menu_order": post.menu_order,
    }
    return apply_filters("rest_prepare_page", data, post)


@router.get("/types")
def list_types() -> dict[str, dict[str, Any]]:
    return BUILTIN_POST_TYPES


@router.get("/types/{post_type}")
def get_type(post_type: str) -> dict[str, Any]:
    if post_type not in BUILTIN_POST_TYPES:
        raise WPError("rest_type_invalid", "Invalid post type.", status=404)
    return BUILTIN_POST_TYPES[post_type]


@router.get("/statuses")
def list_statuses() -> dict[str, dict[str, Any]]:
    return BUILTIN_STATUSES


@router.get("/statuses/{status_slug}")
def get_status(status_slug: str) -> dict[str, Any]:
    if status_slug not in BUILTIN_STATUSES:
        raise WPError("rest_status_invalid", "Invalid status.", status=404)
    return BUILTIN_STATUSES[status_slug]


@router.get("/pages")
def list_pages(
    response: Response,
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    parent: int | None = Query(None),
    status: str | None = Query(None),
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(WPPost).where(WPPost.post_type == "page")
    count_stmt = select(func.count()).select_from(WPPost).where(WPPost.post_type == "page")

    if principal is None or not principal.has_cap("edit_pages"):
        stmt = stmt.where(WPPost.post_status == "publish")
        count_stmt = count_stmt.where(WPPost.post_status == "publish")
    elif status:
        stmt = stmt.where(WPPost.post_status == status)
        count_stmt = count_stmt.where(WPPost.post_status == status)

    if parent is not None:
        stmt = stmt.where(WPPost.post_parent == parent)
        count_stmt = count_stmt.where(WPPost.post_parent == parent)

    total = db.execute(count_stmt).scalar_one()
    rows = (
        db.execute(
            stmt.order_by(WPPost.menu_order.asc(), WPPost.id.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        .scalars()
        .all()
    )
    apply_wp_pagination_headers(response, total=total, page=page, per_page=per_page, base_url="/wp-json/wp/v2/pages")
    return [_serialize_page(r) for r in rows]


@router.post("/pages", status_code=201)
def create_page(
    body: PageCreate,
    principal: AuthPrincipal = Depends(
        require_capability(
            "edit_pages",
            unauth_code="rest_cannot_create",
            unauth_message="Sorry, you are not allowed to create pages as this user.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    page_obj = WPPost(
        post_author=principal.user_id,
        post_date=now,
        post_date_gmt=now,
        post_content=body.content,
        post_title=body.title,
        post_excerpt=body.excerpt,
        post_status=body.status,
        post_name=_slugify(body.slug or body.title),
        post_modified=now,
        post_modified_gmt=now,
        post_parent=body.parent,
        menu_order=body.menu_order,
        post_type="page",
    )
    db.add(page_obj)
    db.commit()
    db.refresh(page_obj)
    do_action("save_post_page", page_obj.id)
    return _serialize_page(page_obj)


@router.get("/pages/{page_id}")
def get_page(
    page_id: int,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    item = db.get(WPPost, page_id)
    if item is None or item.post_type != "page":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if item.post_status != "publish" and (principal is None or not principal.has_cap("edit_pages")):
        raise WPError("rest_forbidden", "Sorry, you are not allowed to view this page.", status=403)
    return _serialize_page(item)


@router.post("/pages/{page_id}")
@router.patch("/pages/{page_id}")
def update_page(
    page_id: int,
    body: PageUpdate,
    _principal: AuthPrincipal = Depends(require_capability("edit_pages")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    item = db.get(WPPost, page_id)
    if item is None or item.post_type != "page":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if body.title is not None:
        item.post_title = body.title
    if body.content is not None:
        item.post_content = body.content
    if body.excerpt is not None:
        item.post_excerpt = body.excerpt
    if body.status is not None:
        item.post_status = body.status
    if body.slug is not None:
        item.post_name = _slugify(body.slug)
    if body.parent is not None:
        item.post_parent = body.parent
    if body.menu_order is not None:
        item.menu_order = body.menu_order
    item.post_modified = datetime.now(timezone.utc)
    item.post_modified_gmt = item.post_modified
    db.commit()
    db.refresh(item)
    return _serialize_page(item)


@router.delete("/pages/{page_id}")
def delete_page(
    page_id: int,
    force: bool = Query(False),
    _principal: AuthPrincipal = Depends(require_capability("edit_pages")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    item = db.get(WPPost, page_id)
    if item is None or item.post_type != "page":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    previous = _serialize_page(item)
    if force:
        db.delete(item)
        db.commit()
        return {"deleted": True, "previous": previous}
    item.post_status = "trash"
    db.commit()
    db.refresh(item)
    return _serialize_page(item)


@router.get("/posts/{post_id}/revisions")
def list_post_revisions(
    post_id: int,
    _principal: AuthPrincipal = Depends(require_capability("edit_posts")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    parent = db.get(WPPost, post_id)
    if parent is None:
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    rows = (
        db.execute(
            select(WPPost)
            .where(WPPost.post_type == "revision", WPPost.post_parent == post_id)
            .order_by(WPPost.id.desc())
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": r.id,
            "author": r.post_author,
            "date": r.post_date.isoformat() if r.post_date else "",
            "parent": r.post_parent,
            "title": {"rendered": r.post_title},
            "content": {"rendered": r.post_content},
        }
        for r in rows
    ]
