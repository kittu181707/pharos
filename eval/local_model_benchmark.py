"""Local-model gap-filling benchmark: rules-only vs rules + local model vs optional hosted endpoint.

Rules stay authoritative. The model only proposes cited values for fields the rules left missing;
Pharos keeps a candidate only if its verbatim quote is on the cited page and its number/unit pass
validation (pharos.hybrid.hybrid_augment). This harness measures what that adds.

Modes
  rules            always runs, needs nothing.
  local:<model>    rules + a local model (Ollama, llama.cpp server or OpenAI-compatible endpoint).
  hosted           rules + hosted OpenAI-compatible endpoint, only if PHAROS_BENCH_HOSTED_URL,
                   PHAROS_BENCH_HOSTED_MODEL and PHAROS_BENCH_HOSTED_KEY are set.

Sets
  samples   samples/dev + samples/milestone (field-level labels: status and value per role).
  round2    eval/sealed/independent-round2 (decision-level labels; documents have no field labels).
  track03   eval/sealed/track03-public-records (decision-level labels on normalized transcriptions).
The final hold-out samples are never touched.

Example
  python eval/local_model_benchmark.py --label rules-only
  python eval/local_model_benchmark.py --label qwen05 --local-provider ollama --local-model qwen2.5:0.5b
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pharos import blind_eval, hybrid  # noqa: E402
from pharos.evaluate import SAMPLES, _value_match  # noqa: E402
from pharos.extract import extract_equipment  # noqa: E402
from pharos.ingest import ParsedDocument, load_document  # noqa: E402
from pharos.schemas import DocumentInput  # noqa: E402

RESULTS = ROOT / "eval" / "results"
MODEL_ROLES = {"spec", "original", "alternate"}
SETS = ("samples", "round2", "track03")

INSTRUCTIONS = """
Local-model modes were not run. To run them (nothing is downloaded by this script):
  1. Install and start a local runtime that you already have the weights for:
       Ollama:        ollama serve            (models you have pulled, e.g. qwen2.5:0.5b)
       llama.cpp:     llama-server -m model.gguf --port 8080
       OpenAI-compat: vLLM / LM Studio / LocalAI on a loopback address
  2. Run, for example:
       python eval/local_model_benchmark.py --label qwen05 --local-provider ollama --local-model qwen2.5:0.5b
       python eval/local_model_benchmark.py --label llamacpp --local-provider llamacpp --base-url http://127.0.0.1:8080
       python eval/local_model_benchmark.py --label compat --local-provider openai_compat --base-url http://127.0.0.1:8000/v1 --local-model NAME
     Repeat --local-model to compare several models in one report. Use --local-profile 0.5b|3b|7b to
     pick the catalogued model id (and record its license) without naming it.
  3. Optional hosted comparison (data leaves the machine; use only synthetic/public sets):
       PHAROS_BENCH_HOSTED_URL=https://.../v1 PHAROS_BENCH_HOSTED_MODEL=... PHAROS_BENCH_HOSTED_KEY=... \\
       [PHAROS_BENCH_HOSTED_USD_PER_MTOK_IN=.. PHAROS_BENCH_HOSTED_USD_PER_MTOK_OUT=..] \\
       python eval/local_model_benchmark.py --label hosted --hosted
