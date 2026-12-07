"""Walk map (walkthrough collisions) from the exported scene, run ON THE PC through pc-blender after export_for_ue5.py:

  pipeline/walk_grid.sh <apt> [body radius in cm]   (sends the script with plan.json; the result is written into ue5_actors.json)

Reads C:\\work\\ue5\\apartments\\<apt>\\ (GLB modules and scene_manifest.json). Projects the triangles of walls, windows,
built-ins and furniture in the 0.15–1.85 m height band onto a 4 cm grid in UE cm (x = 100·x_bl, y = −100·y_bl), adds the open
door leaves, inflates obstacles by the body radius, and keeps only the room and loggia floor reachable from the start.
Writes walk_grid into scene_manifest.json (the UE build copies it to ue5_actors.json), walk_grid.json and walk_grid.png.
"""
import base64
import json
import math
import os
import sys
from collections import deque
from pathlib import Path

import bpy
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
arg = lambda n, d: type(d)(argv[argv.index(n) + 1]) if n in argv else d
APT = arg("--apt", "loft")
BODY = arg("--body", 20.0)  # cm
CELL = arg("--cell", 4.0)  # cm
Z0, Z1 = 0.15, 1.85
APT_DIR = Path(rf"C:\work\ue5\apartments\{APT}")
OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
man = json.loads((APT_DIR / "scene_manifest.json").read_text(encoding="utf-8"))
IN = Path(os.environ.get("PC_IN_DIR", "."))
plan = json.loads(((IN / "plan.json") if (IN / "plan.json").exists() else (APT_DIR / "plan.json")).read_text(encoding="utf-8"))
CX, CY = plan["size_m"][0] / 2.0, plan["size_m"][1] / 2.0

bpy.ops.wm.read_factory_settings(use_empty=True)
for mod in ("shell_walls", "shell_trim", "shell_windows_frame", "shell_windows_glass", "furniture"):
    p_ = Path(man["modules"].get(mod, ""))
    if p_.exists():
        bpy.ops.import_scene.gltf(filepath=str(p_))

