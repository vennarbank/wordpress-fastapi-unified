from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.models import WPPost
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2/search", tags=["search"])


def wp_query(
    db: Session,
    *,
    search: str = "",
    post_types: list[str] | None = None,
    post_status: str = "publish",
    page: int = 1,
    per_page: int = 10,
) -> tuple[list[WPPost], int]:
    types = post_types or ["post", "page"]
    stmt = select(WPPost).where(WPPost.post_type.in_(types), WPPost.post_status == post_status)
    count_stmt = select(func.count()).select_from(WPPost).where(
        WPPost.post_type.in_(types), WPPost.post_status == post_status
    )
    if search:
        pattern = f"%{search}%"
        cond = or_(WPPost.post_title.ilike(pattern), WPPost.post_content.ilike(pattern))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    total = db.execute(count_stmt).scalar_one()
    rows = (
        db.execute(stmt.order_by(WPPost.post_date.desc(), WPPost.id.desc()).offset((page - 1) * per_page).limit(per_page))
        .scalars()
        .all()
    )
    return list(rows), total


@router.get("")
def search_site(
    response: Response,
    search: str = Query(""),
    type: str = Query("post"),
    subtype: str = Query("any"),
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    subtypes = ["post", "page"] if subtype == "any" else [s.strip() for s in subtype.split(",") if s.strip()]
    rows, total = wp_query(db, search=search, post_types=subtypes, page=page, per_page=per_page)
    apply_wp_pagination_headers(response, total=total, page=page, per_page=per_page, base_url="/wp-json/wp/v2/search")
    return [
        {
            "id": r.id,
            "title": r.post_title,
            "url": f"/?p={r.id}" if r.post_type == "post" else f"/?page_id={r.id}",
            "type": type,
            "subtype": r.post_type,
        }
        for r in rows
    ]
