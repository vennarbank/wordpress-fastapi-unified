from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPTerm, WPTermRelationship, WPTermTaxonomy
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2", tags=["taxonomies"])

BUILTIN_TAXONOMIES: dict[str, dict[str, Any]] = {
    "category": {
        "name": "Categories",
        "slug": "category",
        "description": "",
        "types": ["post"],
        "hierarchical": True,
        "rest_base": "categories",
        "rest_namespace": "wp/v2",
    },
    "post_tag": {
        "name": "Tags",
        "slug": "post_tag",
        "description": "",
        "types": ["post"],
        "hierarchical": False,
        "rest_base": "tags",
        "rest_namespace": "wp/v2",
    },
    "nav_menu": {
        "name": "Navigation Menus",
        "slug": "nav_menu",
        "description": "",
        "types": ["nav_menu_item"],
        "hierarchical": False,
        "rest_base": "menus",
        "rest_namespace": "wp/v2",
    },
}


class TagCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str | None = None
    description: str = ""


class TagUpdate(BaseModel):
    name: str | None = None
    slug: str | None = None
    description: str | None = None


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return s or "term"


def _serialize_tag(term: WPTerm, tt: WPTermTaxonomy) -> dict[str, Any]:
    return {
        "id": tt.term_taxonomy_id,
        "count": tt.count,
        "description": tt.description,
        "link": f"/tag/{term.slug}/",
        "name": term.name,
        "slug": term.slug,
        "taxonomy": tt.taxonomy,
        "meta": [],
    }


@router.get("/taxonomies")
def list_taxonomies() -> dict[str, dict[str, Any]]:
    return BUILTIN_TAXONOMIES


@router.get("/taxonomies/{taxonomy}")
def get_taxonomy(taxonomy: str) -> dict[str, Any]:
    if taxonomy not in BUILTIN_TAXONOMIES:
        raise WPError("rest_taxonomy_invalid", "Invalid taxonomy.", status=404)
    return BUILTIN_TAXONOMIES[taxonomy]


@router.get("/tags")
def list_tags(
    response: Response,
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    total = db.execute(
        select(func.count()).select_from(WPTermTaxonomy).where(WPTermTaxonomy.taxonomy == "post_tag")
    ).scalar_one()
    rows = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.taxonomy == "post_tag")
        .order_by(WPTermTaxonomy.term_taxonomy_id.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    apply_wp_pagination_headers(response, total=total, page=page, per_page=per_page, base_url="/wp-json/wp/v2/tags")
    return [_serialize_tag(term, tt) for term, tt in rows]


@router.post("/tags", status_code=201)
def create_tag(
    body: TagCreate,
    _principal: AuthPrincipal = Depends(require_capability("manage_categories")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    slug = _slugify(body.slug or body.name)
    existing = db.execute(
        select(WPTerm)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.taxonomy == "post_tag", WPTerm.slug == slug)
    ).scalar_one_or_none()
    if existing is not None:
        raise WPError("term_exists", "A term with the name provided already exists with this parent.", status=400)

    term = WPTerm(name=body.name, slug=slug)
    db.add(term)
    db.flush()
    tt = WPTermTaxonomy(term_id=term.term_id, taxonomy="post_tag", description=body.description, parent=0, count=0)
    db.add(tt)
    db.commit()
    db.refresh(term)
    db.refresh(tt)
    return _serialize_tag(term, tt)


@router.get("/tags/{tag_id}")
def get_tag(tag_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.term_taxonomy_id == tag_id, WPTermTaxonomy.taxonomy == "post_tag")
    ).first()
    if row is None:
        raise WPError("rest_term_invalid", "Term does not exist.", status=404)
    return _serialize_tag(row[0], row[1])


@router.post("/tags/{tag_id}")
@router.patch("/tags/{tag_id}")
def update_tag(
    tag_id: int,
    body: TagUpdate,
    _principal: AuthPrincipal = Depends(require_capability("manage_categories")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.term_taxonomy_id == tag_id, WPTermTaxonomy.taxonomy == "post_tag")
    ).first()
    if row is None:
        raise WPError("rest_term_invalid", "Term does not exist.", status=404)
    term, tt = row
    if body.name is not None:
        term.name = body.name
    if body.slug is not None:
        term.slug = _slugify(body.slug)
    if body.description is not None:
        tt.description = body.description
    db.commit()
    db.refresh(term)
    db.refresh(tt)
    return _serialize_tag(term, tt)


@router.delete("/tags/{tag_id}")
def delete_tag(
    tag_id: int,
    force: bool = Query(False),
    _principal: AuthPrincipal = Depends(require_capability("manage_categories")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not force:
        raise WPError("rest_trash_not_supported", "Terms do not support trashing. Set 'force=true' to delete.", status=501)
    row = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.term_taxonomy_id == tag_id, WPTermTaxonomy.taxonomy == "post_tag")
    ).first()
    if row is None:
        raise WPError("rest_term_invalid", "Term does not exist.", status=404)
    term, tt = row
    previous = _serialize_tag(term, tt)
    db.query(WPTermRelationship).filter(WPTermRelationship.term_taxonomy_id == tag_id).delete()
    db.delete(tt)
    db.delete(term)
    db.commit()
    return {"deleted": True, "previous": previous}
