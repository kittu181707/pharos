import asyncio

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
        assert server.instructions.endswith(f"({len(names)} tools): {', '.join(names)}.")
    for enabled, baseline in (("stdio_media_enabled", "stdio_default"),
                              ("stdio_extended_media_enabled", "stdio_extended"),
                              ("authenticated_http_media_enabled", "authenticated_http")):
        assert set(profiles[enabled]["tools"]) - set(profiles[baseline]["tools"]) == {"ingest_jobsite_media"}
