"""Public vendor/product discovery against RECORDED real responses (tests/fixtures/public_vendor).

Each fixture stores the exact source URL and retrieval time of a real response, so CI runs offline.
The live test is skipped unless PHAROS_LIVE_TESTS=1.
"""
import json
import os
from pathlib import Path

import pytest

from pharos import public_vendor_discovery as pvd
from pharos.public_vendor_discovery import PublicVendorRequest, discover_public_vendors
from pharos.vendors import VendorDiscoveryRequest, discover_vendors

FIXTURES = Path(__file__).parent / "fixtures" / "public_vendor"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fetch_all(url):
    for path in FIXTURES.glob("*.json"):
        data = _load(path.name)
        if data.get("source_url") == url:
            return json.dumps(data["response"]).encode(), data["retrieved_at"]
    raise OSError("no recording for " + url)


def _fetch(url):
    for path in FIXTURES.glob("wikidata_*.json"):
        data = _load(path.name)
        if data["source_url"] == url:
            return json.dumps(data["response"]).encode(), data["retrieved_at"]
    raise OSError("no recording for " + url)


def test_widened_categories_gleif_osm_dedupe_and_scoring_factors(monkeypatch):
    monkeypatch.delenv("SAM_API_KEY", raising=False)
    for cat in ("ups", "busway", "cable_tray"):
        res = discover_public_vendors(PublicVendorRequest(category=cat, max_candidates=25), fetch=_fetch_all, catalogue=_catalogue)
        assert res.status == "candidates_found"
        assert res.candidates
        for c in res.candidates:
            assert c.scoring_factors
            assert all(f.source_url.startswith("https://") and f.retrieved_at for f in c.scoring_factors)

    # Regional OSM electrical subcontractor lead without product-class evidence stays < 0.5 confidence
    sub = discover_public_vendors(
        PublicVendorRequest(category="electrical subcontractor", region="Phoenix, Arizona", max_candidates=25),
        fetch=_fetch_all,
        catalogue=_catalogue,
    )
    assert sub.status == "candidates_found"
    assert any(s.kind == "osm_nominatim" for c in sub.candidates for s in c.sources)
    for c in sub.candidates:
        if not any(s.kind in ("wikidata_entity", "manufacturer_catalogue_page") for s in c.sources):
            assert c.confidence < 0.5
            assert any("No product-class evidence" in n for n in c.needs_human)

    # Dedupe & GLEIF enrichment check on transformer
    tx = discover_public_vendors(
        PublicVendorRequest(category="transformer", region="United States", max_candidates=25),
        fetch=_fetch_all,
        catalogue=_catalogue,
    )
    gleif_enriched = [c for c in tx.candidates if c.lei]
    assert gleif_enriched
    assert any(s.kind == "gleif_lei" for s in gleif_enriched[0].sources)
    assert any(f.factor == "gleif_active_entity" for f in gleif_enriched[0].scoring_factors)
    assert all(s.source != "SAM.gov Entity API" for s in tx.sources)


def _catalogue(category, publisher):
    name = {"transformer": "catalogue_schneider_transformer.json", "generator": "catalogue_generac_generator.json"}[category]
    return _load(name)["response"]


def run(**kw):
    return discover_public_vendors(PublicVendorRequest(**kw), fetch=_fetch, catalogue=_catalogue)


def test_fixtures_carry_source_url_and_date():
    for path in FIXTURES.glob("*.json"):
        data = _load(path.name)
        assert data["source_url"].startswith("https://") and data["retrieved_at"].startswith("20"), path.name


def test_transformer_candidates_are_real_sourced_and_ranked():
    result = run(category="liquid-filled transformer", region="Malaysia",
                 ratings={"rated_kva": 2500, "primary_voltage_v": 11000})
    assert result.status == "candidates_found" and result.resolved_category == "transformer"
    names = [c.legal_name for c in result.candidates]
    assert "EWT Transformer" in names and "Schneider Electric" in names
    assert result.candidates[0].legal_name == "EWT Transformer"  # only region match ranks first
    for cand in result.candidates:
        assert cand.sources and all(s.url.startswith("https://") and s.retrieved_at for s in cand.sources)
        assert cand.matched_capabilities and all(m.quote and m.source_url and m.retrieved_at for m in cand.matched_capabilities)
        assert 0 < cand.confidence <= 0.65 and cand.confidence_basis
        assert any("ratings" in n for n in cand.needs_human)  # ratings are never evidenced by public records
        assert any("liquid filled" in n for n in cand.needs_human)  # subtype not evidenced
    ewt = result.candidates[0]
    assert ewt.region_match is True and ewt.website == "http://www.ewt.com.my/" and ewt.wikidata_id == "Q99767528"
    assert ewt.sources[0].url == "https://www.wikidata.org/wiki/Q99767528"


