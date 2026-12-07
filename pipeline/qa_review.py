"""Automatic scene review (QA worker), run ON THE PC through pc-blender after export_for_ue5.py:

  pipeline/qa_review.sh <apt>   (sends the script with plan.json and furniture.json; output lands in data/apartments/<apt>/ue_meta/)

Reads C:\\work\\ue5\\apartments\\<apt>\\ (GLB modules and scene_manifest.json), imports them into an empty Blender
and looks for four kinds of problems:
  overlap   interpenetrating furniture (samples from surface A inside solid B deeper than 1.5 cm),
  in_wall   furniture sunk into walls deeper than 3 cm,
  z_fight   coplanar, same-facing faces of different objects (flicker),
  floating  furniture hanging in the air (> 3 cm above whatever is below), excluding wall-hung items.
Writes qa_review.json (most severe first) and qa_review.png (top-down plan with the findings marked).
Coordinates: Blender (x, y, z) m; UE cm = (100x, −100y, 100z); plan m: x = x_bl + CX, y = CY − y_bl.
"""
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

T0 = time.time()
argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
arg = lambda n, d: type(d)(argv[argv.index(n) + 1]) if n in argv else d
APT = arg("--apt", "loft")
OVERLAP_MIN = arg("--overlap", 0.015)  # m, furniture interpenetration depth
SOFT_MIN = arg("--soft", 0.04)  # m, for soft items (pillows, blankets, plants)
WALL_MIN = arg("--wall", 0.03)  # m, depth inside a wall
ZF_DIST = arg("--zdist", 0.0015)  # m, distance between planes
ZF_AREA = arg("--zarea", 25.0)  # cm², minimum shared area
FLOAT_MIN = arg("--float", 0.03)  # m
MAX_PAIRS = arg("--max-pairs", 600)
PAIR_PTS = arg("--pair-pts", 3000)
ITEM_PTS = arg("--item-pts", 20000)

APT_DIR = Path(rf"C:\work\ue5\apartments\{APT}")
OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
IN = Path(os.environ.get("PC_IN_DIR", "."))
man = json.loads((APT_DIR / "scene_manifest.json").read_text(encoding="utf-8"))
rd = lambda n: json.loads(((IN / n) if (IN / n).exists() else (APT_DIR / n)).read_text(encoding="utf-8"))
plan = rd("plan.json")
fur = rd("furniture.json")
FITEMS = {it["name"]: it for it in (fur["items"] if isinstance(fur, dict) else fur)}
CX, CY = plan["size_m"][0] / 2.0, plan["size_m"][1] / 2.0
log = lambda *a: print("[qa_review]", *a, flush=True)
skipped = []

# ---------- import ----------
bpy.ops.wm.read_factory_settings(use_empty=True)
MODS = [m for m in man["modules"] if m != "shell_window_backdrop"]
obj_mod = {}
for mod in MODS:
    p_ = Path(man["modules"][mod])
    if not p_.exists():
        skipped.append(f"missing module {mod}")
        continue
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(p_))
    for ob in set(bpy.data.objects) - before:
        obj_mod[ob.name] = mod
log(f"import {time.time() - T0:.1f}s, {len(obj_mod)} objects")

NAMES = sorted(FITEMS, key=len, reverse=True)
strip = lambda s: re.sub(r"\.\d{3}$", "", s)


def item_of(ob):
    p = ob
    while p is not None:
        n = strip(p.name)
        if n.startswith("pivot_"):
            return n[6:]
        p = p.parent
    n = strip(ob.name)
    for nm in NAMES:
        if n == nm or n.startswith(nm + "_") or n.startswith(nm + "."):
            return nm
    return n


