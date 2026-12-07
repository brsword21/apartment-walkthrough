"""Floor plan from a vector PDF (developer's unit sheet) -> plan.json + preview with an area check.

Usage: python3 pipeline/parse_plan.py input/plans/<sheet>.pdf out/<name>

No AI, pure geometry from the PDF vectors:
 1. legend -> wall colours (structural, partition); scale from the scale-bar ticks (0 and N m),
 2. walls: fills in the wall colours from the largest cluster (skipping the legend and the floor thumbnail), as vectors,
 3. doors: quarter arcs next to walls -> hinge, width, swing direction, wall thickness,
 4. interior: whatever cannot be reached from the sheet edge through walls, doors and strokes (facade, railing),
 5. rooms: watershed from the room numbers; names and areas from the sheet's table -> area error,
 6. windows: edges of indoor rooms facing the outside/terrace that are neither wall nor door,
 7. furniture drawn on the plan: stroke clusters inside rooms (boxes to be labelled by a vision model).
Output in metres: x to the right, y down the plan, (0, 0) = top-left corner of the plan area.
"""

import json
import math
import re
import sys
from pathlib import Path

import fitz
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

PX = 100  # px per metre (1 px = 1 cm)

pdf, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
page = fitz.open(pdf)[0]
drawings = page.get_drawings()
words = page.get_text("words")
rgb = lambda c: tuple(round(v, 2) for v in c) if c else None
center = lambda w: ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
close = lambda a, b, t=0.03: bool(a and b and all(abs(x - y) <= t for x, y in zip(a, b)))

# --- 1. legend and scale ------------------------------------------------------------------------------------
wall_colors = []
for w in sorted([w for w in words if w[4].lower().startswith("ścian")], key=lambda w: (w[1], w[0])):
    cx, cy = center(w)
    cand = []
    for d in drawings:
        r = d["rect"]
        if d["type"] in ("f", "fs") and d.get("fill") and 2 < r.width < 60 and 2 < r.height < 30:
            dist = math.hypot((r.x0 + r.x1) / 2 - cx, (r.y0 + r.y1) / 2 - cy)
            if dist < 80:
                cand.append((dist, rgb(d["fill"])))
    if cand:
        c = min(cand)[1]
        if c not in wall_colors and c != (1.0, 1.0, 1.0):
            wall_colors.append(c)
wall_colors = wall_colors[:2]
if not wall_colors:  # sheet without a readable legend: use the most frequent dark fills
    import collections

    cnt = collections.Counter(rgb(d["fill"]) for d in drawings if d["type"] in ("f", "fs") and d.get("fill"))
    dark = [c for c, k in cnt.most_common() if k >= 20 and 0.05 < (0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]) < 0.55]
    wall_colors = dark[:2]

ticks = []
for d in drawings:
    for it in d["items"]:
        if it[0] == "l" and 2 < math.hypot(it[2].x - it[1].x, it[2].y - it[1].y) < 16:
            ticks.append((it[1], it[2]))


def snap(w):
    cx, cy = center(w)
    best = None
    for a, b in ticks:
        for q in (a, b):
            dist = math.hypot(q.x - cx, q.y - cy)
            if dist < 14 and (best is None or dist < best[0]):
                vert = abs(a.x - b.x) < abs(a.y - b.y)
                best = (dist, (a.x if vert else cx, cy if vert else a.y))
    return best


scale = None
for z in [w for w in words if w[4] == "0"]:
    for m in [w for w in words if re.fullmatch(r"\d+\s?m", w[4])]:
        sz, sm = snap(z), snap(m)
        if sz and sm:
            val = float(re.sub(r"\D", "", m[4]))
            dist = math.hypot(sm[1][0] - sz[1][0], sm[1][1] - sz[1][1])
            if dist > 20 and (scale is None or val > scale[1]):
                scale = (dist / val, val)
ppm = scale[0]  # pt per metre
print(f"walls from legend: {wall_colors}; scale {ppm:.3f} pt/m (scale bar {scale[1]:.0f} m, 1:{1000 / (ppm / 72 * 25.4):.0f})")

# --- 2. walls -----------------------------------------------------------------------------------------------
wall_d = [d for d in drawings if d["type"] in ("f", "fs") and any(close(rgb(d.get("fill")), c) for c in wall_colors)]
rects = [d["rect"] for d in wall_d]
g = 0.25 * ppm
par = list(range(len(rects)))


def find(i):
    while par[i] != i:
        par[i] = par[par[i]]
        i = par[i]
    return i


