"""Extended local benchmark: cold vs warm latency, percentiles, memory, hardware, and trust probes."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import sys
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pharos import core  # noqa: E402
from pharos.ingest import parse_bytes  # noqa: E402
from pharos.provenance import build_decision_provenance, run_fabrication_audit  # noqa: E402
from pharos.reliability import SLOTracker, percentile, run_local_security_probe  # noqa: E402
from pharos.schemas import CaseInput  # noqa: E402
from pharos.store import Store  # noqa: E402

DEFAULT_SAMPLE = ROOT / "samples" / "dev" / "dev-01-oakridge"
DEFAULT_OUT = ROOT / "eval" / "results" / "extended-local-benchmark.json"


def _peak_rss_mb() -> float | None:
    if os.name == "nt":
        try:
            class _MemCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _MemCounters()
            counters.cb = ctypes.sizeof(_MemCounters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            fn = getattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
            fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemCounters), ctypes.c_ulong]
            fn.restype = ctypes.c_bool
            if fn(handle, ctypes.byref(counters), counters.cb):
                return round(counters.PeakWorkingSetSize / (1024 * 1024), 3)
        except Exception:
            return None
    try:
        import resource

        rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
        return round(rss_kb / divisor, 3)
    except Exception:
        return None


def _total_ram_gb() -> float | None:
    if os.name == "nt":
        try:
            class _MemStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemStatusEx()
            status.dwLength = ctypes.sizeof(_MemStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return round(status.ullTotalPhys / (1024**3), 2)
        except Exception:
            return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round((pages * page_size) / (1024**3), 2)
    except Exception:
        return None


def hardware_metadata() -> dict[str, Any]:
    return {
        "os": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "total_ram_gb": _total_ram_gb(),
        "python_version": platform.python_version(),
    }


def run_extended_benchmark(
    sample_dir: Path | str = DEFAULT_SAMPLE,
    *,
    warm_iterations: int = 5,
    out_path: Path | str | None = None,
) -> dict[str, Any]:
    """Benchmark cold vs warm latency, memory, SLO compliance, and trust checks."""
    pkg = str(Path(sample_dir).resolve())
    tools = [
        ("check_submittal", core.check_submittal),
        ("compare_substitution", core.compare_substitution),
        ("screen_consequences", core.screen_consequences),
        ("decide_and_ask", core.decide_and_ask),
    ]

    tracemalloc.start()
    tracker = SLOTracker()
    tool_metrics: dict[str, dict[str, Any]] = {}
    last_outputs: dict[str, Any] = {}

    # Cold-start: fresh Store per tool invocation
    for name, fn in tools:
        st_cold = Store(":memory:")
        t0 = perf_counter()
        out = fn(CaseInput(case_id=f"bench-cold-{name}", package_dir=pkg), st_cold)
        cold_ms = round(1000.0 * (perf_counter() - t0), 3)
        tracker.record_output(name, out, latency_ms=cold_ms)
        last_outputs[name] = out
        tool_metrics[name] = {"cold_start_ms": cold_ms, "warm_runs_ms": []}

    # Warm-start: reuse Store across repeated runs
    warm_store = Store(":memory:")
    for iteration in range(warm_iterations):
        for name, fn in tools:
            t0 = perf_counter()
            out = fn(CaseInput(case_id=f"bench-warm-{name}", package_dir=pkg), warm_store)
            warm_ms = round(1000.0 * (perf_counter() - t0), 3)
            tracker.record_output(name, out, latency_ms=warm_ms)
            tool_metrics[name]["warm_runs_ms"].append(warm_ms)
            last_outputs[name] = out

    _, traced_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    for name, metrics in tool_metrics.items():
        all_runs = [metrics["cold_start_ms"], *metrics["warm_runs_ms"]]
        warm_runs = metrics["warm_runs_ms"]
        metrics["warm_mean_ms"] = round(sum(warm_runs) / len(warm_runs), 3) if warm_runs else 0.0
        metrics["p50_ms"] = percentile(all_runs, 50.0)
        metrics["p95_ms"] = percentile(all_runs, 95.0)
        metrics["p99_ms"] = percentile(all_runs, 99.0)

    slo_report = tracker.evaluate()
    provenance = build_decision_provenance(
        last_outputs["decide_and_ask"],
        submittal_check=last_outputs["check_submittal"],
        screen_result=last_outputs["screen_consequences"],
        compare_result=last_outputs["compare_substitution"],
    )
    source_texts: dict[str, str] = {}
    for pdf in sorted(Path(pkg).glob("*.pdf")):
        parsed = parse_bytes(pdf.name, pdf.read_bytes(), "reference")
        source_texts[pdf.name] = "\n".join(page.text for page in parsed.pages)
    schedule_path = Path(pkg) / "schedule.json"
    if schedule_path.exists():
        source_texts[schedule_path.name] = schedule_path.read_text(encoding="utf-8")
    fabrication = run_fabrication_audit(last_outputs["decide_and_ask"], source_texts=source_texts)
    security = run_local_security_probe()

    report: dict[str, Any] = {
        "benchmark": "pharos-extended-local-benchmark",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sample_case": Path(sample_dir).name,
        "warm_iterations": warm_iterations,
        "hardware": hardware_metadata(),
        "memory": {
            "tracemalloc_peak_mb": round(traced_peak_bytes / (1024 * 1024), 3),
            "process_peak_rss_mb": _peak_rss_mb(),
        },
        "tools": tool_metrics,
        "slo_compliance": slo_report.model_dump(mode="json"),
        "provenance_summary": {
            "case_id": provenance.case_id,
            "nodes": len(provenance.nodes),
            "edges": len(provenance.edges),
            "is_acyclic": provenance.is_acyclic(),
        },
        "fabrication_audit": fabrication.model_dump(mode="json"),
        "security_probe": security.model_dump(mode="json"),
    }

    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Pharos extended local benchmark.")
    parser.add_argument("--sample", default=str(DEFAULT_SAMPLE), help="Sample case directory")
    parser.add_argument("--warm-iterations", type=int, default=5, help="Warm-start iterations per tool")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output JSON path")
    args = parser.parse_args()
    report = run_extended_benchmark(args.sample, warm_iterations=args.warm_iterations, out_path=args.out)
    print(json.dumps(
        {
            "out": str(args.out),
            "slo_compliant": report["slo_compliance"]["compliant"],
            "p50_ms": report["slo_compliance"]["p50_ms"],
            "p95_ms": report["slo_compliance"]["p95_ms"],
            "p99_ms": report["slo_compliance"]["p99_ms"],
            "peak_rss_mb": report["memory"]["process_peak_rss_mb"],
            "security_passed": report["security_probe"]["passed"],
        },
        indent=2,
    ))


if __name__ == "__main__":
    main()
