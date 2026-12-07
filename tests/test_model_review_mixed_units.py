"""Defensive numeric-alias citation tests using inert provider transcripts."""

import json

import pytest

from pharos import core
from pharos import llm_extract as model
from pharos.extract import extract_document
from pharos.ingest import parse_bytes
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


class Reply:
    def __init__(self, field, quote, value, unit):
        self.text = json.dumps({field: {"value": value, "unit": unit, "page": 1, "quote": quote}})
        self.calls = 0

    def complete(self, system, user):
        self.calls += 1
        return self.text


@pytest.mark.parametrize(("field", "line", "value", "unit"), [
    ("heat_loss_kw", "Total thermal dissipation: 5.2 kW; standby configuration: 1250 W.", 5.2, "kW"),
    ("heat_loss_kw", "Total thermal dissipation: 5.2 kW (5,200 W equivalent).", 5.2, "kW"),
    ("lead_time_weeks", "Estimated dispatch interval: 20 weeks; separate configuration: 28 days.", 20, "weeks"),
    ("impedance_pct", "Combined resistance and reactance: 5.75 pct; other configuration: 0.075 per unit.", 5.75, "%"),
])
def test_alias_never_selects_among_same_dimension_quantities(field, line, value, unit):
    document = parse_bytes("quote.txt", f"Transformer quotation.\n{line}".encode(), "alternate")
    fields = extract_document(document)
    assert fields[field].status == "not_stated"
    reply = Reply(field, line, value, unit)
    notes = model.augment(document, {field: fields[field]}, reply)
    assert reply.calls == 1
    assert fields[field].status == "not_stated"
    assert fields[field].value is None
    assert not fields[field].detail
    assert any("proposal rejected" in note for note in notes)


def test_clean_alias_with_a_different_dimension_remains_review_only(monkeypatch):
    line = "Total thermal dissipation: 5.2 kW at a 1250 kVA nameplate rating."
    provider = Reply("heat_loss_kw", line, 5.2, "kW")
    monkeypatch.setattr(model, "client_from_env", lambda: provider)
    inp = CaseInput(documents=[DocumentInput(role="alternate", name="quote.txt",
                                            text=f"Transformer quotation.\n{line}")])
    result = core.compare_substitution(inp, Store(":memory:"))
    field = next(row.alternate for row in result.fields if row.field == "heat_loss_kw")
    assert field.status == "not_stated" and field.value is None
    candidate = field.detail["review_candidate"]
    assert candidate["value"] == 5.2 and candidate["status"] == "needs_review"
    assert candidate["evidence"]["verified"] and candidate["evidence"]["quote"] == line
    assert provider.calls == 1


def test_competing_alias_revalidated_and_rejected_when_returned_from_cache(monkeypatch):
    line = "Total thermal dissipation: 5.2 kW; standby configuration: 1250 W."
    provider = Reply("heat_loss_kw", line, 5.2, "kW")
    provider.review_cache_namespace = "inert-regression-fixture"
    monkeypatch.setattr(model, "_cache_read", lambda _key: provider.text)
    monkeypatch.setattr(model, "client_from_env", lambda: provider)
    inp = CaseInput(documents=[DocumentInput(role="alternate", name="quote.txt",
                                            text=f"Transformer quotation.\n{line}")])
    result = core.compare_substitution(inp, Store(":memory:"))
    field = next(row.alternate for row in result.fields if row.field == "heat_loss_kw")
    assert field.status == "not_stated" and field.value is None and not field.detail
    assert provider.calls == 0
    assert result.meta.guardrail_log["model_verified_cache_hit"] == 1
    assert result.meta.guardrail_log["model_evidence_rejected"] == 1
    assert "model_review_candidate" not in result.meta.guardrail_log


def test_unavailable_provider_leaves_the_same_deterministic_comparison(monkeypatch):
    class Unavailable:
        def complete(self, system, user):
            raise TimeoutError

    line = "Total thermal dissipation: 5.2 kW."
    inp = CaseInput(documents=[DocumentInput(role="alternate", name="quote.txt",
                                            text=f"Transformer quotation.\n{line}")])
    monkeypatch.setattr(model, "client_from_env", lambda: None)
    baseline = core.compare_substitution(inp, Store(":memory:"))
    monkeypatch.setattr(model, "client_from_env", Unavailable)
    actual = core.compare_substitution(inp, Store(":memory:"))
    assert actual.fields == baseline.fields
    assert actual.meta.guardrail_log["model_provider_error"] == 1