for i in range(len(rects)):
    for j in range(i + 1, len(rects)):
        a, b = rects[i], rects[j]
        if a.x0 - g <= b.x1 and b.x0 - g <= a.x1 and a.y0 - g <= b.y1 and b.y0 - g <= a.y1:
            par[find(i)] = find(j)
groups = {}
for i in range(len(rects)):
    groups.setdefault(find(i), []).append(i)
main = max(groups.values(), key=lambda gr: sum(rects[i].width * rects[i].height for i in gr))
bb = fitz.Rect(rects[main[0]])
for i in main:
    bb |= rects[i]
m8 = 0.8 * ppm
bb = fitz.Rect(bb.x0 - m8, bb.y0 - m8, bb.x1 + m8, bb.y1 + m8)
main_walls = [wall_d[i] for i in main]
# room-number circles use the wall colour: drop them (small fill with a number inside)
badges = [w for w in words if re.fullmatch(r"\d{1,2}", w[4])]
main_walls = [d for d in main_walls if not (d["rect"].width < 0.6 * ppm and d["rect"].height < 0.6 * ppm and any(d["rect"].contains(fitz.Point(*center(w))) for w in badges))]
z = PX / ppm  # px per pt
W, H = int(bb.width * z) + 1, int(bb.height * z) + 1


def px(p):
    return ((p.x - bb.x0) * z, (p.y - bb.y0) * z)


def flat(it, steps=16):
    k = it[0]
    if k == "l":
        return [it[1], it[2]]
    if k == "c":
        p0, p1, p2, p3 = it[1:5]
        res = []
        for s in range(steps + 1):
            t = s / steps
            u = 1 - t
            res.append(fitz.Point(u**3 * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t**3 * p3.x, u**3 * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t**3 * p3.y))
        return res
    if k == "re":
        r = it[1]
        return [r.tl, r.tr, r.br, r.bl, r.tl]
    if k == "qu":
        q = it[1]
        return [q.ul, q.ur, q.lr, q.ll, q.ul]
    return []


def rings(d):
    """Polygon rings from one PDF path (a new subpath starts wherever continuity breaks)."""
    res, cur = [], []
    for it in d["items"]:
        pts = flat(it)
        if not pts:
            continue
        if it[0] in ("re", "qu"):
            res.append(pts)
            continue
        if cur and math.hypot(cur[-1].x - pts[0].x, cur[-1].y - pts[0].y) > 0.01:
            res.append(cur)
            cur = []
        cur = cur + (pts if not cur else pts[1:])
    if cur:
        res.append(cur)
    return [r for r in res if len(r) > 2]


def fill_mask(ds):
    m = np.zeros((H, W), bool)
    for d in ds:
        acc = np.zeros((H, W), bool)
        for ring in rings(d):  # even-odd fill rule, as in PDF
            im = Image.new("1", (W, H), 0)
            ImageDraw.Draw(im).polygon([px(p) for p in ring], fill=1)
            acc ^= np.array(im, bool)
        m |= acc
    return m


kinds = ["structural", "partition"]
walls_by = {kinds[i]: fill_mask([d for d in main_walls if close(rgb(d.get("fill")), c)]) for i, c in enumerate(wall_colors)}
walls = np.zeros((H, W), bool)
for m in walls_by.values():
    walls |= m
wall_vectors = {k: [] for k in walls_by}
for d in main_walls:
    k = kinds[[close(rgb(d.get("fill")), c) for c in wall_colors].index(True)]
    wall_vectors[k].append([[[round(px(p)[0] / PX, 4), round(px(p)[1] / PX, 4)] for p in ring] for ring in rings(d)])

def touches(r, box):  # Rect.intersects rejects empty rects (horizontal and vertical strokes)
    return r.x0 <= box.x1 and r.x1 >= box.x0 and r.y0 <= box.y1 and r.y1 >= box.y0


in_box = [d for d in drawings if touches(d["rect"], bb) and d["type"] in ("s", "fs")]
im = Image.new("1", (W, H), 0)
dr = ImageDraw.Draw(im)
for d in in_box:
    for it in d["items"]:
        pts = flat(it)
        if len(pts) >= 2:
            dr.line([px(p) for p in pts], fill=1, width=2)
strokes = np.array(im, bool)

# --- 3. doors ------------------------------------------------------------------------------------------------
dist_wall = ndi.distance_transform_edt(~walls)


