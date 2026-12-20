from __future__ import annotations

import html
import re
from typing import Any, Callable

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPPost

router = APIRouter(tags=["runtime"])

_SHORTCODES: dict[str, Callable[[dict[str, str], str], str]] = {}


def add_shortcode(tag: str, func: Callable[[dict[str, str], str], str]) -> None:
    _SHORTCODES[tag] = func


def do_shortcode(content: str) -> str:
    if "[" not in content:
        return content
    pattern = re.compile(r"\[([a-zA-Z0-9_-]+)([^\]]*)\](?:(.*?)\[/\1\])?", re.DOTALL)

    def _replace(match: re.Match[str]) -> str:
        tag = match.group(1)
        if tag not in _SHORTCODES:
            return match.group(0)
        attr_str = match.group(2) or ""
        inner = match.group(3) or ""
        attrs = dict(re.findall(r'([a-zA-Z0-9_-]+)=["\']([^"\']*)["\']', attr_str))
        return _SHORTCODES[tag](attrs, inner)

    return pattern.sub(_replace, content)


# Built-in default shortcodes
add_shortcode("caption", lambda attrs, inner: f'<figure class="wp-caption">{inner}</figure>')


@router.get("/wp-json/oembed/1.0/embed")
def oembed_embed(
    url: str = Query(...),
    maxwidth: int = Query(600, ge=100, le=2000),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    post = db.execute(
        select(WPPost).where(WPPost.post_type == "post", WPPost.post_status == "publish").order_by(WPPost.id.desc())
    ).scalars().first()
    title = post.post_title if post else "WordPress Unified"
    return {
        "version": "1.0",
        "provider_name": "WordPress Unified",
        "provider_url": "http://localhost:18080",
        "type": "rich",
        "width": maxwidth,
        "height": 338,
        "title": title,
        "html": f'<blockquote class="wp-embedded-content"><a href="{html.escape(url)}">{html.escape(title)}</a></blockquote>',
    }


@router.get("/feed/")
def rss_feed(db: Session = Depends(get_db)) -> Response:
    posts = (
        db.execute(
            select(WPPost)
            .where(WPPost.post_type == "post", WPPost.post_status == "publish")
            .order_by(WPPost.post_date.desc())
            .limit(10)
        )
        .scalars()
        .all()
    )
    items_xml = "\n".join(
        f"<item><title>{html.escape(p.post_title)}</title><link>/?p={p.id}</link>"
        f"<guid>/?p={p.id}</guid><description>{html.escape(p.post_excerpt or p.post_content[:200])}</description></item>"
        for p in posts
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0"><channel>'
        "<title>WordPress Unified</title><link>http://localhost:18080</link>"
        "<description>Just another WordPress site</description>"
        f"{items_xml}"
        "</channel></rss>"
    )
    return Response(content=xml, media_type="application/rss+xml")
