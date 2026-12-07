"""Deterministic fake-provider tests for local-model gap filling (no runtime or network needed)."""
import json

from pharos import hybrid as H
from pharos.extract import extract_equipment
from pharos.ingest import parse_bytes

GOOD = "Percent resistance and reactance combined, nominal: five point seven five percent, i.e. 5.75 pct on base."
GAP_DOC = "Synthetic supplier document.\n" + GOOD
ROUTER = H.TaskRouter(hardware=H.HardwareProfile(ram_gb=16.0, cpu_count=8))


def _doc(text=GAP_DOC):
    return parse_bytes("supplier.txt", text.encode(), "alternate")


def _reply(**item):
    base = {"value": 5.75, "unit": "%", "page": 1, "quote": GOOD}
    return json.dumps({"impedance_pct": {**base, **item}})


def _run(reply, text=GAP_DOC):
    doc = _doc(text)
    fields = extract_equipment(doc)
    adapter = H.OfflineMockAdapter(responses=reply)
    out = H.hybrid_augment(doc, fields, adapter, router=ROUTER)
    return fields, out, adapter


def test_accepted_verified_candidate_is_labeled_and_not_authoritative():
    fields, out, adapter = _run(_reply())
    fv = fields["impedance_pct"]
    assert fv.status == "not_stated" and fv.value is None
    cand = fv.detail["review_candidate"]
    assert cand["origin"] == "local_model" and cand["value"] == 5.75
    assert cand["quote"] == GOOD and cand["page"] == 1 and 0 < cand["confidence"] <= 0.6
    assert cand["needs_human"] and "impedance_pct" in out["gap_fill"]["needs_human"]
    assert out["gap_fill"]["accepted"][0]["field"] == "impedance_pct" and adapter.calls == 1


def test_hallucinated_quote_is_rejected_and_logged():
    fields, out, _ = _run(_reply(quote=GOOD.replace("5.75", "6.50")))
    assert "review_candidate" not in (fields["impedance_pct"].detail or {})
    assert out["gap_fill"]["accepted"] == []
    rejected = out["gap_fill"]["rejected"][0]
    assert rejected["field"] == "impedance_pct" and "not found" in rejected["reason"]


def test_bad_unit_is_rejected():
    fields, out, _ = _run(_reply(unit="kV"))
    assert "review_candidate" not in (fields["impedance_pct"].detail or {})
    assert out["gap_fill"]["accepted"] == [] and len(out["gap_fill"]["rejected"]) == 1


def test_wrong_number_for_a_real_quote_is_rejected():
    fields, out, _ = _run(_reply(value=6.5))
    assert "review_candidate" not in (fields["impedance_pct"].detail or {})
    assert len(out["gap_fill"]["rejected"]) == 1


def test_rules_value_is_never_overridden_and_disagreement_goes_to_a_person():
    text = "Synthetic supplier document.\nImpedance: 7.00 %\n" + GOOD
    doc = _doc(text)
    fields = extract_equipment(doc)
    rules_value = fields["impedance_pct"].value
    assert fields["impedance_pct"].status == "documented" and rules_value == 7.0
    adapter = H.OfflineMockAdapter(responses=_reply())
    out = H.hybrid_augment(doc, fields, adapter, router=ROUTER, check_disagreements_on_documented=True)
    assert fields["impedance_pct"].value == rules_value and fields["impedance_pct"].status == "documented"
    assert "review_candidate" not in (fields["impedance_pct"].detail or {})
    assert out["disagreements"] and out["disagreements"][0]["escalate_to_human"]
    assert "impedance_pct" in out["gap_fill"]["needs_human"]
    assert "human_escalation" in fields["impedance_pct"].detail


def test_default_path_makes_zero_model_calls():
    doc = _doc()
    fields = extract_equipment(doc)
    out = H.hybrid_augment(doc, fields, None, router=ROUTER)
    assert out["route"] == "deterministic_only" and out["notes"] == []
    assert "review_candidate" not in (fields["impedance_pct"].detail or {})
    # Environment defaults select no adapter, so nothing can call a model.
    assert H.create_adapter("") is None and H.create_adapter("none") is None


def test_profiles_reuse_offline_kit_license_data_and_adapter_factory():
    from pharos.offline_kit import MODEL_PROFILES

    by_id = {p.model_id: p for p in MODEL_PROFILES}
    for size in ("0.5b", "3b", "7b"):
        prof = H.local_model_profile(size)
        assert prof["license"] == by_id[prof["model_id"]].license
        assert prof["license_source"] == by_id[prof["model_id"]].license_source
    assert H.create_adapter("ollama", profile="3b").model_id == "qwen2.5:3b"
    assert H.create_adapter("llamacpp", profile="7b").provider == "llamacpp"
    assert H.create_adapter("openai_compat", profile="0.5b").model_id == "qwen2.5:0.5b"
