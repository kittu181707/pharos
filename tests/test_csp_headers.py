"""Verify served index.html inline script and style blocks match Content-Security-Policy hashes."""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.security import SECURITY_HEADERS


def test_served_index_inline_blocks_match_csp_hashes():
    csp = SECURITY_HEADERS["Content-Security-Policy"]
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]

    index_path = Path(__file__).resolve().parent.parent / "ui" / "dist" / "index.html"
    if not index_path.is_file():
        return
    html = index_path.read_text(encoding="utf-8")

    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    for body in scripts:
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in csp

    styles = set(re.findall(r'style="([^"]*)"', html))
    for style in styles:
        digest = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in csp

    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("content-security-policy") == csp
