#!/usr/bin/env bash
# Linux-only, provisioned artifacts and dependencies; no fetches or services beyond this namespace.
set -euo pipefail
self=$(realpath -- "${BASH_SOURCE[0]}")
folder=$(dirname "$self")
if [[ "${1:-}" != --inside ]]; then
  [[ "$#" == 5 ]] || { echo "Usage: bash $0 SOURCE_DIR PYTHON RUNTIME_DIR RUNTIME_TARBALL MODEL_GGUF" >&2; exit 2; }
  parent=$(readlink /proc/self/ns/net)
  root=$(realpath -- "$1")
  # Do not resolve the venv python symlink to the system interpreter.
  python="$(realpath -- "$(dirname -- "$2")")/$(basename -- "$2")"
  runtime=$(realpath -- "$3")
  archive=$(realpath -- "$4")
  gguf=$(realpath -- "$5")
  [[ $(awk '/MemAvailable:/ {print $2}' /proc/meminfo) -ge 7340032 ]] || { echo "Require 7 GiB available memory" >&2; exit 3; }
  printf 'b4f4c9a1b3150917a5d2c4b2242bd6ae89f2f64723cf43eb738623b0fa685562  %s\n' "$archive" | sha256sum -c >&2
  printf '9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8  %s\n' "$gguf" | sha256sum -c >&2
  # Compare the actual server executable with the validated archive; prepare only from that archive.
  [[ "$(sha256sum "$runtime/llama-server" | cut -d' ' -f1)" == "$(tar -xOzf "$archive" llama-b13044/llama-server | sha256sum | cut -d' ' -f1)" ]]
  exec timeout -k 5s 145s unshare -Urn env -i PATH=/usr/bin:/bin HOME=/nonexistent LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 bash "$self" --inside "$parent" "$root" "$python" "$runtime" "$gguf"
fi
shift
parent=$1 root=$2 python=$3 runtime=$4 gguf=$5
scratch=$(mktemp -d)
llama= api=
cleanup() {
  if [[ -n "$api" ]]; then kill "$api" 2>/dev/null || true; wait "$api" 2>/dev/null || true; fi
  if [[ -n "$llama" ]]; then kill "$llama" 2>/dev/null || true; wait "$llama" 2>/dev/null || true; fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT
"$python" "$folder/offline_probe.py" --parent-netns "$parent" >"$scratch/isolation.json"
# The pinned local files are ordinary arguments, never URLs.
started=$(date +%s%3N)
bash -c 'ulimit -v 5800000; exec taskset -c 0-3 "$@"' _ "$runtime/llama-server" -m "$gguf" \
  --alias offline-proof --host 127.0.0.1 --port 24369 -ngl 0 -t 2 -tb 2 -c 4096 \
  --parallel 1 --threads-http 1 --no-webui --no-agent --no-ui-mcp-proxy --seed 42 --temp 0 \
  >"$scratch/llama.log" 2>&1 &
llama=$!
export PHAROS_DB="$scratch/case.sqlite" PYTHONPATH="$root" PHAROS_LLM_PROVIDER=local
export PHAROS_LLM_MODEL=offline-proof PHAROS_LOCAL_MODEL_URL=http://127.0.0.1:24369/v1
export PHAROS_LOCAL_MODEL_RESPONSE_FORMAT=json_schema PHAROS_LLM_TIMEOUT_SECONDS=25
(cd "$root"; exec "$python" -m uvicorn pharos.api:app --host 127.0.0.1 --port 24368) \
  >"$scratch/api.log" 2>&1 &
api=$!
wait_ready() {
  local pid=$1 url=$2 output=$3
  for _ in {1..160}; do
    kill -0 "$pid" 2>/dev/null || return 1
    if curl --noproxy '*' -fsS --max-time 1 "$url" >"$output" 2>/dev/null; then return 0; fi
    sleep .2
  done
  return 1
}
if ! wait_ready "$llama" http://127.0.0.1:24369/health "$scratch/model-health.json"; then tail -20 "$scratch/llama.log" >&2; exit 4; fi
if ! wait_ready "$api" http://127.0.0.1:24368/api/health "$scratch/api-health.json"; then tail -20 "$scratch/api.log" >&2; exit 4; fi
current=$(readlink /proc/self/ns/net)
[[ "$current" == "$(readlink "/proc/$api/ns/net")" && "$current" == "$(readlink "/proc/$llama/ns/net")" ]]
ready_ms=$(( $(date +%s%3N) - started ))
request_started=$(date +%s%3N)
"$python" "$folder/offline_probe.py" --compare-port 24368 >"$scratch/result.json"
request_ms=$(( $(date +%s%3N) - request_started ))
peak_kib=$(awk '/^VmHWM:/ {print $2}' "/proc/$llama/status")
"$python" - "$scratch" "$ready_ms" "$request_ms" "$peak_kib" <<'PY'
from pathlib import Path
import json, sys
p=Path(sys.argv[1])
out={"kernel_isolation":json.loads((p/"isolation.json").read_text()),
     "runtime_and_api_same_verified_namespace":True,
     "startup_until_both_http_ready_ms":int(sys.argv[2]),
     "application_request_wall_ms":int(sys.argv[3]),
     "model_process_vm_hwm_kib":int(sys.argv[4]),
     "application_result":json.loads((p/"result.json").read_text())}
print(json.dumps(out,indent=2))
PY
