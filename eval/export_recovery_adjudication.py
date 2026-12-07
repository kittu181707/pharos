"""Export input-only copies of the seven archived recovery cases for reviewer adjudication."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "sealed" / "independent-round1"


def export_cases(destination: Path):
    destination.mkdir(parents=True, exist_ok=False)
    index = {}
    for label_path in sorted(ROOT.glob("*/labels.json")):
        if json.loads(label_path.read_text(encoding="utf-8"))["kind"] != "decide":
            continue
        scenario = label_path.parent
        package = destination / scenario.name
        package.mkdir()
        hashes = {}
        for source in sorted(scenario.iterdir()):
            if source.name == "labels.json" or not source.is_file():
                continue
            shutil.copyfile(source, package / source.name)
            hashes[source.name] = hashlib.sha256(source.read_bytes()).hexdigest()
        index[scenario.name] = hashes
    (destination / "input-sha256.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    (destination / "review-form.md").write_text(
        "# Recovery adjudication\n\nReviewer role, date and conflicts of interest\n\n"
        "Read each case before viewing historical labels or Pharos output. Record your own answer first.\n\n"
        "| Case | Existing-order deadline and slack | Substitute-only outcome | Best feasible schedule plan and recovery |"
        " Buyer action and basis | Controlling PO lines and action per line | Next call and question | Evidence and open items |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        + "".join(f"| {case} | | | | | | | |\n" for case in index),
        encoding="utf-8",
    )
    if len(index) != 7:
        raise ValueError(f"Expected seven historical recovery cases, found {len(index)}.")
    print(f"Exported {len(index)} input-only case folders to {destination}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    export_cases(parser.parse_args().destination)
