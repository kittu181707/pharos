import asyncio
import json

from pharos.server import _make_mcp
from scripts import export_tool_registry


def test_committed_registry_matches_generator():
    committed = export_tool_registry.DOCS / "TOOL_REGISTRY.json"
    assert committed.read_text(encoding="utf-8") == export_tool_registry.render()


def test_profiles_match_mcp_listing_and_instructions(monkeypatch):
    profiles = export_tool_registry.registry()["profiles"]
    expected_counts = {
        "stdio_default": 21,
        "http": 25,
        "authenticated_http": 18,
        "stdio_extended": 25,
        "stdio_media_enabled": 22,
        "stdio_extended_media_enabled": 26,
        "authenticated_http_media_enabled": 19,
        "authenticated_http_specialists": 24,
        "authenticated_http_specialists_media_enabled": 25,
    }
    for name, (settings, _, _) in export_tool_registry.PROFILES.items():
        profile = profiles[name]
        for variable, value in profile["environment"].items():
            monkeypatch.setenv(variable, value)
        server = _make_mcp(**settings)
        tools = asyncio.run(server.list_tools())
        names = sorted(tool.name for tool in tools)
        for tool in tools:
            assert tool.outputSchema is not None, (name, tool.name)
            assert {"confidence", "needs_human"} <= tool.outputSchema["properties"].keys(), (name, tool.name)
        assert names == profile["tools"]
        assert len(names) == profile["count"] == expected_counts[name]
        if settings.get("protected"):
            assert profile["tool_permissions"] == {tool: tool for tool in names}
        assert server.instructions.endswith(f"({len(names)} tools): {', '.join(names)}.")
    for enabled, baseline in (("stdio_media_enabled", "stdio_default"),
                              ("stdio_extended_media_enabled", "stdio_extended"),
                              ("authenticated_http_media_enabled", "authenticated_http"),
                              ("authenticated_http_specialists_media_enabled", "authenticated_http_specialists")):
        assert set(profiles[enabled]["tools"]) - set(profiles[baseline]["tools"]) == {"ingest_jobsite_media"}
    assert set(profiles["authenticated_http_specialists"]["tools"]) - set(profiles["authenticated_http"]["tools"]) == {
        "evaluate_bid_tco_npv", "check_standards_and_multilingual", "trace_decision_provenance",
        "create_adjudication_packet", "discover_public_vendors", "ingest_site_media",
    }


def test_documented_audit_denominators_match_the_archived_cohorts():
    root = export_tool_registry.ROOT
    report = json.loads((root / "eval/results/SCOREBOARD.json").read_text(encoding="utf-8"))
    rows = {row["name"]: row for row in report["sets"]}
    round_one = rows["independent-round1"]
    compliance = (root / "docs/TRACK03_COMPLIANCE.md").read_text(encoding="utf-8")
    scenario_rate = round_one["passed"] / round_one["cases"]
    assert f"{round_one['passed']}/{round_one['cases']} scenarios ({scenario_rate:.2%})" in compliance
    checks = round_one["details"]
    assert (f"{checks['labeled_checks_passed']}/{checks['labeled_checks']} labeled checks "
            f"({round_one['accuracy']:.2%})") in compliance

    stdio = rows["mcp-stdio"]
    latency = rows["tool-latency"]
    evaluation = (root / "docs/EVALUATION.md").read_text(encoding="utf-8")
    assert f"**{stdio['passed']} / {stdio['cases']}** calls across **{stdio['details']['tools_listed']}** tools" in evaluation
    assert f"**{stdio['details']['citation_claims_checked']}** mapped fixture claims" in evaluation
    assert f"**{latency['passed']} / {latency['cases']}** schema-valid responses" in evaluation

    matrix = (root / "docs/TRACK03_JD_MATRIX.md").read_text(encoding="utf-8")
    for release_path in ("pharos/native_media.py", "pharos/rc_records.py", "tests/test_track03_specialist_contracts.py"):
        assert release_path in matrix and (root / release_path).is_file()
