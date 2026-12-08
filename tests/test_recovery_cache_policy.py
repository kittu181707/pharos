from pharos import context, core
from pharos.ingest import parse_bytes
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

DOC = "Transformer\nRated capacity: 1250 kVA\n"


def test_fresh_recheck_after_policy_change_preserves_old_keyed_receipt(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "recovery.sqlite3"))
    generation = context.RECOVERY_POLICY_GENERATION
    monkeypatch.setattr(context, "RECOVERY_POLICY_GENERATION", b"test-old-policy\0")
    inp = CaseInput(case_id="policy", expected_version=0,
                    documents=[DocumentInput(role="alternate", name="offer.txt", text=DOC)])
    original = core.decide_and_ask(inp, store, idempotency_key="cache-policy-001")
    monkeypatch.setattr(context, "RECOVERY_POLICY_GENERATION", generation)
    # Deliberate replay returns what the original operation did, not a fresh approval.
    assert core.decide_and_ask(inp, store, idempotency_key="cache-policy-001") == original
    latest = core.decide_and_ask(CaseInput(case_id="policy"), store)
    assert latest.version == 2
    assert latest.inputs_hash != original.inputs_hash
    assert core.decide_and_ask(CaseInput(case_id="policy"), store).version == 2


def test_resubmitting_same_bytes_refreshes_legacy_parse_once(tmp_path):
    db = str(tmp_path / "recovery.sqlite3")
    current = parse_bytes("offer.txt", DOC.encode(), "alternate")
    assert current.parse_generation is not None
    legacy = current.model_copy(update={"parse_generation": None})
    store = Store(db)
    store.ensure_case("refreshed")
    assert store.add_document("refreshed", legacy)
    first = core.decide_and_ask(CaseInput(case_id="refreshed"), store)
    assert store.add_document("refreshed", current)
    assert not Store(db).add_document("refreshed", current)
    assert len(store.document_revisions("refreshed")) == 2
    assert store.active_documents("refreshed")["alternate"].sha256 == legacy.sha256
    latest = core.decide_and_ask(CaseInput(case_id="refreshed"), store)
    assert latest.version == 2
    assert latest.inputs_hash != first.inputs_hash
