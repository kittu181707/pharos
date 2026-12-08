"""Replay the core buying decisions through a real MCP stdio session."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import StdioServerParameters
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without installing
from pharos.mcp_startup import ready_stdio_session  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


async def replay() -> dict:
    env = {**os.environ, "PHAROS_DB": ":memory:", "PHAROS_LLM_PROVIDER": ""}
    params = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"], cwd=str(ROOT), env=env)
    async with ready_stdio_session(params) as (client, _):

        async def call(tool: str, arguments: dict) -> dict:
            response = await client.call_tool(tool, arguments)
            if response.isError:
                raise RuntimeError(response.content[0].text)
            return response.structuredContent or json.loads(response.content[0].text)

        decisions = []
        for target, action, premium in [(2, "switch", 15_000), (4, "ask", 57_000)]:
            brief = await call("recovery_brief", {"package_dir": "samples/buyer/target-tradeoff",
                                                  "case_id": "judge-replay", "recovery_target_weeks": target})
            plan_id = (brief.get("buyer_plan_id") or brief.get("recommended_option_id")
                       or (brief.get("best_schedule_plan") or {}).get("option_id"))
            selected = next(option for option in brief["options"] if option["id"] == plan_id)
            assert brief["buyer_action"] == action and selected["incremental_cost"]["amount"] == premium
            assert brief["meta"]["model_calls"] == 0 and brief["meta"]["cost_usd"] == 0
            decisions.append({"target_weeks": target, "buyer_action": action,
                              "cost": selected["incremental_cost"], "next_call": brief["next_call"],
                              "delay_exposure": selected["delay_exposure"],
                              "version": brief["version"], "meta": brief["meta"]})

        request = json.loads((ROOT / "samples/buyer/commercial-bids.json").read_bytes())
        bids = await call("level_bids", {"request": request})
        reviews = {review["bid"]["vendor"]: review for review in bids["reviews"]}
        assert bids["comparable_vendors_by_price"] == ["Barton", "Cinder"]
        assert float(reviews["Aster"]["rows"]["freight"]["planning_plug"]) == 7_500
        assert float(reviews["Dover"]["subtotal_difference"]) == 7_000
        return {"recovery_brief": decisions,
                "level_bids": {"comparable_vendors": bids["comparable_vendors_by_price"],
                               "aster_freight_plug_usd": 7500, "dover_subtotal_discrepancy_usd": 7000,
                               "meta": bids["meta"]}}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(replay()), indent=2))
