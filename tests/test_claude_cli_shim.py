"""Shim request/response translation with the subprocess mocked (no real CLI call)."""
import json
import types

from eval import claude_cli_openai_shim as S


def _runner(stdout, rc=0):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return types.SimpleNamespace(stdout=stdout, stderr="", returncode=rc)
    run.seen = seen
    return run


def test_messages_flatten_and_json_format():
    p = S.messages_to_prompt({"messages": [{"role": "system", "content": "SYS"}, {"role": "user", "content": "USR"}],
                              "response_format": {"type": "json_object"}})
    assert "[SYSTEM]\nSYS" in p and "[USER]\nUSR" in p and "JSON" in p


def test_success_translation_and_log(tmp_path):
    out = json.dumps({"result": '{"a": 1}', "usage": {"input_tokens": 10, "output_tokens": 4}})
    r = _runner(out)
    log = tmp_path / "calls.jsonl"
    code, resp = S.handle_completion({"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                                     tmp_path / "cwd", log, 5, runner=r)
    assert code == 200 and resp["choices"][0]["message"]["content"] == '{"a": 1}'
    assert resp["usage"]["total_tokens"] == 14 and "latency_s" in resp
    assert r.seen["cmd"][:2] == ["claude", "-p"] and "--disallowedTools" in r.seen["cmd"]
    assert "hi" in r.seen["kw"]["input"]
    rec = json.loads(log.read_text().splitlines()[0])
    assert rec["ok"] is True and len(rec["prompt_sha256"]) == 64 and "hi" not in log.read_text()


def test_cli_error_returns_502_and_logs(tmp_path):
    log = tmp_path / "calls.jsonl"
    code, resp = S.handle_completion({"messages": [{"role": "user", "content": "x"}]}, tmp_path / "cwd", log, 5,
                                     runner=_runner(json.dumps({"is_error": True, "result": "boom"})))
    assert code == 502 and "boom" in resp["error"]["message"]
    assert json.loads(log.read_text())["ok"] is False
