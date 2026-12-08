"""Replay two synthetic commercial proof legs through a real local MCP client."""
from __future__ import annotations

import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

from mcp import StdioServerParameters
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without installing
from pharos.mcp_startup import ready_stdio_session  # noqa: E402

BIDS = Path("samples/buyer/commercial-bids.json")
RECOVERY = "samples/buyer/target-tradeoff"


async def replay() -> dict:
    env = {"PHAROS_DB": ":memory:", "PHAROS_LLM_PROVIDER": "", "PHAROS_LLM_MODEL": ""}
    server = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"], cwd=str(Path.cwd()), env=env)
    async with ready_stdio_session(server) as (client, _):

        async def call(tool: str, arguments: dict) -> dict:
            out = await client.call_tool(tool, arguments)
            if out.isError:
                raise RuntimeError(out.content[0].text)
            response = out.structuredContent or json.loads(out.content[0].text)
            assert response["meta"]["model_calls"] == 0
            return response

        request = json.loads(BIDS.read_text())
        bids = await call("level_bids", {"request": request})
        rows = {review["bid"]["vendor"]: review for review in bids["reviews"]}
        aster, barton = rows["Aster"], rows["Barton"]
        freight = aster["rows"]["freight"]
        assert bids["comparable_vendors_by_price"] == ["Barton", "Cinder"]
        assert Decimal(barton["comparable_subtotal"]) == 116000
        assert Decimal(aster["bid"]["quoted_subtotal"]) == 108000 and aster["comparable_subtotal"] is None
        assert freight["status"] == "excluded" and Decimal(freight["planning_plug"]) == 7500
        assert Decimal(aster["planning_total"]) == 115500
        assert aster["planning_total"] is not None
        assert "buyer arranges collection" in freight["line"]["evidence"]["quote"]
        assert {Decimal(price) for price in ("6000", "9000")} == {
            Decimal(row["rows"]["freight"]["line"]["extended_price"]) for row in (barton, rows["Cinder"])
        }
        assert len(freight["plug_sources"]) == 2

        decisions = []
        for target in (2, 4):
            brief = await call("recovery_brief", {"package_dir": RECOVERY, "case_id": "kaya-commercial-proof",
                                                  "recovery_target_weeks": target})
            plan_id = brief.get("buyer_plan_id") or (brief.get("best_schedule_plan") or {}).get("option_id")
            plan = next(option for option in brief["options"] if option["id"] == plan_id)
            cost = plan["incremental_cost"]
            assert cost["currency"] == "USD" and any("T-17" in source for source in cost["sources"])
            if target == 2:
                assert brief["buyer_action"] == "switch" and brief["buyer_plan_id"] == "substitute"
                assert cost["amount"] == 15000 and "before release" in brief["next_call"]["why"]
            else:
                assert brief["buyer_action"] == "ask" and brief["buyer_plan_id"] is None
                assert cost["amount"] == 57000 and "factory slot confirmation" in brief["next_call"]["why"].casefold()
                assert "SG-42" in brief["next_call"]["why"]
            decisions.append({"target_weeks": target, "buyer_action": brief["buyer_action"],
                              "buyer_plan_id": brief["buyer_plan_id"], "scenario_option_id": plan_id,
                              "illustrative_incremental_cost": cost, "next_call": brief["next_call"]})
        return {
            "scope": "Two separate synthetic fixtures. Commercial bid output does not feed recovery.",
            "commercial": {"comparable_vendors": bids["comparable_vendors_by_price"],
                           "barton_comparable_usd": barton["comparable_subtotal"],
                           "aster_quoted_usd": aster["bid"]["quoted_subtotal"],
                           "aster_comparable_usd": aster["comparable_subtotal"],
                           "aster_exclusion": freight["line"]["evidence"],
                           "aster_planning_only_usd": aster["planning_total"],
                           "freight_plug_usd": freight["planning_plug"],
                           "freight_plug_sources": freight["plug_sources"]},
            "recovery": decisions,
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(replay()), indent=2))
