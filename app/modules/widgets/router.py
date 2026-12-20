from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthPrincipal, require_capability
from app.core.db import get_db
from app.core.errors import WPError
from app.core.models import WPOption

router = APIRouter(prefix="/wp-json/wp/v2", tags=["widgets"])

SIDEBARS_OPTION = "sidebars_widgets"
WIDGETS_OPTION = "unified_widgets_store"


class WidgetCreate(BaseModel):
    id_base: str = Field(min_length=1, max_length=64)
    sidebar: str = Field(min_length=1, max_length=64)
    instance: dict[str, Any] = Field(default_factory=dict)


class WidgetUpdate(BaseModel):
    sidebar: str | None = None
    instance: dict[str, Any] | None = None


def _load_json_option(db: Session, name: str, default: Any) -> Any:
    row = db.execute(select(WPOption).where(WPOption.option_name == name)).scalar_one_or_none()
    if row is None or not row.option_value:
        return default
    return json.loads(row.option_value)


def _save_json_option(db: Session, name: str, value: Any) -> None:
    row = db.execute(select(WPOption).where(WPOption.option_name == name)).scalar_one_or_none()
    encoded = json.dumps(value)
    if row is None:
        db.add(WPOption(option_name=name, option_value=encoded))
    else:
        row.option_value = encoded
    db.commit()


@router.get("/sidebars")
def list_sidebars(
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    sidebars: dict[str, list[str]] = _load_json_option(db, SIDEBARS_OPTION, {"sidebar-1": []})
    return [{"id": sid, "widgets": wids} for sid, wids in sidebars.items()]


@router.get("/widgets")
def list_widgets(
    sidebar: str | None = None,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    store: dict[str, dict[str, Any]] = _load_json_option(db, WIDGETS_OPTION, {})
    items = list(store.values())
    if sidebar is not None:
        items = [w for w in items if w.get("sidebar") == sidebar]
    return items


@router.post("/widgets", status_code=201)
def create_widget(
    body: WidgetCreate,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    store: dict[str, dict[str, Any]] = _load_json_option(db, WIDGETS_OPTION, {})
    sidebars: dict[str, list[str]] = _load_json_option(db, SIDEBARS_OPTION, {"sidebar-1": []})

    widget_id = f"{body.id_base}-{uuid.uuid4().hex[:6]}"
    widget = {
        "id": widget_id,
        "id_base": body.id_base,
        "sidebar": body.sidebar,
        "instance": body.instance,
    }
    store[widget_id] = widget
    sidebars.setdefault(body.sidebar, []).append(widget_id)
    _save_json_option(db, WIDGETS_OPTION, store)
    _save_json_option(db, SIDEBARS_OPTION, sidebars)
    return widget


@router.get("/widgets/{widget_id}")
def get_widget(
    widget_id: str,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    store: dict[str, dict[str, Any]] = _load_json_option(db, WIDGETS_OPTION, {})
    if widget_id not in store:
        raise WPError("rest_widget_not_found", "Widget not found.", status=404)
    return store[widget_id]


@router.patch("/widgets/{widget_id}")
def update_widget(
    widget_id: str,
    body: WidgetUpdate,
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    store: dict[str, dict[str, Any]] = _load_json_option(db, WIDGETS_OPTION, {})
    if widget_id not in store:
        raise WPError("rest_widget_not_found", "Widget not found.", status=404)
    sidebars: dict[str, list[str]] = _load_json_option(db, SIDEBARS_OPTION, {"sidebar-1": []})
    widget = store[widget_id]
    if body.sidebar is not None and body.sidebar != widget["sidebar"]:
        old_sb = widget["sidebar"]
        if old_sb in sidebars and widget_id in sidebars[old_sb]:
            sidebars[old_sb].remove(widget_id)
        sidebars.setdefault(body.sidebar, []).append(widget_id)
        widget["sidebar"] = body.sidebar
    if body.instance is not None:
        widget["instance"] = body.instance
    _save_json_option(db, WIDGETS_OPTION, store)
    _save_json_option(db, SIDEBARS_OPTION, sidebars)
    return widget


@router.delete("/widgets/{widget_id}")
def delete_widget(
    widget_id: str,
    force: bool = Query(default=False),
    _principal: AuthPrincipal = Depends(require_capability("edit_theme_options")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    store: dict[str, dict[str, Any]] = _load_json_option(db, WIDGETS_OPTION, {})
    if widget_id not in store:
        raise WPError("rest_widget_not_found", "Widget not found.", status=404)
    sidebars: dict[str, list[str]] = _load_json_option(db, SIDEBARS_OPTION, {"sidebar-1": []})
    widget = store[widget_id]
    old_sb = widget["sidebar"]
    if old_sb in sidebars and widget_id in sidebars[old_sb]:
        sidebars[old_sb].remove(widget_id)
    if force:
        deleted = store.pop(widget_id)
        _save_json_option(db, WIDGETS_OPTION, store)
        _save_json_option(db, SIDEBARS_OPTION, sidebars)
        return {"deleted": True, "previous": deleted}
    widget["sidebar"] = "wp_inactive_widgets"
    sidebars.setdefault("wp_inactive_widgets", []).append(widget_id)
    _save_json_option(db, WIDGETS_OPTION, store)
    _save_json_option(db, SIDEBARS_OPTION, sidebars)
    return widget
