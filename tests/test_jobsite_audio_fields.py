import pytest

from pharos.multimodal import ingest_jobsite_audio


def _observation(quote):
    transcript = f"[00:12-00:19] Foreman: {quote}"
    result = ingest_jobsite_audio(transcript.encode("utf-8"), filename="walkthrough.txt")
    observation, = result.observations
    assert (observation.timestamp_start, observation.timestamp_end) == ("00:12", "00:19")
    assert observation.verbatim_quote == quote
    for key, field in observation.fields.items():
        assert field.value == observation.extracted_data[key]
        evidence, = field.evidence
        assert evidence.quote == quote
        assert evidence.document == result.file
        assert evidence.sha256 == result.sha256
    return observation


def test_spoken_nameplate_and_clearance():
    observation = _observation(
        "transformer T1 nameplate shows 2500 kVA, impedance 5.75 percent, door is 2.3 metres wide"
    )
    assert observation.category == "nameplate_rating"
    assert observation.equipment_tag == "T1"
    assert {key: (field.value, field.unit) for key, field in observation.fields.items()} == {
        "equipment_tag": ("T1", None),
        "kva": (2500, "kVA"),
        "impedance_pct": (5.75, "%"),
        "clearance_width_mm": (2300, "mm"),
    }


@pytest.mark.parametrize("reading", ["impedance 5.75 percent", "5.75 % Z", "%Z 5.75", "Z = 5.75%"])
def test_impedance_notation(reading):
    observation = _observation(reading)
    assert observation.category == "nameplate_rating"
    assert observation.fields["impedance_pct"].value == 5.75


@pytest.mark.parametrize(
    ("quote", "tag"),
    [("transformer T1", "T1"), ("TX-1", "TX-1"), ("XFMR 2", "XFMR 2"), ("switchgear SWGR-A", "SWGR-A")],
)
def test_equipment_tag_notation(quote, tag):
    observation = _observation(quote)
    assert observation.equipment_tag == tag
    assert observation.fields["equipment_tag"].value == tag


@pytest.mark.parametrize("quote", ["95 percent complete", "95% complete", "Impedance unreadable, 95% complete"])
def test_unrelated_percentages(quote):
    observation = _observation(quote)
    assert "impedance_pct" not in observation.extracted_data
    assert "impedance_pct" not in observation.fields


@pytest.mark.parametrize(
    ("quote", "category"),
    [
        ("Nameplate shows 2500 kVA", "nameplate_rating"),
        ("The door is 2.3 metres wide", "site_constraint"),
        ("Crane setup is behind schedule", "rigging_issue"),
        ("Shipping paperwork is ready", "other"),
        ("Delivery is on time, but crane setup is late", "rigging_issue"),
        ("Delivery is not delayed", "other"),
        ("Delivery of TX-1 is delayed 3 weeks", "delivery_delay"),
        ("Shipping slipped by 2 weeks", "delivery_delay"),
        ("Lead time was pushed back 2 weeks", "delivery_delay"),
    ],
)
def test_delivery_delay_requires_shipping_context_and_delay(quote, category):
    assert _observation(quote).category == category


def test_equipment_tag_needs_prefix_or_digit():
    from pharos.multimodal import _TAG_RE

    def tag(text):
        m = _TAG_RE.search(text)
        return (m.group(1) or m.group(2)) if m else None

    for good in ("TX-1", "SWGR-A", "MCC-2B", "GEN-3", "SB-12A", "XFMR 2"):
        assert tag(good) == good
    assert tag("transformer T1 nameplate") == "T1"
    for bad in ("call CDC-INFO now", "PO-4471", "ABC-DEF", "rated per UL-489"):
        assert tag(bad) is None
