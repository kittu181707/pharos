#!/usr/bin/env bash
# One-command private deployment: workbench + MCP (Streamable HTTP) + local open-weight model.
#
#   scripts/deploy_private.sh                 # rules-only + pinned local Qwen2.5 0.5B
#   scripts/deploy_private.sh --rules-only    # deterministic engine only, no model container
#   scripts/deploy_private.sh --down          # stop the stack (volumes kept)
#
# The app, MCP and model containers run on an internal Docker network (no route out).
# Only an nginx TCP gateway is published, on 127.0.0.1. The one step that needs the
# internet is the first model download; it runs in a separate throwaway container.
# Pre-seed the pharos_pharos-models volume (see docs/PRIVATE_DEPLOYMENT.md) to skip it.
set -euo pipefail
cd "$(dirname "$0")/.."

# Pinned model: tag plus the Ollama image ID that tag resolved to when it was measured.
MODEL="${PHAROS_LLM_MODEL:-qwen2.5:0.5b}"
declare -A PINNED_ID=( ["qwen2.5:0.5b"]="a8b0c5157701" ["qwen2.5:1.5b"]="65ec06548149" ["qwen2.5:3b"]="357c53fb659c" )
OLLAMA_IMAGE="ollama/ollama:0.13.5"
PROJECT="${COMPOSE_PROJECT_NAME:-pharos}"
HTTP_PORT="${PHAROS_HTTP_PORT:-8000}"
MCP_PORT="${PHAROS_MCP_PORT:-8808}"
WAIT_SECONDS="${PHAROS_DEPLOY_WAIT_SECONDS:-180}"
export PHAROS_LLM_MODEL="$MODEL" PHAROS_HTTP_PORT="$HTTP_PORT" PHAROS_MCP_PORT="$MCP_PORT" COMPOSE_PROJECT_NAME="$PROJECT"

use_model=1
for arg in "$@"; do
  case "$arg" in
    --rules-only) use_model=0 ;;
    --down) docker compose -f compose.yaml -f compose.model.yaml -f compose.private.yaml -f compose.private.model.yaml down --remove-orphans; exit 0 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "docker compose v2 is required" >&2; exit 1; }
[ -f ui/dist/index.html ] || { echo "ui/dist is missing; run 'make ui' once (needs Node) or use a release checkout" >&2; exit 1; }

files=(-f compose.yaml -f compose.private.yaml)
model_volume="${PROJECT}_pharos-models"

provision_model() {
  local name="${MODEL%%:*}" tag="${MODEL##*:}"
  local want="${PINNED_ID[$MODEL]:-}" cached
  if cached="$(docker run --rm --network none --entrypoint sha256sum -v "$model_volume:/root/.ollama:ro" "$OLLAMA_IMAGE" \
       "/root/.ollama/models/manifests/registry.ollama.ai/library/$name/$tag" 2>/dev/null)"; then
    if [ -n "$want" ] && [[ "$cached" != "$want"* ]]; then
      echo "Cached model $MODEL does not match pinned ID $want." >&2; return 1
    fi
    echo "model $MODEL already present in volume $model_volume"; return 0
  fi
  echo "pulling $MODEL once into $model_volume (the only step that needs internet)"
  local tmp="${PROJECT}-model-provision"
  docker rm -f "$tmp" >/dev/null 2>&1 || true
  docker run -d --name "$tmp" -v "$model_volume:/root/.ollama" "$OLLAMA_IMAGE" >/dev/null || return 1
  trap 'docker rm -f "$tmp" >/dev/null 2>&1 || true' RETURN
  local i; for i in $(seq 1 30); do docker exec "$tmp" ollama list >/dev/null 2>&1 && break; sleep 1; done
  docker exec "$tmp" ollama pull "$MODEL" || return 1
  local id; id="$(docker exec "$tmp" ollama list | awk -v m="$MODEL" '$1==m {print $2}')"
  if [ -n "$want" ] && [ "$id" != "$want" ]; then
    echo "model $MODEL resolved to image ID $id, expected pinned $want; refusing to use it" >&2; return 1
  fi
  echo "model $MODEL verified (ID $id)"
}

if [ "$use_model" = 1 ]; then
  if provision_model; then
    files+=(-f compose.model.yaml -f compose.private.model.yaml)
  else
    echo "WARNING: local model unavailable; starting the deterministic rules-only stack (0 model calls)." >&2
  fi
fi

docker compose "${files[@]}" up -d --build --remove-orphans
# Pick up changes to the inline gateway config on redeployment.
docker compose "${files[@]}" up -d --no-deps --force-recreate gateway

wait_for() { # name, command...
  local name="$1"; shift; local end=$((SECONDS + WAIT_SECONDS))
  until "$@" >/dev/null 2>&1; do
    [ $SECONDS -lt $end ] || { echo "timed out waiting for $name" >&2; docker compose "${files[@]}" logs --tail 40 >&2; exit 1; }
    sleep 2
  done
  echo "healthy: $name"
}
mcp_init() {
  curl -fsS -m 5 -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"deploy-check","version":"1"}}}' \
    "http://127.0.0.1:$MCP_PORT/mcp"
}
wait_for "workbench API" curl -fsS -m 5 "http://127.0.0.1:$HTTP_PORT/api/health"
wait_for "MCP Streamable HTTP" mcp_init

mode="rules-only (0 model calls)"
case " ${files[*]} " in *compose.model.yaml*) mode="local model $MODEL via Ollama on the internal network" ;; esac
model_ready() { docker compose "${files[@]}" exec -T ollama ollama list | grep -F -- "$MODEL"; }
if [ "$mode" != "rules-only (0 model calls)" ]; then
  wait_for "private Ollama model" model_ready
fi
cat <<MSG

Pharos private stack is up ($mode).
  Workbench : http://127.0.0.1:$HTTP_PORT
  MCP (loopback, unauthenticated): http://127.0.0.1:$MCP_PORT/mcp
  Health    : http://127.0.0.1:$HTTP_PORT/api/health
App, MCP and model containers have no route to the internet (network pharos_private is internal).
Prove it from this checkout:  uv run --locked python scripts/verify_offline.py
Stop:                         scripts/deploy_private.sh --down
MSG
