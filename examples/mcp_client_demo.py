"""Call the Pharos MCP server on a sample package or first select a supported offer from candidate submittals.

    python examples/mcp_client_demo.py [package_dir] [recovery_target_weeks]
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent


async def main(package: str, target: float | None, candidates: list[Path], facts_file: Path | None) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"], cwd=str(ROOT), env={**os.environ, "PHAROS_DB": ":memory:"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print("tools:", [t.name for t in tools])
            args: dict = {"package_dir": package, "case_id": "mcp-demo"}
            facts = json.loads(facts_file.read_text(encoding="utf-8")) if facts_file else {}
            if target is not None:
                args["recovery_target_weeks"] = target
            if candidates:
                base = Path(package).resolve()
                manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
                inputs = [{**d, "path": str(base / d["path"])} for d in manifest["documents"] if d["role"] != "alternate"]
                library = [{"role": "library", "name": str(p.resolve()), "path": str(p.resolve())} for p in candidates]
                found = await session.call_tool("find_alternatives", {"documents": [d for d in inputs if d['role'] in {'spec', 'original'}] + library})
                if found.isError:
                    raise RuntimeError(found.content[0].text)
                discovery = json.loads(found.content[0].text)
                selected = next((c for c in discovery["candidates"] if c["verdict"] == "supported"), None)
                print("discovery:", discovery["summary"])
                if selected is None:
                    print("No supported offer. Ask for a verified model before evaluating the swap.")
                    return
                print("selected :", selected["model"], "from", selected["library_document"])
                args["documents"] = inputs + [{"role": "alternate", "path": selected["library_document"]}]
                facts["offered_model"] = selected["model"]
            if facts:
                args["project_facts"] = facts
            response = await session.call_tool("recovery_brief", args)
            if response.isError:
                raise RuntimeError(response.content[0].text)
            decision = json.loads(response.content[0].text)
            print("\nanswer  :", decision["answer"])
            print("headline:", decision["headline"])
            compare = json.loads((await session.call_tool("compare_substitution", {"case_id": "mcp-demo"})).content[0].text)
            screen = json.loads((await session.call_tool("screen_consequences", {"case_id": "mcp-demo"})).content[0].text)
            print("\ncompare :", compare["summary"])
            for f in screen["findings"]:
                print(f"finding : [{f['label']:14}] {f['title']}")
            print("\nengineer questions:", *decision["engineer_questions"], sep="\n  - ")
            print("vendor questions  :", *decision["vendor_questions"], sep="\n  - ")
            print("recommendation:", decision["recommendation"])
            for option in decision["options"]:
                if "delay_exposure" in option:
                    print(option["id"], "exposure:", json.dumps(option["delay_exposure"]))
            print("brief run:", decision["meta"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", default="samples/dev/dev-01-oakridge")
    parser.add_argument("target", nargs="?", type=float)
    parser.add_argument("--candidate", action="append", type=Path, default=[], help="candidate supplier submittal PDF or text; repeat for a library")
    parser.add_argument("--facts", type=Path, help="optional project facts JSON")
    args = parser.parse_args()
    asyncio.run(main(args.package, args.target, args.candidate, args.facts))
