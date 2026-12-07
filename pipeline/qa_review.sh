#!/bin/bash
# Automatic scene review on the PC (pipeline/qa_review.py): interpenetrating furniture, furniture inside walls, flicker
# (z-fighting) and floating furniture. Output: data/apartments/<apt>/ue_meta/qa_review.json (+ qa_review.png).
#   pipeline/qa_review.sh <apt> [extra script options, e.g. --overlap 0.02 --zarea 40]
# Env: PC_BLENDER_BIN = path to the pc-blender client (default: pc-bridge/pc-blender in this repo).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APT="${1:-loft}"; shift || true
D="$ROOT/data/apartments/$APT"
ST="${TMPDIR:-/tmp}/qareview_$APT"; rm -rf "$ST"; mkdir -p "$ST"
cp "$ROOT/pipeline/qa_review.py" "$D/plan.json" "$D/furniture.json" "$ST/"
"${PC_BLENDER_BIN:-$ROOT/pc-bridge/pc-blender}" run --script qa_review.py -o "$D/ue_meta" "$ST" -- --apt "$APT" "$@" 2>&1 | grep -E "qa_review\]|Error|Traceback|line [0-9]+" || true
python3 - "$D/ue_meta/qa_review.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"[qa_review] {r['apt']} {r['generated_at']}: {r['counts']}  ({r['runtime_s']} s on the PC)")
for f in r["findings"][:15]:
    print(f"  {f['severity']:6} {f['kind']:8} {' / '.join(f['items'])}  {f['metric']}  @ plan {f['plan_xy_m']}")
for s in r.get("skipped", []):
    print("  skipped:", s)
PY
