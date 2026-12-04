"""Prepare the frozen Track 03 public-record cases for pharos-blind."""
import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent / "sealed" / "track03-public-records"


def write_json(path: Path, data: dict) -> None:
    path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def prepare(destination: Path) -> int:
    data = (ROOT / "cases.json").read_text(encoding="utf-8").encode("utf-8")
    expected, name = (ROOT / "SHA256SUMS").read_text(encoding="utf-8").split()
    if name != "cases.json" or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Track 03 evaluation freeze does not match cases.json.")

    dataset = json.loads(data)
    destination.mkdir(parents=True, exist_ok=False)
    for case in dataset["cases"]:
        case_id = case["id"]
        target = destination / case_id
        target.mkdir()
        kind = case["kind"]
        write_json(target / "labels.json", {
            "id": case_id, "package": case["source"], "kind": kind, "expected": case["expected"],
        })
        if kind == "assess_delivery_risk":
            write_json(target / "request.json", case["request"])
            continue
        source_url = dataset["sources"][case["source"]]["url"]
        documents = []
        for role, text in case["documents"].items():
            filename = f"{role}.txt"
            (target / filename).write_bytes(f"{text}\n\nPublic source: {source_url}\n".encode("utf-8"))
            documents.append({"role": role, "path": filename})
        documents.append({"role": "schedule", "path": "schedule.json"})
        schedule = case["schedule"]
        write_json(target / "schedule.json", schedule)
        manifest = {"id": case_id, "title": case["title"], "documents": documents}
        if "recovery_target_weeks" in schedule:
            manifest["recovery_target_weeks"] = schedule["recovery_target_weeks"]
        write_json(target / "manifest.json", manifest)
    return len(dataset["cases"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Prepared {prepare(args.destination)} hash-verified cases at {args.destination}.")