def near_wall(p):
    x, y = int(round(p[0])), int(round(p[1]))
    return dist_wall[y, x] if 0 <= x < W and 0 <= y < H else 1e9


def wall_thickness(p, t, n):
    """Wall thickness at the door frame: step 4 cm into the wall along the opening, then measure both ways along the normal."""
    q = p - t * 4
    tot = 0
    for sgn in (1, -1):
        k = 0
        while k < 80:
            x, y = np.round(q + sgn * n * k).astype(int)
            if not (0 <= x < W and 0 <= y < H) or not walls[y, x]:
                break
            k += 1
        tot += k
    return max(tot - 1, 6)


doors = []
im = Image.new("1", (W, H), 0)
dr = ImageDraw.Draw(im)
def arcs(d):
    """Arcs in a path: Bezier curves or polylines of a dozen-odd segments (CAD export) -> point chains."""
    chains, cur = [], []
    for it in d["items"]:
        pts = flat(it, 8)
        if len(pts) < 2:
            continue
        if cur and math.hypot(cur[-1].x - pts[0].x, cur[-1].y - pts[0].y) > 0.05:
            chains.append(cur)
            cur = []
        cur = cur + (pts if not cur else pts[1:])
    if cur:
        chains.append(cur)
    return [np.array([px(q) for q in c]) for c in chains if len(c) >= 5]


for d in in_box:
    for pts in arcs(d):
        A_ = np.c_[2 * pts, np.ones(len(pts))]
        sol = np.linalg.lstsq(A_, (pts**2).sum(1), rcond=None)[0]
        C = sol[:2]
        r = math.sqrt(max(sol[2] + C @ C, 0))
        if r < 1 or np.abs(np.hypot(*(pts - C).T) - r).max() > 2.5:
            continue
        p0, p3 = pts[0], pts[-1]
        ang = math.degrees(math.acos(np.clip(np.dot(p0 - C, p3 - C) / r / r, -1, 1)))
        if not (55 < r < 125 and 80 < ang < 100) or near_wall(C) > 14:
            continue
        e0, e3 = near_wall(p0), near_wall(p3)
        if min(e0, e3) > 16:
            continue
        P, leaf = (p0, p3) if e0 <= e3 else (p3, p0)
        if any(np.linalg.norm(C - o["C"]) < 10 and np.linalg.norm(P - o["P"]) < 10 for o in doors):
            continue
        t = (P - C) / np.linalg.norm(P - C)
        n = (leaf - C) / np.linalg.norm(leaf - C)
        doors.append({"C": C, "P": P, "leaf": leaf, "r": r, "thick": wall_thickness(C, t, n)})
        dr.line([tuple(C), tuple(P)], fill=1, width=6)
closures = np.array(im, bool)

# --- 4. interior ---------------------------------------------------------------------------------------------
lab, _ = ndi.label(~(walls | closures | strokes))
border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
outside = np.isin(lab, list(border))
interior = ~outside & ~walls
dbg = np.full((H, W, 3), 255, np.uint8); dbg[outside] = (230, 230, 255); dbg[walls] = (40, 40, 40); dbg[strokes & ~walls] = (150, 150, 150); dbg[closures] = (255, 100, 0)
Image.fromarray(dbg).save(out / "debug_outside.png")

