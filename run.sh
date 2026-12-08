#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
extra=()
case "${PHAROS_NATIVE_MEDIA:-}" in
  local|private)
    extra=(--extra media)
    if [[ -n "${PHAROS_LOCAL_OBJECT_MODEL:-}${PHAROS_LOCAL_POSE_MODEL:-}" ]]; then
      extra+=(--extra media-vision)
    fi
    ;;
esac
exec uv run --locked --no-dev "${extra[@]}" pharos-api --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
