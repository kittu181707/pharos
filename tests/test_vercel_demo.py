"""The hosted Vercel build can rebuild a bundled sample on a fresh function instance."""
from fastapi.testclient import TestClient

from pharos import core
from pharos.api import app
from pharos.store import Store

SAMPLE = "buyer/target-tradeoff"
CASE = "ui-target-tradeoff-hosted-1"
H2 = {"X-Pharos-Sample": SAMPLE, "X-Pharos-Target": "2"}
H4 = {"X-Pharos-Sample": SAMPLE, "X-Pharos-Target": "4"}


def test_sample_case_rehydrates_after_the_function_instance_changes(monkeypatch, tmp_path):
    monkeypatch.setenv("PHAROS_DEMO_REHYDRATE", "1")
    try:
        core.set_default_store(Store(str(tmp_path / "first.sqlite")))
        client = TestClient(app)
        first = client.post(
            "/api/cases/from-sample",
            data={"sample_id": SAMPLE, "case_id": CASE},
            headers=H2,
        )
        assert first.status_code == 200
        assert first.json()["version"] == 1

        # A second serverless instance has a different /tmp and an empty database.
        core.set_default_store(Store(str(tmp_path / "second.sqlite")))
        restored = client.get(f"/api/cases/{CASE}", headers=H2)
        assert restored.status_code == 200
        assert restored.json()["decision"]["target_weeks"] == 2

        # The target update also survives landing on the fresh instance.
        core.set_default_store(Store(str(tmp_path / "third.sqlite")))
        updated = client.post(
            "/api/tools/decide",
            json={"case_id": CASE, "recovery_target_weeks": 4, "expected_version": 1},
            headers=H4,
        )
        assert updated.status_code == 200
        assert updated.json()["target_weeks"] == 4
        assert updated.json()["meta"]["model_calls"] == 0
    finally:
        core.set_default_store(None)
