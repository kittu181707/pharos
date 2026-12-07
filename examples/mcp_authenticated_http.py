"""Configure and smoke-test upload-only authenticated Streamable HTTP.

Server setup:
  1. Create a private durable state directory (POSIX mode 0700); put its path in
     PHAROS_MCP_STATE_DIR.
  2. Provision one independent high-entropy URL-safe bearer key per principal.
     A 32-byte secrets.token_urlsafe result fits the required format. Inject the
     JSON object {principal: key} as PHAROS_MCP_BEARER_KEYS via a secret manager.
  3. Start: python -m pharos.server --http --authenticated --port 8808
     For remote use, keep this listener private behind a TLS reverse proxy that
     forwards Authorization and the original Host, does not log credentials,
     and rate-limits/sizes uploads. Set PHAROS_MCP_ALLOWED_HOSTS to exact allowed
     Host values (comma-separated, ports included only when sent).
     PHAROS_MCP_CONCURRENT_CASES controls concurrent case/vendor jobs (default 4).
     PHAROS_MCP_ADMISSION_SECONDS bounds the worker queue (default 5 seconds,
     allowed 0.05–30). A client can shorten its queue wait using the optional
     X-Pharos-Queue-Wait-Ms header; 0 means no queuing.
     This is not a deadline for in-flight writes, which aren't abandoned or
     automatically retried. Read case state before retrying an uncertain write.
     Protected tool failures use standard isError and the additive
     _meta["pharos/error"] object (code, action, safeToRetryWithoutRechecking).
     Only MCP_BUSY explicitly means the tool did not start. Successful tool
     payloads and unprotected stdio behavior are unchanged.
  4. In a separate client environment set PHAROS_MCP_CLIENT_KEY, then use:
     python examples/mcp_authenticated_http.py http://127.0.0.1:8808/mcp

This is out-of-band bearer provisioning, not OAuth discovery or validation with
Amber. State belongs to the principal; different keys for different principals
cannot read each other's cases. Rotate/revoke keys by updating the operator's
configuration and restarting. Never expose the unauthenticated HTTP listener.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def allowed_demo_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        local = parsed.hostname == "localhost"
        if parsed.hostname and not local:
            try:
                local = ipaddress.ip_address(parsed.hostname).is_loopback
            except ValueError:
                pass
        return bool(parsed.hostname and not parsed.username and not parsed.password
                    and not parsed.fragment and not parsed.query
                    and (parsed.scheme == "https" or (parsed.scheme == "http" and local)))
    except ValueError:
        return False


async def smoke(url: str, key: str):
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + key}, timeout=20, trust_env=False) as client:
        async with streamable_http_client(url, http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                info = await session.initialize()
                listed = await session.list_tools()
                print(f"{info.serverInfo.name}: {len(listed.tools)} tools, MCP {info.protocolVersion}")
                result = await session.call_tool("check_submittal", {
                    "documents": [
                        {"role": "spec", "name": "synthetic-spec.txt", "text": "Transformer\nRated capacity: 1500 kVA"},
                        {"role": "alternate", "name": "synthetic-offer.txt", "text": "Transformer\nRated capacity: 1000 kVA"},
                    ],
                })
                if result.isError:
                    raise RuntimeError("Synthetic submittal check failed.")
                payload = result.structuredContent or json.loads(result.content[0].text)
                print(json.dumps({"test": "synthetic submittal", "requirements": payload["counts"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    args = parser.parse_args()
    key = os.environ.get("PHAROS_MCP_CLIENT_KEY")
    if not key:
        parser.error("Inject the key as PHAROS_MCP_CLIENT_KEY.")
    if not allowed_demo_url(args.url):
        parser.error("The endpoint must use HTTPS unless on loopback.")
    asyncio.run(smoke(args.url, key))


if __name__ == "__main__":
    main()
