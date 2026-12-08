"""Optional SAM.gov Entity API adapter (only active when SAM_API_KEY is set)."""
from __future__ import annotations

import json
import os
from typing import Any, Callable
from urllib.parse import urlencode

SAM_ENDPOINT = "https://api.sam.gov/entity-information/v3/entities"
SAM_ENTITY_URL = "https://sam.gov/entity/{uei}/core"

Fetch = Callable[[str], tuple[bytes, str]]


def sam_search_url(legal_name: str, api_key: str) -> str:
    qs = urlencode({"legalBusinessName": legal_name, "registrationStatus": "A", "api_key": api_key})
    return f"{SAM_ENDPOINT}?{qs}"


def lookup_sam_entities(
    names: list[str],
    fetch: Fetch,
    *,
    api_key: str | None = None,
    max_queries: int = 5,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Verify US federal SAM.gov registration status when SAM_API_KEY is configured."""
    key = api_key if api_key is not None else os.environ.get("SAM_API_KEY", "").strip()
    if not key:
        return {}, "skipped"
    verified: dict[str, dict[str, Any]] = {}
    for name in names[:max_queries]:
        url = sam_search_url(name, key)
        try:
            body, retrieved_at = fetch(url)
            data = json.loads(body)
            rows = data.get("entityData") or []
        except Exception:  # noqa: BLE001
            continue
        if not rows:
            continue
        reg = (rows[0].get("entityRegistration") or {})
        uei = str(reg.get("ueiSAM") or "").strip()
        biz_name = str(reg.get("legalBusinessName") or "").strip()
        status = str(reg.get("registrationStatus") or "").strip()
        if uei and biz_name:
            verified[name] = {
                "uei": uei,
                "legal_name": biz_name,
                "status": status,
                "url": SAM_ENTITY_URL.format(uei=uei),
                "retrieved_at": retrieved_at,
            }
    return verified, "ok"
