"""Independent, deterministic MCP procurement client using bundled synthetic facts.

Run: python examples/pharos_procurement_policy_agent.py --scenario all
No Amber access, LLM, live vendor lookup, sourcing outreach, order, or approval.
The child MCP server uses in-memory SQLite. All case documents are sent as text.
"""
from __future__ import annotations

from argparse import ArgumentParser
import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Awaitable, Callable

from mcp import StdioServerParameters
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without installing
from pharos.mcp_startup import ready_stdio_session  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOOL_CONTRACT = "1.0"
SCENARIOS = ("supported", "missing_evidence", "deviation", "availability_unknown", "availability_declined")
TOOLS = ("find_alternatives", "check_submittal", "recovery_brief")
ToolCall = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class BadHandoff(ValueError):
    """A required field, matching document or source did not survive a tool handoff."""


def _required_obj(value, label):
    if not isinstance(value, dict):
        raise BadHandoff(f"Missing or malformed {label}.")
    return value


def _list_of_objects(value, label):
    if not isinstance(value, list) or any(not isinstance(e, dict) for e in value):
        raise BadHandoff(f"Missing or malformed {label}.")
    return value


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _cited(items, doc):
    """Check text-fixture identity and literal quote independently of server flags."""
    if not isinstance(items, list):
        return False
    digest = hashlib.sha256(doc["text"].encode("utf-8")).hexdigest()
    pages = doc["text"].split("\f")
    return any(
        isinstance(ev, dict) and ev.get("verified") is True and _text(ev.get("quote"))
        and ev.get("document") == doc["name"] and ev.get("sha256") == digest
        and type(ev.get("page")) is int and 1 <= ev["page"] <= len(pages)
        and " ".join(ev["quote"].split()) in " ".join(pages[ev["page"] - 1].split())
        for ev in items
    )


@dataclass(frozen=True)
class Offer:
    model: str
    document: dict[str, str]
    availability: str
    availability_source: str | None
    availability_model: str | None


@dataclass(frozen=True)
class Scenario:
    name: str
    spec: dict[str, str]
    baseline: list[dict[str, str]]
    offers: tuple[Offer, ...]
    target_weeks: float


def _load_bundled(role, path: Path):
    p = path.resolve()
    if not p.is_relative_to((ROOT / "samples").resolve()):
        raise ValueError("Demo fixtures must stay inside the bundled samples.")
    return {"role": role, "name": p.name, "text": p.read_text(encoding="utf-8")}


def bundled_scenario(name: str) -> Scenario:
    if name not in SCENARIOS:
        raise ValueError("Unknown synthetic scenario.")
    base = ROOT / "samples" / "buyer" / "scope-tradeoff"
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    docs = [_load_bundled(row["role"], base / row["path"]) for row in manifest["documents"]]
    spec = next(doc for doc in docs if doc["role"] == "spec")
    alternate = next(doc for doc in docs if doc["role"] == "alternate")
    if name == "missing_evidence":
        alternate = {**alternate, "text": "\n".join(
            line for line in alternate["text"].splitlines() if "impedance" not in line.casefold()
        )}
    if name == "deviation":
        alternate = {**alternate, "text": alternate["text"].replace("2,500 kVA", "1,750 kVA")}
    status = {"availability_unknown": "unknown", "availability_declined": "not_available"}.get(name, "confirmed")
    confirmation = None if status == "unknown" else (
        "Synthetic supplier availability statement A-1, line 1; exact demonstration model TX-Alternate"
    )
    offer = Offer("TX-Alternate", alternate, status, confirmation, None if status == "unknown" else "TX-Alternate")
    baseline = [doc for doc in docs if doc["role"] not in {"spec", "alternate"}]
    return Scenario(name, spec, baseline, (offer,), manifest["recovery_target_weeks"])


