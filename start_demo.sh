#!/usr/bin/env bash
# Starts the demo: checks the GPU worker, launches the Unreal stream if it is not running,
# then starts the web configurator on http://localhost:5173.
#
# Usage:  PC_HOST=<gpu-host> ./start_demo.sh [apartment-id]
#
# Environment:
#   PC_HOST         address of the GPU machine running pc-bridge/pc_worker.py (required)
#   PC_BLENDER_BIN  path to the pc-blender client (default: pc-blender on PATH, else pc-bridge/pc-blender)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
APT_ID="${1:-a27}"

if [[ -z "${PC_HOST:-}" ]]; then
  echo "PC_HOST is not set. Example: PC_HOST=192.0.2.10 ./start_demo.sh ${APT_ID}" >&2
  exit 1
fi

PC_BLENDER_BIN="${PC_BLENDER_BIN:-$(command -v pc-blender || echo "${ROOT}/pc-bridge/pc-blender")}"

echo "=== ArchViz UE 5.8 real-time configurator ==="
echo "[1/3] Checking GPU worker (${PC_HOST}:8765)..."
curl -fsS "http://${PC_HOST}:8765/health" && echo ""

if ! curl -fsS -m 2 "http://${PC_HOST}:30010/remote/info" >/dev/null 2>&1; then
  echo "[2/3] Launching Pixel Streaming 2 + UE 5.8 (${APT_ID}) on the GPU machine..."
  "${PC_BLENDER_BIN}" run \
    --script Scripts/launch_stream.py \
    -o "${ROOT}/data/apartments/${APT_ID}/ue_meta" \
    "${ROOT}/ue5" -- --action start --apt "${APT_ID}"
else
  echo "[2/3] UE 5.8 Remote Control (${PC_HOST}:30010) is already online."
fi

echo "[3/3] Starting the web configurator (http://localhost:5173)..."
cd "${ROOT}/web"
exec pnpm dev
