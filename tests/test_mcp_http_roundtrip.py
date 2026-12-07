import asyncio
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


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

    def client_factory(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth, trust_env=False)

    async def roundtrip():
        async with streamablehttp_client(url, httpx_client_factory=client_factory) as (read, write, _):
            async with ClientSession(read, write) as session:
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
            deadline = time.monotonic() + 60
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail("MCP subprocess did not start")
            asyncio.run(asyncio.wait_for(roundtrip(), timeout=15))
        except BaseException:
            print(log_path.read_text(encoding="utf-8", errors="replace"))
            raise
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
