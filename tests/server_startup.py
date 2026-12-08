"""Readiness checks for loopback server subprocesses used by integration tests."""
import time

import httpx

from pharos.mcp_startup import log_tail, startup_timeout

MCP_ACCEPT = {"Accept": "application/json, text/event-stream"}


def wait_for_http(process, log_path, url, probe):
    timeout = startup_timeout()
    deadline = time.monotonic() + timeout
    detail = "no response"
    with httpx.Client(trust_env=False) as client:
        while (remaining := deadline - time.monotonic()) > 0:
            if process.poll() is not None:
                break
            try:
                response, ready = probe(client, min(remaining, 5.0))
                if ready and process.poll() is None:
                    return
                detail = f"HTTP {response.status_code}"
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                detail = f"{type(exc).__name__}: {exc}"
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    with log_path.open("rb") as log:
        tail = log_tail(log)
    status = process.poll()
    reason = f"exited with code {status}" if status is not None else f"startup timeout after {timeout:g} s"
    raise RuntimeError(f"Server at {url} {reason} ({detail})\nSubprocess log tail:\n{tail}")


def wait_for_mcp(process, log_path, url, token=None):
    def probe(client, timeout):
        if token is None:
            # A stateful server rejects a GET without a session ID after routing
            # the request through the MCP transport. Leave initialization to the test.
            response = client.get(url, headers=MCP_ACCEPT, timeout=timeout)
            return response, response.status_code == 400 and "Missing session ID" in response.text
        response = client.post(
            url, headers={**MCP_ACCEPT, "Authorization": f"Bearer {token}"}, timeout=timeout,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "pharos-test-readiness", "version": "1"},
            }},
        )
        return response, response.is_success and "serverInfo" in response.json().get("result", {})

    wait_for_http(process, log_path, url, probe)
