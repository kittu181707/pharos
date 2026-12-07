"""Cross-system fuzzy entity resolution for link_procurement_records."""
import pytest

from pharos.rc_records import LinkRequest, link_procurement_records
from pharos.record_linking import (
    canonical_tag, extract_ratings, parse_model, po_key, vendor_key, _vendor_relation,
)

ERP = {"record_id": "4500123456-0010", "system": "ERP PO export", "source": "PO_EXPORT.csv row 88",
       "purchase_order_line": "4500123456-0010", "vendor": "Eaton Corp.", "model_number": "dt-2500 c",
       "description": "XFMR PADMOUNT 2500KVA 13.8KV 5.75%Z", "kva": 2500}
XER = {"record_id": "A1450", "system": "P6 XER", "source": "schedule.xer TASK row 212",
       "description": "Set TX-01 pad mounted transformer PO 4500123456 L10"}
SUB = {"record_id": "SUB-26-033-R2", "system": "Submittal", "source": "Submittal 26 12 19 p.4",
       "equipment_tag": "XFMR-01", "vendor": "Eaton Corporation", "model_number": "DT2500-C REV B",
       "description": "2,500 kVA pad-mounted transformer, 13.8 kV, 5.75 %Z"}
BID = {"record_id": "BID-7-L3", "system": "Bid", "source": "Bid tab Eaton p.2 line 3",
       "vendor": "EATON ELECTRICAL", "model_number": "DT-2500", "kva": 2500, "primary_kv": 13.8,
       "description": "Pad mount transformer 2500 kVA"}
REG = {"record_id": "V-0042", "system": "Vendor registry", "source": "registry.xlsx row 42",
       "vendor": "Eaton Corp", "description": "Eaton transformer supplier"}


def run(rows):
    return link_procurement_records(LinkRequest.model_validate({"scope": "Bldg E", "records": rows}))


def test_normalizers():
    assert {canonical_tag(t) for t in ("T1", "TX-1", "XFMR-01", "t 01")} == {"T1"}
    assert canonical_tag("T2") != canonical_tag("T1")
    assert parse_model("DT-2500 C REV B") == ("DT2500C", "DT2500")
    assert parse_model("dt2500lf")[0] == "DT2500LF"
    assert po_key(None, "PO 4500123456 LN 10") == po_key("4500123456", "0010") == "4500123456:10"
    assert vendor_key("Eaton Corp.") == vendor_key("EATON CORPORATION") == "eaton"
    assert vendor_key("Acme Co") != vendor_key("Acme")
    assert _vendor_relation("Acme Co", "Acme") == "ambiguous"
    assert _vendor_relation("Acme", "Zenith Power") == "different"
    r = extract_ratings("2,500 kVA 13.8kV Z=5.75% 4,200 kg")
    assert r == {"kva": 2500, "primary_kv": 13.8, "impedance_pct": 5.75, "weight_kg": 4200}


def test_same_transformer_across_five_systems_links_with_sources():
    res = run([ERP, XER, SUB, BID, REG])
    big = max(res.groups, key=lambda g: len(g.records))
    ids = {r.record_id for r in big.records}
    assert {"4500123456-0010", "A1450", "SUB-26-033-R2", "BID-7-L3"} <= ids
    assert big.match_status in ("linked", "probable") and not big.conflicts
    assert 0 < big.confidence <= 1 and big.confidence_basis
    for ev in big.evidence:
        assert ev.left_source and ev.right_source and ev.signals and ev.confidence_basis
        assert all(s.left_source and s.right_source for s in ev.signals)
    erp_sub = [e for e in big.evidence if {e.left_system, e.right_system} == {"ERP PO export", "Submittal"}]
    assert erp_sub and {s.field for s in erp_sub[0].signals} >= {"model_number", "vendor", "kva"}
    erp_xer = [e for e in big.evidence if {e.left_system, e.right_system} == {"ERP PO export", "P6 XER"}]
    assert erp_xer and erp_xer[0].signals[0].field == "purchase_order_line"
    # PO ref read out of free-text activity name is weighted down: a lead for a person, not a hard link
    assert erp_xer[0].match_status == "probable" and "description text" in erp_xer[0].signals[0].detail


def test_order_independent():
    a = run([ERP, XER, SUB, BID, REG])
    b = run([REG, BID, SUB, XER, ERP])
    key = lambda r: [(g.match_status, g.confidence, sorted(x.record_id for x in g.records)) for g in r.groups]
    assert key(a) == key(b)


