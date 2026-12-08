"""Audit 70 regressions: bid scope bought apart or conditional on an alternate, catalogue maker aliases, transcript negation."""
from contextlib import closing

import pytest

from pharos import core
from pharos.bids import BidLevelRequest, level_bids
from pharos.schemas import CaseInput
from pharos.site_media_bridge import ingest_site_media
from pharos.store import Store

BASIS = {"tax": "included", "freight": "included", "duties": "not_applicable"}
SCOPE = "Chiller witness testing and commissioning report"


def _cite(quote, document):
    return {"document": document, "page": 1, "quote": quote}


def _bid(name, price, clause=None, alternate_line=None):
    f = name.replace(" ", "-") + ".txt"
    c = lambda s: _cite(s, f)
    lines = [{"id": "WIT", "status": "included", "quantity": 1, "unit": "lot", "extended_price": price,
              "evidence": c(f"{SCOPE}, 1 lot: {price} USD")}]
    if alternate_line:
        lines.append(alternate_line(c))
    return {"vendor": name, "currency": "USD", "quoted_subtotal": price, "subtotal_evidence": c(f"Quoted subtotal: {price} USD"),
            "valid_through": "2027-06-30", "validity_evidence": c("Valid through 2027-06-30"),
            "lines": lines,
            "terms": {"basis": BASIS, "basis_evidence": c("Tax included; freight included; duties not applicable."),
                      "pricing": "firm", "pricing_evidence": c("Prices are firm.")},
            "clauses": [c(clause)] if clause else []}


def _award(cheap_clause, alternates=None, alternate_line=None, package_id="HV-9"):
    data = {"requirements": [{"id": "WIT", "item": SCOPE, "quantity": 1, "unit": "lot", "evidence": _cite(SCOPE, "rfq.txt")}],
            "package_id": package_id, "decision_as_of": "2027-03-01", "currency": "USD", "required_basis": BASIS,
            "bids": [_bid("Cheap Commissioning", 30000, cheap_clause, alternate_line), _bid("Dearer Field Services", 41000)]}
    if alternates:
        data["alternates"] = alternates
    award = level_bids(BidLevelRequest.model_validate(data)).award.model_dump(mode="json")
    return award


def _is_unsafe(award):
    return award["decision"] == "award" and award["recommended_vendor"] == "Cheap Commissioning"


@pytest.mark.parametrize("clause", [
    SCOPE + " will be purchased separately from the owner's commissioning agent.",
    SCOPE + " is owner-direct and not part of this bid.",
    SCOPE + " to be bought directly from the owner's agent under a separate procurement.",
    SCOPE + " is a separate procurement by the owner.",
])
def test_scope_bought_separately_holds_award_with_cited_clause(clause):
    award = _award(clause)
    assert not _is_unsafe(award)
    assert award["decision"] != "award" or award["recommended_vendor"] == "Dearer Field Services"
    text = str(award)
    assert clause in text


@pytest.mark.parametrize("clause", [
    SCOPE + " will be included only if the construction manager exercises Add Alternate 07.",
    SCOPE + " is provided only when Alternate 3 is accepted.",
    SCOPE + " is contingent upon the owner electing the add alternate.",
])
def test_scope_only_under_unaccepted_alternate_holds_award(clause):
    award = _award(clause)
    assert not _is_unsafe(award)
    assert clause in str(award)


@pytest.mark.parametrize("clause", [
    SCOPE + " is included in this proposal.",
    SCOPE + " is performed under this contract, HV-9.",
    SCOPE + " is not purchased separately and is included in our price.",
    SCOPE + " has no separate procurement; it is included.",
    SCOPE + " is included regardless of alternates.",
    SCOPE + " is included in the base bid and is not dependent on any alternate.",
    SCOPE + " is included whether or not Alternate 07 is exercised.",
])
def test_same_contract_and_negated_wording_still_awards(clause):
    award = _award(clause)
    assert award["decision"] == "award"
    assert award["recommended_vendor"] == "Cheap Commissioning"


def test_accepted_alternate_resolves_conditional_scope():
    clause = SCOPE + " will be included only if the construction manager exercises Add Alternate 07."
    alt_line = lambda c: {"id": "ALT-07", "status": "alternate", "quantity": 1, "unit": "lot", "extended_price": 0,
                          "evidence": c("Add Alternate 07, witness testing: 0 USD")}
    held = _award(clause, alternate_line=alt_line)
    assert not _is_unsafe(held)
    accepted = _award(clause, alternate_line=alt_line,
                      alternates=[{"item_id": "ALT-07", "accepted": True, "direction": "add"}])
    assert accepted["decision"] == "award" and accepted["recommended_vendor"] == "Cheap Commissioning"
    declined = _award(clause, alternate_line=alt_line,
                      alternates=[{"item_id": "ALT-07", "accepted": False, "direction": "add"}])
    assert not _is_unsafe(declined)


