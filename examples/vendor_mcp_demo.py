"""Call the vendor tools over MCP with the bundled synthetic samples.

    python examples/vendor_mcp_demo.py

Both tools refuse to search the open market or invent a company. Discovery ranks only the supplied
registry; pre-qualification turns missing evidence into needs_data instead of a pass.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "pharos.server"],
        cwd=str(ROOT),
        env={**os.environ, "PHAROS_DB": ":memory:"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print("tools:", len(tools), [t.name for t in tools])

            discovery = json.loads((ROOT / "samples/vendor/discovery-request.json").read_text(encoding="utf-8"))
            found = await session.call_tool("discover_vendors", discovery)
            if found.isError:
                raise RuntimeError(found.content[0].text)
            result = json.loads(found.content[0].text)
            print("\ndiscover_vendors:", result["status"], "|", result["summary"])
            for candidate in result["candidates"]:
                print(f"  shortlist: {candidate['legal_name']} ({candidate['score']:.2f})")
                for claim in candidate["matched_capabilities"]:
                    print(f"    capability: {claim['value']} — \"{claim['quote']}\"")
            for excluded in result["excluded"]:
                print(f"  excluded : {excluded['legal_name']}: {excluded['reason']}")
            print("  confidence:", result["confidence"], "|", result["confidence_basis"])
            print("  model calls:", result["meta"]["model_calls"], "| fees:", result["meta"]["cost_usd"])

            packet = json.loads((ROOT / "samples/vendor/prequalification-request.json").read_text(encoding="utf-8"))
            qualified = await session.call_tool("prequalify_vendor", packet)
            if qualified.isError:
                raise RuntimeError(qualified.content[0].text)
            result = json.loads(qualified.content[0].text)
            print("\nprequalify_vendor:", result["status"], "|", result["summary"])
            print("  counts:", result["counts"])
            for item in result["needs_human"]:
                print("  human  :", item)
            print("  confidence:", result["confidence"], "|", result["confidence_basis"])
            print("  model calls:", result["meta"]["model_calls"], "| fees:", result["meta"]["cost_usd"])


if __name__ == "__main__":
    asyncio.run(main())
