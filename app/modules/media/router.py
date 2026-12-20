from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, get_optional_principal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.hooks import apply_filters, do_action
from app.core.models import WPPost, WPPostMeta
from app.core.pagination import apply_wp_pagination_headers

router = APIRouter(prefix="/wp-json/wp/v2/media", tags=["media"])

UPLOAD_ROOT = Path(os.environ.get("WP_UPLOAD_DIR", "/tmp/wp_uploads"))


class MediaUpdate(BaseModel):
    title: str | None = None
    alt_text: str | None = None
    caption: str | None = None
    description: str | None = None
    post: int | None = None


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return s or "attachment"


def _serialize_media(db: Session, post: WPPost) -> dict[str, Any]:
    alt = db.execute(
        select(WPPostMeta).where(WPPostMeta.post_id == post.id, WPPostMeta.meta_key == "_wp_attachment_image_alt")
    ).scalar_one_or_none()
    attached = db.execute(
        select(WPPostMeta).where(WPPostMeta.post_id == post.id, WPPostMeta.meta_key == "_wp_attached_file")
    ).scalar_one_or_none()
    source_url = post.guid or (f"/wp-content/uploads/{attached.meta_value}" if attached else "")
    data = {
        "id": post.id,
        "date": post.post_date.isoformat() if post.post_date else "",
        "slug": post.post_name,
        "status": post.post_status,
        "type": "attachment",
        "link": f"/?attachment_id={post.id}",
        "title": {"rendered": post.post_title},
        "author": post.post_author,
        "caption": {"rendered": post.post_excerpt},
        "alt_text": alt.meta_value if alt else "",
        "media_type": "image" if (post.post_mime_type or "").startswith("image/") else "file",
        "mime_type": post.post_mime_type or "application/octet-stream",
        "media_details": {"file": attached.meta_value if attached else post.post_name},
        "post": post.post_parent or None,
        "source_url": source_url,
    }
    return apply_filters("rest_prepare_attachment", data, post)


@router.get("")
def list_media(
    response: Response,
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    mime_type: str | None = Query(None),
    _principal: AuthPrincipal | None = Depends(get_optional_principal),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(WPPost).where(WPPost.post_type == "attachment")
    count_stmt = select(func.count()).select_from(WPPost).where(WPPost.post_type == "attachment")
    if mime_type:
        stmt = stmt.where(WPPost.post_mime_type.like(f"{mime_type}%"))
        count_stmt = count_stmt.where(WPPost.post_mime_type.like(f"{mime_type}%"))

    total = db.execute(count_stmt).scalar_one()
    rows = db.execute(stmt.order_by(WPPost.id.desc()).offset((page - 1) * per_page).limit(per_page)).scalars().all()
    apply_wp_pagination_headers(response, total=total, page=page, per_page=per_page, base_url="/wp-json/wp/v2/media")
    return [_serialize_media(db, r) for r in rows]


@router.post("", status_code=201)
async def upload_media(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    alt_text: str = Form(""),
    caption: str = Form(""),
    post: int = Form(0),
    principal: AuthPrincipal = Depends(
        require_capability(
            "upload_files",
            unauth_code="rest_cannot_create",
            unauth_message="Sorry, you are not allowed to upload media.",
        )
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    safe_name = os.path.basename(file.filename or "upload.bin")
    content = await file.read()
    target = UPLOAD_ROOT / safe_name
    target.write_bytes(content)

    now = datetime.now(timezone.utc)
    attachment = WPPost(
        post_author=principal.user_id,
        post_date=now,
        post_date_gmt=now,
        post_content="",
        post_title=title or os.path.splitext(safe_name)[0],
        post_excerpt=caption,
        post_status="inherit",
        post_name=_slugify(os.path.splitext(safe_name)[0]),
        post_modified=now,
        post_modified_gmt=now,
        post_parent=post,
        guid=f"/wp-content/uploads/{safe_name}",
        post_type="attachment",
        post_mime_type=file.content_type or "application/octet-stream",
    )
    db.add(attachment)
    db.flush()
    db.add(WPPostMeta(post_id=attachment.id, meta_key="_wp_attached_file", meta_value=safe_name))
    if alt_text:
        db.add(WPPostMeta(post_id=attachment.id, meta_key="_wp_attachment_image_alt", meta_value=alt_text))
    db.commit()
    db.refresh(attachment)
    do_action("add_attachment", attachment.id)
    return _serialize_media(db, attachment)


@router.get("/{media_id}")
def get_media(media_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    item = db.get(WPPost, media_id)
    if item is None or item.post_type != "attachment":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    return _serialize_media(db, item)


@router.post("/{media_id}")
@router.patch("/{media_id}")
def update_media(
    media_id: int,
    body: MediaUpdate,
    _principal: AuthPrincipal = Depends(require_capability("upload_files")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    item = db.get(WPPost, media_id)
    if item is None or item.post_type != "attachment":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    if body.title is not None:
        item.post_title = body.title
    if body.caption is not None:
        item.post_excerpt = body.caption
    if body.description is not None:
        item.post_content = body.description
    if body.post is not None:
        item.post_parent = body.post
    if body.alt_text is not None:
        meta = db.execute(
            select(WPPostMeta).where(WPPostMeta.post_id == media_id, WPPostMeta.meta_key == "_wp_attachment_image_alt")
        ).scalar_one_or_none()
        if meta is None:
            db.add(WPPostMeta(post_id=media_id, meta_key="_wp_attachment_image_alt", meta_value=body.alt_text))
        else:
            meta.meta_value = body.alt_text
    item.post_modified = datetime.now(timezone.utc)
    item.post_modified_gmt = item.post_modified
    db.commit()
    db.refresh(item)
    return _serialize_media(db, item)


@router.delete("/{media_id}")
def delete_media(
    media_id: int,
    force: bool = Query(False),
    _principal: AuthPrincipal = Depends(require_capability("delete_posts")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not force:
        raise WPError("rest_trash_not_supported", "Attachments do not support trashing. Set 'force=true' to delete.", status=501)
    item = db.get(WPPost, media_id)
    if item is None or item.post_type != "attachment":
        raise WPError("rest_post_invalid_id", "Invalid post ID.", status=404)
    previous = _serialize_media(db, item)
    db.query(WPPostMeta).filter(WPPostMeta.post_id == media_id).delete()
    db.delete(item)
    db.commit()
    do_action("delete_attachment", media_id)
    return {"deleted": True, "previous": previous}
