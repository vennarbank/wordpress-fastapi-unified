from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.hardening import object_cache
from app.main import app
from app.modules.runtime.router import do_shortcode


def _admin_headers(client: TestClient) -> dict[str, str]:
    tok = client.post("/auth/token", json={"username": "admin", "password": "AdminPass123!"})
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def test_hardening_settings_search_themes_runtime() -> None:
    object_cache.flush()
    object_cache.set("k1", "v1", group="test", expire=60)
    assert object_cache.get("k1", group="test") == "v1"

    assert do_shortcode("[caption]Hello[/caption]") == '<figure class="wp-caption">Hello</figure>'

    with TestClient(app) as client:
        hdr = _admin_headers(client)

        # Settings & Application Passwords
        s = client.patch("/wp-json/wp/v2/settings", headers=hdr, json={"title": "Unified Pro"})
        assert s.status_code == 200
        assert s.json()["title"] == "Unified Pro"
        ap = client.post("/wp-json/wp/v2/users/1/application-passwords", headers=hdr, json={"name": "CI"})
        assert ap.status_code == 201
        app_uuid = ap.json()["uuid"]
        assert client.delete(f"/wp-json/wp/v2/users/1/application-passwords/{app_uuid}", headers=hdr).json()["deleted"] is True

        # Search
        sr = client.get("/wp-json/wp/v2/search?search=Hello")
        assert sr.status_code == 200

        # Themes & Templates
        assert len(client.get("/wp-json/wp/v2/themes", headers=hdr).json()) >= 1
        tpl = client.post("/wp-json/wp/v2/templates", headers=hdr, json={"slug": "home", "title": "Home", "content": "<!-- wp:paragraph /-->"})
        assert tpl.status_code == 201

        # oEmbed & RSS Feed
        assert client.get("/wp-json/oembed/1.0/embed?url=http://localhost:18080/").status_code == 200
        feed = client.get("/feed/")
        assert feed.status_code == 200
        assert "<rss version=\"2.0\">" in feed.text
