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


class _Resp:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def _capture(monkeypatch, adapter, body):
    sent = {}

    def fake_open(req, timeout=None):
        sent["body"] = json.loads(req.data)
        return _Resp(body)

    monkeypatch.setattr(H.urllib.request, "urlopen", fake_open)
    from pharos import llm_extract as L

    ask = "Fields:\n- impedance_pct: impedance\n- rated_kva: kVA\n\nDocument:\nx"
    adapter.complete(L.SYSTEM, ask)
    return sent["body"]


def test_ollama_request_carries_the_schema_at_temperature_zero(monkeypatch):
    body = _capture(monkeypatch, H.OllamaAdapter(model="qwen2.5:0.5b"), {"message": {"content": "{}"}})
    schema = body["format"]
    assert isinstance(schema, dict) and schema["type"] == "object"
    assert set(schema["properties"]) == {"impedance_pct", "rated_kva"} and schema["additionalProperties"] is False
    assert body["options"]["temperature"] == 0 and body["stream"] is False
    assert "minimum" not in json.dumps(schema) and "maxLength" not in json.dumps(schema)


def test_openai_compat_and_llamacpp_requests_carry_the_schema(monkeypatch):
    reply = {"choices": [{"message": {"content": "{}"}}]}
    compat = _capture(monkeypatch, H.OpenAICompatAdapter(model="m"), reply)
    assert compat["response_format"]["type"] == "json_schema"
    assert set(compat["response_format"]["json_schema"]["schema"]["properties"]) == {"impedance_pct", "rated_kva"}
    cpp = _capture(monkeypatch, H.LlamaCppAdapter(model="m", base_url="http://127.0.0.1:8080"), reply)
    assert set(cpp["response_format"]["schema"]["properties"]) == {"impedance_pct", "rated_kva"}


def test_non_pharos_prompt_stays_schema_free(monkeypatch):
    sent = {}
    monkeypatch.setattr(H.urllib.request, "urlopen", lambda req, timeout=None: (sent.update(b=json.loads(req.data)), _Resp({"message": {"content": "{}"}}))[1])
    H.OllamaAdapter(model="m").complete("sys", "free text")
    assert sent["b"]["format"] == "json"
