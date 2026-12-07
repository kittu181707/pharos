"""Check lockfile-derived CycloneDX inventories before publishing CI artifacts."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

_ECOSYSTEMS = {"pypi": "files.pythonhosted.org", "npm": "registry.npmjs.org"}


def validate_bom(document: dict, ecosystem: str) -> dict:
    if ecosystem not in _ECOSYSTEMS:
        raise ValueError("Unknown inventory ecosystem.")
    if document.get("bomFormat") != "CycloneDX" or document.get("specVersion") != "1.5":
        raise ValueError("Expected a CycloneDX 1.5 inventory.")
    root = document["metadata"]["component"]
    packages = document["components"]
    if not packages:
        raise ValueError("Inventory omitted all runtime packages.")
    references = [item["bom-ref"] for item in [root, *packages]]
    if any(not ref for ref in references) or len(set(references)) != len(references):
        raise ValueError("Inventory component references must be unique and nonempty.")
    for item in packages:
        if not item["name"] or not item["version"] or not item["purl"].startswith(f"pkg:{ecosystem}/"):
            raise ValueError("Inventory package requires a name, version and matching purl.")
        for ref in item.get("externalReferences", []):
            if ref["type"] != "distribution":
                continue
            url = urlsplit(ref["url"])
            if (url.scheme != "https" or url.netloc != _ECOSYSTEMS[ecosystem]
                    or url.query or url.fragment):
                raise ValueError("Distribution references must use an uncredentialed public registry URL.")
    known = set(references)
    dependencies = document["dependencies"]
    parent_refs = [node["ref"] for node in dependencies]
    if len(parent_refs) != len(set(parent_refs)) or set(parent_refs) != known:
        raise ValueError("Dependency graph does not identify every declared component exactly once.")
    for node in dependencies:
        if not set(node.get("dependsOn", [])) <= known:
            raise ValueError("Dependency graph refers to an undeclared component.")
    return {"ecosystem": ecosystem, "components": len(packages), "graph_nodes": len(dependencies)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--npm", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        results = [
            validate_bom(json.loads(path.read_text(encoding="utf-8")), ecosystem)
            for path, ecosystem in ((args.python, "pypi"), (args.npm, "npm"))
        ]
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps({"inventories": results}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
