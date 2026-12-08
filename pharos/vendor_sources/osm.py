"""OpenStreetMap Overpass adapter (keyless) for regional industrial & electrical contractors."""
from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import urlencode

OVERPASS_API = "https://overpass-api.de/api/interpreter"
NOMINATIM_API = "https://nominatim.openstreetmap.org/search"
OSM_NODE_URL = "https://www.openstreetmap.org/{osm_type}/{osm_id}"

Fetch = Callable[[str], tuple[bytes, str]]


def osm_nominatim_url(category: str, region: str | None) -> str | None:
    """Build a Nominatim search URL for regional electrical contractors or industrial sites."""
    if not region:
        return None
    term = {
        "electrical_subcontractor": "electric",
        "transformer": "transformer",
        "switchgear": "switchgear",
        "generator": "generator",
        "ups": "power supply",
        "busway": "busway",
        "cable_tray": "cable tray",
    }.get(category)
    if not term:
        return None
    qs = urlencode({
        "q": f"{term} {region}",
        "format": "jsonv2",
        "addressdetails": 1,
        "extratags": 1,
        "limit": 15,
    })
    return f"{NOMINATIM_API}?{qs}"


def query_nominatim_vendors(
    category: str,
    region: str | None,
    fetch: Fetch,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Query Nominatim for regional suppliers/contractors with readable names and OSM URLs."""
    url = osm_nominatim_url(category, region)
    if url is None:
        return [], None, None
    body, retrieved_at = fetch(url)
    rows = json.loads(body)
    if not isinstance(rows, list):
        return [], url, retrieved_at
    out: list[dict[str, Any]] = []
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            display = str(row.get("display_name") or "").strip()
            name = display.split(",")[0].strip() if display else ""
        osm_type = str(row.get("osm_type") or "").strip()
        osm_id = row.get("osm_id")
        if not name or osm_type not in {"node", "way", "relation"} or osm_id is None:
            continue
        extratags = row.get("extratags") or {}
        address = row.get("address") or {}
        website = str(extratags.get("website") or extratags.get("contact:website") or "").strip() or None
        if website and not website.startswith(("http://", "https://")):
            website = None
        country = str(address.get("country") or region or "").strip()
        city = str(address.get("city") or address.get("town") or address.get("state") or "").strip()
        out.append({
            "name": name,
            "operator": extratags.get("operator"),
            "brand": extratags.get("brand"),
            "website": website,
            "country": country,
            "city": city,
            "tag_label": str(row.get("type") or row.get("class") or "industrial"),
            "source_url": OSM_NODE_URL.format(osm_type=osm_type, osm_id=osm_id),
            "query_url": url,
            "retrieved_at": retrieved_at,
        })
    return out, url, retrieved_at

_REGION_BBOX: dict[str, tuple[float, float, float, float]] = {
    "texas": (29.5, -98.7, 33.0, -95.1),
    "united states": (29.5, -98.7, 33.0, -95.1),
    "phoenix": (33.35, -112.2, 33.6, -111.9),
    "phoenix arizona": (33.35, -112.2, 33.6, -111.9),
    "germany": (50.8, 6.5, 51.6, 7.8),
    "india": (18.9, 72.7, 19.3, 73.1),
    "malaysia": (2.9, 101.4, 3.3, 101.8),
    "canada": (43.5, -79.8, 43.9, -79.1),
    "united kingdom": (51.3, -0.5, 51.7, 0.2),
    "us midwest": (41.6, -88.0, 42.1, -87.5),
}

_CATEGORY_TAGS: dict[str, list[str]] = {
    "electrical_subcontractor": ['node["craft"="electrician"]["name"]', 'way["craft"="electrician"]["name"]'],
    "transformer": ['node["industrial"="electrical"]["name"]', 'way["industrial"="electrical"]["name"]'],
    "switchgear": ['node["industrial"="electrical"]["name"]', 'way["industrial"="electrical"]["name"]'],
    "generator": ['node["industrial"="engineering"]["name"]'],
    "ups": ['node["industrial"="electrical"]["name"]'],
    "busway": ['node["industrial"="electrical"]["name"]'],
    "cable_tray": ['node["industrial"="electrical"]["name"]'],
}


def _norm_region(region: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (region or "").casefold()).split())


def osm_overpass_url(category: str, region: str | None) -> str | None:
    """Build an Overpass QL query URL for a supported region bounding box."""
    bbox = _REGION_BBOX.get(_norm_region(region))
    tags = _CATEGORY_TAGS.get(category)
    if bbox is None or not tags:
        return None
    s, w, n, e = bbox
    box = f"{s},{w},{n},{e}"
    clauses = ";".join(f"{t}({box})" for t in tags)
    ql = f"[out:json][timeout:15];({clauses};);out center 25;"
    return f"{OVERPASS_API}?{urlencode({'data': ql})}"


def query_osm_vendors(
    category: str,
    region: str | None,
    fetch: Fetch,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Query Overpass for regional industrial/contractor entries with readable names."""
    url = osm_overpass_url(category, region)
    if url is None:
        return [], None, None
    body, retrieved_at = fetch(url)
    data = json.loads(body)
    elements = data.get("elements") or []
    out: list[dict[str, Any]] = []
    for el in elements:
        tags = el.get("tags") or {}
        name = str(tags.get("name") or tags.get("operator") or tags.get("brand") or "").strip()
        osm_type = str(el.get("type") or "node")
        osm_id = el.get("id")
        if not name or osm_id is None:
            continue
        website = str(tags.get("website") or tags.get("contact:website") or "").strip() or None
        if website and not website.startswith(("http://", "https://")):
            website = None
        country = str(tags.get("addr:country") or region or "").strip()
        city = str(tags.get("addr:city") or "").strip()
        craft = str(tags.get("craft") or tags.get("industrial") or tags.get("office") or "industrial").strip()
        out.append({
            "name": name,
            "operator": tags.get("operator"),
            "brand": tags.get("brand"),
            "website": website,
            "country": country,
            "city": city,
            "tag_label": craft,
            "source_url": OSM_NODE_URL.format(osm_type=osm_type, osm_id=osm_id),
            "query_url": url,
            "retrieved_at": retrieved_at,
        })
    return out, url, retrieved_at
