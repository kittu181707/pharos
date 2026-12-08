"""Public arrival and historical forecast keep their sparse-data outputs distinct."""
import pytest
from fastapi.testclient import TestClient

from pharos.api import app


def quote_payload():
    return {
        "quoted_production_weeks": {"minimum": 22, "maximum": 24, "source": "Synthetic supplier quote, p. 2"},
        "transit_weeks": {"value": 2, "source": "Synthetic freight quote, p. 1"},
        "start": "order",
        "order_week": {"value": 6, "source": "Synthetic purchase-order release, row 1"},
    }


def comparable(index, quoted=20):
    return {
        "observation_id": f"delivery-{index}",
        "quoted_weeks": quoted,
        "actual_weeks": 60,
        "source": f"Synthetic comparables, row {index}",
    }


@pytest.mark.parametrize("observations", [
    [],
    [comparable(i) for i in range(4)],
    [comparable(1)] * 12,
    [comparable(i, quoted=0) for i in range(12)],
    [comparable(i) for i in range(4)] + [
        comparable(5), {**comparable(5), "actual_weeks": 150},
    ],
], ids=["none", "four", "deduplicated", "unusable", "contradictory"])
def test_imprecise_sparse_history_cannot_replace_the_sourced_quote(observations):
    payload = quote_payload()
    response = TestClient(app).post("/api/tools/estimate-arrival", json={
        **payload, "comparable_observations": observations,
    })
    assert response.status_code == 200
    r = response.json()
    assert r["status"] == "conditional_on_quoted_terms"
    assert r["weeks_after_start"] == [24, 26]
    assert r["onsite_week_range"] == [30, 32]
    assert r["reference"] is None and r["reference_onsite_week_range"] is None
    assert r["empirical_forecast"] is None
    assert r["decision_confidence"] is None
    assert "delivery reliability is unmeasured" in r["confidence_basis"]
    assert r["sources"]["quoted_production_weeks"] == payload["quoted_production_weeks"]["source"]
    assert r["sources"]["transit_weeks"] == payload["transit_weeks"]["source"]
    assert r["sources"]["order_week"] == payload["order_week"]["source"]


def test_no_anchor_means_no_calendar_estimate_even_with_a_quote():
    payload = quote_payload()
    del payload["order_week"]
    response = TestClient(app).post("/api/tools/estimate-arrival", json=payload)
    assert response.status_code == 200
    r = response.json()
    assert r["status"] == "needs_order_date"
    assert r["weeks_after_start"] == [24, 26]
    assert r["onsite_week_range"] is None and r["empirical_forecast"] is None
    assert r["needs_human"]


def test_eight_comparables_can_describe_spread_but_not_predict():
    response = TestClient(app).post("/api/tools/estimate-arrival", json={
        **quote_payload(), "comparable_observations": [comparable(i) for i in range(8)],
    })
    assert response.status_code == 200
    r = response.json()
    assert r["onsite_week_range"] == [30, 32]
    assert r["reference"]["observations"] == 8
    assert "not a statistical forecast" in r["reference"]["basis"]
    assert r["empirical_forecast"] is None


def test_historical_estimator_does_not_borrow_outside_family_or_region():
    base = {
        "supplier": "Synthetic transformer supplier",
        "family": "transformer",
        "region": "north",
        "ordered": "2026-01-01",
        "delivered": "2026-01-31",
        "observed_at": "2026-02-01",
        "source": "Synthetic historical log",
        "quoted_days": 21,
        "quote_observed_at": "2025-12-15",
    }
    history = [{"id": "relevant", **base}]
    for i in range(10):
        outside = {"family": "switchgear"} if i % 2 else {"region": "south"}
        history.append({**base, **outside, "id": f"irrelevant-{i}"})
    response = TestClient(app).post("/api/planning/lead-time", json={
        "family": base["family"], "region": base["region"], "supplier": base["supplier"],
        "as_of": "2026-04-01", "history": history,
    })
    assert response.status_code == 200
    r = response.json()
    assert r["status"] == "insufficient_comparable_history"
    assert r["eligible_orders"] == 1
    assert r["estimate_days"] is None and r["interval_days"] is None
