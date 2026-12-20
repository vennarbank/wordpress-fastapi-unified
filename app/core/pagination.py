from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlencode

from fastapi import Response


def apply_wp_pagination_headers(
    response: Response,
    *,
    total: int,
    per_page: int,
    page: int,
    base_url: str,
    query_params: dict[str, Any] | None = None,
) -> int:
    """Attach X-WP-Total, X-WP-TotalPages, and RFC 5988 Link headers."""
    safe_per_page = max(1, per_page)
    total_pages = max(1, math.ceil(total / safe_per_page)) if total > 0 else 0
    response.headers["X-WP-Total"] = str(total)
    response.headers["X-WP-TotalPages"] = str(total_pages)

    links: list[str] = []
    params = dict(query_params or {})
    if page > 1 and total_pages > 0:
        prev_params = {**params, "page": page - 1, "per_page": safe_per_page}
        links.append(f'<{base_url}?{urlencode(prev_params)}>; rel="prev"')
    if page < total_pages:
        next_params = {**params, "page": page + 1, "per_page": safe_per_page}
        links.append(f'<{base_url}?{urlencode(next_params)}>; rel="next"')
    if links:
        response.headers["Link"] = ", ".join(links)
    return total_pages
