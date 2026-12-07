#!/bin/bash
# Walk map on the PC (pipeline/walk_grid.py), written into the local ue5_actors.json and scene_manifest.json
# used by the configurator; on the PC it goes into scene_manifest.json for the next UE build.
# Env: PC_BLENDER_BIN = path to the pc-blender client (default: pc-bridge/pc-blender in this repo).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APT="${1:-loft}"; BODY="${2:-20}"
D="$ROOT/data/apartments/$APT"
ST="${TMPDIR:-/tmp}/walkgrid_$APT"; rm -rf "$ST"; mkdir -p "$ST"
cp "$ROOT/pipeline/walk_grid.py" "$D/plan.json" "$ST/"
"${PC_BLENDER_BIN:-$ROOT/pc-bridge/pc-blender}" run --script walk_grid.py -o "$D/ue_meta" "$ST" -- --apt "$APT" --body "$BODY" 2>&1 | grep -E "walk_grid\]|Error|Traceback|line [0-9]+" || true
python3 - "$D" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1]) / "ue_meta"
g = json.loads((d / "walk_grid.json").read_text())
for f in ("ue5_actors.json", "scene_manifest.json"):
    p = d / f
    if p.exists():
        j = json.loads(p.read_text())
        j["walk_grid"] = g
        p.write_text(json.dumps(j, indent=2, ensure_ascii=False))
print("[walk_grid] written to ue5_actors.json and scene_manifest.json")
PY
