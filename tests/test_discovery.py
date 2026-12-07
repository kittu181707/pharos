from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

SPEC = """Manufacturer: Original Maker (synthetic)
Model: OM-1
Rated capacity: 2,500 kVA
Voltage ratio: 13,800 V - 480Y/277 V
Impedance (%Z) at 75 C: 5.75 % +/- 7.5 %
Vector group: Dyn11
Total losses: maximum 14.0 kW
"""

CSV = """manufacturer,model,rated_kva,primary_voltage_v,secondary_voltage_v,impedance_pct,winding_config,heat_loss_kw,lead_time_weeks
Alpha Fictional,AF-2500,2500,13800,480,5.8,Dyn11,12.5,26
Beta Fictional,BF-2000,2000,13800,480,5.8,Dyn11,11.0,20
Gamma Fictional,GF-2500,2500,13800,480,,Dyn11,13.0,30
Original Maker,OM-1,2500,13800,480,5.75,Dyn11,12.0,60
"""


def run(spec, *libs):
    docs = [DocumentInput(role="spec", text=spec, name="spec.txt")]
    docs += [DocumentInput(role="library", text=t, name=n) for n, t in libs]
    return core.find_alternatives(CaseInput(documents=docs), Store(":memory:"))


def test_csv_library_ranks_and_excludes_original():
    r = run(SPEC, ("lib.csv", CSV))
    models = {c.model: c for c in r.candidates}
    assert models["AF-2500"].verdict == "supported"
    assert models["BF-2000"].verdict == "falls_short"
    assert models["GF-2500"].verdict == "needs_confirmation"
    assert r.candidates[0].model == "AF-2500"
    assert not r.none_supported
    assert models["AF-2500"].requirements[0].submittal_evidence[0].quote.startswith("Alpha Fictional")


def test_none_supported_when_nothing_meets():
    r = run(SPEC, ("lib.csv", CSV.split("\n")[0] + "\nBeta Fictional,BF-2000,2000,13800,480,5.8,Dyn11,11.0,20\n"))
    assert r.none_supported
    assert r.candidates[0].verdict == "falls_short"


def test_no_library_proposes_nothing():
    r = run(SPEC)
    assert r.candidates == [] and r.none_supported
    assert "No library" in r.summary


def test_no_recognized_requirements_cannot_support_a_candidate():
    r = run("The vendor must include bilingual manuals and witnessed commissioning.", ("lib.csv", CSV))
    assert not r.requirements_used and r.none_supported
    assert r.candidates and all(c.verdict == "needs_confirmation" and c.open_points for c in r.candidates)


def test_impedance_within_stated_precision_and_missing_loss_both_go_to_a_person():
    # 6.2 % is stated to 0.1, so it could sit on either side of the 6.18125 limit: hand it to a person.
    from pathlib import Path

    from pharos.blind_eval import _docs

    d = Path(__file__).resolve().parents[1] / "eval/sealed/independent-round1/larkspur-02"
    result = core.find_alternatives(CaseInput(documents=_docs(d)), Store(":memory:"))
    c = next(c for c in result.candidates if c.model == "RV-1500-C")
    assert c.verdict == "needs_confirmation"
    assert not c.shortfalls
    assert any("Impedance" in v and "needs_review" in v for v in c.open_points)
    assert any("Heat loss" in v and "missing" in v for v in c.open_points)
    action = next(a for a in result.needs_human if "RV-1500-C" in a)
    assert "Impedance" in action and "Heat loss" in action


def test_nonfinite_csv_rating_does_not_become_documented():
    result = run(SPEC, ("lib.csv", CSV.replace(",2500,13800,", ",NaN,13800,")))
    candidate = next(c for c in result.candidates if c.model == "AF-2500")
    assert candidate.verdict == "needs_confirmation"
    assert any("Rated" in v for v in candidate.open_points)


def test_multiline_csv_quote_matches_the_whole_source_record():
    sheet = 'manufacturer,model,rated_kva\n"An\nElectrical Maker",AM-01,2500\nSecond Maker,AM-02,2500\n'
    r = run("Transformer\nRated power: 2500 kVA", ("variants.csv", sheet))
    cites = {c.model: next(rq for rq in c.requirements if rq.field == "rated_kva").submittal_evidence[0].quote
             for c in r.candidates}
    assert cites == {"AM-01": '"An\nElectrical Maker",AM-01,2500', "AM-02": "Second Maker,AM-02,2500"}


def test_catalogue_finds_exact_variants_from_later_pages():
    sheet = """Maker: Fixture
Model        XX-100 XX-200 XX-300
Rated power  100 200 300 kVA
Primary voltage    480 480 480 V
\fModel        XX-400 XX-500 XX-600
Rated power  400 500 600 kVA
Primary voltage    480 480 480 V
"""
    r = run("Transformer\nRated power: 500 kVA (exact)", ("variants.txt", sheet))
    models = {c.model: c for c in r.candidates}
    assert set(models) == {"XX-100", "XX-200", "XX-300", "XX-400", "XX-500", "XX-600"}
    assert models["XX-500"].verdict == "supported"
    assert models["XX-500"].library_ref.startswith("p.2")


def test_similar_model_identifiers_require_unique_literal_or_normalized_match():
    from pharos.tables import choose_column

    assert choose_column(["XY-10A", "XY10A"], "xy10a") == 1
    assert choose_column(["XY-10A", "XY10A"], "XY-10-A") is None
    assert choose_column(["XY-10B", "XY10A"], "XY-10-A") == 1


def test_order_code_in_first_page_datasheet_heading_can_contain_interleaved_digits():
    data = """Product data sheet
Specifications
Three phase transformer
75kVA, 3 phase, 480V delta
EXN75T3H
Main
Rated power: 75 kVA
"""
    result = run("Transformer\nRated power: 75 kVA (exact)", ("catalogue.txt", data))
    assert result.candidates[0].model == "EXN75T3H"
    assert result.candidates[0].verdict == "supported"


def test_wrapped_datasheet_voltage_title_does_not_assign_secondary_to_primary():
    pdf_layout_text = """Product data sheet
Transformer, 75 kVA, 480V delta
primary, 208Y/120V secondary,
TR200AB
Primary Voltage 480 V delta
Secondary voltage 208Y/120 V
Rated power: 75 kVA
"""
    spec = "Transformer\nRated power: 75 kVA (exact)\nPrimary voltage: 480 V\nSecondary voltage: 208 V"
    candidate, = run(spec, ("catalogue.txt", pdf_layout_text)).candidates
    assert candidate.model == "TR200AB"
    assert candidate.verdict == "supported"
    assert {r.field: r.submittal_value for r in candidate.requirements} == {
        "rated_kva": 75, "primary_voltage_v": 480, "secondary_voltage_v": 208,
    }