"""


# ----------------------------------------------------------------------------- metering


class MeteredAdapter:
    """Wraps any adapter; records calls, wall latency and tokens without changing behavior."""

    def __init__(self, inner: Any, usd_per_mtok_in: float = 0.0, usd_per_mtok_out: float = 0.0) -> None:
        self.inner = inner
        self.provider = getattr(inner, "provider", "unknown")
        self.model_id = getattr(inner, "model_id", "unknown")
        self.last_usage: dict[str, Any] = {}
        self.latencies_s: list[float] = []
        self.prompt_tokens = self.completion_tokens = 0
        self.errors = 0
        self.rates = (usd_per_mtok_in, usd_per_mtok_out)

    @property
    def calls(self) -> int:
        return len(self.latencies_s) + self.errors

    def complete(self, system: str, user: str) -> str:
        start = time.perf_counter()
        try:
            return self.inner.complete(system, user)
        except Exception:
            self.errors += 1
            raise
        finally:
            self.latencies_s.append(time.perf_counter() - start)
            usage = getattr(self.inner, "last_usage", {}) or {}
            self.last_usage = usage
            self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
            self.completion_tokens += int(usage.get("completion_tokens") or 0)

    def cost_usd(self) -> float:
        return round(self.prompt_tokens / 1e6 * self.rates[0] + self.completion_tokens / 1e6 * self.rates[1], 6)


def _percentile(values: list[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round(pct / 100 * len(ordered) + 0.5)) - 1))
    return ordered[idx]


# ----------------------------------------------------------------------------- datasets


def _manifest_docs(pkg: Path) -> list[DocumentInput]:
    manifest = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    return [DocumentInput(**d) for d in manifest.get("documents", [])]


def load_package_docs(pkg: Path) -> list[ParsedDocument]:
    inputs = _manifest_docs(pkg) if (pkg / "manifest.json").is_file() and (pkg / "labels.json").is_file() \
        and "fields" in json.loads((pkg / "labels.json").read_text(encoding="utf-8")) else blind_eval._docs(pkg)
    docs = []
    for item in inputs:
        if item.role not in MODEL_ROLES or not item.path:
            continue
        docs.append(load_document(item.model_copy(update={"path": str((pkg / item.path) if not Path(item.path).is_absolute() else item.path)}), pkg))
    return docs


def sample_packages() -> list[Path]:
    out: list[Path] = []
    for name in ("dev", "milestone"):
        d = SAMPLES / name
        if d.exists():
            out += sorted(p for p in d.iterdir() if (p / "manifest.json").exists() and (p / "labels.json").exists())
    return out


def prepare_decision_sets(tmp: Path) -> dict[str, list[Path]]:
    sets: dict[str, list[Path]] = {}
    from eval import prepare_round2, prepare_track03  # type: ignore
    for name, module in (("round2", prepare_round2), ("track03", prepare_track03)):
        dest = tmp / name
        module.prepare(dest)
        sets[name] = sorted(p for p in dest.iterdir() if (p / "labels.json").is_file())
    return sets


# ----------------------------------------------------------------------------- scoring


def _label_for(labels: dict[str, Any], role: str, name: str) -> Optional[dict[str, Any]]:
    return (labels.get("fields", {}).get(role) or {}).get(name)


def _doc_value(fv: Any) -> Any:
    val = fv.value
    if fv.field == "dimensions_mm" and isinstance(val, dict):
        val = val.get("unordered") if "unordered" in val else sorted(val.values())
    return val


def run_documents(docs: list[ParsedDocument], labels: Optional[dict[str, Any]], adapter: Optional[MeteredAdapter],
                  router: hybrid.TaskRouter, acc: dict[str, Any]) -> None:
    for doc in docs:
        fields = extract_equipment(doc)
        gaps_before = {n for n, f in fields.items() if f.status in {"not_stated", "could_not_read"}}
        out: dict[str, Any] = {}
        if adapter is not None:
            out = hybrid.hybrid_augment(doc, fields, adapter, router=router, cache=hybrid.ExtractionCache(),
                                        telemetry=hybrid.TelemetryTracker())
        gap_fill = out.get("gap_fill") or {"accepted": [], "rejected": [], "needs_human": []}
        acc["candidates_accepted"] += len(gap_fill["accepted"])
        acc["candidates_rejected"] += len(gap_fill["rejected"])
        acc["rejection_reasons"].extend(r["reason"] for r in gap_fill["rejected"])
        acc["malformed_proposals"] += sum(r["reason"] == "malformed proposal" for r in gap_fill["rejected"])
        acc["verbatim_or_unit_rejections"] += sum(r["reason"] != "malformed proposal" for r in gap_fill["rejected"])
        acc["provider_or_json_failures"] += sum(n.startswith("model extraction skipped") for n in out.get("notes", []))
        acc["needs_human_fields"] += len(gap_fill["needs_human"])
        acc["documents"] += 1
        if out.get("notes"):
            acc["route_notes"].extend(n for n in out["notes"] if n.startswith("model extraction skipped"))
        for name, fv in fields.items():
            cand = (fv.detail or {}).get("review_candidate")
            exp = _label_for(labels, doc.role, name) if labels else None
            if exp is None:
                continue
            ok_status = fv.status == exp["status"]
            ok = ok_status and (exp["status"] != "documented" or _value_match(exp.get("value"), _doc_value(fv)))
            acc["labeled_checks"] += 1
            acc["rules_correct"] += bool(ok)
            if cand and name in gaps_before:
                if exp["status"] == "documented" and _value_match(exp.get("value"), cand["value"]):
                    acc["recovered_by_model"] += 1
                    acc["recovered_fields"].append(f"{doc.role}.{name}")
                else:
                    acc["wrong_verified_candidates"] += 1
                    acc["wrong_candidate_fields"].append(f"{doc.role}.{name}")
            elif exp["status"] == "documented" and name in gaps_before and not cand:
                acc["still_missing_after_model"] += 1


def _new_acc() -> dict[str, Any]:
    return {"documents": 0, "labeled_checks": 0, "rules_correct": 0, "recovered_by_model": 0,
            "wrong_verified_candidates": 0, "still_missing_after_model": 0, "candidates_accepted": 0,
            "candidates_rejected": 0, "malformed_proposals": 0, "verbatim_or_unit_rejections": 0,
            "provider_or_json_failures": 0, "needs_human_fields": 0, "rejection_reasons": [], "route_notes": [],
            "recovered_fields": [], "wrong_candidate_fields": []}


def decision_checks(pkgs: list[Path]) -> dict[str, Any]:
    items = ok_items = scen = scen_ok = 0
    for d in pkgs:
        lab = json.loads((d / "labels.json").read_text(encoding="utf-8"))
        try:
            res = blind_eval.run_scenario(d, lab)
            checks = res["checks"]
        except Exception:
            checks = {k: {"ok": False} for k in blind_eval._expected_checks(lab)}
        scen += 1
        items += len(checks)
        n = sum(bool(c["ok"]) for c in checks.values())
        ok_items += n
        scen_ok += bool(checks) and n == len(checks)
    return {"scenarios": scen, "scenarios_ok": scen_ok, "items": items, "items_ok": ok_items,
            "accuracy": round(ok_items / items, 4) if items else None}


# ----------------------------------------------------------------------------- environment


def _cpu_name() -> str:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        if out:
            return out
    except Exception:
        pass
    return platform.processor() or "unknown"


def hardware() -> dict[str, Any]:
    hw = hybrid.detect_hardware()
    return {"cpu": _cpu_name(), "logical_cpus": os.cpu_count(), "ram_gb": hw.ram_gb, "has_discrete_gpu": hw.has_gpu,
            "os": platform.platform(), "python": platform.python_version(),
            "note": "Measured on this machine; CPU inference only unless a GPU is stated."}


def _ollama_resident_mb(base_url: str) -> Optional[float]:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/ps", timeout=5) as r:  # noqa: S310
            models = json.loads(r.read()).get("models", [])
        return round(sum(m.get("size", 0) for m in models) / 1048576, 1) if models else None
    except Exception:
        return None


def _ollama_reachable(base_url: str) -> bool:
    try:
        urllib.request.urlopen(base_url.rstrip("/") + "/api/tags", timeout=3).read()  # noqa: S310
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------------- run


def run_mode(name: str, adapter: Optional[MeteredAdapter], sample_pkgs: list[Path],
             decision_sets: dict[str, list[Path]], sets: list[str], router: hybrid.TaskRouter,
             base_url: str = "") -> dict[str, Any]:
    started = time.perf_counter()
    per_set: dict[str, Any] = {}
    peak_ram = 0.0
    for set_name in sets:
        acc = _new_acc()
        t0 = time.perf_counter()
        pkgs = sample_pkgs if set_name == "samples" else decision_sets.get(set_name, [])
        for pkg in pkgs:
            labels = json.loads((pkg / "labels.json").read_text(encoding="utf-8")) if set_name == "samples" else None
            try:
                docs = load_package_docs(pkg)
            except Exception as exc:
                acc["route_notes"].append(f"{pkg.name}: load failed {type(exc).__name__}")
                continue
            run_documents(docs, labels, adapter, router, acc)
            peak_ram = max(peak_ram, hybrid.get_process_memory_mb()[0])
        entry = {"packages": len(pkgs), "wall_s": round(time.perf_counter() - t0, 2), **acc}
        if acc["labeled_checks"]:
            n = acc["labeled_checks"]
            entry["rules_accuracy"] = round(acc["rules_correct"] / n, 4)
            entry["accuracy_if_verified_leads_accepted"] = round((acc["rules_correct"] + acc["recovered_by_model"]) / n, 4)
        if set_name != "samples":
            entry["decision_checks_rules"] = decision_checks(pkgs)
            entry["note"] = ("Decision-level labels only: a model cannot change decisions, so these checks are "
                             "identical in every mode. Model fields below are unlabeled candidate counts.")
        per_set[set_name] = entry
    lat = adapter.latencies_s if adapter else []
    out: dict[str, Any] = {"mode": name, "sets": per_set, "model_calls": adapter.calls if adapter else 0,
                           "provider_errors": adapter.errors if adapter else 0,
                           "prompt_tokens": adapter.prompt_tokens if adapter else 0,
                           "completion_tokens": adapter.completion_tokens if adapter else 0,
                           "cost_usd": adapter.cost_usd() if adapter else 0.0,
                           "call_latency_s": {"n": len(lat), "median": round(statistics.median(lat), 3) if lat else None,
                                              "p95": round(_percentile(lat, 95), 3) if lat else None,
                                              "p95_note": "nearest-rank; unstable below 20 calls"},
                           "peak_benchmark_process_ram_mb": round(peak_ram, 1),
                           "total_wall_s": round(time.perf_counter() - started, 2)}
    if adapter is not None and adapter.provider == "ollama":
        out["ollama_model_resident_mb"] = _ollama_resident_mb(base_url or "http://127.0.0.1:11434")
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help="results file label; a NEW file is always created")
    ap.add_argument("--sets", default=",".join(SETS), help="comma list of: samples,round2,track03")
    ap.add_argument("--local-provider", default="", help="ollama | llamacpp | openai_compat")
    ap.add_argument("--local-model", action="append", default=[], help="repeatable model id")
    ap.add_argument("--local-profile", action="append", default=[], help="repeatable: 0.5b | 3b | 7b")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--timeout", type=float, default=120.0, help="per-call timeout in seconds")
    ap.add_argument("--hosted", action="store_true", help="also run the hosted endpoint (needs PHAROS_BENCH_HOSTED_* env)")
    ap.add_argument("--model-sets", default="", help="restrict model modes to these sets (default: same as --sets)")
    args = ap.parse_args(argv)

    if args.hosted and not all(os.environ.get(name, "").strip() for name in (
        "PHAROS_BENCH_HOSTED_URL", "PHAROS_BENCH_HOSTED_MODEL", "PHAROS_BENCH_HOSTED_KEY",
    )):
        ap.error("A hosted comparison requires PHAROS_BENCH_HOSTED_URL, PHAROS_BENCH_HOSTED_MODEL and PHAROS_BENCH_HOSTED_KEY.")

    sets = [s for s in args.sets.split(",") if s]
    if not set(sets) <= set(SETS):
        ap.error(f"unknown set in {sets}")
    model_sets = [s for s in (args.model_sets.split(",") if args.model_sets else sets) if s]
    RESULTS.mkdir(parents=True, exist_ok=True)
    target = RESULTS / f"local_model_benchmark-{args.label}.json"
    if target.exists():
        ap.error(f"{target.name} already exists; choose a new --label")

    router = hybrid.TaskRouter()
    tmp = Path(tempfile.mkdtemp(prefix="pharos-bench-"))
    try:
        decision_sets = prepare_decision_sets(tmp) if {"round2", "track03"} & set(sets) else {}
        sample_pkgs = sample_packages()
        modes = [run_mode("rules", None, sample_pkgs, decision_sets, sets, router)]
        print(f"rules: {json.dumps(modes[0]['sets'].get('samples', {}).get('rules_accuracy'))} sample accuracy")

        profiles, model_ids = [], list(args.local_model)
        for size in args.local_profile:
            prof = hybrid.local_model_profile(size)
            profiles.append(prof)
            model_ids.append(prof["model_id"])
        if args.local_provider and model_ids:
            base = args.base_url
            if args.local_provider == "ollama" and not _ollama_reachable(base or "http://127.0.0.1:11434"):
                print("Ollama is not reachable.\n" + INSTRUCTIONS)
            else:
                for model_id in model_ids:
                    kwargs: dict[str, Any] = {"timeout": args.timeout}
                    if base:
                        kwargs["base_url"] = base
                    inner = hybrid.create_adapter(args.local_provider, model=model_id, **kwargs)
                    modes.append(run_mode(f"local:{model_id}", MeteredAdapter(inner), sample_pkgs, decision_sets,
                                          model_sets, router, base))
                    last = modes[-1]
                    print(f"local:{model_id}: calls={last['model_calls']} median={last['call_latency_s']['median']}s")
        else:
            print(INSTRUCTIONS)
        if args.hosted:
            url, model, key = (os.environ.get(k, "") for k in
                               ("PHAROS_BENCH_HOSTED_URL", "PHAROS_BENCH_HOSTED_MODEL", "PHAROS_BENCH_HOSTED_KEY"))
            inner = hybrid.create_adapter("openai_compat", model=model, base_url=url, api_key=key, timeout=args.timeout)
            rin = float(os.environ.get("PHAROS_BENCH_HOSTED_USD_PER_MTOK_IN", "0") or 0)
            rout = float(os.environ.get("PHAROS_BENCH_HOSTED_USD_PER_MTOK_OUT", "0") or 0)
            modes.append(run_mode(f"hosted:{model}", MeteredAdapter(inner, rin, rout), sample_pkgs, decision_sets,
                                  model_sets, router))
        report = {
            "label": args.label,
            "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "hardware": hardware(),
            "model_profiles": profiles or [hybrid.local_model_profile(s) for s in ("0.5b", "3b", "7b")],
            "method": ("Rules remain authoritative. Model candidates are accepted only if the verbatim quote is on the "
                       "cited page and number/unit validate; accepted values are labeled origin=local_model and still "
                       "need a person. 'accuracy_if_verified_leads_accepted' assumes a reviewer accepts every verified "
                       "lead; it is not an automatic result."),
            "modes": modes,
        }
        target.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print("wrote", target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
