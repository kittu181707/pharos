"""Synthetic release acceptance: do not infer clearance from a supplier revision."""
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from pharos import api, core
from pharos.store import Store

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SAMPLE_ID = "acceptance/harbor-transformer"
PACKAGE = SAMPLES / SAMPLE_ID


def test_frozen_harbor_fixture_recovery_and_revised_release_hold(monkeypatch, tmp_path):
    for record in (PACKAGE / "acceptance.sha256").read_text().splitlines():
        digest, filename = record.split("  ", 1)
        assert hashlib.sha256((PACKAGE / filename).read_bytes()).hexdigest() == digest
    expected = json.loads((PACKAGE / "expectations.json").read_text())
    monkeypatch.setattr(api, "SAMPLES", SAMPLES)
    monkeypatch.setattr(core, "_DEFAULT_STORE", Store(tmp_path / "harbor.sqlite"))
    client = TestClient(api.app)
    case = "acceptance-harbor"
    response = client.post("/api/cases/from-sample", data={"sample_id": SAMPLE_ID, "case_id": case})
    assert response.status_code == 200
    first = response.json()
    response = client.post(f"/api/cases/{case}/apply-sample-revision", data={
        "sample_id": SAMPLE_ID, "label": "B", "expected_version": first["version"],
    })
    assert response.status_code == 200
    second = response.json()
    # Rev A: the unit cannot pass the elevator and no route is cited, so recovery is not credited.
    assert first["schedule_answer"] == "not_met"
    assert second["schedule_answer"] == "met"  # schedule arithmetic, not release clearance

    for revision, result in (("A", first), ("B", second)):
        frozen = expected[revision]
        findings = {row["key"]: row for row in result["findings"]}
        arrival = expected["alternate_quote_arrival_week"]
        m = result["milestone"]
        assert result["target_weeks"] == expected["recovery_target_weeks"]
        assert result["arrival"]["onsite_week_range"] == [arrival, arrival]
        assert result["arrival"]["status"] == "conditional_on_quoted_terms"
        assert m["baseline_week"] + m["install_test_weeks"] == expected["baseline_week"]
        assert m["alternate_week_best"] + m["install_test_weeks"] == expected["conditional_milestone_if_all_holds_resolve"]
        if revision == "A":
            # The elevator blocker has no cited route, so the weeks are shown as potential only and not credited.
            assert result["substitute_recovery_weeks"] == 0
            assert m["max_recoverable_weeks"] == expected["conditional_recovery_if_all_holds_resolve"]
        else:
            assert result["substitute_recovery_weeks"] == expected["conditional_recovery_if_all_holds_resolve"]
        assert m["controlling_item_alternate"] == "Harbor switchgear"

        elevator = findings["weight:elevator"]
        assert elevator["label"] == frozen["elevator"]
        assert elevator["computed"]["gross_kg"] == frozen["gross_lift_kg"]
        assert elevator["computed"]["limit_kg"] == expected["elevator_limit_kg"]
        for evidence in elevator["supplier_evidence"] + elevator["requirement_evidence"]:
            assert evidence["verified"] and evidence["page"] == 1
            assert evidence["quote"] in (PACKAGE / evidence["document"]).read_text()
        assert any(e["revision"] == revision for e in elevator["supplier_evidence"])

        cooling = findings["heat:cooling"]
        assert frozen["thermal"] == "needs_data" and cooling["label"] == "not_stated"
        assert any(e["quote"] == "Cooling capacity available for this unit: 17 kW"
                   and e["verified"] and e["page"] == 1 for e in cooling["requirement_evidence"])
        assert any("rated load" in q and f'{expected["cooling_capacity_kw"]} kW' in q
                   for q in result["vendor_questions"])
        assert (result["buyer_action"] in {"switch", "switch_and_expedite"}) is frozen["may_recommend_switch"]
        assert result["buyer_action"] == "ask" and result["buyer_plan_id"] is None
        assert result["decision_confidence"] is None

    assert second["headline"].startswith("Hold substitution release") and "rated load" in second["next_call"]["why"]
    change = next(row for row in second["diff"]["changed"] if row["key"] == "weight:elevator")
    assert (change["from"], change["to"]) == (expected["A"]["elevator"], expected["B"]["elevator"])
    assert "heat:cooling" in second["diff"]["still_open"]
    assert not second["diff"]["milestone_moved"]
    original = client.get(f"/api/cases/{case}/versions/{first['version']}").json()
    assert original["buyer_action"] == "ask"
    assert original["inputs_hash"] == first["inputs_hash"] != second["inputs_hash"]


def test_documented_acceptable_losses_remove_the_cooling_release_hold(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "_DEFAULT_STORE", Store(tmp_path / "harbor-complete.sqlite"))
    documents = []
    for role, filename in (
        ("spec", "buyer-spec.txt"), ("original", "incumbent.txt"),
        ("alternate", "alternate-b.txt"), ("logistics", "receiving.txt"), ("schedule", "schedule.json"),
    ):
        data = (PACKAGE / filename).read_bytes()
        if role == "alternate":
            data += b"Total losses at rated load: 15 kW\n"
        documents.append(("files", (filename, data)))
    response = TestClient(api.app).post("/api/upload", files=documents, data={
        "roles": "spec,original,alternate,logistics,schedule", "recovery_target_weeks": "20",
    })
    assert response.status_code == 200
    result = response.json()
    thermal = next(row for row in result["findings"] if row["key"] == "heat:cooling")
    assert thermal["label"] == "cleared" and thermal["formula"] == "15 kW ≤ 17 kW"
    assert result["schedule_answer"] == "met" and result["buyer_action"] == "switch"
    assert "Hold substitution release pending cooling verification" not in result["headline"]
