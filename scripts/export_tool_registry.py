"""Export the effective Pharos MCP tool profiles and their contract annotations."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PROFILES = {
    "stdio_default": ({"local_stdio": True}, "disabled", "0"),
    "http": ({}, "disabled", "0"),
    "authenticated_http": ({"protected": True}, "disabled", "0"),
    "stdio_extended": ({"local_stdio": True}, "disabled", "1"),
    "stdio_media_enabled": ({"local_stdio": True}, "local", "0"),
    "stdio_extended_media_enabled": ({"local_stdio": True}, "local", "1"),
    "authenticated_http_media_enabled": ({"protected": True}, "private", "0"),
    "authenticated_http_specialists": ({"protected": True, "specialist_profile": True}, "disabled", "0"),
    "authenticated_http_specialists_media_enabled": (
        {"protected": True, "specialist_profile": True}, "private", "0"),
}


def registry():
    from pharos.server import _make_mcp

    document = json.loads((DOCS / "TOOL_REGISTRY_METADATA.json").read_text(encoding="utf-8"))
    profiles = {}
    for name, (settings, media, extended) in PROFILES.items():
        env = {"PHAROS_NATIVE_MEDIA": media, "PHAROS_MCP_EXTENDED": extended}
        with patch.dict(os.environ, env):
            tools = sorted(asyncio.run(_make_mcp(**settings).list_tools()), key=lambda tool: tool.name)
        profile = {"environment": env, "count": len(tools), "tools": [tool.name for tool in tools]}
        if settings.get("protected"):
            profile["launch_flags"] = ["--http", "--authenticated"]
            if settings.get("specialist_profile"):
                profile["launch_flags"].append("--specialists")
            profile["tool_permissions"] = {tool.name: tool.meta["pharos/permission"] for tool in tools}
            if all((tool.meta or {}).get("pharos/network") == "offline" for tool in tools):
                profile["network"] = "offline"
        profiles[name] = profile

    document["profiles"] = profiles
    document["extended_specialists"]["tools"] = sorted(
        set(profiles["http"]["tools"]) - set(profiles["stdio_default"]["tools"])
    )
    return document


def render():
    return json.dumps(registry(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    (DOCS / "TOOL_REGISTRY.json").write_text(render(), encoding="utf-8", newline="\n")