# --- 5. rooms ------------------------------------------------------------------------------------------------
# text rows with direction (sheets are sometimes rotated 90 degrees): lines with the same direction on the same line
items = []
for blk in page.get_text("dict")["blocks"]:
    for ln in blk.get("lines", []):
        txt = "".join(sp["text"] for sp in ln["spans"]).strip()
        if not txt:
            continue
        dx, dy = ln["dir"]
        x0, y0, x1, y1 = ln["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        items.append((round(dx), round(dy), -dy * cx + dx * cy, dx * cx + dy * cy, txt, fitz.Rect(ln["bbox"])))
text_rows = []
for it in sorted(items, key=lambda v: (v[0], v[1], v[2])):
    if text_rows and text_rows[-1][0][:2] == it[:2] and abs(text_rows[-1][-1][2] - it[2]) < 3.5:
        text_rows[-1].append(it)
    else:
        text_rows.append([it])
rows, height = {}, None
for row in text_rows:
    row.sort(key=lambda v: v[3])
    s = " ".join(v[4] for v in row)
    if all(touches(v[5], bb) for v in row):
        continue
    for mm in re.finditer(r"(?:^|\s)(\d{1,2})\s+([A-Za-zżźćńółęąśŻŹĆŃÓŁĘĄŚ][^\d]{2,40}?)\s+(\d+[,.]\d{2})\s*m", s):
        rows[int(mm.group(1))] = (mm.group(2).strip(), float(mm.group(3).replace(",", ".")))
    hm = re.search(r"wysoko\S*\s+\S+\s+(\d[,.]\d{1,2})", s, re.I)
    if hm:
        height = float(hm.group(1).replace(",", "."))

print("table:", rows, "height:", height)
nums = []
for w in words:
    if re.fullmatch(r"\d{1,2}", w[4]) and touches(fitz.Rect(w[:4]), bb):
        x, y = (center(w)[0] - bb.x0) * z, (center(w)[1] - bb.y0) * z
        if 0 <= int(x) < W and 0 <= int(y) < H and int(w[4]) in rows:
            nums.append((int(w[4]), x, y))
markers = np.zeros((H, W), np.int32)
markers[outside | walls | closures] = -1
rooms = []
for k, (n_, x, y) in enumerate(sorted(nums), start=1):
    x, y = int(x), int(y)
    if not interior[y, x] or closures[y, x]:
        ys, xs = np.nonzero(interior[max(0, y - 40) : y + 40, max(0, x - 40) : x + 40])
        if len(xs) == 0:
            print(f"WARNING: room {n_} has no interior (leaks to the outside)")
            continue
        i = np.argmin((xs - min(40, x)) ** 2 + (ys - min(40, y)) ** 2)
        x, y = max(0, x - 40) + xs[i], max(0, y - 40) + ys[i]
    markers[y, x] = k
    name, area = rows[n_]
    rooms.append({"n": n_, "label": k, "name": name, "stated_m2": area, "outdoor": bool(re.search(r"taras|balkon|loggi", name, re.I))})
def flood(mask, seeds, cost):
    """Priority-queue watershed: rooms grow from their numbers, boundaries land in narrow passages."""
    import heapq

    lab_ = np.zeros(mask.shape, np.int32)
    hq = []
    for (y, x), k in seeds:
        lab_[y, x] = k
        heapq.heappush(hq, (0.0, y, x))
    h_, w_ = mask.shape
    while hq:
        c, y, x = heapq.heappop(hq)
        k = lab_[y, x]
        for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= yy < h_ and 0 <= xx < w_ and mask[yy, xx] and lab_[yy, xx] == 0:
                lab_[yy, xx] = k
                heapq.heappush(hq, (max(c, cost[yy, xx]), yy, xx))
    return lab_


# pockets = interior areas enclosed by strokes. An unnumbered pocket that touches the outside across a single
# stroke is a facade or railing strip (excluded from the area); the rest are furniture inside a room (added to the room).
free_in = interior & ~closures & ~strokes
pk, npk = ndi.label(free_in)
seeded = set(pk[markers > 0].tolist()) - {0}
near_out = ndi.binary_dilation(outside, iterations=4)
facade = np.zeros((H, W), bool)
for i, sl in enumerate(ndi.find_objects(pk), start=1):
    if i in seeded or sl is None:
        continue
    comp = pk[sl] == i
    # a facade strip is narrow (< 50 cm) and borders the outside; wide areas are rooms
    if (comp & near_out[sl]).any() and ndi.distance_transform_edt(np.pad(comp, 1)).max() < 25:
        facade[sl] |= comp
work = interior & ~closures & ~facade
# watershed on a 2 cm grid with strokes as boundaries, then pockets and strokes go to the neighbouring room
m2 = work[::2, ::2]  # strokes are not boundaries (a room number is sometimes drawn on a piece of furniture)
d2 = ndi.distance_transform_edt(m2)
seeds = []
for (y, x), k in zip(zip(*np.nonzero(markers > 0)), markers[markers > 0]):
    seeds.append(((y // 2, x // 2), int(k)))
    m2[y // 2, x // 2] = True
l2 = flood(m2, seeds, d2.max() - d2)
lbl = np.repeat(np.repeat(l2, 2, 0), 2, 1)[:H, :W]
lbl[~work] = 0
for it in range(3):  # furniture pockets: take the most frequent label on the rim
    pk2, n2 = ndi.label(work & (lbl == 0) & ~strokes)
    for i, sl in enumerate(ndi.find_objects(pk2), start=1):
        if sl is None:
            continue
        sl2 = tuple(slice(max(0, a.start - 4), a.stop + 4) for a in sl)
        comp = pk2[sl2] == i
        ring = ndi.binary_dilation(comp, iterations=4) & ~comp
        vals = lbl[sl2][ring]
        vals = vals[vals > 0]
        if len(vals):
            lbl[sl2][comp] = np.bincount(vals).argmax()
miss = work & (lbl == 0)
if miss.any():
    idx = ndi.distance_transform_edt(lbl == 0, return_distances=False, return_indices=True)
    lbl[miss] = lbl[idx[0][miss], idx[1][miss]]
interior = interior & ~facade
lbl[closures] = 0  # the door opening (within the wall thickness) does not belong to the room

for r in rooms:
    m = lbl == r["label"]
    r["computed_m2"] = round(m.sum() / PX**2, 2)
    r["error_pct"] = round(100 * (r["computed_m2"] - r["stated_m2"]) / r["stated_m2"], 1)
    # floor as rectangles (2 cm), joined in Blender
    sm = m[::2, ::2]
    rr = []
    for yy in range(sm.shape[0]):
        row = sm[yy]
        if not row.any():
            continue
        e = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(np.int8), [0]])))
        for a_, b_ in zip(e[::2], e[1::2]):
            rr.append([a_ * 2, yy * 2, b_ * 2, yy * 2 + 2])
    # merge identical spans vertically
    merged, open_ = [], {}
    for x0, y0, x1, y1 in rr:
        key = (x0, x1)
        if key in open_ and open_[key][3] == y0:
            open_[key][3] = y1
        else:
            if key in open_:
                merged.append(open_[key])
            open_[key] = [x0, y0, x1, y1]
    merged += list(open_.values())
    r["floor_rects"] = [[v / PX for v in q] for q in merged]
    ys, xs = np.nonzero(m)
    r["centroid"] = [round(xs.mean() / PX, 3), round(ys.mean() / PX, 3)]
    r["bbox"] = [round(xs.min() / PX, 3), round(ys.min() / PX, 3), round(xs.max() / PX, 3), round(ys.max() / PX, 3)]

# --- 6. windows-----------------------------------------------------------------------------------------------
outdoor_l = [r["label"] for r in rooms if r["outdoor"]]
indoor = np.isin(lbl, [r["label"] for r in rooms if not r["outdoor"]])
outer = outside | np.isin(lbl, outdoor_l)
outer = outer | facade
edge = ndi.binary_dilation(indoor, iterations=3) & ~indoor & ~walls & ndi.binary_dilation(outer, iterations=6) & ~ndi.binary_dilation(closures, iterations=10)
ys, xs = np.nonzero(edge)
P_ = np.stack([xs, ys], 1).astype(float)
rng = np.random.default_rng(0)
windows = []
alive = np.ones(len(P_), bool)
for _ in range(40):
    idx = np.flatnonzero(alive)
    if len(idx) < 60:
        break
    best = None
    for _ in range(300):
        i, j = rng.choice(idx, 2, replace=False)
        v = P_[j] - P_[i]
        L = np.linalg.norm(v)
        if L < 20:
            continue
        v /= L
        nrm = np.array([-v[1], v[0]])
        inl = idx[np.abs((P_[idx] - P_[i]) @ nrm) < 3]
        if best is None or len(inl) > len(best[0]):
            best = (inl, P_[i], v)
    if best is None or len(best[0]) < 60:
        break
    inl, p0_, v = best
    alive[inl] = False
    pr = np.sort((P_[inl] - p0_) @ v)
    cuts = np.flatnonzero(np.diff(pr) > 25)
    for seg in np.split(pr, cuts + 1):
        if seg[-1] - seg[0] < 50:
            continue
        a_, b_ = p0_ + v * seg[0], p0_ + v * seg[-1]
        mid = ((a_ + b_) / 2).astype(int)
        win = lbl[max(0, mid[1] - 12) : mid[1] + 12, max(0, mid[0] - 12) : mid[0] + 12]
        to_out = bool(len(outdoor_l) and np.isin(win, outdoor_l).any())
        windows.append({"a": [round(a_[0] / PX, 3), round(a_[1] / PX, 3)], "b": [round(b_[0] / PX, 3), round(b_[1] / PX, 3)], "length": round((seg[-1] - seg[0]) / PX, 2), "to_outdoor": to_out})

# --- 7. furniture drawn on the plan: stroke clusters inside rooms ---------------------------------------------------
fur = strokes & interior & ~ndi.binary_dilation(walls, iterations=3) & ~ndi.binary_dilation(closures, iterations=4)
lf, nf = ndi.label(ndi.binary_dilation(fur, iterations=3))
furniture = []
for i, sl in enumerate(ndi.find_objects(lf), start=1):
    h_, w_ = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
    if max(h_, w_) < 25:
        continue
    cy, cx = (sl[0].start + sl[0].stop) / 2, (sl[1].start + sl[1].stop) / 2
    room = int(lbl[int(cy), int(cx)])
    furniture.append({"id": len(furniture), "box": [round(sl[1].start / PX, 2), round(sl[0].start / PX, 2), round(sl[1].stop / PX, 2), round(sl[0].stop / PX, 2)], "size": [round(w_ / PX, 2), round(h_ / PX, 2)], "room": next((r["n"] for r in rooms if r["label"] == room), None)})

# apartment footprint (for the ceiling): interior + walls
foot = ndi.binary_fill_holes(interior | walls)
fs = foot[::2, ::2]
foot_rects = []
for yy in range(fs.shape[0]):
    row = fs[yy]
    e = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(np.int8), [0]])))
    for a_, b_ in zip(e[::2], e[1::2]):
        foot_rects.append([a_ * 2 / PX, yy * 2 / PX, b_ * 2 / PX, (yy * 2 + 2) / PX])

