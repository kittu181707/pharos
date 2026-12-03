"""Replay every exported tool using the public MCP client and bundled inputs."""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path.cwd()


def sample(path):
    return json.loads((ROOT / "samples" / path).read_text(encoding="utf-8"))


async def verify():
    case = {"package_dir": "samples/buyer/target-tradeoff", "recovery_target_weeks": 2}
    day = {"value": 2, "source": "Project schedule, row 1"}
    bids = sample("buyer/commercial-bids.json")
    fixtures = {
        "compare_substitution": case,
        "screen_consequences": case,
        "check_submittal": case,
        "recovery_brief": case,
        "find_alternatives": {**case, "documents": [
            {"role": "spec", "text": "Transformer rating: 1500 kVA"},
            {"role": "library", "text": "Model: New-1500\nTransformer rating: 1500 kVA"},
        ]},
        "check_elevator_load": {
            "section_kg": {"value": 400, "source": "Vendor shipping sheet, p1"},
            "limit_kg": {"value": 500, "source": "Elevator certificate, p1"},
            "additional_load_kg": {"value": 50, "source": "Lift plan, p2"},
        },
        "estimate_arrival": {
            "quoted_production_weeks": {"minimum": 10, "maximum": 12, "source": "Quote, p1"},
            "transit_weeks": day, "approval_week": day,
        },
        "assess_delivery_risk": {
            "po_lines": [{"line_id": "XFMR", "baseline": {"week": 14, "source": "Order, p1"}}],
            "post_handoff_weeks": day,
        },
        "assess_stage_path": {"stages": [{"id": "Commissioning", "duration": day}]},
        "level_recovery_quote": {
            "requirements": [{"id": "freight", "item": "Freight", "source": "RFQ, p3"}],
            "offers": [{"id": "freight", "status": "included", "source": "Quote, p2"}],
        },
        "level_bids": {"request": bids},
        "preview_expedite": {"request": {"source": "Supplier email", "line_id": "SWG", "text":
            "On-site readiness: project week 6\nExpedite premium: USD 5000\nValid through: 2026-12-31\nConditions: none"}},
        "discover_vendors": sample("vendor/discovery-request.json"),
        "prequalify_vendor": sample("vendor/prequalification-request.json"),
    }
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PHAROS_LLM_", "PHAROS_MODEL_"))}
    server = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"],
                                   cwd=str(ROOT), env={**env, "PHAROS_DB": ":memory:"})
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert names == set(fixtures), names ^ set(fixtures)
            for name, args in fixtures.items():
                response = await client.call_tool(name, args)
                assert not response.isError, (name, response.content)
                output = response.structuredContent or json.loads(response.content[0].text)
                if "result" in output and "meta" not in output:
                    output = output["result"]
                meta = output["meta"]
                assert meta["model_calls"] == 0 and meta["cost_usd"] == 0, (name, meta)
                print(f"{name}: {meta['latency_ms']} ms, {meta['model_calls']} model calls, USD {meta['cost_usd']}")
            response = await client.call_tool("check_elevator_load", fixtures["check_elevator_load"] | {"limit_kg": {}})
            assert response.isError, "The service accepted an unsourced weight limit."
    print(f"{len(fixtures)}/{len(fixtures)} MCP tools passed.")


if __name__ == "__main__":
    asyncio.run(verify())
