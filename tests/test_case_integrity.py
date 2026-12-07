from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


PACKAGE = str(Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff")
CASE = "procurement-case"


def test_overlapping_writers_preserve_a_coherent_chain_across_store_instances(tmp_path):
    path = str(tmp_path / "shared.db")
    stores = [Store(path) for _ in range(12)]
    core.decide_and_ask(CaseInput(case_id=CASE, package_dir=PACKAGE), stores[0])
    original = (Path(PACKAGE) / "alternate.txt").read_text(encoding="utf-8")
    start = Barrier(len(stores))

    def request(index):
        filename = f"supplier-reply-{index}.txt"
        target = index + 3
        doc = DocumentInput(role="alternate", name=filename, text=original, revision=str(index))
        start.wait(timeout=15)
        result = core.decide_and_ask(CaseInput(case_id=CASE, recovery_target_weeks=target, revised_documents=[doc]), stores[index])
        assert result.target_weeks == target
        assert next(d for d in result.documents if d.role == "alternate").name == filename
        return result

    with ThreadPoolExecutor(max_workers=len(stores)) as workers:
        replies = sorted(workers.map(request, range(len(stores))), key=lambda result: result.version)

    reopened = Store(path)
    assert [d["version"] for d in reopened.history(CASE)] == list(range(1, 14))
    assert all(r.diff.from_version == r.version - 1 for r in replies)
    assert len([d for d in reopened.document_revisions(CASE) if d["role"] == "alternate"]) == 13
    retried = core.decide_and_ask(CaseInput(case_id=CASE), reopened)
    assert retried.version == 13 and retried.target_weeks == replies[-1].target_weeks


@pytest.mark.parametrize("in_memory", [False, True])
def test_invalid_revision_rolls_back_documents_facts_and_target(tmp_path, in_memory):
    st = Store(":memory:" if in_memory else str(tmp_path / "shared.db"))
    first = core.decide_and_ask(CaseInput(case_id=CASE, package_dir=PACKAGE), st)
    invalid = CaseInput(case_id=CASE, recovery_target_weeks=4,
                        revised_documents=[DocumentInput(role="alternate", path=str(Path(PACKAGE) / "alternate.txt"), revision="B")],
                        project_facts={"schedule": {"options": [{"type": "expedite", "line": "SG", "new_week": -1}]}})
    with pytest.raises(ValueError, match="valid readiness week"):
        core.decide_and_ask(invalid, st)
    assert len(st.document_revisions(CASE)) == len(first.documents)
    assert st.case_inputs(CASE) == ({}, 2)
    assert core.decide_and_ask(CaseInput(case_id=CASE), st).version == 1
    assert core.decide_and_ask(CaseInput(case_id=CASE, recovery_target_weeks=4), st).version == 2


def test_revision_label_and_name_are_part_of_the_saved_evidence_identity():
    st = Store(":memory:")
    first = core.decide_and_ask(CaseInput(case_id=CASE, package_dir=PACKAGE), st)
    source = Path(PACKAGE) / "alternate.txt"
    update = CaseInput(case_id=CASE, revised_documents=[
        DocumentInput(role="alternate", name="accepted-copy.txt", path=str(source), revision="B"),
    ])
    second = core.decide_and_ask(update, st)
    assert second.version == 2 and first.inputs_hash != second.inputs_hash
    first_doc = next(d for d in first.documents if d.role == "alternate")
    revised = next(d for d in second.documents if d.role == "alternate")
    assert first_doc.sha256 == revised.sha256
    assert (revised.name, revised.revision) == ("accepted-copy.txt", "B")
    assert core.decide_and_ask(update, st).version == 2


def test_target_change_records_the_actual_commercial_decision():
    st = Store(":memory:")
    first = core.decide_and_ask(CaseInput(case_id=CASE, package_dir=PACKAGE), st)
    second = core.decide_and_ask(CaseInput(case_id=CASE, recovery_target_weeks=4), st)
    previous, current = second.diff.buyer_before, second.diff.buyer_after
    assert previous.target_weeks == 2 and previous.price.amount == 15000
    assert current.target_weeks == 4 and current.price.amount == 57000
    assert current.next_call["party"] == "Switchgear vendor" and current.action == "ask"
    saved = st.get_decision(CASE, first.version)
    assert saved["target_weeks"] == 2 and saved["buyer_plan_id"] == "substitute"
    assert saved["recommended_option_id"] is None