# glTF import: Blender (x, y, z) is preserved (export and import are symmetric), so UE = (100x, −100y)
tris = []
dg = bpy.context.evaluated_depsgraph_get()
for ob in bpy.context.scene.objects:
    if ob.type != "MESH":
        continue
    me = ob.data
    me.calc_loop_triangles()
    nv = len(me.vertices)
    nt = len(me.loop_triangles)
    if not nt:
        continue
    co = np.empty(nv * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    mw = np.array(ob.matrix_world, dtype=np.float32)
    co = co @ mw[:3, :3].T + mw[:3, 3]
    vi = np.empty(nt * 3, np.int32)
    me.loop_triangles.foreach_get("vertices", vi)
    t = co[vi.reshape(-1, 3)]
    zmin, zmax = t[:, :, 2].min(1), t[:, :, 2].max(1)
    t = t[(zmax >= Z0) & (zmin <= Z1)]
    if len(t):
        tris.append(np.stack([t[:, :, 0] * 100.0, -t[:, :, 1] * 100.0], -1))
T = np.concatenate(tris) if tris else np.zeros((0, 3, 2), np.float32)

# room floors (plan: x right, y down) -> UE cm: u = 100(x − CX), v = 100(y − CY)
fr = []
for r in plan["rooms"]:
    for x0, y0, x1, y1 in r.get("floor_rects", []):
        fr.append((100 * (x0 - CX), 100 * (y0 - CY), 100 * (x1 - CX), 100 * (y1 - CY)))
fr = np.array(fr, np.float32)
u0, v0 = float(fr[:, 0].min()) - 60, float(fr[:, 1].min()) - 60
W = int(math.ceil((float(fr[:, 2].max()) + 60 - u0) / CELL))
H = int(math.ceil((float(fr[:, 3].max()) + 60 - v0) / CELL))
occ = np.zeros((H, W), bool)


def mark(pts):
    iu = np.floor((pts[:, 0] - u0) / CELL).astype(np.int64)
    iv = np.floor((pts[:, 1] - v0) / CELL).astype(np.int64)
    ok = (iu >= 0) & (iu < W) & (iv >= 0) & (iv < H)
    occ[iv[ok], iu[ok]] = True


if len(T):
    e = np.maximum.reduce([np.linalg.norm(T[:, 0] - T[:, 1], axis=1), np.linalg.norm(T[:, 1] - T[:, 2], axis=1), np.linalg.norm(T[:, 2] - T[:, 0], axis=1)])
    m = np.clip(np.ceil(e / (CELL * 0.5)), 1, 400).astype(np.int32)
    for mm in np.unique(m):
        sel = T[m == mm]
        ii, jj = np.meshgrid(np.arange(mm + 1), np.arange(mm + 1), indexing="ij")
        keep = (ii + jj) <= mm
        a = (ii[keep] / mm).astype(np.float32)
        b = (jj[keep] / mm).astype(np.float32)
        c = 1.0 - a - b
        step = max(1, 4_000_000 // len(a))
        for k0 in range(0, len(sel), step):
            ch = sel[k0 : k0 + step]
            pts = ch[:, None, 0, :] * a[None, :, None] + ch[:, None, 1, :] * b[None, :, None] + ch[:, None, 2, :] * c[None, :, None]
            mark(pts.reshape(-1, 2))
# open door leaves (in the scene they sit at the origin; in UE they stand open at the angle from the manifest)
for d in man.get("doors", []):
    hx, hy = d["hinge_bl"][0], d["hinge_bl"][1]
    yaw = math.radians(d["open_yaw_bl_deg"] if d.get("default_open", True) else d["closed_yaw_bl_deg"])
    w = d.get("width_m", 0.9) - 0.05
    f = np.linspace(0, w, int(w / 0.01) + 2)
    mark(np.stack([(hx + np.cos(yaw) * f) * 100.0, -(hy + np.sin(yaw) * f) * 100.0], -1).astype(np.float32))

floor = np.zeros_like(occ)
pad = 16.0  # overlap for door thresholds and gaps between floor strips from the plan
for x0, y0, x1, y1 in fr:
    a0, a1 = int((x0 - pad - u0) // CELL), int(math.ceil((x1 + pad - u0) / CELL))
    b0, b1 = int((y0 - pad - v0) // CELL), int(math.ceil((y1 + pad - v0) / CELL))
    floor[max(0, b0) : min(H, b1), max(0, a0) : min(W, a1)] = True

rr = int(math.ceil(BODY / CELL))
dil = occ.copy()
for dv in range(-rr, rr + 1):
    for du in range(-rr, rr + 1):
        if du * du + dv * dv > (BODY / CELL) ** 2 or (du == 0 and dv == 0):
            continue
        sh = np.zeros_like(occ)
        sh[max(0, dv) : H + min(0, dv), max(0, du) : W + min(0, du)] = occ[max(0, -dv) : H + min(0, -dv), max(0, -du) : W + min(0, -du)]
        dil |= sh
free = floor & ~dil

seeds_bl = [man["spawn"]["pos_bl"]] + [c["pos_bl"] for c in man.get("cameras", [])]
seeds = [(int((s[0] * 100 - u0) // CELL), int((-s[1] * 100 - v0) // CELL)) for s in seeds_bl]
reach = np.zeros_like(free)
dq = deque()
for iu, iv in seeds:
    if 0 <= iu < W and 0 <= iv < H and free[iv, iu] and not reach[iv, iu]:
        reach[iv, iu] = True
        dq.append((iv, iu))
while dq:
    iv, iu = dq.popleft()
    for dv, du in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        jv, ju = iv + dv, iu + du
        if 0 <= jv < H and 0 <= ju < W and free[jv, ju] and not reach[jv, ju]:
            reach[jv, ju] = True
            dq.append((jv, ju))

# preview: black obstacles, grey body margin, yellow free but unreachable floor, green reachable, red start points
rgb = np.full((H, W, 3), 0.95, np.float32)
rgb[floor & dil & ~occ] = (0.7, 0.7, 0.7)
rgb[free & ~reach] = (0.98, 0.85, 0.3)
rgb[reach] = (0.35, 0.75, 0.45)
rgb[occ] = (0.08, 0.08, 0.08)
for iu, iv in seeds:
    if 0 <= iu < W and 0 <= iv < H:
        rgb[max(0, iv - 1) : iv + 2, max(0, iu - 1) : iu + 2] = (0.9, 0.1, 0.1)
img = bpy.data.images.new("walk_grid", W, H, alpha=False)
rgba = np.concatenate([rgb, np.ones((H, W, 1), np.float32)], -1)
img.pixels.foreach_set(rgba[::-1].ravel())
img.filepath_raw = str(OUT / "walk_grid.png")
img.file_format = "PNG"
img.save()

grid = {"origin_ue": [round(u0, 2), round(v0, 2)], "cell_cm": CELL, "w": W, "h": H, "body_cm": BODY,
        "bits": base64.b64encode(np.packbits(reach.astype(np.uint8).ravel()).tobytes()).decode()}
man["walk_grid"] = grid
(APT_DIR / "scene_manifest.json").write_text(json.dumps(man, indent=2, ensure_ascii=False), encoding="utf-8")
(OUT / "walk_grid.json").write_text(json.dumps(grid), encoding="utf-8")
print(f"[walk_grid] {W}x{H} @ {CELL} cm, body {BODY} cm: {int(reach.sum())} reachable / {int(free.sum())} free cells, {len(T)} triangles", flush=True)
