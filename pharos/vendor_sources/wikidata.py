"""Widened Wikidata SPARQL adapter (P31/P279* subclasses + P452 industry) and extended categories."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlencode

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
ENTITY_URL = "https://www.wikidata.org/wiki/{qid}"

# Verified Wikidata QIDs for equipment classes & industries (checked via wbsearchentities):
# - transformer: Q11658 (transformer), Q190024 (power transformer), Q1530097 (distribution transformer)
# - switchgear: Q1273786 (switchgear), Q215188 (circuit breaker); industry Q43035 (electrical engineering)
# - generator: Q131502 (electric generator), Q1753139 (diesel generator)
# - ups: Q207696 (uninterruptible power supply); industry Q593143 (power electronics)
# - busway: Q1030817 (busbar); industry Q43035 (electrical engineering)
# - cable_tray: Q1719645 (cable tray); industry Q43035 (electrical engineering)
# - electrical_subcontractor: industry Q43035 (electrical engineering)
WIDENED_PRODUCT_CLASSES: dict[str, dict[str, Any]] = {
    "transformer": {"qids": ["Q11658", "Q190024", "Q1530097"], "industry_qids": []},
    "switchgear": {"qids": ["Q1273786", "Q215188"], "industry_qids": ["Q43035"]},
    "generator": {"qids": ["Q131502", "Q1753139"], "industry_qids": []},
    "ups": {"qids": ["Q207696"], "industry_qids": ["Q593143"]},
    "busway": {"qids": ["Q1030817"], "industry_qids": ["Q43035"]},
    "cable_tray": {"qids": ["Q1719645"], "industry_qids": ["Q43035"]},
    "electrical_subcontractor": {"qids": [], "industry_qids": ["Q43035"]},
}


def sparql_widened_url(qids: list[str], industry_qids: list[str] | None = None) -> str:
    """Build a Wikidata SPARQL query across product subclasses and industry (P452)."""
    unions: list[str] = []
    if qids:
        vals = " ".join(f"wd:{q}" for q in qids)
        unions.append(
            f"{{ VALUES ?prod {{ {vals} }} ?item wdt:P1056 ?prod . }}"
        )
    if industry_qids:
        ivals = " ".join(f"wd:{q}" for q in industry_qids)
        unions.append(
            f"{{ VALUES ?prod {{ {ivals} }} ?item wdt:P452 ?prod . }}"
        )
    body_union = " UNION ".join(unions)
    query = (
        "SELECT DISTINCT ?item ?itemLabel ?website ?countryLabel ?prod ?prodLabel WHERE {\n"
        f"  {body_union}\n"
        "  ?item wdt:P856 ?website .\n"
        "  OPTIONAL { ?item wdt:P17 ?country . }\n"
        '  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }\n'
        "} LIMIT 200"
    )
    return SPARQL_ENDPOINT + "?" + urlencode({"query": query, "format": "json"})


def widened_wikidata_records(
    body: bytes, query_url: str, retrieved_at: str, dropped: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Parse widened Wikidata SPARQL bindings, dropping unlabelled items."""
    rows = json.loads(body)["results"]["bindings"]
    companies: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            qid = row["item"]["value"].rsplit("/", 1)[-1]
            label = row["itemLabel"]["value"].strip()
            product = row["prodLabel"]["value"].strip()
            product_qid = row["prod"]["value"].rsplit("/", 1)[-1]
            website = row["website"]["value"].strip()
        except (KeyError, AttributeError, TypeError):
            continue
        if not re.fullmatch(r"Q\d+", qid):
            continue
        if not label or re.fullmatch(r"Q\d+", label):
            dropped.append({
                "name": qid,
                "source_url": ENTITY_URL.format(qid=qid),
                "reason": "Wikidata item has no English label, so no company name can be stated.",
            })
            continue
        entry = companies.setdefault(qid, {
            "qid": qid, "name": label, "websites": [], "countries": [],
            "claims": {}, "query_url": query_url, "retrieved_at": retrieved_at,
        })
        if website.startswith(("http://", "https://")) and website not in entry["websites"]:
            entry["websites"].append(website)
        country = row.get("countryLabel", {}).get("value", "").strip()
        if country and not re.fullmatch(r"Q\d+", country) and country not in entry["countries"]:
            entry["countries"].append(country)
        entry["claims"].setdefault(product_qid, product)
    return companies