def test_unlabelled_wikidata_item_is_dropped_not_named():
    result = run(category="transformer")
    assert all(c.legal_name != "Q4460097" for c in result.candidates)
    assert any(d.name == "Q4460097" and "no English label" in d.reason for d in result.dropped)


def test_thin_evidence_needs_human_and_region_mismatch_flagged():
    result = run(category="switchgear", region="Germany")
    assert {c.legal_name for c in result.candidates} >= {"Wöhner GmbH & Co. KG", "Allis Electric"}
    woehner = next(c for c in result.candidates if c.legal_name.startswith("Wöhner"))
    allis = next(c for c in result.candidates if c.legal_name == "Allis Electric")
    assert woehner.region_match is True and allis.region_match is False
    assert result.candidates[0] is woehner
    assert any("differs from requested region" in n for n in allis.needs_human)
    assert all(c.confidence < 0.65 for c in result.candidates)


def test_no_invented_companies():
    allowed = set()
    for path in FIXTURES.glob("wikidata_*.json"):
        allowed |= {b["itemLabel"]["value"] for b in _load(path.name)["response"]["results"]["bindings"]}
    for name in ("catalogue_schneider_transformer.json", "catalogue_generac_generator.json"):
        allowed |= {_load(name)["response"]["publisher"]}
    for category in ("transformer", "switchgear", "generator", "ups", "busway", "cable_tray", "electrical_subcontractor"):
        for cand in run(category=category, max_candidates=50).candidates:
            assert cand.legal_name in allowed


def test_offline_returns_clear_unavailable_result(monkeypatch):
    called = []
    monkeypatch.setattr(pvd, "_http_get", lambda url: called.append(url))
    result = discover_public_vendors(PublicVendorRequest(category="transformer", offline=True))
    assert result.status == "unavailable_offline" and "unavailable offline" in result.message
    assert result.candidates == [] and not called
    monkeypatch.setenv("PHAROS_OFFLINE", "1")
    assert discover_public_vendors(PublicVendorRequest(category="transformer")).status == "unavailable_offline"


def test_unreachable_sources_do_not_guess():
    def down(url):
        raise OSError("network down")

    def cat_down(category, publisher):
        raise OSError("network down")

    result = discover_public_vendors(PublicVendorRequest(category="generator"), fetch=down, catalogue=cat_down)
    assert result.status == "source_unavailable" and result.candidates == []


def test_unsupported_category_is_refused():
    result = run(category="chiller")
    assert result.status == "unsupported_category" and not result.candidates


def test_product_alternatives_exclude_specified_manufacturer_and_explain():
    ratings = {"rated_kva": 30, "primary_voltage_v": 480, "secondary_voltage_v": 208, "phases": 3, "cooling": "liquid-filled"}
    result = run(category="transformer", ratings=ratings, specified_manufacturer="ABB")
    assert result.product_alternatives and not result.excluded_same_manufacturer
    by_model = {a.model: a for a in result.product_alternatives}
    exn30 = by_model["EXN30T3H"]
    assert exn30.manufacturer == "Schneider Electric" and exn30.source_url.startswith("https://www.se.com/")
    status = {c.requirement: c for c in exn30.checks}
    assert status["rated_kva"].status == "matches" and status["rated_kva"].quote == "30kVA"
    assert status["primary_voltage_v"].status == "matches" and status["secondary_voltage_v"].status == "matches"
    assert status["cooling"].status == "falls_short" and "dry type" in status["cooling"].offered
    assert exn30.verdict == "falls_short" and "cooling" in exn30.explanation
    assert by_model["EXN15T3H"].checks[0].status == "falls_short"  # 15 kVA < 30 kVA
    # Schneider is the specified manufacturer: none of its listings may be offered as an alternative.
    same = run(category="transformer", ratings=ratings, specified_manufacturer="Schneider Electric")
    assert same.product_alternatives == [] and len(same.excluded_same_manufacturer) == 3


