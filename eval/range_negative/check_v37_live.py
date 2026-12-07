"""Run stock evaluation and observe guardrail outcome codes for its hybrid arm."""
from __future__ import annotations

import json
import platform
from collections import Counter
from hashlib import sha256
from pathlib import Path

from pharos import hybrid_eval
from pharos import llm_extract as local


def main():
    data = Path(__file__).with_name("range-negative-fixture.json").read_bytes()
    manifest = json.loads(data)
    ids = {sha256(case["text"].encode()).hexdigest(): case["id"] for case in manifest["cases"]}
    assert len(ids) == len(manifest["cases"])
    client = local.client_from_env()
    if not isinstance(client, local.HTTPClient) or client.provider != "local":
        raise SystemExit("This diagnostic requires an explicitly configured local HTTP provider.")
    original_augment, original_event = local.augment, local.record_guardrail
    events_by_case = {}

    def observe(doc, fields, client):
        events = Counter()

        def on_event(code):
            events[code] += 1
            original_event(code)

        local.record_guardrail = on_event
        try:
            return original_augment(doc, fields, client)
        finally:
            local.record_guardrail = original_event
            events_by_case[ids[doc.sha256]] = dict(events)

    local.augment = observe
    try:
        report = hybrid_eval.evaluate(manifest, client)
    finally:
        local.augment = original_augment
    report["fixture_sha256"] = sha256(data).hexdigest()
    report["hybrid_guardrail_events"] = events_by_case
    report["model_alias"] = client.model
    report["model_response_format"] = client.response_format
    report["environment"] = {"python": platform.python_version(), "platform": platform.system(), "machine": platform.machine()}
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
