from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import (
    AuthPrincipal,
    get_optional_principal,
    require_capability,
)
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hooks import apply_filters, do_action
from app.core.models import WPComment, WPOption, WPPost, WPTerm, WPTermTaxonomy, WPUser
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2", tags=["rest_api"])

SLUG_RE = re.compile(r"^[a-z0-9-]+$")


class PostCreate(BaseModel):
    title: str = ""
    content: str = ""
    excerpt: str = ""
    status: str = Field(default="draft", pattern="^(publish|draft|pending|private|trash)$")
    slug: str | None = None


class PostUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    excerpt: str | None = None
    status: str | None = Field(default=None, pattern="^(publish|draft|pending|private|trash)$")
    slug: str | None = None


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = None
    description: str = ""


class CommentCreate(BaseModel):
    post: int
    content: str = Field(min_length=1)
    author_name: str = ""
    author_email: str = ""


class OptionUpdate(BaseModel):
    value: Any


def _serialize_post(post: WPPost) -> dict[str, Any]:
    return {
        "id": post.id,
        "slug": post.post_name,
        "status": post.post_status,
        "type": post.post_type,
        "title": {"rendered": apply_filters("the_title", post.post_title)},
        "content": {"rendered": apply_filters("the_content", post.post_content)},
        "excerpt": {"rendered": post.post_excerpt},
        "author": post.post_author,
        "date": post.post_date.isoformat() if post.post_date else None,
        "modified": post.post_modified.isoformat() if post.post_modified else None,
    }