def _supported_choices(report, offers, spec):
    report = _required_obj(report, "alternatives result")
    if type(report.get("none_supported")) is not bool:
        raise BadHandoff("Missing or malformed alternatives decision.")
    candidates = _list_of_objects(report.get("candidates"), "alternative candidates")
    statuses = {"supported", "needs_confirmation", "falls_short"}
    resolved = []
    seen = set()
    for candidate in candidates:
        verdict = candidate.get("verdict")
        if not isinstance(verdict, str) or verdict not in statuses:
            raise BadHandoff("An alternative verdict was missing or malformed.")
        if verdict != "supported":
            continue
        exact = [
            offer for offer in offers
            if offer.model == candidate.get("model") and offer.document["name"] == candidate.get("library_document")
        ]
        if len(exact) != 1 or exact[0].model in seen:
            raise BadHandoff("A supported alternative did not match exactly one known local offer.")
        seen.add(exact[0].model)
        requirements = _list_of_objects(candidate.get("requirements"), "supported alternative requirements")
        if not requirements:
            raise BadHandoff("A supported alternative has no evaluated requirements.")
        if any(row.get("verdict") != "complies" or not _cited(row.get("requirement_evidence"), spec)
               or not _cited(row.get("submittal_evidence"), exact[0].document) for row in requirements):
            raise BadHandoff("An alternative was called supported without two-sided requirement evidence.")
        resolved.append(exact[0])
    if report["none_supported"] == bool(resolved):
        raise BadHandoff("The alternative summary conflicts with its candidates.")
    return resolved, [row["verdict"] for row in candidates]


def _verify_submittal(report, offer, spec):
    report = _required_obj(report, "submittal result")
    if report.get("offered_model") != offer.model:
        raise BadHandoff("Submittal result did not identify the selected exact model.")
    reqs = _list_of_objects(report.get("requirements"), "submittal requirements")
    states = {"complies", "deviates", "missing", "unreadable", "conflicting", "needs_review"}
    if not reqs:
        raise BadHandoff("No evaluated submittal requirements were returned.")
    flags = []
    for row in reqs:
        verdict = row.get("verdict")
        if not isinstance(verdict, str) or verdict not in states or not _text(row.get("field")):
            raise BadHandoff("The submittal returned an unknown requirement status.")
        if verdict == "complies":
            if not _cited(row.get("requirement_evidence"), spec) or not _cited(row.get("submittal_evidence"), offer.document):
                raise BadHandoff("A passing requirement is missing verified citations.")
        else:
            flags.append(verdict)
    return flags


async def evaluate(scenario: Scenario, dispatch: ToolCall):
    calls = []
    stage = "alternatives"

    async def call(name, args):
        calls.append(name)
        return await dispatch(name, args)

    def outcome(action, reason, **detail):
        return {
            "scenario": scenario.name, "synthetic": True, "policy_action": action, "reason": reason,
            "calls": calls[:], "human_approval_required": True, "purchase_made": False, **detail,
        }

    try:
        alternatives = await call("find_alternatives", {
            "documents": [scenario.spec, *[
                {**offer.document, "role": "library"} for offer in scenario.offers
            ]],
        })
        supported, statuses = _supported_choices(alternatives, scenario.offers, scenario.spec)
        if not supported:
            if "needs_confirmation" in statuses:
                return outcome("request_missing_evidence", "No supported model; at least one alternative needs evidence.")
            return outcome("request_alternative", "None of the evaluated offers meets the documented requirements.")
        # Prefer a separately sourced exact-model availability confirmation;
        # never infer availability from the technical verdict or lead time.
        offered = sorted(
            supported,
            key=lambda offer: not (offer.availability == "confirmed" and _text(offer.availability_source)
                                   and offer.availability_model == offer.model),
        )
        held = []
        for offer in offered:
            stage = "submittal"
            report = await call("check_submittal", {
                "documents": [scenario.spec, offer.document], "offered_model": offer.model,
            })
            flags = _verify_submittal(report, offer, scenario.spec)
            if flags:
                held.append("deviation" if "deviates" in flags else "evidence")
                continue
            if offer.availability == "not_available" and _text(offer.availability_source) and offer.availability_model == offer.model:
                held.append("unavailable")
                continue
            if offer.availability != "confirmed" or not _text(offer.availability_source) or offer.availability_model != offer.model:
                held.append("availability")
                continue
            stage = "recovery"
            brief = _required_obj(await call("recovery_brief", {
                "documents": [scenario.spec, *scenario.baseline, offer.document],
                "project_facts": {"offered_model": offer.model},
                "recovery_target_weeks": scenario.target_weeks,
            }), "recovery brief")
            options = _list_of_objects(brief.get("options"), "recovery options")
            answer = brief.get("answer")
            if (not isinstance(answer, str) or answer not in {"yes", "only_if", "no_not_alone", "no", "needs_data"}
                    or not _text(brief.get("headline"))):
                raise BadHandoff("The recovery brief did not return a recognized decision and headline.")
            if answer == "needs_data" or not options:
                return outcome("request_recovery_evidence", "The schedule options have unresolved inputs.",
                               model=offer.model, reported_answer=answer)
            return outcome("review_recovery_options", "Technical evidence and separate synthetic availability support analysis, not purchase.",
                           model=offer.model, reported_answer=answer, option_count=len(options),
                           availability_source=offer.availability_source)
        if "availability" in held:
            return outcome("request_availability", "An exact-model supplier availability confirmation is missing.")
        if "evidence" in held:
            return outcome("request_missing_evidence", "The independent submittal check still needs evidence.")
        if "unavailable" in held:
            return outcome("request_alternative", "Technically supported offers are unavailable in the supplied scenario.")
        return outcome("request_alternative", "The independent submittal check found a documented deviation.")
    except BadHandoff as exc:
        return outcome("review_tool_handoff", str(exc), blocked_stage=stage)


