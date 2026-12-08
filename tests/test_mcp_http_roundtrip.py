import asyncio
import os
import socket
import subprocess
import sys

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from pharos.mcp_startup import REQUEST_TIMEOUT
from server_startup import wait_for_mcp


def test_cli_streamable_http_roundtrip(tmp_path):
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", 0))
        except OSError as exc:
            pytest.skip(f"Cannot bind a loopback port: {exc}")
        port = listener.getsockname()[1]

    env = {**os.environ, "PHAROS_DB": ":memory:"}
    env.pop("PHAROS_MCP_AUTH_TOKEN", None)
    url = f"http://127.0.0.1:{port}/mcp"

    async def roundtrip():
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, trust_env=False) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _), ClientSession(
                read, write,
            ) as session:
                initialized = await session.initialize()
                assert initialized.serverInfo.name == "Pharos"
                listed = await session.list_tools()
                assert "check_elevator_load" in {tool.name for tool in listed.tools}
                result = await session.call_tool("check_elevator_load", {
                    "section_kg": {"value": 2000, "source": "Packing list"},
                    "limit_kg": {"value": 3000, "source": "Lift plate"},
                    "additional_load_kg": {"value": 100, "source": "Rigging plan"},
                })
                assert not result.isError, result.content
                assert result.structuredContent["status"] == "within_weight_limit"

    log_path = tmp_path / "server.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "pharos.server", "--http", "--port", str(port)],
            env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            wait_for_mcp(process, log_path, url)
            asyncio.run(roundtrip())
        except BaseException:
            print(log_path.read_text(encoding="utf-8", errors="replace"))
            raise
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
