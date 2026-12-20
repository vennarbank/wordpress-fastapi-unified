from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class ParityCase:
    name: str
    method: str
    path: str
    expected_headers: tuple[str, ...] = ()
    compare_error_code: bool = False


DEFAULT_CASES: list[ParityCase] = [
    ParityCase(name="wp_json_index", method="GET", path="/wp-json/"),
    ParityCase(name="unauth_users_me", method="GET", path="/wp-json/wp/v2/users/me", compare_error_code=True),
]


def fetch(base_url: str, method: str, path: str) -> tuple[int, dict[str, str], dict | str]:
    req = urllib.request.Request(f"{base_url.rstrip('/')}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            headers = {k.lower(): v for k, v in resp.headers.items()}
            try:
                return resp.status, headers, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, headers, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        headers = {k.lower(): v for k, v in e.headers.items()}
        try:
            return e.code, headers, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, headers, raw


def compare(wp_origin: str, fastapi_origin: str, cases: list[ParityCase] = DEFAULT_CASES) -> int:
    mismatches = 0
    for case in cases:
        s_wp, h_wp, b_wp = fetch(wp_origin, case.method, case.path)
        s_fa, h_fa, b_fa = fetch(fastapi_origin, case.method, case.path)
        diffs: list[str] = []
        if s_wp != s_fa:
            diffs.append(f"status wp={s_wp} != fa={s_fa}")
        if case.compare_error_code and isinstance(b_wp, dict) and isinstance(b_fa, dict):
            if b_wp.get("code") != b_fa.get("code"):
                diffs.append(f"error.code wp={b_wp.get('code')!r} != fa={b_fa.get('code')!r}")
        for hdr in case.expected_headers:
            k = hdr.lower()
            if h_wp.get(k) != h_fa.get(k):
                diffs.append(f"header {hdr} wp={h_wp.get(k)!r} != fa={h_fa.get(k)!r}")
        if diffs:
            mismatches += 1
            print(f"[DIFF] {case.name}: " + "; ".join(diffs))
        else:
            print(f"[PASS] {case.name}: status={s_fa}")
    print(f"Summary: {len(cases) - mismatches}/{len(cases)} matched")
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python parity/diff_runner.py <wp_php_origin> <fastapi_origin>")
        raise SystemExit(2)
    raise SystemExit(compare(sys.argv[1], sys.argv[2]))