plan = {
    "source": pdf.name,
    "scale_pt_per_m": round(ppm, 4),
    "size_m": [round(W / PX, 2), round(H / PX, 2)],
    "height_m": height,
    "walls": wall_vectors,
    "doors": [{"hinge": [round(d["C"][0] / PX, 3), round(d["C"][1] / PX, 3)], "end": [round(d["P"][0] / PX, 3), round(d["P"][1] / PX, 3)], "leaf": [round(d["leaf"][0] / PX, 3), round(d["leaf"][1] / PX, 3)], "width": round(d["r"] / PX, 3), "wall_thickness": round(d["thick"] / PX, 3)} for d in doors],
    "windows": windows,
    "rooms": rooms,
    "plan_furniture": furniture,
    "footprint_rects": foot_rects,
}
(out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False))

# --- preview ---------------------------------------------------------------------------------------------------
pal = np.array([[255, 255, 255], [229, 196, 160], [170, 205, 225], [200, 225, 170], [235, 200, 215], [215, 210, 170], [190, 190, 230], [230, 220, 150], [180, 220, 210], [225, 180, 180], [205, 205, 205], [160, 200, 160], [210, 170, 210], [200, 180, 150]], np.uint8)
img = pal[lbl % len(pal)]
img[strokes & interior] = (img[strokes & interior] * 0.6).astype(np.uint8)
img[walls_by.get("structural", walls)] = (50, 60, 62)
if "partition" in walls_by:
    img[walls_by["partition"]] = (110, 140, 170)
