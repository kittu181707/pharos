import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def document(name, pages, *, role="library"):
    text = "\f".join(f"{name} procurement notes, page {i + 1}" for i in range(pages))
    return DocumentInput(role=role, name=f"{name}.txt", text=text)


def test_incoming_documents_and_revisions_share_one_page_budget(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "case.sqlite3"))
    monkeypatch.setattr(core, "MAX_CASE_PARSED_PAGES", 3)
    request = CaseInput(case_id="case", documents=[document("datasheet", 2)],
                        revised_documents=[document("revision", 2)])
    with pytest.raises(core.CasePageLimitError, match="New and revised .*3-page"):
        with core.prepare_case(request, store):
            pytest.fail("rejected batches must not reach analysis")
    assert not store.case_exists("case")

    request.revised_documents = [document("revision", 1)]
    with core.prepare_case(request, store):
        assert len(store.active_documents("case")) == 2


def test_active_budget_rejection_rolls_back_and_replacement_frees_pages(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "case.sqlite3"))
    monkeypatch.setattr(core, "MAX_CASE_PARSED_PAGES", 3)
    with core.prepare_case(CaseInput(case_id="case", documents=[
        document("requirements", 2, role="spec"), document("brochure", 1),
    ], project_facts={"offered_model": "A"}, recovery_target_weeks=4), store):
        pass

    before = store.document_revisions("case")
    rejected = CaseInput(case_id="case", revised_documents=[document("catalogue", 1)],
                         project_facts={"offered_model": "B"}, recovery_target_weeks=8)
    with pytest.raises(core.CasePageLimitError, match="Active case .*3-page"):
        with core.prepare_case(rejected, store):
            pytest.fail("rejected batches must not reach analysis")
    assert store.document_revisions("case") == before
    assert store.case_inputs("case") == ({"offered_model": "A"}, 4)

    rejected.revised_documents.insert(0, document("short requirements", 1, role="spec"))
    with core.prepare_case(rejected, store):
        assert sum(len(d.pages) for d in store.active_documents("case").values()) == 3
    assert len(store.document_revisions("case")) == len(before) + 2


def test_legacy_case_is_preserved_and_can_be_reduced(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "legacy.sqlite3"))
    with core.prepare_case(CaseInput(case_id="case", documents=[
        document("catalogue", 2), document("brochure", 2),
    ]), store):
        pass
    before = store.document_revisions("case")

    monkeypatch.setattr(core, "MAX_CASE_PARSED_PAGES", 3)
    with pytest.raises(core.CasePageLimitError, match="Active case"):
        with core.prepare_case(CaseInput(case_id="case"), store):
            pytest.fail("legacy records must not bypass analysis limits")
    assert store.document_revisions("case") == before

    with core.prepare_case(CaseInput(case_id="case", revised_documents=[
        document("catalogue", 1),
    ]), store):
        assert sum(len(d.pages) for d in store.active_documents("case").values()) == 3


def test_protected_mcp_distinguishes_case_and_individual_limits(tmp_path, monkeypatch):
    import asyncio

    from pharos import ingest, server

    store = Store(str(tmp_path / "mcp.sqlite3"))
    monkeypatch.setattr(core, "MAX_CASE_PARSED_PAGES", 3)
    monkeypatch.setattr(ingest, "MAX_DOCUMENT_PAGES", 2)

    async def run():
        mcp = server._make_mcp(protected=True)
        token = server._principal_store.set(store)
        try:
            for code, incoming in (
                ("CASE_PAGE_LIMIT", [document("catalogue", 2), document("brochure", 2)]),
                ("DOCUMENT_LIMIT", [document("catalogue", 3)]),
            ):
                result = await mcp.call_tool("recovery_brief", {
                    "case_id": "case",
                    "documents": [d.model_dump(exclude_none=True) for d in incoming],
                })
                assert result.isError
                error = result.meta["pharos/error"]
                assert error["code"] == code
                assert error["action"]
        finally:
            server._principal_store.reset(token)

    asyncio.run(run())
    assert not store.case_exists("case")
