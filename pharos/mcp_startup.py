"""Bounded MCP startup helpers (test and verification support: examples, eval, tests).

Not used by the product runtime. Lives in the package so standalone example
scripts and tests share one readiness policy (PHAROS_TEST_STARTUP_TIMEOUT, default 90 s)."""
import math
import os
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from tempfile import TemporaryFile

import anyio
from mcp import ClientSession
from mcp.client.stdio import stdio_client

REQUEST_TIMEOUT = 60.0
_LOG_TAIL_BYTES = 8192


def startup_timeout() -> float:
    timeout = float(os.environ.get("PHAROS_TEST_STARTUP_TIMEOUT", "90"))
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("PHAROS_TEST_STARTUP_TIMEOUT must be a finite positive number of seconds")
    return timeout


def log_tail(log) -> str:
    log.seek(max(0, log.seek(0, os.SEEK_END) - _LOG_TAIL_BYTES))
    return log.read().decode("utf-8", errors="replace").strip() or "(empty)"


@asynccontextmanager
async def ready_stdio_session(server):
    timeout = startup_timeout()
    initialized = False
    startup_error = None
    with TemporaryFile(mode="w+b") as log:
        try:
            async with stdio_client(server, errlog=log) as (read, write), ClientSession(
                read, write, read_timeout_seconds=timedelta(seconds=max(timeout, REQUEST_TIMEOUT)),
            ) as session:
                try:
                    # One initialize request is the readiness handshake. Repeating it
                    # on the same MCP session would violate the protocol.
                    with anyio.fail_after(timeout):
                        info = await session.initialize()
                except TimeoutError:
                    startup_error = f"MCP server startup timeout after {timeout:g} s"
                    raise
                except Exception as exc:
                    startup_error = str(exc)
                    raise
                initialized = True
                yield session, info
        except Exception as exc:
            tail = log_tail(log)
            if not initialized:
                raise RuntimeError(f"MCP stdio startup failed: {startup_error or exc}\nSubprocess stderr tail:\n{tail}") from exc
            print(f"MCP subprocess stderr tail:\n{tail}", file=sys.stderr)
            raise
