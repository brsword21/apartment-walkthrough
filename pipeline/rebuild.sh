#!/bin/bash
# Rebuild one apartment without re-parsing the floor plan and without the staging step:
#   pipeline/rebuild.sh loft [mood]      Blender export -> UE build -> stream start
# The UE stream is stopped during export and build (frees the GPU and file locks).
# Env: PC_BLENDER_BIN = path to the pc-blender client (default: pc-bridge/pc-blender in this repo).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APT="${1:-loft}"; MOOD="${2:-milanese}"; REIMPORT="${REIMPORT-furniture}"  # GLB modules to re-import in UE (the rest comes from cache)
PCB="${PC_BLENDER_BIN:-$ROOT/pc-bridge/pc-blender}"
D="$ROOT/data/apartments/$APT"
t0=$(date +%s)
echo "[rebuild] stop stream"
"$PCB" run --script Scripts/launch_stream.py -o "$D/ue_meta/stream_status" "$ROOT/ue5" -- --action stop --apt "$APT" 2>&1 | tail -2 || true
cp "$ROOT/pipeline/export_for_ue5.py" "$D/export_for_ue5.py"
rm -f "$D/ue_meta/scene_manifest.json"
# The PC gets a copy without unused props: only the props/ files listed in furniture.json
STAGE="${TMPDIR:-/tmp}/archviz_stage_$APT"
rm -rf "$STAGE"; mkdir -p "$STAGE"
rsync -a --exclude 'props/glb' --exclude 'props/_*' --exclude 'ue_meta' --exclude '.DS_Store' "$D/" "$STAGE/"
mkdir -p "$STAGE/props/glb"
{ grep -o 'props/glb/[A-Za-z0-9_.-]*' "$D/furniture.json" || true; } | sort -u | while read -r f; do [ -f "$D/$f" ] && cp "$D/$f" "$STAGE/$f" || echo "[rebuild] missing $f"; done
echo "[rebuild] blender export ($(du -sh "$STAGE" | cut -f1))"
"$PCB" run --script export_for_ue5.py -o "$D/ue_meta" "$STAGE" -- --apt "$APT" --mood "$MOOD" --crown 2>&1 | grep -E "^\[ *[0-9.]+s\]|Error|error|Traceback|File \"|missing|failed" | tail -40
[ -f "$D/ue_meta/scene_manifest.json" ] || { echo "[rebuild] EXPORT FAILED"; exit 1; }
echo "[rebuild] export done $(( $(date +%s) - t0 ))s; walk grid"
"$ROOT/pipeline/walk_grid.sh" "$APT" "${BODY_CM:-20}"
echo "[rebuild] walk grid done $(( $(date +%s) - t0 ))s; ue build"
rm -f "$D/ue_meta/ue5_actors.json"
"$PCB" run --script Scripts/run_ue5_build.py -o "$D/ue_meta" "$ROOT/ue5" -- --apt "$APT" ${REIMPORT:+--reimport "$REIMPORT"} 2>&1 | grep -E "ArchVizUE5\]|ue5-build|Error:|Traceback|line [0-9]+" | tail -30
[ -f "$D/ue_meta/ue5_actors.json" ] || { echo "[rebuild] UE BUILD FAILED"; exit 1; }
echo "[rebuild] build done $(( $(date +%s) - t0 ))s; start stream"
"$PCB" run --script Scripts/launch_stream.py -o "$D/ue_meta/stream_status" "$ROOT/ue5" -- --action start --apt "$APT" 2>&1 | tail -4
echo "[rebuild] total $(( $(date +%s) - t0 ))s"