# ---------- world-space triangles ----------
objs = []  # (name, module, item, tris (n,3,3))
for ob in bpy.context.scene.objects:
    if ob.type != "MESH" or ob.name not in obj_mod:
        continue
    me = ob.data
    me.calc_loop_triangles()
    nv, nt = len(me.vertices), len(me.loop_triangles)
    if not nt:
        continue
    co = np.empty(nv * 3, np.float64)
    me.vertices.foreach_get("co", co)
    mw = np.array(ob.matrix_world, dtype=np.float64)
    co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    vi = np.empty(nt * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", vi)
    vi = vi.reshape(-1, 3)
    if np.linalg.det(mw[:3, :3]) < 0:  # mirroring (negative scale) flips the vertex winding, and therefore the normals
        vi = vi[:, ::-1]
    mod = obj_mod[ob.name]
    objs.append((ob.name, mod, item_of(ob) if mod == "furniture" else mod, co[vi]))
log(f"{len(objs)} meshes, {sum(len(o[3]) for o in objs)} triangles")

WALLHUNG = re.compile(r"(^|_)art(_|$)|mirror|sconce|oled|tv_walnut_ribbed|voile|drape|curtain|chandelier|shelf|shower_arm|shower_glass|pietra|toilet")
SOFT = re.compile(r"pillow|blanket|towel|rug|mat\b|_mat|slipper|bedding|hedge|broadleaf|palm|plant|succulent|basil|lavender|wheat|blossom|throw|voile|drape|curtain")
CURTAIN = re.compile(r"voile|drape|curtain")

items = {}
for name, mod, it, t in objs:
    if mod != "furniture":
        continue
    d = items.setdefault(it, {"objs": [], "tris": []})
    d["objs"].append(name)
    d["tris"].append(t)
rng = np.random.default_rng(7)
for it, d in items.items():
    t = np.concatenate(d["tris"])
    d["tris"] = t
    v = t.reshape(-1, 3)
    d["lo"], d["hi"] = v.min(0), v.max(0)
    ar = 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
    d["area"] = float(ar.sum())
    n = int(np.clip(d["area"] / 4e-4, 200, ITEM_PTS))
    if d["area"] <= 0:
        d["pts"] = v[:1]
    else:
        k = rng.choice(len(t), n, p=ar / ar.sum())
        r1, r2 = rng.random(n), rng.random(n)
        s = np.sqrt(r1)
        d["pts"] = t[k, 0] * (1 - s)[:, None] + t[k, 1] * (s * (1 - r2))[:, None] + t[k, 2] * (s * r2)[:, None]
    d["wpt"] = d["area"] / len(d["pts"]) * 1e4  # cm² per sample
    fi = FITEMS.get(it, {})
    d["wallhung"] = bool(WALLHUNG.search(it)) or bool(fi.get("floating"))
    d["soft"] = bool(SOFT.search(it))
log(f"{len(items)} furniture items, samples ready {time.time() - T0:.1f}s")


def bvh_of(t):
    v = t.reshape(-1, 3)
    return BVHTree.FromPolygons(v.tolist(), np.arange(len(v)).reshape(-1, 3).tolist(), all_triangles=True)


DIRS = [Vector(d) for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]


def inside_depth(bvh, p, thr, maxd=5.0, need=5):
    """Depth of point p inside a closed solid (None when outside or shallower than thr)."""
    loc, nrm, _, dist = bvh.find_nearest(p, maxd)
    if loc is None or dist < thr or (p - loc).dot(nrm) >= 0:
        return None
    miss = 0
    for dv in DIRS:
        if bvh.ray_cast(p, dv, 30.0)[0] is None:
            miss += 1
            if miss > 6 - need:
                return None
    return dist


to_plan = lambda b: [round(float(b[0]) + CX, 3), round(CY - float(b[1]), 3)]
to_ue = lambda b: [round(100 * float(b[0]), 1), round(-100 * float(b[1]), 1), round(100 * float(b[2]), 1)]
findings = []


def dir_pl(axis, sign):
    return {(0, 1): "right on the plan", (0, -1): "left on the plan", (1, 1): "up the plan", (1, -1): "down the plan",
            (2, 1): "up", (2, -1): "down"}[(axis, sign)]


# ---------- 1. furniture interpenetration ----------
T1 = time.time()
names = sorted(items)
pairs = []
for i, a in enumerate(names):
    A = items[a]
    for b in names[i + 1 :]:
        B = items[b]
        ov = np.minimum(A["hi"], B["hi"]) - np.maximum(A["lo"], B["lo"])
        if (ov > OVERLAP_MIN).all():
            if CURTAIN.search(a) and CURTAIN.search(b):
                continue
            pairs.append((float(np.prod(ov)), a, b, ov))
pairs.sort(reverse=True)
if len(pairs) > MAX_PAIRS:
    skipped.append(f"overlap: skipped {len(pairs) - MAX_PAIRS} pairs with the smallest shared AABB volume")
    pairs = pairs[:MAX_PAIRS]
bvhs = {}
getb = lambda n: bvhs.setdefault(n, bvh_of(items[n]["tris"]))
for _, a, b, ov in pairs:
    thr = SOFT_MIN if (items[a]["soft"] or items[b]["soft"]) else OVERLAP_MIN
    best = None
    for x, y in ((a, b), (b, a)):
        X, Y = items[x], items[y]
        P = X["pts"]
        m = ((P >= Y["lo"] - 1e-4) & (P <= Y["hi"] + 1e-4)).all(1)
        Pm = P[m]
        if not len(Pm):
            continue
        w = X["wpt"]
        if len(Pm) > PAIR_PTS:
            w *= len(Pm) / PAIR_PTS
            Pm = Pm[rng.choice(len(Pm), PAIR_PTS, replace=False)]
        bv = getb(y)
        hit, dmax = [], 0.0
        for p in Pm:
            dd = inside_depth(bv, Vector(p), thr)
            if dd is not None:
                hit.append(p)
                dmax = max(dmax, dd)
        if len(hit) >= 3:
            area = len(hit) * w
            if best is None or dmax > best["depth"]:
                best = {"depth": dmax, "area": area, "c": np.mean(hit, 0), "n": len(hit)}
    if best and best["area"] >= 5.0:
        dcm = best["depth"] * 100
        sev = "high" if dcm >= 8 or best["area"] >= 300 else "medium" if dcm >= 4 or best["area"] >= 80 else "low"
        va = np.prod(items[a]["hi"] - items[a]["lo"])
        vb = np.prod(items[b]["hi"] - items[b]["lo"])
        small, big = (a, b) if va <= vb else (b, a)
        ax = int(np.argmin(ov))
        S, Bg = items[small], items[big]
        sg = 1 if (S["lo"][ax] + S["hi"][ax]) >= (Bg["lo"][ax] + Bg["hi"][ax]) else -1
        if ax == 1:
            sg = -sg  # the plan y axis is flipped relative to Blender
        findings.append({"kind": "overlap", "severity": sev, "items": [a, b], "plan_xy_m": to_plan(best["c"]), "ue_cm": to_ue(best["c"]),
                         "metric": {"depth_cm": round(dcm, 1), "area_cm2": round(best["area"], 0), "samples_inside": best["n"]},
                         "fix_hint": (f"Reposition {small}: it sits ~{math.ceil(dcm)} cm inside {big} (e.g. inside a cabinet instead of on the countertop)."
                                      if ((S["lo"] >= Bg["lo"] - 0.01) & (S["hi"] <= Bg["hi"] + 0.01)).all()
                                      else f"Move {small} ~{math.ceil(dcm)} cm {dir_pl(ax, sg)}; it intersects {big}.")})
log(f"overlap: {len(pairs)} pairs checked in {time.time() - T1:.1f}s")

# ---------- 2. furniture inside walls ----------
T2 = time.time()
walls = [o[3] for o in objs if o[1] == "shell_walls"]
if walls:
    WT = np.concatenate(walls)
    wb = bvh_of(WT)
    wlo, whi = WT.reshape(-1, 3).min(0), WT.reshape(-1, 3).max(0)
    for it in names:
        X = items[it]
        if CURTAIN.search(it):
            continue
        P = X["pts"]
        hit, dmax = [], 0.0
        for p in P:
            dd = inside_depth(wb, Vector(p), WALL_MIN, maxd=0.6)
            if dd is not None:
                hit.append(p)
                dmax = max(dmax, dd)
        if len(hit) >= 3:
            area = len(hit) * X["wpt"]
            if area < 5.0:
                continue
            dcm = dmax * 100
            sev = "high" if dcm >= 10 or area >= 400 else "medium" if dcm >= 5 else "low"
            c = np.mean(hit, 0)
            findings.append({"kind": "in_wall", "severity": sev, "items": [it, "shell_walls"], "plan_xy_m": to_plan(c), "ue_cm": to_ue(c),
                             "metric": {"depth_cm": round(dcm, 1), "area_cm2": round(area, 0), "samples_inside": len(hit)},
                             "fix_hint": f"Move {it} ~{math.ceil(dcm)} cm away from the wall."})
else:
    skipped.append("in_wall: no shell_walls")
log(f"in_wall in {time.time() - T2:.1f}s")

# ---------- 3. flicker (z-fighting) ----------
T3 = time.time()
ZT, ZO = [], []
for oi, (name, mod, it, t) in enumerate(objs):
    if mod == "shell_ceiling":
        continue
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    cr = np.cross(e1, e2)
    ar = 0.5 * np.linalg.norm(cr, axis=1)
    k = ar >= 1e-4  # ≥ 1 cm²
    if k.any():
        ZT.append(t[k])
        ZO.append(np.full(int(k.sum()), oi, np.int32))
ZT = np.concatenate(ZT)
ZO = np.concatenate(ZO)
cr = np.cross(ZT[:, 1] - ZT[:, 0], ZT[:, 2] - ZT[:, 0])
ZA = 0.5 * np.linalg.norm(cr, axis=1)
ZN = cr / (2 * ZA[:, None])
ZD = np.einsum("ij,ij->i", ZN, ZT[:, 0])
NQ = np.round(ZN * 60).astype(np.int32)
DQ = np.floor(ZD / ZF_DIST).astype(np.int64)
log(f"z_fight: {len(ZT)} triangles ≥ 1 cm²")
buckets = {}
key = NQ[:, 0].astype(np.int64) * 1_000_000_000_000 + NQ[:, 1].astype(np.int64) * 1_000_000_000 + NQ[:, 2].astype(np.int64) * 10_000_000 + DQ
order = np.argsort(key, kind="stable")
ks = key[order]
cuts = np.flatnonzero(np.diff(ks)) + 1
starts = np.concatenate([[0], cuts])
ends = np.concatenate([cuts, [len(ks)]])
groups = {int(ks[s]): order[s:e] for s, e in zip(starts, ends)}
COS1 = math.cos(math.radians(1.0))


def clip_area(P, Q):
    """Intersection area of two 2D triangles (Sutherland–Hodgman)."""
    def orient(T):
        return T if (T[1][0] - T[0][0]) * (T[2][1] - T[0][1]) - (T[1][1] - T[0][1]) * (T[2][0] - T[0][0]) > 0 else T[::-1]
    out = [tuple(p) for p in orient(P)]
    Q = orient(Q)
    for i in range(3):
        a, b = Q[i], Q[(i + 1) % 3]
        inp, out = out, []
        if not inp:
            break
        side = lambda p: (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        s = inp[-1]
        for e in inp:
            if side(e) >= 0:
                if side(s) < 0:
                    out.append(inter(s, e, a, b))
                out.append(e)
            elif side(s) >= 0:
                out.append(inter(s, e, a, b))
            s = e
    if len(out) < 3:
        return 0.0
    return 0.5 * abs(sum(out[i][0] * out[(i + 1) % len(out)][1] - out[(i + 1) % len(out)][0] * out[i][1] for i in range(len(out))))


def inter(s, e, a, b):
    dx, dy = e[0] - s[0], e[1] - s[1]
    ex, ey = b[0] - a[0], b[1] - a[1]
    den = dx * ey - dy * ex
    if abs(den) < 1e-18:
        return e
    t = ((a[0] - s[0]) * ey - (a[1] - s[1]) * ex) / den
    return (s[0] + t * dx, s[1] + t * dy)


zpairs = {}
clip_budget = 400_000
for kk, idx in groups.items():
    nxt = groups.get(kk + 1)
    cand = idx if nxt is None else np.concatenate([idx, nxt])
    if len(np.unique(ZO[cand])) < 2:
        continue
    n = ZN[idx[0]]
    u = np.cross(n, [0, 0, 1] if abs(n[2]) < 0.9 else [1, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    P2 = np.stack([ZT[cand] @ u, ZT[cand] @ v], -1)  # (m,3,2)
    lo2, hi2 = P2.min(1), P2.max(1)
    oc = ZO[cand]
    nA = len(idx)
    for i in range(nA):
        # pairs (i from this bucket) × (j from this and the next one), no duplicates within a bucket
        j0 = i + 1
        js = np.arange(j0, len(cand))
        js = js[oc[js] != oc[i]]
        if not len(js):
            continue
        ok = (lo2[js, 0] < hi2[i, 0]) & (hi2[js, 0] > lo2[i, 0]) & (lo2[js, 1] < hi2[i, 1]) & (hi2[js, 1] > lo2[i, 1])
        js = js[ok]
        if not len(js):
            continue
        gi = cand[i]
        gj = cand[js]
        ok = (np.abs(ZD[gj] - ZD[gi]) < ZF_DIST) & ((ZN[gj] @ ZN[gi]) > COS1)
        for j, g in zip(js[ok], gj[ok]):
            if clip_budget <= 0:
                break
            clip_budget -= 1
            a_ = clip_area(P2[i], P2[j])
            if a_ <= 1e-6:
                continue
            o1, o2 = sorted((int(oc[i]), int(oc[j])))
            r = zpairs.setdefault((o1, o2), {"area": 0.0, "c": np.zeros(3), "dist": 0.0})
            r["area"] += a_
            r["c"] += a_ * (ZT[gi].mean(0) + ZT[g].mean(0)) / 2
            r["dist"] = max(r["dist"], abs(float(ZD[g] - ZD[gi])))
if clip_budget <= 0:
    skipped.append("z_fight: hit the limit of 400k triangle intersections, some pairs unchecked")
shell_agg = {}
for (o1, o2), r in zpairs.items():
    acm = r["area"] * 1e4
    if acm < ZF_AREA:
        continue
    c = r["c"] / r["area"]
    n1, n2 = objs[o1], objs[o2]
    if n1[1] != "furniture" and n2[1] != "furniture":
        # inside the shell (skirting, window frames, walls): this is a shell generator bug, not furniture placement,
        # so we aggregate them into one finding per module pair instead of hundreds of tiny ones
        g = shell_agg.setdefault(tuple(sorted((n1[1], n2[1]))), {"area": 0.0, "pairs": 0, "worst": (0.0, None, None)})
        g["area"] += acm
        g["pairs"] += 1
        if acm > g["worst"][0]:
            g["worst"] = (acm, c, (n1[0], n2[0]), r["dist"])
        continue
    sev = "high" if acm >= 1000 else "medium" if acm >= 150 else "low"
    lab = lambda o: o[2] if o[1] == "furniture" else o[1]
    movable = n1 if n1[1] == "furniture" else n2
    other = n2 if movable is n1 else n1
    if other[1] == "shell_walls" and r["dist"] < ZF_DIST:
        hint = f"Check the normals of {movable[0]} (the back lying on the wall shows through a flipped front) or move it 2 mm off the wall."
    elif n1[1] == "furniture" and n2[1] == "furniture" and n1[2] == n2[2]:
        hint = f"Pull back one of the panels ({n1[0]} or {n2[0]}) by 1–2 mm or delete the duplicated face."
    else:
        hint = f"Move {movable[0]} 2 mm away from {lab(n2 if movable is n1 else n1)} (or trim the shared face)."
    findings.append({"kind": "z_fight", "severity": sev, "items": [lab(n1), lab(n2)], "plan_xy_m": to_plan(c), "ue_cm": to_ue(c),
                     "metric": {"area_cm2": round(acm, 0), "plane_dist_mm": round(r["dist"] * 1000, 2), "same_facing": True,
                                "item_a": n1[2], "item_b": n2[2], "obj_a": n1[0], "obj_b": n2[0]},
                     "fix_hint": hint})
for (m1, m2), g in shell_agg.items():
    acm, c, (oa, ob), dist = g["worst"]
    findings.append({"kind": "z_fight", "severity": "low", "items": [m1, m2], "plan_xy_m": to_plan(c), "ue_cm": to_ue(c),
                     "metric": {"area_cm2": round(g["area"], 0), "object_pairs": g["pairs"], "worst_area_cm2": round(acm, 0),
                                "plane_dist_mm": round(dist * 1000, 2), "same_facing": True, "worst_obj_a": oa, "worst_obj_b": ob,
                                "shell_internal": True},
                     "fix_hint": f"Shell: {g['pairs']} pairs of duplicated faces in {m1}/{m2}; remove the duplicates in the shell generator."})
log(f"z_fight in {time.time() - T3:.1f}s, {len(zpairs)} object pairs with any shared plane")

# ---------- 4. floating furniture ----------
T4 = time.time()
sup = [(o[3], o[2]) for o in objs if o[1] not in ("shell_ceiling", "shell_windows_glass")]
ST = np.concatenate([s[0] for s in sup])
item_ids = {n: i for i, n in enumerate(sorted({s[1] for s in sup}))}
SI = np.concatenate([np.full(len(s[0]), item_ids[s[1]], np.int32) for s in sup])
sb = bvh_of(ST)
down = Vector((0, 0, -1))
for it in names:
    X = items[it]
    if X["wallhung"]:
        continue
    v = X["tris"].reshape(-1, 3)
    zmin = float(X["lo"][2])
    bot = v[v[:, 2] <= zmin + 0.01]
    if len(bot) > 24:
        bot = bot[rng.choice(len(bot), 24, replace=False)]
    own = item_ids[it]
    gap = math.inf
    for p in bot:
        o = Vector((float(p[0]), float(p[1]), float(p[2]) + 0.02))
        for _ in range(40):
            loc, _, idx, _ = sb.ray_cast(o, down, 50.0)
            if loc is None:
                break
            if SI[idx] == own:
                o = loc + Vector((0, 0, -1e-4))
                continue
            gap = min(gap, float(p[2]) - loc.z)
            break
        if gap <= FLOAT_MIN:
            break
    if gap > FLOAT_MIN:
        c = np.array([(X["lo"][0] + X["hi"][0]) / 2, (X["lo"][1] + X["hi"][1]) / 2, zmin])
        g = gap * 100 if math.isfinite(gap) else None
        sev = "high" if g is None or g >= 15 else "medium" if g >= 6 else "low"
        findings.append({"kind": "floating", "severity": sev, "items": [it], "plan_xy_m": to_plan(c), "ue_cm": to_ue(c),
                         "metric": {"gap_cm": round(g, 1) if g is not None else None, "z_min_cm": round(zmin * 100, 1)},
                         "fix_hint": f"Lower {it} by ~{math.floor(g)} cm." if g is not None else f"{it} has nothing underneath: move it above the floor."})
log(f"floating in {time.time() - T4:.1f}s")

# ---------- result ----------
SEV = {"high": 0, "medium": 1, "low": 2}
mag = lambda f: f["metric"].get("depth_cm") or f["metric"].get("gap_cm") or (f["metric"].get("area_cm2", 0) / 100.0) or 0
findings.sort(key=lambda f: (SEV[f["severity"]], -mag(f)))
counts = {k: sum(1 for f in findings if f["kind"] == k) for k in ("overlap", "in_wall", "z_fight", "floating")}
counts["by_severity"] = {s: sum(1 for f in findings if f["severity"] == s) for s in SEV}
res = {"apt": APT, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "counts": counts,
       "thresholds": {"overlap_cm": OVERLAP_MIN * 100, "soft_overlap_cm": SOFT_MIN * 100, "wall_cm": WALL_MIN * 100,
                      "zfight_dist_mm": ZF_DIST * 1000, "zfight_area_cm2": ZF_AREA, "floating_cm": FLOAT_MIN * 100},
       "items_checked": len(items), "pairs_checked": len(pairs), "skipped": skipped,
       "runtime_s": round(time.time() - T0, 1), "findings": findings}
(OUT / "qa_review.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

# preview: top-down plan at 2 cm/px, dark walls, furniture as rectangles, findings as dots (colour = kind, size = severity)
try:
    CELL = 0.02
    W, H = int(plan["size_m"][0] / CELL) + 1, int(plan["size_m"][1] / CELL) + 1
    rgb = np.full((H, W, 3), 0.96, np.float32)
    px = lambda xb, yb: (np.floor((xb + CX) / CELL).astype(np.int64), np.floor((CY - yb) / CELL).astype(np.int64))
    if walls:
        for t in np.concatenate(walls)[:: 1]:
            lo, hi = t.min(0), t.max(0)
            if hi[2] < 0.1 or lo[2] > 2.0:
                continue
            n = int(max(2, np.linalg.norm(hi[:2] - lo[:2]) / CELL * 1.5))
            a, b = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
            k = (a + b) <= 1
            pts = t[0] + np.outer(a[k], t[1] - t[0]) + np.outer(b[k], t[2] - t[0])
            ix, iy = px(pts[:, 0], pts[:, 1])
            ok = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
            rgb[iy[ok], ix[ok]] = (0.25, 0.25, 0.27)
    for it, X in items.items():
        ix, iy = px(np.array([X["lo"][0], X["hi"][0]]), np.array([X["hi"][1], X["lo"][1]]))
        x0, x1, y0, y1 = max(0, int(ix[0])), min(W - 1, int(ix[1])), max(0, int(iy[0])), min(H - 1, int(iy[1]))
        if x1 <= x0 or y1 <= y0:
            continue
        rgb[y0 : y1 + 1, [x0, x1]] = (0.65, 0.65, 0.68)
        rgb[[y0, y1], x0 : x1 + 1] = (0.65, 0.65, 0.68)
    KC = {"overlap": (0.85, 0.1, 0.1), "in_wall": (0.55, 0.15, 0.75), "z_fight": (0.1, 0.4, 0.9), "floating": (0.95, 0.55, 0.05)}
    RAD = {"high": 9, "medium": 6, "low": 4}
    yy, xx = np.mgrid[0:H, 0:W]
    for f in reversed(findings):
        cx, cy = int(f["plan_xy_m"][0] / CELL), int(f["plan_xy_m"][1] / CELL)
        r = RAD[f["severity"]]
        d2 = (xx - cx) ** 2 + (yy - cy) ** 2
        rgb[d2 <= r * r] = KC[f["kind"]]
        rgb[(d2 <= (r + 2) ** 2) & (d2 > r * r)] = (1, 1, 1)
    img = bpy.data.images.new("qa_review", W, H, alpha=False)
    img.pixels.foreach_set(np.concatenate([rgb, np.ones((H, W, 1), np.float32)], -1)[::-1].ravel())
    img.filepath_raw = str(OUT / "qa_review.png")
    img.file_format = "PNG"
    img.save()
except Exception as e:  # the preview must never kill the report
    log(f"PNG failed: {e}")
log(f"done in {time.time() - T0:.1f}s: {json.dumps(counts)}")
