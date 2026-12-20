from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def _admin_headers(client: TestClient) -> dict[str, str]:
    tok = client.post("/auth/token", json={"username": "admin", "password": "AdminPass123!"})
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def test_media_taxonomies_pages_menus_end_to_end() -> None:
    with TestClient(app) as client:
        hdr = _admin_headers(client)

        # 1) Media & Attachments
        up = client.post(
            "/wp-json/wp/v2/media",
            headers=hdr,
            files={"file": ("logo.png", b"\x89PNG\r\n\x1a\n", "image/png")},
            data={"title": "Site Logo", "alt_text": "Logo alt"},
        )
        assert up.status_code == 201, up.text
        mid = up.json()["id"]
        assert up.json()["media_type"] == "image"
        assert up.json()["alt_text"] == "Logo alt"
        assert client.get(f"/wp-json/wp/v2/media/{mid}").status_code == 200
        assert client.delete(f"/wp-json/wp/v2/media/{mid}?force=true", headers=hdr).json()["deleted"] is True

        # 2) Taxonomies & Terms
        assert "post_tag" in client.get("/wp-json/wp/v2/taxonomies").json()
        tag = client.post("/wp-json/wp/v2/tags", headers=hdr, json={"name": "FastAPI", "description": "Python web"})
        assert tag.status_code == 201, tag.text
        tid = tag.json()["id"]
        assert client.patch(f"/wp-json/wp/v2/tags/{tid}", headers=hdr, json={"name": "FastAPI 2"}).json()["name"] == "FastAPI 2"
        assert client.delete(f"/wp-json/wp/v2/tags/{tid}?force=true", headers=hdr).json()["deleted"] is True

        # 3) Pages & Custom Post Types
        assert "page" in client.get("/wp-json/wp/v2/types").json()
        assert "publish" in client.get("/wp-json/wp/v2/statuses").json()
        pg = client.post(
            "/wp-json/wp/v2/pages",
            headers=hdr,
            json={"title": "About Us", "content": "<p>Hello</p>", "status": "publish", "menu_order": 1},
        )
        assert pg.status_code == 201, pg.text
        pid = pg.json()["id"]
        assert client.get("/wp-json/wp/v2/pages").status_code == 200
        assert client.delete(f"/wp-json/wp/v2/pages/{pid}?force=true", headers=hdr).json()["deleted"] is True

        # 4) Menus & Navigation
        menu = client.post("/wp-json/wp/v2/menus", headers=hdr, json={"name": "Main Menu", "locations": ["primary"]})
        assert menu.status_code == 201, menu.text
        menu_id = menu.json()["id"]
        item = client.post(
            "/wp-json/wp/v2/menu-items",
            headers=hdr,
            json={"title": "Home", "url": "/", "menus": menu_id, "menu_order": 1},
        )
        assert item.status_code == 201, item.text
        item_id = item.json()["id"]
        assert len(client.get(f"/wp-json/wp/v2/menu-items?menus={menu_id}", headers=hdr).json()) >= 1
        assert client.get("/wp-json/wp/v2/menu-locations/primary", headers=hdr).json()["menu"] == menu_id
        assert client.delete(f"/wp-json/wp/v2/menu-items/{item_id}?force=true", headers=hdr).json()["deleted"] is True
        assert client.delete(f"/wp-json/wp/v2/menus/{menu_id}?force=true", headers=hdr).json()["deleted"] is True
