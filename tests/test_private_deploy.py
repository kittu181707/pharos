"""Static and offline checks for the one-command private deployment."""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SH = (ROOT / "scripts" / "deploy_private.sh").read_text()
PS1 = (ROOT / "scripts" / "deploy_private.ps1").read_text()
PRIVATE = (ROOT / "compose.private.yaml").read_text()
PRIVATE_MODEL = (ROOT / "compose.private.model.yaml").read_text()


def _load_verify():
    spec = importlib.util.spec_from_file_location("verify_offline", ROOT / "scripts" / "verify_offline.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_offline"] = module
    spec.loader.exec_module(module)
    return module


verify = _load_verify()


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash unavailable")
@pytest.mark.skipif(sys.platform == "win32", reason="bash -n is checked on the Linux CI job")
def test_shell_script_parses() -> None:
    assert subprocess.run(["bash", "-n", str(ROOT / "scripts" / "deploy_private.sh")]).returncode == 0


def test_scripts_pin_the_same_models_and_image() -> None:
    sh_ids = dict(re.findall(r'\["(qwen2\.5:[0-9.]+b)"\]="([0-9a-f]{12})"', SH))
    ps_ids = dict(re.findall(r"'(qwen2\.5:[0-9.]+b)' = '([0-9a-f]{12})'", PS1))
    assert sh_ids and sh_ids == ps_ids
    image = "ollama/ollama:0.13.5"
    assert image in SH and image in PS1
    assert image in (ROOT / "compose.model.yaml").read_text()
    assert "qwen2.5:0.5b" in SH and "qwen2.5:0.5b" in PS1


def test_both_scripts_use_the_private_overlays_and_wait_for_health() -> None:
    for text in (SH, PS1):
        for name in ("compose.yaml", "compose.private.yaml", "compose.model.yaml", "compose.private.model.yaml"):
            assert name in text
        assert "/api/health" in text and "/mcp" in text
        assert "rules-only" in text.lower()
        assert "MCP (loopback, unauthenticated)" in text
    assert 'command: ["pharos-mcp", "--http", "--host"' in (ROOT / "compose.yaml").read_text()


def test_overlay_has_no_route_out_for_app_and_model_containers() -> None:
    assert re.search(r"private:\n\s+internal: true", PRIVATE)
    assert PRIVATE.count("ports: !reset []") == 2  # workbench and mcp publish nothing themselves
    assert PRIVATE.count("networks: [private]") == 2
    assert "networks: [private]" in PRIVATE_MODEL and "host-edge" not in PRIVATE_MODEL
    # only the gateway touches the host-facing network, and only on loopback
    assert PRIVATE.count("host-edge") == 2
    assert PRIVATE.count('"127.0.0.1:') == 2 and '"0.0.0.0:' not in PRIVATE
    assert 'PHAROS_OFFLINE: "1"' in PRIVATE and 'PHAROS_EGRESS_BLOCKED: "1"' in PRIVATE


def test_gateway_resolves_private_service_names_after_rebuild() -> None:
    assert "resolver 127.0.0.11" in PRIVATE
    assert "set $$workbench_upstream workbench:8000;" in PRIVATE
    assert "set $$mcp_upstream mcp:8808;" in PRIVATE
    assert "proxy_pass $$workbench_upstream;" in PRIVATE and "proxy_pass $$mcp_upstream;" in PRIVATE
    assert all("up -d --no-deps --force-recreate gateway" in script for script in (SH, PS1))


def test_makefile_exposes_private_target() -> None:
    make = (ROOT / "Makefile").read_text()
    assert re.search(r"^private:\n\tbash scripts/deploy_private\.sh$", make, re.M)


def test_airgap_readiness_is_ready_only_after_a_failed_egress_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    # A developer machine may hold a real cloud key; that key must block readiness, so clear it here.
    for key in verify.CLOUD_KEYS:
        monkeypatch.delenv(key, raising=False)
    ok, detail = verify.airgap_readiness(True)
    assert ok and detail == "READY"
    ok, detail = verify.airgap_readiness(False)
    assert not ok and "PHAROS_EGRESS_BLOCKED" in detail


def test_cloud_keys_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in verify.CLOUD_KEYS:
        monkeypatch.delenv(key, raising=False)
    assert verify.no_cloud_keys()[0]
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    ok, detail = verify.no_cloud_keys()
    assert not ok and "OPENAI_API_KEY" in detail and "x'" not in detail


def test_clean_env_drops_credentials_and_forces_rules_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    env = verify.clean_env()
    assert "ANTHROPIC_API_KEY" not in env
    assert env["PHAROS_OFFLINE"] == "1" and env["PHAROS_LLM_PROVIDER"] == "none"


def test_bundled_sample_decision_passes_every_label() -> None:
    ok, detail = verify.sample_decision()
    assert ok, detail
    assert "0 model calls" in detail


def test_socket_guard_blocks_non_loopback_but_not_loopback() -> None:
    probe = textwrap.dedent('''
        import socket
        for host in ("1.1.1.1", "example.com"):
            try:
                socket.create_connection((host, 443), 1)
            except OSError:
                pass
            else:
                raise SystemExit("egress allowed to " + host)
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        socket.create_connection(srv.getsockname(), 1).close()
        print("guard ok")
    ''')
    proc = subprocess.run([sys.executable, "-c", verify.GUARD + probe], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert "guard ok" in proc.stdout
