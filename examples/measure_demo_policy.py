"""Measure cold local policy replay, including client and server startup."""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

EXPECTED = {
    "supported": "review_recovery_options",
    "missing_evidence": "request_missing_evidence",
    "deviation": "request_alternative",
    "availability_unknown": "request_availability",
    "availability_declined": "request_alternative",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, choices=range(1, 11), default=5)
    args = parser.parse_args()
    fixture = Path("examples/pharos_procurement_policy_agent.py")
    samples = []
    normalized = None
    for _ in range(args.runs):
        start = time.perf_counter()
        trace = subprocess.run(
            [sys.executable, str(fixture), "--scenario", "all"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        samples.append(round((time.perf_counter() - start) * 1000, 3))
        rows = json.loads(trace.stdout)
        cases = {r["scenario"]: r["policy_action"] for r in rows}
        if len(rows) != 5 or cases != EXPECTED:
            raise ValueError(f"Unexpected policy actions: {cases}")
        if any(r["purchase_made"] or not r["human_approval_required"] for r in rows):
            raise ValueError("Unexpected approval boundary")
        projection = [
            {k: row[k] for k in ("scenario", "policy_action", "calls")} for row in rows
        ]
        if normalized is not None and normalized != projection:
            raise ValueError("The policy trace changed between runs")
        normalized = projection
    print(json.dumps({
        "synthetic": True,
        "scope": "Five cases per fresh Python client and local MCP server process, including setup and teardown",
        "platform": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "fixture_script_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "runs": args.runs,
        "milliseconds": samples,
        "median_ms": statistics.median(samples),
        "min_ms": min(samples),
        "max_ms": max(samples),
        "model_configuration": "disabled in child",
        "paid_model_api_fees_usd": 0,
        "local_compute_cost_measured": False,
        "trace": normalized,
    }, indent=2))


if __name__ == "__main__":
    main()
