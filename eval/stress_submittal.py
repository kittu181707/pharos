"""Layout and wording stress test for check_submittal (metamorphic, synthetic).

Each case draws one canonical transformer requirement set and one offered unit, then renders both documents
with randomly chosen, independently written phrasings for every field (units, qualifiers, separators, tables,
prose). The expected verdict is computed from the canonical numbers, not from Pharos. A correct engine must
return that verdict or abstain (missing/unreadable/conflicting/needs_review). A different definite verdict is
an error. This set is generated, so it measures robustness to wording, not real-world accuracy.

    uv run --locked python eval/stress_submittal.py --cases 400 --seed 7
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pharos import core  # noqa: E402
from pharos.schemas import CaseInput, DocumentInput  # noqa: E402
from pharos.store import Store  # noqa: E402

ABSTAIN = {"missing", "unreadable", "conflicting", "needs_review", None}


def thousands(v: float, dec: int = 0) -> str:
    return f"{v:,.{dec}f}"


def eu(v: float, dec: int = 0) -> str:
    s = f"{v:,.{dec}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


# ---------------------------------------------------------------- spec phrasings (template id, renderer)
def spec_kva(v):
    return [
        ("kva.min_colon", f"Rated power: minimum {thousands(v)} kVA"),
        ("kva.nlt", f"Rated capacity shall be not less than {thousands(v)} kVA."),
        ("kva.mva", f"Rating: not less than {v/1000:g} MVA"),
        ("kva.paren_unit", f"Rated power (kVA): {thousands(v)} minimum"),
        ("kva.atleast", f"The transformer shall be rated at least {int(v)} kVA, self-cooled."),
    ]


def spec_pri(v):
    return [
        ("pri.v", f"Primary voltage: {thousands(v)} V"),
        ("pri.kv", f"Primary voltage: {v/1000:g} kV"),
        ("pri.hv", f"HV winding: {v/1000:g} kV, three phase"),
        ("pri.rated", f"Rated primary voltage: {int(v)} V"),
    ]


def spec_sec(v):
    ln = round(v / 1.732)
    return [
        ("sec.v", f"Secondary voltage: {thousands(v)} V"),
        ("sec.wye", f"Secondary voltage: {int(v)}Y/{ln} V"),
        ("sec.lv", f"LV winding: {int(v)} V"),
    ]


def spec_imp(v, tol):
    return [
        ("imp.pm", f"Impedance: {v:.2f} % ±{tol:g} %"),
        ("imp.tolerance_word", f"Percent impedance: {v:.2f}% (tolerance ±{tol:g}%)"),
        ("imp.plusminus_ascii", f"%Z: {v:.2f} % +/- {tol:g} %"),
        ("imp.prose", f"Impedance shall be {v:.2f} percent, plus or minus {tol:g} percent."),
    ]


def spec_wind(v):
    return {
        "delta-wye": [("wind.word", "Winding connection: delta-wye"), ("wind.dyn", "Vector group: Dyn11"),
                      ("wind.prose", "Connections: delta primary, wye secondary")],
        "delta-delta": [("wind.word", "Winding connection: delta-delta"), ("wind.dd", "Vector group: Dd0")],
    }[v]


def spec_loss(v):
    return [
        ("loss.max", f"Total losses: shall not exceed {v:g} kW"),
        ("loss.maxword", f"Maximum total losses: {v:g} kW"),
        ("loss.w", f"Total losses shall not exceed {thousands(v*1000)} W at rated load."),
    ]


def spec_weight(v):
    return [
        ("wt.max", f"Total weight: maximum {thousands(v)} kg"),
        ("wt.nte", f"Total weight shall not exceed {thousands(v)} kg."),
        ("wt.lb", f"Total weight: maximum {thousands(round(v*2.20462))} lb"),
    ]


def spec_heavy(v):
    return [
        ("hv.max", f"Heaviest shipping section: maximum {thousands(v)} kg"),
        ("hv.nte", f"The heaviest shipping section shall not exceed {thousands(v)} kg."),
    ]


# ---------------------------------------------------------------- offered phrasings
def alt_kva(v):
    return [
        ("a.kva.colon", f"Rated power: {thousands(v)} kVA"),
        ("a.kva.mva", f"Rated power: {v/1000:g} MVA"),
        ("a.kva.cap", f"Rated capacity: {int(v)} kVA ONAN"),
    ]


def alt_pri(v):
    return [("a.pri.v", f"Primary voltage: {thousands(v)} V"), ("a.pri.kv", f"Primary voltage: {v/1000:g} kV"),
            ("a.pri.hv", f"HV: {v/1000:g} kV")]


def alt_sec(v):
    return [("a.sec.v", f"Secondary voltage: {thousands(v)} V"), ("a.sec.wye", f"Secondary voltage: {int(v)}Y/{round(v/1.732)} V"),
            ("a.sec.lv", f"LV: {int(v)} V")]


def alt_imp(v):
    return [("a.imp.colon", f"Impedance: {v:.2f} %"), ("a.imp.z", f"%Z at 85 C: {v:.2f} %"),
            ("a.imp.pct", f"Percent impedance: {v:.1f}%")]


def alt_wind(v):
    return {
        "delta-wye": [("a.wind.word", "Winding connection: delta-wye"), ("a.wind.dyn", "Vector group: Dyn1")],
        "delta-delta": [("a.wind.word", "Winding connection: Delta - Delta"), ("a.wind.dd", "Vector group: Dd0")],
        "wye-wye": [("a.wind.word", "Winding connection: wye-wye"), ("a.wind.yy", "Vector group: YNyn0")],
    }[v]


def alt_loss(nl, ll):
    tot = nl + ll
    return [
        ("a.loss.total", f"Total losses: {tot:g} kW"),
        ("a.loss.split", f"No-load loss: {nl:g} kW\nLoad loss: {ll:g} kW"),
        ("a.loss.w", f"Total losses: {thousands(tot*1000)} W"),
    ]


def alt_weight(v):
    return [("a.wt.kg", f"Total weight: {thousands(v)} kg"), ("a.wt.lb", f"Total weight: {thousands(round(v*2.20462))} lb"),
            ("a.wt.t", f"Total weight: {v/1000:g} t")]


def alt_heavy(v):
    return [("a.hv.kg", f"Heaviest shipping section: {thousands(v)} kg"),
            ("a.hv.lift", f"Heaviest lift (core and coil in tank): {thousands(v)} kg")]


def pick(rng, options):
    return rng.choice(options)


def build(rng: random.Random):
    kva = rng.choice([1000, 1500, 2000, 2500, 3000])
    pri = rng.choice([4160, 12470, 13800, 34500])
    sec = rng.choice([208, 480, 600])
    imp = rng.choice([5.75, 6.0, 6.5])
    tol = rng.choice([7.5, 10.0])
    wind = rng.choice(["delta-wye", "delta-delta"])
    loss = rng.choice([14.0, 18.0, 20.0, 25.0])
    wt = rng.choice([5200, 7000, 9500])
    heavy = rng.choice([3100, 4000])

    o_kva = rng.choice([kva, kva + 500, kva - 500 if kva > 1000 else kva + 1000])
    o_pri = rng.choice([pri, pri, 13200 if pri == 13800 else pri])
    o_sec = rng.choice([sec, sec, 480 if sec != 480 else 208])
    o_imp = round(rng.choice([imp, imp * 1.05, imp * 0.97, imp * 1.09, imp * 0.88]), 2)
    o_wind = rng.choice([wind, wind, "wye-wye"])
    nl = round(rng.uniform(2, 6), 1)
    ll = round(rng.choice([loss - nl - 1.0, loss - nl + 0.6, loss - nl - 3.0]), 1)
    o_wt = rng.choice([wt - 300, wt + 150, wt - 1000])
    o_heavy = rng.choice([heavy - 200, heavy + 50])

    lo, hi = imp * (1 - tol / 100), imp * (1 + tol / 100)
    total = round(nl + ll, 3)
    expected = {
        "rated_kva": "complies" if o_kva >= kva else "deviates",
        "primary_voltage_v": "complies" if o_pri == pri else "deviates",
        "secondary_voltage_v": "complies" if o_sec == sec else "deviates",
        "impedance_pct": "complies" if lo - 1e-9 <= o_imp <= hi + 1e-9 else "deviates",
        "winding_config": "complies" if o_wind == wind else "deviates",
        "heat_loss_kw": "complies" if total <= loss + 1e-9 else "deviates",
        "total_weight_kg": "complies" if o_wt <= wt else "deviates",
        "heaviest_transport_weight_kg": "complies" if o_heavy <= heavy else "deviates",
    }
    # Skip boundary cases where rounding of a rendered unit (lb) could flip the verdict.
    spec_parts = [pick(rng, spec_kva(kva)), pick(rng, spec_pri(pri)), pick(rng, spec_sec(sec)), pick(rng, spec_imp(imp, tol)),
                  pick(rng, spec_wind(wind)), pick(rng, spec_loss(loss)), pick(rng, spec_weight(wt)), pick(rng, spec_heavy(heavy))]
    alt_parts = [pick(rng, alt_kva(o_kva)), pick(rng, alt_pri(o_pri)), pick(rng, alt_sec(o_sec)), pick(rng, alt_imp(o_imp)),
                 pick(rng, alt_wind(o_wind)), pick(rng, alt_loss(nl, ll)), pick(rng, alt_weight(o_wt)), pick(rng, alt_heavy(o_heavy))]
    rng.shuffle(spec_parts)
    rng.shuffle(alt_parts)
    spec = "SECTION 26 12 19 - PAD-MOUNTED TRANSFORMER (synthetic stress document)\n\n" + "\n".join(t for _, t in spec_parts) + "\n"
    alt = ("SUBMITTAL DATA (synthetic stress document)\nManufacturer: Stress Vendor\nModel: SV-1\n\n"
           + "\n".join(t for _, t in alt_parts) + "\n")
    fields = list(expected)
    templates = dict(zip(fields, [None] * len(fields)))
    order = ["rated_kva", "primary_voltage_v", "secondary_voltage_v", "impedance_pct", "winding_config", "heat_loss_kw",
             "total_weight_kg", "heaviest_transport_weight_kg"]
    s_ids = {p[0].split(".")[0]: p[0] for p in spec_parts}
    a_ids = {p[0].split(".")[1]: p[0] for p in alt_parts}
    keys = {"rated_kva": ("kva", "kva"), "primary_voltage_v": ("pri", "pri"), "secondary_voltage_v": ("sec", "sec"),
            "impedance_pct": ("imp", "imp"), "winding_config": ("wind", "wind"), "heat_loss_kw": ("loss", "loss"),
            "total_weight_kg": ("wt", "wt"), "heaviest_transport_weight_kg": ("hv", "hv")}
    for f in order:
        sk, ak = keys[f]
        templates[f] = (s_ids[sk], a_ids[ak])
    return spec, alt, expected, templates


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--show", type=int, default=0, help="print this many failing documents")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    tally = Counter()
    by_template: dict[str, Counter] = defaultdict(Counter)
    shown = 0
    failures = []
    for i in range(args.cases):
        spec, alt, expected, templates = build(rng)
        docs = [DocumentInput(role="spec", text=spec, name="spec.txt"), DocumentInput(role="alternate", text=alt, name="alternate.txt")]
        res = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
        got = {r.field: r.verdict for r in res.requirements}
        for f, want in expected.items():
            g = got.get(f)
            kind = "correct" if g == want else "abstain" if g in ABSTAIN else "wrong"
            tally[kind] += 1
            for t in templates[f]:
                by_template[t][kind] += 1
            if kind != "correct":
                failures.append({"case": i, "field": f, "expected": want, "got": g, "templates": templates[f]})
                if shown < args.show:
                    shown += 1
                    print(f"--- case {i} field {f}: expected {want}, got {g} via {templates[f]}\n{spec}\n{alt}")
    n = sum(tally.values())
    print(f"items {n}: correct {tally['correct']} ({tally['correct']/n:.1%}), abstain {tally['abstain']} ({tally['abstain']/n:.1%}), "
          f"wrong {tally['wrong']} ({tally['wrong']/n:.1%})")
    answered = tally["correct"] + tally["wrong"]
    if answered:
        print(f"precision when answering: {tally['correct']/answered:.1%}")
    bad = sorted(((t, c) for t, c in by_template.items() if c["wrong"] or c["abstain"]), key=lambda x: -(x[1]["wrong"] * 10 + x[1]["abstain"]))
    for t, c in bad:
        print(f"  {t:22s} correct {c['correct']:4d}  abstain {c['abstain']:4d}  wrong {c['wrong']:4d}")
    if args.out:
        args.out.write_text(json.dumps({"seed": args.seed, "cases": args.cases, "tally": tally, "failures": failures}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