def _reply_body(result):
    if result.isError:
        raise BadHandoff("The MCP tool returned an error instead of decision data.")
    if result.structuredContent is not None:
        return _required_obj(result.structuredContent, "structured tool payload")
    if len(result.content) != 1 or getattr(result.content[0], "type", None) != "text":
        raise BadHandoff("The MCP tool did not return a usable text or structured payload.")
    try:
        return _required_obj(json.loads(result.content[0].text), "tool response")
    except json.JSONDecodeError:
        raise BadHandoff("The MCP tool returned non-JSON decision data.") from None


def local_stdio_params() -> StdioServerParameters:
    # The demo refuses Python socket connections in the child. This is a
    # fixture safeguard, not an OS sandbox or a general deployment control.
    offline = (
        "import sys\n"
        "def audit(event, args):\n"
        # Windows asyncio builds its wakeup pipe from a loopback socket pair, so only
        # that loopback connect is allowed there; everything else stays blocked.
        "    if event == 'socket.connect' and not (sys.platform == 'win32' and "
        "isinstance(args[1], tuple) and args[1][0] in ('127.0.0.1', '::1')):\n"
        "        raise OSError('network disabled for synthetic demo')\n"
        "sys.addaudithook(audit)\n"
        "from pharos.server import main\n"
        "main()\n"
    )
    return StdioServerParameters(
        command=sys.executable, args=["-c", offline], cwd=str(ROOT),
        env={"PHAROS_DB": ":memory:", "PHAROS_LLM_PROVIDER": "", "PHAROS_LLM_MODEL": "",
             **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.environ.get("SYSTEMROOT") else {})},
    )


async def run_demo(names):
    params = local_stdio_params()
    async with ready_stdio_session(params) as (session, _):
        listed = {tool.name: tool for tool in (await session.list_tools()).tools}
        if any(name not in listed or (listed[name].meta or {}).get("pharos/contractVersion") != TOOL_CONTRACT
               for name in TOOLS):
            raise SystemExit("MCP server does not advertise the required Pharos v1 tool contracts.")

        async def dispatch(tool, args):
            return _reply_body(await session.call_tool(tool, args))

        return [await evaluate(bundled_scenario(name), dispatch) for name in names]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="all")
    args = parser.parse_args()
    names = SCENARIOS if args.scenario == "all" else (args.scenario,)
    print(json.dumps(asyncio.run(run_demo(names)), indent=2))


if __name__ == "__main__":
    main()
