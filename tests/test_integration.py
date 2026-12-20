from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp_db = Path(tempfile.mkdtemp(prefix="wp_unified_int_")) / "int.db"
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "integration-test-secret-32-chars-min"

from fastapi.testclient import TestClient  # noqa: E402

from app.core.auth import hash_password  # noqa: E402
from app.core.db import SessionLocal, init_db  # noqa: E402
from app.core.models import WPUser, WPUserMeta  # noqa: E402
from app.main import app  # noqa: E402


def _seed_admin() -> None:
    init_db()
    with SessionLocal() as db:
        if db.query(WPUser).filter_by(user_login="admin").first() is None:
            user = WPUser(
                user_login="admin",
                user_pass=hash_password("AdminPass123!"),
                user_nicename="admin",
                user_email="admin@example.com",
                display_name="Admin",
            )
            db.add(user)
            db.flush()
            db.add(WPUserMeta(user_id=user.id, meta_key="wp_role", meta_value="administrator"))
            db.commit()


def test_all_four_modules_unified_end_to_end() -> None:
    _seed_admin()
    with TestClient(app) as client:
        # Authenticate with JWT Bearer
        tok = client.post("/auth/token", json={"username": "admin", "password": "AdminPass123!"}).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1) rest_api: create draft + published posts, verify public filtering + pagination headers
        r_pub = client.post("/wp-json/wp/v2/posts", json={"title": "Hello WP", "content": "Body", "status": "publish"}, headers=hdr)
        assert r_pub.status_code == 201
        post_id = r_pub.json()["id"]
        r_draft = client.post("/wp-json/wp/v2/posts", json={"title": "Secret Draft", "status": "draft"}, headers=hdr)
        assert r_draft.status_code == 201

        pub_list = client.get("/wp-json/wp/v2/posts")
        assert pub_list.status_code == 200
        assert pub_list.headers["X-WP-Total"] == "1"
        assert all(p["status"] == "publish" for p in pub_list.json())

        # Unauth options/users must fail closed
        assert client.get("/wp-json/wp/v2/options").status_code == 401
        assert client.get("/wp-json/wp/v2/users").status_code == 401

        # Category slug validation
        bad_cat = client.post("/wp-json/wp/v2/categories", json={"name": "Bad", "slug": "BAD SLUG!"}, headers=hdr)
        assert bad_cat.status_code == 400
        assert bad_cat.json()["code"] == "rest_invalid_slug"

        # 2) widgets: create, filter by sidebar, move, delete force=true, 404 rest_widget_not_found
        w = client.post("/wp-json/wp/v2/widgets", json={"id_base": "text", "sidebar": "sidebar-1", "instance": {"title": "Hi"}}, headers=hdr)
        assert w.status_code == 201
        wid = w.json()["id"]
        assert len(client.get("/wp-json/wp/v2/widgets?sidebar=sidebar-1", headers=hdr).json()) == 1
        assert client.delete(f"/wp-json/wp/v2/widgets/{wid}?force=true", headers=hdr).json()["deleted"] is True
        assert client.get(f"/wp-json/wp/v2/widgets/{wid}", headers=hdr).json()["code"] == "rest_widget_not_found"

        # 3) customize: publish changeset updates theme_mods_default option in same DB
        cs = client.post("/wp-json/wp/v2/customize/changesets", json={"status": "publish", "settings": {"blogname": "Unified WP"}}, headers=hdr)
        assert cs.status_code == 201
        assert client.get("/wp-json/wp/v2/customize/settings", headers=hdr).json()["settings"]["blogname"] == "Unified WP"

        # 4) blocks: create, list patterns, render block via filter hook
        blk = client.post("/wp-json/wp/v2/blocks", json={"title": "Banner", "content": "<!-- wp:paragraph --><p>Hi</p><!-- /wp:paragraph -->"}, headers=hdr)
        assert blk.status_code == 201
        assert len(client.get("/wp-json/wp/v2/block-patterns/patterns").json()) >= 1
        rendered = client.post("/wp-json/wp/v2/block-renderer/core/paragraph", json={"attributes": {"content": "Hello"}}, headers=hdr)
        assert rendered.status_code == 200
        assert "wp-block-core-paragraph" in rendered.json()["rendered"]

        # 5) WP cookie + nonce enforcement works across the unified modules
        login = client.post("/wp-login.php", data={"log": "admin", "pwd": "AdminPass123!"})
        assert login.status_code == 200
        nonce = login.json()["wp_rest_nonce"]
        assert client.post("/wp-json/wp/v2/posts", json={"title": "No Nonce"}).status_code == 403
        assert client.post("/wp-json/wp/v2/posts", json={"title": "With Nonce", "status": "publish"}, headers={"X-WP-Nonce": nonce}).status_code == 201
        assert client.delete(f"/wp-json/wp/v2/posts/{post_id}?force=true", headers=hdr).json()["deleted"] is True