def test_distractors_do_not_link():
    t2 = {**SUB, "record_id": "SUB-2", "equipment_tag": "TX-2", "model_number": "DT2500-C"}
    other_vendor = {"record_id": "B9", "system": "Bid", "source": "bid p9", "vendor": "Zenith Power",
                    "model_number": "DT-2500", "kva": 2500}
    other_kva = {"record_id": "B10", "system": "Quote", "source": "q p1", "vendor": "Eaton Corp",
                 "model_number": "DT-2500", "kva": 1500}
    res = run([ERP, t2, other_vendor, other_kva])
    for g in res.groups:  # nothing is auto-linked; the untagged ERP row vs tagged T2 is at most a lead for a person
        assert len(g.records) == 1 or (g.match_status != "linked" and g.needs_human), g
        assert not ({"B9", "B10"} & {r.record_id for r in g.records} and len(g.records) > 1)


def test_model_alone_and_similar_vendor_alone_never_link():
    res = run([{"record_id": "1", "system": "Bid", "source": "b", "model_number": "BB-77"},
               {"record_id": "2", "system": "Submittal", "source": "s", "model_number": "bb 77"}])
    assert all(g.match_status == "no_match" for g in res.groups)


def test_acme_co_vs_acme_goes_to_human_not_linked():
    a = {"record_id": "1", "system": "ERP", "source": "erp r1", "equipment_tag": "T1", "vendor": "Acme Co"}
    b = {"record_id": "2", "system": "Submittal", "source": "sub p1", "equipment_tag": "TX-1", "vendor": "Acme"}
    g, = run([a, b]).groups
    assert g.match_status == "conflict" and g.needs_human
    assert any(c["field"] == "vendor" for c in g.conflict_details)


def test_conflict_case_serial_matches_but_ratings_differ():
    a = {"record_id": "1", "system": "ERP", "source": "erp r1", "serial_number": "SN-0016", "kva": 2500}
    b = {"record_id": "2", "system": "Submittal", "source": "sub p1", "serial_number": "sn0016", "kva": 1500}
    res = run([a, b])
    g, = res.groups
    assert g.status == "conflict" and g.match_status == "conflict" and g.needs_human
    ev, = g.evidence
    assert ev.conflicting_fields[0].field == "kva" and ev.conflicting_fields[0].left_source == "erp r1"
    assert res.needs_human


def test_tie_between_candidates_is_not_auto_linked():
    bid = {"record_id": "B1", "system": "Bid", "source": "b1", "vendor": "Eaton", "model_number": "DT-2500", "kva": 2500}
    erp1 = {"record_id": "L1", "system": "ERP", "source": "erp 1", "vendor": "Eaton Inc", "model_number": "DT2500", "kva": 2500}
    erp2 = {**erp1, "record_id": "L2", "source": "erp 2"}
    res = run([bid, erp1, erp2])
    g, = [g for g in res.groups if len(g.records) > 1]
    assert g.match_status == "conflict" and "Multiple competing rows from the same system." in g.conflicts


def test_suffix_difference_is_probable_not_linked():
    a = {"record_id": "1", "system": "Spec", "source": "spec p1", "model_number": "DT-2500-C", "vendor": "Eaton"}
    b = {"record_id": "2", "system": "Bid", "source": "bid p1", "model_number": "DT-2500-LF", "vendor": "Eaton Corp"}
    assert all(g.match_status != "linked" for g in run([a, b]).groups)


def test_explicit_po_line_and_serial_link_cleanly():
    a = {"record_id": "L1", "system": "ERP", "source": "erp r1", "po_number": "4500123456", "purchase_order_line": "10",
         "serial_number": "SN-77"}
    b = {"record_id": "S1", "system": "Photo", "source": "IMG_0042.jpg nameplate", "purchase_order_line": "PO 4500123456 L0010",
         "serial_number": "sn77"}
    g, = run([a, b]).groups
    assert g.match_status == "linked" and not g.needs_human and g.confidence >= 0.85


def test_shared_tag_with_different_serial_is_conflict_not_dropped():
    a = {"record_id": "1", "system": "erp", "source": "erp r1", "equipment_tag": "AHU-X94", "serial_number": "A122840"}
    b = {"record_id": "2", "system": "submittal", "source": "sub p3", "equipment_tag": "AHU-X94", "serial_number": "A122841"}
    g, = run([a, b]).groups
    assert g.status == "conflict" and g.needs_human and g.conflicts
