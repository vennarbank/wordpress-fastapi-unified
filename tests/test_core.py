from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Use an isolated temp SQLite DB and explicit secret before importing app modules.
_tmp_db = Path(tempfile.mkdtemp(prefix="wp_unified_test_")) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret-for-unit-tests-only-32chars"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect  # noqa: E402

from app.core.auth import hash_password  # noqa: E402
from app.core.db import SessionLocal, engine, init_db  # noqa: E402
from app.core.hooks import HookRegistry  # noqa: E402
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


def test_canonical_schema_tables_exist() -> None:
    _seed_admin()
    tables = set(inspect(engine).get_table_names())
    expected = {
        "wp_users",
        "wp_usermeta",
        "wp_posts",
        "wp_postmeta",
        "wp_comments",
        "wp_commentmeta",
        "wp_terms",
        "wp_term_taxonomy",
        "wp_term_relationships",
        "wp_termmeta",
        "wp_options",
        "wp_links",
    }
    assert expected.issubset(tables)


def test_hooks_priority_and_filters() -> None:
    reg = HookRegistry()
    order: list[str] = []
    reg.add_action("init", lambda: order.append("b"), priority=20)
    reg.add_action("init", lambda: order.append("a"), priority=5)
    reg.do_action("init")
    assert order == ["a", "b"]

    reg.add_filter("the_title", lambda v: v.strip(), priority=5)
    reg.add_filter("the_title", lambda v: v.upper(), priority=10)
    assert reg.apply_filters("the_title", "  hello  ") == "HELLO"


def test_jwt_bearer_and_wp_cookie_nonce_auth() -> None:
    _seed_admin()
    with TestClient(app) as client:
        # Unauthenticated returns WordPress WP_Error shape
        r = client.get("/wp-json/wp/v2/users/me")
        assert r.status_code == 401
        assert r.json()["code"] == "rest_not_logged_in"
        assert r.json()["data"]["status"] == 401

        # 1) JWT Bearer auth (API)
        tok_resp = client.post("/auth/token", json={"username": "admin", "password": "AdminPass123!"})
        assert tok_resp.status_code == 200
        token = tok_resp.json()["access_token"]
        me_jwt = client.get("/wp-json/wp/v2/users/me", headers={"Authorization": f"Bearer {token}"})
        assert me_jwt.status_code == 200
        assert me_jwt.json()["auth_method"] == "jwt"
        mut_jwt = client.post(
            "/wp-json/wp/v2/parity/echo-mutation",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert mut_jwt.status_code == 200

        # 2) WordPress cookie + nonce compatibility auth
        login = client.post("/wp-login.php", data={"log": "admin", "pwd": "AdminPass123!"})
        assert login.status_code == 200
        nonce = login.json()["wp_rest_nonce"]
        assert nonce

        # Safe GET works with cookie alone
        me_cookie = client.get("/wp-json/wp/v2/users/me")
        assert me_cookie.status_code == 200
        assert me_cookie.json()["auth_method"] == "cookie"

        # Mutating POST with cookie and NO nonce MUST fail closed (401 unauthenticated, matching WordPress)
        mut_no_nonce = client.post("/wp-json/wp/v2/parity/echo-mutation")
        assert mut_no_nonce.status_code == 401
        assert mut_no_nonce.json()["code"] == "rest_not_logged_in"

        # Mutating POST with cookie + valid X-WP-Nonce succeeds
        mut_ok = client.post("/wp-json/wp/v2/parity/echo-mutation", headers={"X-WP-Nonce": nonce})
        assert mut_ok.status_code == 200
        assert mut_ok.json()["auth_method"] == "cookie"
