"""HTTP API for the evidence workbench. It calls exactly the same core functions as the MCP server."""
from __future__ import annotations

import base64
import json
import os
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal, Optional

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import core
from .bids import BidLevelRequest, LeveledBids, level_bids
from .checks import (ArrivalResult, ComparableObservation, MassFact, ProductionRange, WeekFact, WeightResult,
                     check_elevator_load, estimate_arrival)
from .ingest import MAX_DOCUMENT_BYTES
from .quote_intake import ExpediteImport, ExpediteIntake, QuotePreview, preview_expedite
from .schemas import CaseInput, DocumentInput
from .schedule import DeliveryRiskResult, PurchaseOrderLine, assess_delivery_risk
from .scope import LeveledScope, ScopeRequest, level_recovery_quote
from .stages import Stage, StagePlan, assess_stage_path
from .vendors import (PrequalificationRequest, VendorDiscoveryRequest, VendorDiscoveryResult,
                      VendorPrequalification, discover_vendors, prequalify_vendor)

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
UI_DIST = ROOT / "ui" / "dist"

app = FastAPI(title="Pharos", version=version("pharos"), description="Substitution decision tools: workbench API")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])


def _inside(path: Path, root: Path) -> bool:
    """True only if `path` is `root` or lies beneath it (a string prefix check would let a sibling like samples_evil through)."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _allowed(path: str) -> bool:
    return _inside(Path(path), SAMPLES)


def _guard(inp: CaseInput) -> CaseInput:
    """The web API only reads files under samples/. Uploaded files arrive as bytes, never as paths."""
    return core.restrict_file_access(inp, SAMPLES)


def _err(exc: Exception) -> HTTPException:
    return HTTPException(409 if isinstance(exc, core.CaseVersionConflict) else 400, str(exc))


def _project_facts(raw: Optional[str]) -> dict | None:
    if not raw:
        return None
    try:
        facts = json.loads(raw)
    except ValueError as exc:
        raise _err(exc)
    if not isinstance(facts, dict):
        raise HTTPException(400, "project_facts_json must be a JSON object")
    return facts


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "tools": [
        "check_submittal", "find_alternatives", "compare_substitution", "screen_consequences",
        "assess_delivery_risk", "estimate_arrival", "assess_stage_path", "check_elevator_load",
        "level_recovery_quote", "level_bids", "preview_expedite", "discover_vendors",
        "prequalify_vendor", "recovery_brief",
    ]}


class ArrivalRequest(BaseModel):
    quoted_production_weeks: ProductionRange
    transit_weeks: WeekFact
    approval_week: WeekFact | None = None
    start: Literal["approval", "order"] = "approval"
    order_week: WeekFact | None = None
    comparable_observations: list[ComparableObservation] | None = None


class ElevatorLoadRequest(BaseModel):
    section_kg: MassFact
    limit_kg: MassFact
    additional_load_kg: MassFact | None = None
    documented_gross_kg: MassFact | None = None


class DeliveryRiskRequest(BaseModel):
    po_lines: list[PurchaseOrderLine]
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact | None = None
    recovery_target_weeks: WeekFact | None = None


@app.post("/api/tools/estimate-arrival")
def tool_estimate_arrival(inp: ArrivalRequest) -> ArrivalResult:
    return estimate_arrival(
        quoted_production_weeks=inp.quoted_production_weeks,
        transit_weeks=inp.transit_weeks,
        approval_week=inp.approval_week,
        start=inp.start,
        order_week=inp.order_week,
        comparable_observations=inp.comparable_observations,
    )


@app.post("/api/tools/check-elevator-load")
def tool_check_elevator_load(inp: ElevatorLoadRequest) -> WeightResult:
    return check_elevator_load(
        section_kg=inp.section_kg,
        limit_kg=inp.limit_kg,
        additional_load_kg=inp.additional_load_kg,
        documented_gross_kg=inp.documented_gross_kg,
    )


@app.post("/api/tools/assess-delivery-risk")
def tool_assess_delivery_risk(inp: DeliveryRiskRequest) -> DeliveryRiskResult:
    return assess_delivery_risk(
        po_lines=inp.po_lines,
        post_handoff_weeks=inp.post_handoff_weeks,
        required_handoff_week=inp.required_handoff_week,
        recovery_target_weeks=inp.recovery_target_weeks,
    )


@app.post("/api/tools/level-recovery-quote")
def tool_level_recovery_quote(inp: ScopeRequest) -> LeveledScope:
    try:
        return level_recovery_quote(inp.requirements, inp.offers, inp.base_price)
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/samples/commercial-bids")
def sample_commercial_bids() -> BidLevelRequest:
    return BidLevelRequest.model_validate_json((SAMPLES / "buyer" / "commercial-bids.json").read_bytes())


@app.post("/api/tools/assess-stage-path")
def tool_assess_stage_path(stages: list[Stage]) -> StagePlan:
    try:
        return assess_stage_path(stages)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/level-bids")
def tool_level_bids(inp: BidLevelRequest) -> LeveledBids:
    try:
        return level_bids(inp)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/preview-expedite")
def tool_preview_expedite(inp: ExpediteIntake) -> QuotePreview:
    return preview_expedite(inp)


@app.get("/api/samples/vendor-discovery")
def sample_vendor_discovery() -> VendorDiscoveryRequest:
    return VendorDiscoveryRequest.model_validate_json((SAMPLES / "vendor" / "discovery-request.json").read_bytes())


@app.post("/api/tools/discover-vendors")
def tool_discover_vendors(inp: VendorDiscoveryRequest) -> VendorDiscoveryResult:
    return discover_vendors(inp)


@app.get("/api/samples/vendor-prequalification")
def sample_vendor_prequalification() -> PrequalificationRequest:
    return PrequalificationRequest.model_validate_json((SAMPLES / "vendor" / "prequalification-request.json").read_bytes())


@app.post("/api/tools/prequalify-vendor")
def tool_prequalify_vendor(inp: PrequalificationRequest) -> VendorPrequalification:
    return prequalify_vendor(inp)


@app.post("/api/cases/{case_id}/expedites")
def tool_import_expedite(case_id: str, inp: ExpediteImport):
    try:
        return core.import_expedite(case_id, inp)
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/samples")
def samples() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for set_dir in sorted(SAMPLES.iterdir() if SAMPLES.exists() else []):
        if not set_dir.is_dir():
            continue
        for pkg in sorted(set_dir.iterdir()):
            mf = pkg / "manifest.json"
            if not mf.exists():
                continue
            m = json.loads(mf.read_text(encoding="utf-8"))
            out.append({
                "id": f"{set_dir.name}/{pkg.name}", "set": set_dir.name, "name": pkg.name, "title": m.get("title"),
                "recovery_target_weeks": m.get("recovery_target_weeks"),
                "documents": [d["role"] for d in m.get("documents", [])],
                "revisions": [r["label"] for r in m.get("revisions", [])],
            })
    return out


@app.post("/api/tools/compare")
def tool_compare(inp: CaseInput) -> Any:
    try:
        return core.compare_substitution(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/screen")
def tool_screen(inp: CaseInput) -> Any:
    try:
        return core.screen_consequences(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/check-submittal")
def tool_check_submittal(inp: CaseInput) -> Any:
    try:
        return core.check_submittal(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/find-alternatives")
def tool_find_alternatives(inp: CaseInput) -> Any:
    try:
        return core.find_alternatives(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/decide")
def tool_decide(inp: CaseInput) -> Any:
    try:
        return core.decide_and_ask(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/from-sample")
def from_sample(sample_id: str = Form(...), case_id: Optional[str] = Form(None), recovery_target_weeks: Optional[float] = Form(None), project_facts_json: Optional[str] = Form(None)) -> Any:
    pkg = (SAMPLES / sample_id).resolve()
    if not _inside(pkg, SAMPLES) or not (pkg / "manifest.json").exists():
        raise HTTPException(404, "unknown sample package")
    inp = CaseInput(package_dir=str(pkg), case_id=case_id, recovery_target_weeks=recovery_target_weeks,
                    project_facts=_project_facts(project_facts_json))
    try:
        return core.decide_and_ask(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/{case_id}/apply-sample-revision")
def apply_sample_revision(case_id: str, sample_id: str = Form(...), label: str = Form(...),
                          expected_version: Optional[int] = Form(None, ge=0)) -> Any:
    pkg = (SAMPLES / sample_id).resolve()
    if not _inside(pkg, SAMPLES) or not (pkg / "manifest.json").exists():
        raise HTTPException(404, "unknown sample package")
    try:
        manifest, _ = core.load_manifest(str(pkg), SAMPLES)
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)
    rev = next((r for r in manifest.get("revisions", []) if r["label"] == label), None)
    if rev is None:
        raise HTTPException(404, "unknown revision")
    if not core.get_store().case_exists(case_id):
        raise HTTPException(404, "unknown case")
    docs = [DocumentInput(**{**d, "path": str(pkg / d["path"])}) for d in rev["documents"]]
    try:
        inp = CaseInput(case_id=case_id, revised_documents=docs, expected_version=expected_version)
        return core.decide_and_ask(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/upload")
async def upload(
    files: list[UploadFile] = File(...),
    roles: str = Form(...),
    revisions: Optional[str] = Form(None),
    case_id: Optional[str] = Form(None),
    recovery_target_weeks: Optional[float] = Form(None),
    project_facts_json: Optional[str] = Form(None),
) -> Any:
    role_list = [r.strip() for r in roles.split(",")]
    rev_list = [r.strip() or None for r in revisions.split(",")] if revisions else [None] * len(files)
    if len(files) > 5 or len(set(role_list)) != len(role_list) or (revisions is not None and len(rev_list) != len(files)):
        raise HTTPException(400, "Provide at most one file per role and one revision per file when revisions are supplied.")
    if len(role_list) != len(files):
        raise HTTPException(400, "give one role per file (comma separated, in file order)")
    docs: list[DocumentInput] = []
    for f, role, rev in zip(files, role_list, rev_list + [None] * len(files)):
        if role not in {"spec", "original", "alternate", "logistics", "schedule"}:
            raise HTTPException(400, f"unknown role '{role}'")
        data = await f.read(MAX_DOCUMENT_BYTES + 1)
        if len(data) > MAX_DOCUMENT_BYTES:
            raise HTTPException(413, "Document exceeds the file size limit.")
        docs.append(DocumentInput(role=role, content_base64=base64.b64encode(data).decode("ascii"), name=f.filename, revision=rev))  # type: ignore[arg-type]
    facts = _project_facts(project_facts_json)
    inp = CaseInput(case_id=case_id, documents=docs, project_facts=facts, recovery_target_weeks=recovery_target_weeks)
    try:
        return core.decide_and_ask(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/{case_id}/revise")
async def revise(case_id: str, file: UploadFile = File(...), role: str = Form("alternate"),
                 revision: Optional[str] = Form(None), expected_version: Optional[int] = Form(None, ge=0)) -> Any:
    if role not in {"spec", "original", "alternate", "logistics", "schedule"}:
        raise HTTPException(400, f"unknown role '{role}'")
    data = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(413, "Document exceeds the file size limit.")
    doc = DocumentInput(role=role, content_base64=base64.b64encode(data).decode("ascii"), name=file.filename, revision=revision)  # type: ignore[arg-type]
    try:
        inp = CaseInput(case_id=case_id, revised_documents=[doc], expected_version=expected_version)
        return core.decide_and_ask(_guard(inp)).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.get("/api/cases")
def list_cases() -> Any:
    return core.get_store().list_cases()


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> Any:
    st = core.get_store()
    with st.transaction(write=False):
        latest = st.latest_decision(case_id)
        if latest is None:
            raise HTTPException(404, "no decision for this case yet")
        history = st.history(case_id)
        latest["history"] = history
        return {"decision": latest, "history": history, "document_revisions": st.document_revisions(case_id)}


class ClarificationUpdate(BaseModel):
    question: str
    party: str
    sent: bool


@app.get("/api/cases/{case_id}/clarifications")
def get_clarifications(case_id: str) -> Any:
    """The clarification queue of the latest decision, with the saved sent/not-sent state of each question."""
    st = core.get_store()
    latest = st.latest_decision(case_id)
    if latest is None:
        raise HTTPException(404, "no decision for this case yet")
    state = st.clarification_state(case_id)
    out = []
    for party, key in (("Vendor", "vendor_questions"), ("Engineer of record", "engineer_questions"), ("Readable copy", "readable_copy_requests")):
        for q in latest.get(key, []):
            k = st.question_key(q)
            out.append({"qkey": k, "party": party, "question": q, "sent": state.get(k, False)})
    return out


@app.post("/api/cases/{case_id}/clarifications")
def update_clarification(case_id: str, body: ClarificationUpdate) -> Any:
    st = core.get_store()
    if not st.case_exists(case_id):
        raise HTTPException(404, "unknown case")
    return st.set_clarification(case_id, body.question, body.party, body.sent)


@app.get("/api/cases/{case_id}/versions/{version}")
def get_version(case_id: str, version: int) -> Any:
    d = core.get_store().get_decision(case_id, version)
    if d is None:
        raise HTTPException(404, "unknown version")
    return d


@app.get("/api/cases/{case_id}/compare")
def case_compare(case_id: str) -> Any:
    try:
        return core.compare_substitution(CaseInput(case_id=case_id)).model_dump(mode="json")
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/cases/{case_id}/screen")
def case_screen(case_id: str) -> Any:
    try:
        return core.screen_consequences(CaseInput(case_id=case_id)).model_dump(mode="json")
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/cases/{case_id}/page")
def case_page(case_id: str, sha: str, page: int) -> Any:
    p = core.get_store().get_page(case_id, sha, page)
    if p is None:
        raise HTTPException(404, "page not found")
    return p


if UI_DIST.exists():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Any:
        f = (UI_DIST / path).resolve()
        if path and _inside(f, UI_DIST) and f.is_file():
            return FileResponse(f)
        return FileResponse(UI_DIST / "index.html")
else:

    @app.get("/", include_in_schema=False)
    def root() -> Any:
        return JSONResponse({"service": "pharos", "ui": "not built (run: make ui)", "docs": "/docs"})


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="pharos-api")
    ap.add_argument("--host", default=os.environ.get("PHAROS_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PHAROS_PORT", "8000")))
    args = ap.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