def _list_posts_by_type(
    post_type: str,
    request: Request,
    response: Response,
    page: int,
    per_page: int,
    status: str | None,
    principal: AuthPrincipal | None,
    db: Session,
) -> list[dict[str, Any]]:
    stmt = select(WPPost).where(WPPost.post_type == post_type)
    if principal is None:
        stmt = stmt.where(WPPost.post_status == "publish")
    elif status:
        stmt = stmt.where(WPPost.post_status == status)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(
        stmt.order_by(WPPost.id.desc()).offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()
    apply_wp_pagination_headers(
        response,
        total=total,
        per_page=per_page,
        page=page,
        base_url=str(request.url).split("?")[0],
    )
    return [_serialize_post(r) for r in rows]


@router.get("/posts")
def list_posts(
    request: Request,
    response: Response,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=10, ge=1, le=100),
    status: str | None = None,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_posts_by_type("post", request, response, page, per_page, status, principal, db)


@router.post("/posts", status_code=201)
def create_post(
    body: PostCreate,
    principal: AuthPrincipal = Depends(
        require_capability(
            "edit_posts",
            unauth_code="rest_cannot_create",
            unauth_message="Sorry, you are not allowed to create posts as this user.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    slug = body.slug or re.sub(r"[^a-z0-9-]+", "-", body.title.lower()).strip("-") or "post"
    post = WPPost(
        post_author=principal.user_id,
        post_title=body.title,
        post_content=body.content,
        post_excerpt=body.excerpt,
        post_status=body.status,
        post_name=slug,
        post_type="post",
    )
    db.add(post)
    db.commit()
    db.refresh(post)
    do_action("save_post", post.id, post)
    return _serialize_post(post)


@router.get("/posts/{post_id}")
def get_post(
    post_id: int,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(select(WPPost).where(WPPost.id == post_id, WPPost.post_type == "post")).scalar_one_or_none()
    if post is None:
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if post.post_status != "publish" and principal is None:
        raise WPError("rest_forbidden", "Sorry, you are not allowed to read this post.", status=401)
    return _serialize_post(post)


@router.patch("/posts/{post_id}")
def update_post(
    post_id: int,
    body: PostUpdate,
    principal: AuthPrincipal = Depends(
        require_capability(
            "edit_posts",
            unauth_code="rest_cannot_create",
            unauth_message="Sorry, you are not allowed to create posts as this user.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(select(WPPost).where(WPPost.id == post_id, WPPost.post_type == "post")).scalar_one_or_none()
    if post is None:
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if post.post_author != principal.user_id and not principal.has_cap("edit_others_posts"):
        raise WPError("rest_cannot_edit", "Sorry, you are not allowed to edit this post.", status=403)
    if body.title is not None:
        post.post_title = body.title
    if body.content is not None:
        post.post_content = body.content
    if body.excerpt is not None:
        post.post_excerpt = body.excerpt
    if body.status is not None:
        post.post_status = body.status
    if body.slug is not None:
        post.post_name = body.slug
    db.commit()
    db.refresh(post)
    return _serialize_post(post)


@router.delete("/posts/{post_id}")
def delete_post(
    post_id: int,
    force: bool = False,
    principal: AuthPrincipal = Depends(require_capability("delete_posts")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(select(WPPost).where(WPPost.id == post_id, WPPost.post_type == "post")).scalar_one_or_none()
    if post is None:
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if post.post_author != principal.user_id and not principal.has_cap("edit_others_posts"):
        raise WPError("rest_cannot_delete", "Sorry, you are not allowed to delete this post.", status=403)
    data = _serialize_post(post)
    if force:
        db.delete(post)
        db.commit()
        return {"deleted": True, "previous": data}
    post.post_status = "trash"
    db.commit()
    db.refresh(post)
    return _serialize_post(post)


@router.get("/pages")
def list_pages(
    request: Request,
    response: Response,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=10, ge=1, le=100),
    status: str | None = None,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_posts_by_type("page", request, response, page, per_page, status, principal, db)


@router.get("/categories")
def list_categories(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.taxonomy == "category")
        .order_by(WPTerm.term_id.asc())
    ).all()
    return [
        {
            "id": term.term_id,
            "name": term.name,
            "slug": term.slug,
            "description": tax.description,
            "count": tax.count,
            "taxonomy": tax.taxonomy,
        }
        for term, tax in rows
    ]


@router.post("/categories", status_code=201)
def create_category(
    body: CategoryCreate,
    _principal: AuthPrincipal = Depends(require_capability("manage_categories")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    slug = (body.slug or re.sub(r"[^a-z0-9-]+", "-", body.name.lower()).strip("-")).lower()
    if not SLUG_RE.fullmatch(slug):
        raise WPError("rest_invalid_slug", "Category slug may only contain lowercase letters, numbers, and hyphens.", status=400)
    term = WPTerm(name=body.name, slug=slug)
    db.add(term)
    db.flush()
    tax = WPTermTaxonomy(term_id=term.term_id, taxonomy="category", description=body.description)
    db.add(tax)
    db.commit()
    return {"id": term.term_id, "name": term.name, "slug": term.slug, "description": tax.description, "taxonomy": "category"}


@router.get("/comments")
def list_comments(post: int | None = None, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    stmt = select(WPComment)
    if post is not None:
        stmt = stmt.where(WPComment.comment_post_id == post)
    rows = db.execute(stmt.order_by(WPComment.comment_id.asc())).scalars().all()
    return [
        {
            "id": c.comment_id,
            "post": c.comment_post_id,
            "author_name": c.comment_author,
            "content": {"rendered": c.comment_content},
            "status": "approved" if c.comment_approved == "1" else "hold",
        }
        for c in rows
    ]


@router.post("/comments", status_code=201)
def create_comment(
    body: CommentCreate,
    principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    comment = WPComment(
        comment_post_id=body.post,
        comment_content=body.content,
        comment_author=principal.username if principal else body.author_name,
        comment_author_email=body.author_email,
        user_id=principal.user_id if principal else 0,
        comment_approved="1" if principal else "0",
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return {
        "id": comment.comment_id,
        "post": comment.comment_post_id,
        "author_name": comment.comment_author,
        "content": {"rendered": comment.comment_content},
        "status": "approved" if comment.comment_approved == "1" else "hold",
    }


@router.get("/users")
def list_users(
    _principal: AuthPrincipal = Depends(require_capability("list_users")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(select(WPUser).order_by(WPUser.id.asc())).scalars().all()
    return [{"id": u.id, "username": u.user_login, "name": u.display_name, "email": u.user_email} for u in rows]


@router.get("/options")
def list_options(
    _principal: AuthPrincipal = Depends(require_capability("manage_options")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    rows = db.execute(select(WPOption).order_by(WPOption.option_name.asc())).scalars().all()
    return {r.option_name: r.option_value for r in rows}


@router.put("/options/{option_name}")
def set_option(
    option_name: str,
    body: OptionUpdate,
    _principal: AuthPrincipal = Depends(require_capability("manage_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    opt = db.execute(select(WPOption).where(WPOption.option_name == option_name)).scalar_one_or_none()
    val_str = str(body.value)
    if opt is None:
        opt = WPOption(option_name=option_name, option_value=val_str)
        db.add(opt)
    else:
        opt.option_value = val_str
    db.commit()
    return {"option_name": option_name, "option_value": val_str}
