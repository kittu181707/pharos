"""Evaluation adapter: expose the Claude Code CLI as a minimal OpenAI-compatible endpoint.

NOT a product dependency. Pharos never imports this module; it exists only so
eval/local_model_benchmark.py can run its "hosted" arm against Claude when no cloud
API key is available, using the operator's own Claude subscription through the
installed `claude` CLI. Use it only on public-record and synthetic sample sets.
The model is identified as "Claude Sonnet via Claude Code CLI" (CLI alias `sonnet`).

Each call runs `claude -p --model sonnet --output-format json --max-turns 1` with all
tools disallowed, in an empty working directory, prompt on stdin. Every call is logged
(timestamp, latency, prompt sha256, ok/error; never the prompt text) to a JSONL file.

Usage:
  python eval/claude_cli_openai_shim.py --port 8765
  PHAROS_BENCH_HOSTED_URL=http://127.0.0.1:8765/v1 PHAROS_BENCH_HOSTED_MODEL=claude-sonnet-cli \\
  PHAROS_BENCH_HOSTED_KEY=local-shim python eval/local_model_benchmark.py --label X --hosted ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

MODEL_LABEL = "Claude Sonnet via Claude Code CLI"
DISALLOWED = "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch,Agent,NotebookEdit"
DEFAULT_CWD = Path("C:/pharos-venvs/tmp-hosted/cwd")
DEFAULT_LOG = Path("C:/pharos-venvs/tmp-hosted/shim-calls.jsonl")
_LOG_LOCK = threading.Lock()


def messages_to_prompt(body: dict[str, Any]) -> str:
    """Flatten OpenAI chat messages into one prompt; honor JSON response_format."""
    parts: list[str] = []
    for m in body.get("messages") or []:
        content = m.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        parts.append(f"[{str(m.get('role', 'user')).upper()}]\n{content or ''}")
    rf = body.get("response_format") or {}
    if rf.get("type") in {"json_object", "json_schema"}:
        note = "Respond with a single valid JSON object only, no prose and no code fences."
        schema = (rf.get("json_schema") or {}).get("schema")
        if schema:
            note += " It must conform to this JSON schema: " + json.dumps(schema)
        parts.append(f"[FORMAT]\n{note}")
    return "\n\n".join(parts)


def build_command(model: str = "sonnet") -> list[str]:
    return [shutil.which("claude") or "claude", "-p", "--model", model, "--output-format", "json", "--max-turns", "1",
            "--disallowedTools", DISALLOWED]


def parse_cli_output(stdout: str) -> tuple[str, dict[str, int]]:
    data = json.loads(stdout)
    if data.get("is_error"):
        raise RuntimeError(f"claude CLI error: {str(data.get('result'))[:200]}")
    text = str(data.get("result") or "")
    u = data.get("usage") or {}
    pt = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) \
        + int(u.get("cache_read_input_tokens") or 0)
    ct = int(u.get("output_tokens") or 0)
    usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct} if u else {}
    return text, usage


def openai_response(text: str, usage: dict[str, int], latency_s: float, model: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": "chatcmpl-cli-" + hashlib.sha256(f"{time.time_ns()}".encode()).hexdigest()[:12],
        "object": "chat.completion", "created": int(time.time()), "model": model,
        "model_description": MODEL_LABEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "latency_s": round(latency_s, 3),
    }
    if usage:
        out["usage"] = usage
    return out


def run_cli(prompt: str, cwd: Path, timeout: float, runner=subprocess.run) -> str:
    cwd.mkdir(parents=True, exist_ok=True)
    proc = runner(build_command(), input=prompt, capture_output=True, text=True, encoding="utf-8",
                  cwd=str(cwd), timeout=timeout, shell=False)
    if proc.returncode != 0 and not (proc.stdout or "").strip():
        raise RuntimeError(f"claude exited {proc.returncode}: {(proc.stderr or '')[:200]}")
    return proc.stdout


def log_call(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOG_LOCK, path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def handle_completion(body: dict[str, Any], cwd: Path, log: Path, timeout: float, runner=subprocess.run
                      ) -> tuple[int, dict[str, Any]]:
    prompt = messages_to_prompt(body)
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    start = time.perf_counter()
    rec: dict[str, Any] = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "prompt_sha256": digest, "prompt_chars": len(prompt)}
    try:
        text, usage = parse_cli_output(run_cli(prompt, cwd, timeout, runner))
        latency = time.perf_counter() - start
        rec.update(ok=True, latency_s=round(latency, 3), **usage)
        log_call(log, rec)
        return 200, openai_response(text, usage, latency, str(body.get("model") or "claude-sonnet-cli"))
    except Exception as exc:  # noqa: BLE001
        rec.update(ok=False, latency_s=round(time.perf_counter() - start, 3),
                   error=f"{type(exc).__name__}: {str(exc)[:200]}")
        log_call(log, rec)
        return 502, {"error": {"message": rec["error"], "type": "cli_error"}}


def make_handler(cwd: Path, log: Path, timeout: float):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict[str, Any]) -> None:
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path.rstrip("/") == "/v1/models":
                self._send(200, {"object": "list", "data": [{"id": "claude-sonnet-cli", "object": "model",
                                                             "description": MODEL_LABEL}]})
            else:
                self._send(404, {"error": {"message": "not found"}})

        def do_POST(self):  # noqa: N802
            if self.path.rstrip("/") != "/v1/chat/completions":
                return self._send(404, {"error": {"message": "not found"}})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
            except Exception:
                return self._send(400, {"error": {"message": "invalid json"}})
            self._send(*handle_completion(body, cwd, log, timeout))

        def log_message(self, *a):  # silence default stderr logging
            pass

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--cwd", type=Path, default=DEFAULT_CWD)
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG)
    ap.add_argument("--timeout", type=float, default=180.0)
    a = ap.parse_args()
    a.cwd.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.cwd, a.log, a.timeout))
    print(f"{MODEL_LABEL} shim on http://127.0.0.1:{a.port}/v1", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
