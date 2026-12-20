from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class ParityResult:
    name: str
    wp_status: int
    fa_status: int
    matched: bool
    note: str = ""


class OriginClient:
    def __init__(self, base_url: str, *, use_rest_route: bool = False) -> None:
        self.base_url = base_url.rstrip("/")
        self.use_rest_route = use_rest_route
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.nonce: str = ""

    def _url(self, route: str) -> str:
        if self.use_rest_route:
            if "?" in route:
                path, qs = route.split("?", 1)
                return f"{self.base_url}/?rest_route={urllib.parse.quote(path, safe='/')}&{qs}"
            return f"{self.base_url}/?rest_route={urllib.parse.quote(route, safe='/')}"
        return f"{self.base_url}/wp-json{route}"

    def request(
        self,
        method: str,
        route: str,
        *,
        json_body: dict[str, Any] | None = None,
        use_nonce: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        headers: dict[str, str] = {}
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if use_nonce and self.nonce:
            headers["X-WP-Nonce"] = self.nonce
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(self._url(route), data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                try:
                    return resp.status, hdrs, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, hdrs, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in e.headers.items()}
            try:
                return e.code, hdrs, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, hdrs, raw

    def login_wp_cookie(self, username: str, password: str) -> None:
        form = urllib.parse.urlencode(
            {"log": username, "pwd": password, "wp-submit": "Log In", "testcookie": "1"}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/wp-login.php",
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with self.opener.open(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
                if isinstance(body, dict) and body.get("wp_rest_nonce"):
                    self.nonce = str(body["wp_rest_nonce"])
                    return
            except json.JSONDecodeError:
                pass
        # Official WordPress PHP: fetch wp_rest nonce via admin-ajax.php
        with self.opener.open(f"{self.base_url}/wp-admin/admin-ajax.php?action=rest-nonce", timeout=20) as resp:
            nonce = resp.read().decode("utf-8", errors="replace").strip()
            if nonce and nonce != "0":
                self.nonce = nonce


def run_suite(wp_origin: str, fa_origin: str, username: str = "admin", password: str = "AdminPass123!") -> int:
    wp_unauth = OriginClient(wp_origin, use_rest_route=True)
    fa_unauth = OriginClient(fa_origin, use_rest_route=False)
    results: list[ParityResult] = []

    def check(name: str, wp_s: int, fa_s: int, wp_b: Any = None, fa_b: Any = None, *, compare_code: bool = False, note: str = "") -> None:
        ok = wp_s == fa_s
        if compare_code and isinstance(wp_b, dict) and isinstance(fa_b, dict):
            if wp_b.get("code") != fa_b.get("code"):
                ok = False
                note = f"code wp={wp_b.get('code')!r} != fa={fa_b.get('code')!r}"
        results.append(ParityResult(name, wp_s, fa_s, ok, note))

    # 1) Unauthenticated baseline
    sw, _, bw = wp_unauth.request("GET", "/")
    sf, _, bf = fa_unauth.request("GET", "/")
    check("wp_json_index", sw, sf)

    sw, _, bw = wp_unauth.request("GET", "/wp/v2/users/me")
    sf, _, bf = fa_unauth.request("GET", "/wp/v2/users/me")
    check("unauth_users_me", sw, sf, bw, bf, compare_code=True)

    # 2) Login with cookie + nonce on BOTH origins
    wp = OriginClient(wp_origin, use_rest_route=True)
    fa = OriginClient(fa_origin, use_rest_route=False)
    wp.login_wp_cookie(username, password)
    fa.login_wp_cookie(username, password)

    sw, _, bw = wp.request("GET", "/wp/v2/users/me", use_nonce=True)
    sf, _, bf = fa.request("GET", "/wp/v2/users/me", use_nonce=True)
    check("auth_users_me", sw, sf)

    # Cookie mutation without nonce MUST be 403 rest_cookie_invalid_nonce on both
    sw, _, bw = wp.request("POST", "/wp/v2/posts", json_body={"title": "No Nonce"}, use_nonce=False)
    sf, _, bf = fa.request("POST", "/wp/v2/posts", json_body={"title": "No Nonce"}, use_nonce=False)
    check("cookie_mutation_no_nonce", sw, sf, bw, bf, compare_code=True)

    # 3) rest_api: posts CRUD + list headers + categories + comments
    sw, hw, bw = wp.request("GET", "/wp/v2/posts", use_nonce=True)
    sf, hf, bf = fa.request("GET", "/wp/v2/posts", use_nonce=True)
    check("list_posts", sw, sf, note=f"X-WP-Total wp={hw.get('x-wp-total')} fa={hf.get('x-wp-total')}")

    sw, _, bw = wp.request("POST", "/wp/v2/posts", json_body={"title": "Parity Post", "content": "Hello", "status": "publish"}, use_nonce=True)
    sf, _, bf = fa.request("POST", "/wp/v2/posts", json_body={"title": "Parity Post", "content": "Hello", "status": "publish"}, use_nonce=True)
    check("create_post", sw, sf)
    wp_pid = bw.get("id") if isinstance(bw, dict) else None
    fa_pid = bf.get("id") if isinstance(bf, dict) else None

    if wp_pid and fa_pid:
        sw, _, _ = wp.request("GET", f"/wp/v2/posts/{wp_pid}", use_nonce=True)
        sf, _, _ = fa.request("GET", f"/wp/v2/posts/{fa_pid}", use_nonce=True)
        check("get_post", sw, sf)

        sw, _, _ = wp.request("DELETE", f"/wp/v2/posts/{wp_pid}?force=true", use_nonce=True)
        sf, _, _ = fa.request("DELETE", f"/wp/v2/posts/{fa_pid}?force=true", use_nonce=True)
        check("delete_post_force", sw, sf)

    sw, _, _ = wp.request("GET", "/wp/v2/categories", use_nonce=True)
    sf, _, _ = fa.request("GET", "/wp/v2/categories", use_nonce=True)
    check("list_categories", sw, sf)

    sw, _, _ = wp.request("GET", "/wp/v2/comments", use_nonce=True)
    sf, _, _ = fa.request("GET", "/wp/v2/comments", use_nonce=True)
    check("list_comments", sw, sf)

    # 4) widgets
    sw, _, _ = wp.request("GET", "/wp/v2/widgets", use_nonce=True)
    sf, _, _ = fa.request("GET", "/wp/v2/widgets", use_nonce=True)
    check("list_widgets", sw, sf)

    # 5) blocks & patterns
    sw, _, _ = wp.request("GET", "/wp/v2/blocks", use_nonce=True)
    sf, _, _ = fa.request("GET", "/wp/v2/blocks", use_nonce=True)
    check("list_blocks", sw, sf)

    sw, _, _ = wp.request("GET", "/wp/v2/block-patterns/patterns", use_nonce=True)
    sf, _, _ = fa.request("GET", "/wp/v2/block-patterns/patterns", use_nonce=True)
    check("list_block_patterns", sw, sf)

    passed = 0
    for r in results:
        tag = "PASS" if r.matched else "DIFF"
        if r.matched:
            passed += 1
        extra = f" ({r.note})" if r.note else ""
        print(f"[{tag}] {r.name:28s} wp={r.wp_status} fa={r.fa_status}{extra}")
    print(f"\nParity summary: {passed}/{len(results)} matched ({(passed / len(results) * 100):.1f}%)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python parity/diff_runner.py <wp_php_origin> <fastapi_origin> [username] [password]")
        raise SystemExit(2)
    user = sys.argv[3] if len(sys.argv) > 3 else "admin"
    pwd = sys.argv[4] if len(sys.argv) > 4 else "AdminPass123!"
    raise SystemExit(run_suite(sys.argv[1], sys.argv[2], user, pwd))
