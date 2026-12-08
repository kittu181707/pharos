import asyncio

import pytest
from fastapi.testclient import TestClient

from pharos import core
from pharos.api import app
from pharos.public_vendor_discovery import PublicVendorRequest, discover_public_vendors
from pharos.server import _make_mcp
from pharos.store import Store


SPEC = """Dry-type three-phase transformer
Rated power: 30 kVA
Primary voltage: 480 V delta
Secondary voltage: 208Y/120 V
Frequency: 60 Hz
"""


def request(spec: str, **kwargs) -> dict:
    return {"documents": [{"role": "spec", "name": "buyer-spec.txt", "text": spec}], **kwargs}


def test_public_catalogue_find_alternatives_without_uploaded_datasheets(monkeypatch):
    monkeypatch.setattr(core, "_DEFAULT_STORE", Store(":memory:"))
    with TestClient(app) as client:
        default = client.post("/api/tools/find-alternatives", json=request(SPEC))
        assert default.status_code == 200 and default.json()["candidates"] == []
        response = client.post("/api/tools/find-alternatives", json=request(SPEC, public_catalogue={}))
    response.raise_for_status()
    matches = [row for row in response.json()["candidates"] if row["verdict"] == "supported"]
    assert {(row["manufacturer"], row["model"]) for row in matches} == {
        ("Schneider Electric", "EXN30T3H"), ("Hammond Power Solutions", "EL1A0030MB"),
    }
    for row in matches:
        for check in row["requirements"]:
            assert check["verdict"] == "complies" and check["submittal_evidence"]
            assert all(ev["document"].startswith("https://") and ev["page"] >= 1 and len(ev["sha256"]) == 64
                       for ev in check["submittal_evidence"])


@pytest.mark.parametrize("spec", [SPEC.replace("Dry-type", "Liquid-filled"), SPEC.replace("208Y/120", "208")])
def test_catalogue_will_not_confirm_construction_or_connection_from_voltage_alone(monkeypatch, spec):
    monkeypatch.setattr(core, "_DEFAULT_STORE", Store(":memory:"))
    with TestClient(app) as client:
        response = client.post("/api/tools/find-alternatives", json=request(spec, public_catalogue={}))
    response.raise_for_status()
    assert response.json()["none_supported"] and response.json()["needs_human"]


def test_mcp_catalogue_excludes_original_brand_alias(monkeypatch):
    monkeypatch.setattr(core, "_DEFAULT_STORE", Store(":memory:"))
    _, output = asyncio.run(_make_mcp(local_stdio=True).call_tool(
        "find_alternatives", request(SPEC, public_catalogue={"exclude_manufacturer": "Square D"}),
    ))
    assert "Schneider Electric" not in output["manufacturers_considered"]
    assert "Hammond Power Solutions" in output["manufacturers_considered"]
    assert output["candidates"][0]["model"] == "EL1A0030MB"
    assert output["candidates"][0]["verdict"] == "supported"


def test_opt_in_manufacturer_leads_available_from_index_offline():
    result = discover_public_vendors(PublicVendorRequest(
        category="transformer", offline=True, include_indexed_manufacturers=True,
    ))
    names = {row.legal_name for row in result.candidates}
    assert {"Schneider Electric", "Hammond Power Solutions"}.issubset(names)
    assert names == {"Schneider Electric", "Hammond Power Solutions", "Acme Electric", "Jefferson Electric", "Prolec GE"}
    assert all(candidate.current_availability == "unknown" and candidate.needs_human for candidate in result.candidates)
    assert all(candidate.sources[0].sha256 for candidate in result.candidates)
