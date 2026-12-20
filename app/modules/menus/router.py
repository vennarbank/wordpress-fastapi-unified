from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPPost, WPPostMeta, WPTerm, WPTermRelationship, WPTermTaxonomy

router = APIRouter(prefix="/wp-json/wp/v2", tags=["menus"])

MENU_LOCATIONS: dict[str, dict[str, Any]] = {
    "primary": {"name": "primary", "description": "Primary Menu", "menu": 0},
    "footer": {"name": "footer", "description": "Footer Menu", "menu": 0},
}


class MenuCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str | None = None
    description: str = ""
    locations: list[str] = Field(default_factory=list)


class MenuItemCreate(BaseModel):
    title: str = Field(..., min_length=1)
    url: str = "#"
    menus: int = Field(..., ge=1)
    parent: int = 0
    menu_order: int = 1
    type: str = "custom"


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return s or "menu"


def _serialize_menu(term: WPTerm, tt: WPTermTaxonomy) -> dict[str, Any]:
    return {
        "id": tt.term_taxonomy_id,
        "description": tt.description,
        "name": term.name,
        "slug": term.slug,
        "meta": [],
        "locations": [loc for loc, cfg in MENU_LOCATIONS.items() if cfg["menu"] == tt.term_taxonomy_id],
    }


def _serialize_menu_item(db: Session, post: WPPost) -> dict[str, Any]:
    url_meta = db.execute(
        select(WPPostMeta).where(WPPostMeta.post_id == post.id, WPPostMeta.meta_key == "_menu_item_url")
    ).scalar_one_or_none()
    type_meta = db.execute(
        select(WPPostMeta).where(WPPostMeta.post_id == post.id, WPPostMeta.meta_key == "_menu_item_type")
    ).scalar_one_or_none()
    rel = db.execute(
        select(WPTermRelationship).where(WPTermRelationship.object_id == post.id)
    ).scalar_one_or_none()
    return {
        "id": post.id,
        "title": {"rendered": post.post_title},
        "status": post.post_status,
        "url": url_meta.meta_value if url_meta else "#",
        "type": type_meta.meta_value if type_meta else "custom",
        "parent": post.post_parent,
        "menu_order": post.menu_order,
        "menus": rel.term_taxonomy_id if rel else 0,
    }


@router.get("/menus")
def list_menus(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.taxonomy == "nav_menu")
        .order_by(WPTermTaxonomy.term_taxonomy_id.asc())
    ).all()
    return [_serialize_menu(term, tt) for term, tt in rows]


@router.post("/menus", status_code=201)
def create_menu(
    body: MenuCreate,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    slug = _slugify(body.slug or body.name)
    term = WPTerm(name=body.name, slug=slug)
    db.add(term)
    db.flush()
    tt = WPTermTaxonomy(term_id=term.term_id, taxonomy="nav_menu", description=body.description, parent=0, count=0)
    db.add(tt)
    db.commit()
    db.refresh(term)
    db.refresh(tt)
    for loc in body.locations:
        if loc in MENU_LOCATIONS:
            MENU_LOCATIONS[loc]["menu"] = tt.term_taxonomy_id
    return _serialize_menu(term, tt)


@router.get("/menus/{menu_id}")
def get_menu(
    menu_id: int,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.term_taxonomy_id == menu_id, WPTermTaxonomy.taxonomy == "nav_menu")
    ).first()
    if row is None:
        raise WPError("rest_term_invalid", "Term does not exist.", status=404)
    return _serialize_menu(row[0], row[1])


@router.delete("/menus/{menu_id}")
def delete_menu(
    menu_id: int,
    force: bool = Query(False),
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not force:
        raise WPError("rest_trash_not_supported", "Menus do not support trashing. Set 'force=true' to delete.", status=501)
    row = db.execute(
        select(WPTerm, WPTermTaxonomy)
        .join(WPTermTaxonomy, WPTerm.term_id == WPTermTaxonomy.term_id)
        .where(WPTermTaxonomy.term_taxonomy_id == menu_id, WPTermTaxonomy.taxonomy == "nav_menu")
    ).first()
    if row is None:
        raise WPError("rest_term_invalid", "Term does not exist.", status=404)
    term, tt = row
    previous = _serialize_menu(term, tt)
    db.query(WPTermRelationship).filter(WPTermRelationship.term_taxonomy_id == menu_id).delete()
    db.delete(tt)
    db.delete(term)
    db.commit()
    return {"deleted": True, "previous": previous}


@router.get("/menu-items")
def list_menu_items(
    menus: int | None = Query(None),
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(WPPost).where(WPPost.post_type == "nav_menu_item")
    if menus is not None:
        stmt = stmt.join(WPTermRelationship, WPPost.id == WPTermRelationship.object_id).where(
            WPTermRelationship.term_taxonomy_id == menus
        )
    rows = db.execute(stmt.order_by(WPPost.menu_order.asc(), WPPost.id.asc())).scalars().all()
    return [_serialize_menu_item(db, r) for r in rows]


@router.post("/menu-items", status_code=201)
def create_menu_item(
    body: MenuItemCreate,
    principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    item = WPPost(
        post_author=principal.user_id,
        post_date=now,
        post_date_gmt=now,
        post_content="",
        post_title=body.title,
        post_excerpt="",
        post_status="publish",
        post_name=_slugify(body.title),
        post_modified=now,
        post_modified_gmt=now,
        post_parent=body.parent,
        menu_order=body.menu_order,
        post_type="nav_menu_item",
    )
    db.add(item)
    db.flush()
    db.add(WPPostMeta(post_id=item.id, meta_key="_menu_item_url", meta_value=body.url))
    db.add(WPPostMeta(post_id=item.id, meta_key="_menu_item_type", meta_value=body.type))
    db.add(WPTermRelationship(object_id=item.id, term_taxonomy_id=body.menus, term_order=body.menu_order))
    db.commit()
    db.refresh(item)
    return _serialize_menu_item(db, item)


@router.delete("/menu-items/{item_id}")
def delete_menu_item(
    item_id: int,
    force: bool = Query(False),
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not force:
        raise WPError("rest_trash_not_supported", "Menu items do not support trashing. Set 'force=true' to delete.", status=501)
    item = db.get(WPPost, item_id)
    if item is None or item.post_type != "nav_menu_item":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    previous = _serialize_menu_item(db, item)
    db.query(WPPostMeta).filter(WPPostMeta.post_id == item_id).delete()
    db.query(WPTermRelationship).filter(WPTermRelationship.object_id == item_id).delete()
    db.delete(item)
    db.commit()
    return {"deleted": True, "previous": previous}


@router.get("/menu-locations")
def list_menu_locations(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
) -> dict[str, dict[str, Any]]:
    return MENU_LOCATIONS


@router.get("/menu-locations/{location}")
def get_menu_location(
    location: str,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
) -> dict[str, Any]:
    if location not in MENU_LOCATIONS:
        raise WPError("rest_menu_location_invalid", "Invalid menu location.", status=404)
    return MENU_LOCATIONS[location]
