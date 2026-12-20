# WordPress FastAPI Unified

Auto-generated and integrated using the **AI Solutions Software Factory by Danursoft**.

A unified **Python 3.11 + FastAPI + PostgreSQL** implementation consolidating four migrated WordPress subsystems into a single application with a single canonical 12-table WordPress schema, `WP_Error` JSON error envelope, priority-ordered hook/filter registry, pagination headers (`X-WP-Total`, `X-WP-TotalPages`, `Link`), **JWT Bearer authentication**, and a **WordPress cookie + HMAC nonce compatibility layer**.

## Integrated Modules
- **`app/modules/rest_api/`** — `/wp-json/wp/v2/{posts,pages,categories,comments,users,options}`
- **`app/modules/widgets/`** — `/wp-json/wp/v2/{sidebars,widgets}`
- **`app/modules/customize/`** — `/wp-json/wp/v2/customize/{settings,changesets}`
- **`app/modules/blocks/`** — `/wp-json/wp/v2/{blocks,block-patterns/patterns,block-renderer/{block_name}}`

## Authentication
1. **JWT Bearer (API):** `POST /auth/token` → `Authorization: Bearer <token>`
2. **WordPress Cookie + Nonce (compatibility):** `POST /wp-login.php` sets HttpOnly `wordpress_logged_in_unified` cookie and returns `wp_rest_nonce`. Mutating requests (`POST`/`PUT`/`PATCH`/`DELETE`) using cookie auth require a valid `X-WP-Nonce` header (or `_wpnonce` query param), otherwise fail closed with `403 rest_cookie_invalid_nonce`.

## Quickstart
```bash
pip install -r requirements.txt
pytest -v
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

## Two-Origin Differential Parity Check
With official WordPress (PHP + MySQL) and this service running:
```bash
docker compose --profile parity up -d
python parity/diff_runner.py http://localhost:8080 http://localhost:8000
```