img[closures] = (255, 106, 19)
pim = Image.fromarray(img)
dr = ImageDraw.Draw(pim)
for w in windows:
    dr.line([(w["a"][0] * PX, w["a"][1] * PX), (w["b"][0] * PX, w["b"][1] * PX)], fill=(30, 120, 255), width=6)
for f in furniture:
    b = [v * PX for v in f["box"]]
    dr.rectangle(b, outline=(200, 0, 160), width=1)
    dr.text((b[0] + 2, b[1] + 1), str(f["id"]), fill=(200, 0, 160))
for r in rooms:
    cx, cy = r["centroid"][0] * PX, r["centroid"][1] * PX
    dr.text((cx - 50, cy - 14), f"{r['n']} {r['name'][:16]}", fill=(0, 0, 0))
    dr.text((cx - 50, cy), f"{r['computed_m2']:.2f} vs {r['stated_m2']:.2f} ({r['error_pct']:+.1f}%)", fill=(0, 0, 0))
pim.save(out / "plan_check.png")

ts, tc = sum(r["stated_m2"] for r in rooms), sum(r["computed_m2"] for r in rooms)
print(f"{'no':>3} {'name':24} {'sheet':>7} {'computed':>8} {'error':>7}")
for r in rooms:
    print(f"{r['n']:>3} {r['name'][:24]:24} {r['stated_m2']:7.2f} {r['computed_m2']:8.2f} {r['error_pct']:+6.1f}%")
print(f"total {ts:.2f} vs {tc:.2f} m2 ({100 * (tc - ts) / ts:+.1f}%); mean |error| {np.mean([abs(r['error_pct']) for r in rooms]):.1f}%; doors {len(doors)}, windows {len(windows)}, plan furniture {len(furniture)}, height {height}")
