from datetime import date
import json

import pytest

from pharos.vendor_public import find_uk_award_leads
from pharos.vendors import PublicAwardSearch


def _award(**extra):
    return {"id": "A", "status": "active", "suppliers": [{"id": "SUP", "name": "Test Supplier Ltd"}], **extra}


def _scope(awards, tender=None):
    release = {
        "id": "012345-2026",
        "date": "2026-12-06T10:00:00Z",
        "tender": tender if tender is not None else {"title": "Switchgear and consultancy"},
        "awards": awards,
        "parties": [{"id": "SUP", "roles": ["supplier"]}],
    }
    return find_uk_award_leads("switchgear", date(2026, 12, 1), date(2026, 12, 8), 5,
                              fetch=lambda _: json.dumps({"releases": [release]}).encode())


@pytest.mark.parametrize("bad", [None, "", "only", {"id": "only"}, False])
def test_explicit_malformed_award_links_never_inherit_tender_title(bad):
    assert not _scope([_award(relatedLots=bad)])["leads"]


@pytest.mark.parametrize("lots", [None, "lot-1", {"id": "lot-1"}, [None], [{"title": "unknown id"}]])
def test_malformed_tender_lots_never_mean_no_lots(lots):
    assert not _scope([_award()], {"title": "Switchgear and consultancy", "lots": lots})["leads"]


def test_unresolved_link_is_not_silently_dropped_from_mixed_scope():
    result = _scope(
        [_award(relatedLots=["matched", "absent"])],
        {"title": "Mixed lots", "lots": [{"id": "matched", "title": "Switchgear supply"}]},
    )
    assert result["leads"] == []


def test_duplicate_lot_id_never_uses_the_last_row_as_scope():
    result = _scope(
        [_award(relatedLots=["lot"])],
        {"title": "Mixed lots", "lots": [
            {"id": "lot", "title": "Consultancy"},
            {"id": "lot", "title": "Switchgear supply"},
        ]},
    )
    assert result["leads"] == []


def test_title_fallback_requires_one_declared_award_not_one_active_award():
    assert not _scope([_award(), {"id": "B", "status": "pending", "suppliers": []}])["leads"]


def test_single_tender_or_truly_untitled_single_resolved_lot_can_use_title():
    assert _scope([_award()])["leads"]
    result = _scope(
        [_award(relatedLots=["only"])],
        {"title": "Switchgear supply", "lots": [{"id": "only", "title": None}]},
    )
    assert result["leads"][0]["evidence"]["related_lots"] == ["only"]


def test_resolved_multi_lot_award_cites_only_matching_lot_titles():
    result = _scope(
        [_award(relatedLots=["first", "second"])],
        {"title": "Mixed", "lots": [
            {"id": "first", "title": "Switchgear supply"},
            {"id": "second", "title": "Consultancy"},
        ]},
    )
    citation = result["leads"][0]["evidence"]
    assert citation["related_lots"] == ["first", "second"]
    assert citation["matched_award_titles"] == ["Switchgear supply"]


def test_withholding_an_ambiguous_award_does_not_hide_resolved_neighbor():
    result = _scope(
        [_award(relatedLots=["absent"]), _award(id="B", relatedLots=["known"])],
        {"title": "Mixed lots", "lots": [{"id": "known", "title": "Switchgear supply"}]},
    )
    assert result["withheld_scope_award_count"] == 1
    assert PublicAwardSearch.model_validate(result).withheld_scope_award_count == 1
    assert [row["evidence"]["award_id"] for row in result["leads"]] == ["B"]


def test_malformed_placeholder_title_is_not_an_untitled_lot():
    result = _scope(
        [_award(relatedLots=["only"])],
        {"title": "Switchgear supply", "lots": [{"id": "only", "title": {"value": "unknown"}}]},
    )
    assert not result["leads"]
