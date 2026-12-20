from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.core.auth import hash_password
from app.core.db import SessionLocal, init_db
from app.core.models import WPUser, WPUserMeta
from app.main import app


def _seed_admin() -> None:
    init_db()
    with SessionLocal() as db:
        if db.query(WPUser).filter(WPUser.user_login == "admin_u").first() is None:
            u = WPUser(
                user_login="admin_u",
                user_pass=hash_password("Pass123!"),
                user_nicename="admin_u",
                user_email="admin_u@example.com",
                user_registered=datetime.now(timezone.utc),
                display_name="Admin U",
            )
            db.add(u)
            db.flush()
            db.add(WPUserMeta(user_id=u.id, meta_key="wp_capabilities", meta_value="administrator"))
            db.commit()


def test_users_crud_and_capabilities() -> None:
    _seed_admin()
    with TestClient(app) as client:
        tok = client.post("/auth/token", json={"username": "admin", "password": "AdminPass123!"})
        assert tok.status_code == 200, tok.text
        admin_hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

        # Create subscriber via /wp/v2/users
        created = client.post(
            "/wp-json/wp/v2/users",
            headers=admin_hdr,
            json={
                "username": "sub_user",
                "email": "sub_user@example.com",
                "password": "SubPass123!",
                "name": "Sub User",
                "roles": ["subscriber"],
            },
        )
        assert created.status_code == 201, created.text
        sub_id = created.json()["id"]
        assert created.json()["roles"] == ["subscriber"]

        # Duplicate username returns 400 existing_user_login
        dup = client.post(
            "/wp-json/wp/v2/users",
            headers=admin_hdr,
            json={"username": "sub_user", "email": "other@example.com", "password": "x"},
        )
        assert dup.status_code == 400
        assert dup.json()["code"] == "existing_user_login"

        # Subscriber cannot create or delete users (403)
        sub_tok = client.post("/auth/token", json={"username": "sub_user", "password": "SubPass123!"}).json()["access_token"]
        sub_hdr = {"Authorization": f"Bearer {sub_tok}"}
        forbidden = client.post(
            "/wp-json/wp/v2/users",
            headers=sub_hdr,
            json={"username": "x2", "email": "x2@example.com", "password": "x"},
        )
        assert forbidden.status_code == 403

        # Subscriber can update /me
        me_upd = client.patch("/wp-json/wp/v2/users/me", headers=sub_hdr, json={"name": "Updated Sub"})
        assert me_upd.status_code == 200
        assert me_upd.json()["name"] == "Updated Sub"

        # Admin promotes subscriber to editor
        prom = client.patch(f"/wp-json/wp/v2/users/{sub_id}", headers=admin_hdr, json={"roles": ["editor"]})
        assert prom.status_code == 200
        assert prom.json()["roles"] == ["editor"]

        # Delete without force=true returns 501
        no_force = client.delete(f"/wp-json/wp/v2/users/{sub_id}", headers=admin_hdr)
        assert no_force.status_code == 501

        # Delete with force=true succeeds
        deleted = client.delete(f"/wp-json/wp/v2/users/{sub_id}?force=true", headers=admin_hdr)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
