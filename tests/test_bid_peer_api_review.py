from decimal import Decimal

from fastapi.testclient import TestClient

from pharos.api import app


def request(client):
    example = client.get("/api/samples/commercial-bids")
    assert example.status_code == 200
    return example.json()


def level(client, inp):
    response = client.post("/api/tools/level-bids", json=inp)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["comparable_vendors_by_price"], {r["bid"]["vendor"]: r for r in body["reviews"]}


def test_ordinary_workbench_bid_result_and_conditional_price_gate():
    with TestClient(app) as client:
        inp = request(client)
        ranking, offers = level(client, inp)
        assert ranking == ["Barton", "Cinder"]
        assert offers["Aster"]["comparable_subtotal"] is None
        assert Decimal(offers["Aster"]["planning_total"]) == 115500
        assert Decimal(offers["Aster"]["rows"]["freight"]["planning_plug"]) == 7500
        assert len(offers["Aster"]["rows"]["freight"]["plug_sources"]) == 2
        inp["bids"][1]["subtotal_evidence"]["quote"] = "Subtotal USD 116,000; pricing subject to factory approval."
        ranking, offers = level(client, inp)
        assert ranking == ["Cinder"]
        assert offers["Barton"]["comparable_subtotal"] is None
        assert offers["Aster"]["planning_total"] is None


def test_incomplete_bids_cannot_supply_each_others_planning_prices():
    with TestClient(app) as client:
        inp = request(client)
        barton = next(bid for bid in inp["bids"] if bid["vendor"] == "Barton")
        testing = next(line for line in barton["lines"] if line["id"] == "testing")
        testing.update(status="excluded", quantity=None, unit=None, extended_price=None)
        testing["evidence"]["quote"] = "On-site acceptance testing excluded."
        barton["quoted_subtotal"] = "109000"
        barton["subtotal_evidence"]["quote"] = "Quoted subtotal: 109,000 USD"
        ranking, offers = level(client, inp)
        assert ranking == ["Cinder"]
        assert offers["Aster"]["comparable_subtotal"] is None
        assert offers["Barton"]["comparable_subtotal"] is None
        assert offers["Aster"]["planning_total"] is None
        assert offers["Barton"]["planning_total"] is None
        assert not offers["Aster"]["rows"]["freight"]["plug_sources"]
        assert not offers["Barton"]["rows"]["testing"]["plug_sources"]


def test_workbench_recovery_reads_separately_sourced_cost_and_operator_hold():
    with TestClient(app) as client:
        res = client.post("/api/cases/from-sample", data={
            "sample_id": "buyer/target-tradeoff", "case_id": "bid-workbench-recovery-review",
            "recovery_target_weeks": "4",
        })
        assert res.status_code == 200, res.text
        result = res.json()
        assert result["buyer_action"] == "ask"
        assert result["buyer_plan_id"] is None
        best = next(option for option in result["options"] if option["id"] == result["best_schedule_plan"]["option_id"])
        assert best["incremental_cost"]["amount"] == 57000
        assert best["incremental_cost"]["currency"] == "USD"
        assert any("SG-42" in s for s in best["incremental_cost"]["sources"])
        assert best["delay_exposure"]["status"] == "conditional_scenario"
        assert best["delay_exposure"]["best"]["net_benefit"] == -7000
        assert "factory slot confirmation" in result["next_call"]["why"].lower()