def test_unstated_requirements_need_confirmation():
    result = run(category="generator", ratings={"rated_kw": 15, "fuel": "diesel", "emissions_tier": "Tier 4"},
                 specified_manufacturer="Cummins")
    sd015 = next(a for a in result.product_alternatives if a.model == "SD015NA")
    states = {c.requirement: c.status for c in sd015.checks}
    assert states == {"rated_kw": "matches", "fuel": "matches", "emissions_tier": "needs_confirmation"}
    assert sd015.verdict == "needs_confirmation" and sd015.needs_human
    assert result.product_alternatives[0].model == "SD015NA"  # best match ranks first


def test_output_feeds_existing_suite_structures():
    result = run(category="transformer", region="Malaysia")
    entries = result.registry_entries
    assert entries and all(e.capabilities and e.source_url for e in entries)
    ranked = discover_vendors(VendorDiscoveryRequest(category="transformer", registry=entries, location="Malaysia"))
    assert ranked.candidates and ranked.candidates[0].legal_name == "EWT Transformer"
    assert result.candidates[0].bid_vendor_label == "EWT Transformer"
    assert result.confidence_semantics == "evidence_heuristic" and result.decision_confidence is None


@pytest.mark.skipif(os.environ.get("PHAROS_LIVE_TESTS") != "1", reason="live public lookup; set PHAROS_LIVE_TESTS=1")
def test_live_wikidata_lookup():
    result = discover_public_vendors(PublicVendorRequest(category="switchgear", use_manufacturer_catalogue=False))
    assert result.status == "candidates_found"
    assert all(c.sources[0].url.startswith("https://www.wikidata.org/wiki/Q") for c in result.candidates)


# ---- buyer-supplied dated offline snapshots, through the in-process MCP client ----
def _mcp_discover(request):
    import asyncio
    from pharos.server import mcp

    _, out = asyncio.run(mcp.call_tool("discover_public_vendors", {"request": request}))
    return out


def test_mcp_offline_snapshot_path_returns_sourced_candidates(monkeypatch):
    monkeypatch.setenv("PHAROS_MCP_FILE_ROOT", str(FIXTURES))
    out = _mcp_discover({"category": "transformer", "offline": True, "snapshot_path": "wikidata_transformer.json"})
    assert out["status"] == "candidates_found" and out["candidates"]
    assert out["snapshot_retrieved_at"] == "2026-12-07T19:42:56+00:00"
    assert out["snapshot_expires_at"].startswith("2027-01-06") and out["snapshot_expired"] is False
    assert len(out["snapshot_sha256"]) == 64
    assert any("Expires 2027-01-06" in text for text in out["limitations"])


def test_mcp_inline_snapshot_requires_matching_sha256(monkeypatch):
    import hashlib
    rec = _load("wikidata_transformer.json")
    body = json.dumps(rec["response"], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    snap = {"source_url": rec["source_url"], "retrieved_at": rec["retrieved_at"], "response": rec["response"],
            "sha256": hashlib.sha256(body).hexdigest()}
    ok = _mcp_discover({"category": "transformer", "snapshot": snap})
    assert ok["status"] == "candidates_found" and ok["snapshot_retrieved_at"] == rec["retrieved_at"]
    bad = _mcp_discover({"category": "transformer", "snapshot": {**snap, "sha256": "0" * 64}})
    assert bad["status"] == "invalid_snapshot" and not bad["candidates"]


@pytest.mark.parametrize("path", ["../wikidata_transformer.json", r"..\x.json", "/etc/x.json",
                                  r"C:\x.json", "sub/../../x.json", "wikidata_transformer.txt"])
def test_mcp_snapshot_path_traversal_is_refused(monkeypatch, path):
    monkeypatch.setenv("PHAROS_MCP_FILE_ROOT", str(FIXTURES))
    out = _mcp_discover({"category": "transformer", "snapshot_path": path})
    assert out["status"] == "invalid_snapshot" and not out["candidates"]


def test_snapshot_expired_is_stated(monkeypatch):
    rec = _load("wikidata_transformer.json")
    rec["retrieved_at"] = "2026-01-01T00:00:00+00:00"
    import hashlib
    body = json.dumps(rec["response"], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    rec["sha256"] = hashlib.sha256(body).hexdigest()
    result = discover_public_vendors(PublicVendorRequest(category="transformer", snapshot=rec))
    assert result.snapshot_expired is True
    assert any("expired" in n.lower() for n in result.needs_human)