# ---- catalogue maker aliases -------------------------------------------------------------------------------------
def _verdicts(rows):
    docs = [{"role": "spec", "text": "Transformer\nMinimum rated power: 2850 kVA", "name": "spec.txt"},
            {"role": "library", "text": "manufacturer,model,rated_kva\n" + rows, "name": "yard.csv"}]
    with closing(Store(":memory:")) as store:
        raw = core.find_alternatives(CaseInput.model_validate({"documents": docs}), store).model_dump(mode="json")
    return sorted(c["verdict"] for c in raw["candidates"]), raw


@pytest.mark.parametrize("a,b", [
    ("Glacier Drive Corp", "Glacier Drive Corp, LLC"),
    ("Glacier Drive LLC", "Glacier Drive"),
    ("Glacier Drive, Inc.", "Glacier Drive Incorporated".replace(" Incorporated", " Inc")),
    ("Glacier Drive L.L.C.", "Glacier Drive Ltd"),
    ("Glacier Drive GmbH", "Glacier Drive"),
    ("Glacier Drive S.A.", "glacier drive"),
])
def test_legal_suffix_variants_of_one_maker_hold_on_conflicting_sku(a, b):
    verdicts, raw = _verdicts(f'"{a}",GD-635,3100\n"{b}",GD-635,2300')
    assert "supported" not in verdicts
    assert verdicts == ["needs_confirmation"]


def test_distinct_makers_reusing_a_sku_stay_separate():
    verdicts, _ = _verdicts("Glacier Drive Corp,GD-635,3100\nMeridian Electric LLC,GD-635,2300")
    assert verdicts == ["falls_short", "supported"]


def test_suffix_only_difference_is_not_the_whole_name():
    verdicts, _ = _verdicts("Corp,GD-635,3100\nLtd,GD-635,2300")
    assert verdicts == ["falls_short", "supported"]


# ---- transcript negation ----------------------------------------------------------------------------------------
def _blockers(text):
    raw = ingest_site_media({"transcripts": [{"file": "w.vtt", "text": "WEBVTT\n\n00:00:01.000 --> 00:00:09.000\nForeman: " + text + "\n"}]})
    return raw


@pytest.mark.parametrize("text", [
    "There is no scaffolding blocking the door. The door is 1100 mm wide.",
    "The scaffolding is not blocking the door.",
    "No debris and no scaffolding on the west side.",
    "Nothing is obstructed at the entry.",
    "The door is unblocked and clear of debris.",
    "The scaffolding has been removed from the door.",
])
def test_negated_obstruction_is_not_a_blocker(text):
    assert _blockers(text).blockers == []


@pytest.mark.parametrize("text", [
    "Scaffolding is blocking the west door.",
    "The door is blocked by debris.",
    "There is no debris but scaffolding is blocking the door.",
])
def test_present_obstruction_is_a_blocker(text):
    assert [b.value for b in _blockers(text).blockers]


def test_historical_cleared_obstruction_is_not_a_blocker_but_is_flagged_with_timecode():
    raw = _blockers("The door was blocked yesterday, the scaffolding was cleared this morning.")
    assert raw.blockers == []
    assert any("00:00:01" in item for item in raw.needs_human)


@pytest.mark.parametrize("text", [
    "I think the scaffolding might be blocking the door.",
    "The door was blocked yesterday.",
])
def test_ambiguous_obstruction_stays_a_review_lead_with_timecode(text):
    raw = _blockers(text)
    assert raw.blockers and raw.blockers[0].timestamp_start
    assert "confirm" in raw.blockers[0].note.lower()


def test_measurement_binds_to_its_own_object():
    raw = _blockers("The door is 1100 mm wide, and the scaffolding leaves 600 mm.")
    values = {f.field: f.value for f in raw.facts}
    assert values.get("door_width_mm") == 1100.0
    assert 600.0 not in values.values()
    raw = _blockers("The pipe rack is 500 mm from the wall. The door is 900 mm wide.")
    assert {f.value for f in raw.facts} == {900.0}
