"""Construction drawing of a unit from DXF (developer's CAD) -> plan.json + preview with an area check + import report.

Usage: <python with ezdxf, shapely, scipy, Pillow> pipeline/parse_dxf.py <file.dxf> out/<name> --unit F3 [--height 2.80]

Same schema as pipeline/parse_plan.py (PDF sheet), so the output goes straight into build_scene.py.
No AI, pure geometry from the drawing (layer and block names below follow the Polish CAD studio conventions):
 1. unit: block OPIS_M (NR_M, POW); rooms: blocks OPIS_POM (NAZ = name, POW = area),
 2. rooms: closed outlines on the layer "A-obrys pomieszczeń" (room outlines). Outlines come in pairs (masonry face
    and plaster face); we take the one whose area matches POW (the inner one), matched to its label by area and distance,
 3. walls: wall-face lines (A-mur, A-ocieplenie, K_ZELBET, 00-ściany g-k, facade on layer 0, windows, doors) on a 1 cm
    raster. Outside = free space that fits a circle of radius 30 cm. Behind every room edge, rays measure the wall
    thickness (up to the outside, a foreign unit or the neighbouring room).
    Unit footprint = rooms + wall strips with corners (without other units' walls glued to ours),
    walls = footprint - rooms - door and window openings,
 4. doors: blocks on layer A-drzwi (arc centre = hinge, arc end at the wall = end of the opening,
    arc end on the leaf-line side = open leaf), opening from the hinge to the end of the leaf; height (height_m)
    from the nearest door label block (WYD); without a label build_scene assumes 2.05 m,
 5. windows: blocks on layer A-okna (longer side = window, glass on the frame axis, posts from the frame squares, height
    from the window label block -> sill_m, head_m, depth_m), plus a mullion-transom curtain wall drawn as loose lines
    on layer 0 (strip between the outermost lines, windows between axes, posts only where profiles exist, door leaves
    from frame rectangles and arcs -> posts, sash, door),
 6. partition vs structural walls: faces between wall-face lines whose boundary lies mostly on drywall (g-k) lines are
    partitions (boundary at the end of the drywall band, no diagonals); columns are always structural; a wall whose
    boundary barely lies on visible wall-face lines (a gap between room outlines) is dropped with a warning,
 7. fixtures from the plan (bathrooms, kitchen, wardrobes) as plan_furniture boxes (block names in the report).
Output in metres: x to the right, y down the plan, (0, 0) = top-left corner of the unit frame (footprint + 0.8 m).
"""

import argparse
import json
import math
import re
import sys
from pathlib import Path

import ezdxf
import numpy as np
from ezdxf import path as ezpath
from ezdxf.math import Vec3
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, polylabel, unary_union

# --- configuration (layer and block names used by the architecture studio) --------------------------------------------
OUTLINE_LAYER = "A-obrys pomieszczeń"
ROOM_LABEL_BLOCK = "OPIS_POM"
UNIT_LABEL_BLOCK = "OPIS_M"
LINE_CLASS = {  # layer -> class of lines that are wall faces (boundaries on the raster)
    "A-mur": "mur",
    "A-ocieplenie": "mur",
    "K_ZELBET": "mur",
    "A-hatch": "mur",
    "00-ściany g-k": "gk",
    "0": "fasada",
    "A-okna": "okno",
    "A-drzwi": "drzwi",
}
DOOR_LAYERS = ("A-drzwi",)
WINDOW_LAYERS = ("A-okna",)
FACADE_LAYERS = ("0",)
POST_LAYERS = ("K_ZELBET", "00-ściany g-k")
FIXTURE_LAYERS = ("A-widok sanitariaty", "A-widok_kuchnia", "A-meble")
OUTDOOR_RE = r"taras|balkon|loggi"
RES_M = 0.01  # analysis raster: 1 cm
MARGIN_OUT_M = 0.8  # output frame around the unit footprint (as in parse_plan.py)
MARGIN_AN_M = 2.0  # analysis frame around the rooms
OPEN_R_M = 0.30  # outside: fits a circle of radius 30 cm (walls are thinner than 60 cm)
MAX_WALL_M = 0.80  # maximum distance a ray travels through wall material
WINDOW_LABEL_BLOCK = "OKNO-OPIS"  # window label: TYP (type), SZE (width), WYS (height) in cm; the studio often puts it on a frozen layer
DOOR_LABEL_BLOCK = "DRZWI-OPIS"  # door label: TYD (type), SZD (width), WYD (height) in cm, NAD (lintel), OGN (fire rating)
LABEL_MAX_M = 1.0  # a window or door label lies at most 1 m from its opening
SILL_M = 0.85  # sill height for block windows: the drawing does not give it (bedroom render: about 0.8 m); confirm in the joinery schedule
WALL_LINE_CLASSES = ("mur", "gk", "fasada", "okno")  # visible solid wall-face lines (excluding doors and room outlines)
MIN_LINE_COVER = 0.20  # a wall with less than 20% of its boundary on these lines (+-3 cm) does not exist in the drawing
NAME_ABBR = [  # Polish abbreviations in NAZ expanded in the room name (the original stays in the report: nazwa_dxf)
    (r"\bp\.\s*pokój\b", "przedpokój"),
    (r"\bpom\.\s*gosp\.?", "pomieszczenie gospodarcze"),
    (r"\bgard\.", "garderoba"),
    (r"\błaz\.", "łazienka"),
    (r"\bkuch\.", "kuchnia"),
]

ap = argparse.ArgumentParser(description="Unit DXF -> plan.json (parse_plan.py schema)")
ap.add_argument("dxf")
ap.add_argument("out")
ap.add_argument("--unit", required=True, help="unit number from the OPIS_M block (NR_M attribute), e.g. F3")
ap.add_argument("--height", type=float, default=2.80, help="room height in m (the drawing does not give it)")
args = ap.parse_args()
src, out = Path(args.dxf), Path(args.out)
out.mkdir(parents=True, exist_ok=True)
assumptions, warnings = [], []


def warn(msg):
    warnings.append(msg)
    print("WARNING:", msg)


doc = ezdxf.readfile(src)
msp = doc.modelspace()
ins_units = doc.header.get("$INSUNITS", 0)
UNIT_M = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0}.get(ins_units)
if UNIT_M is None:
    UNIT_M = 0.01
    warn(f"$INSUNITS={ins_units}: unknown drawing unit, assuming centimetres")
CM = 0.01 / UNIT_M  # drawing units per 1 cm
PXU = RES_M / UNIT_M  # drawing units per raster pixel
H_M = args.height
assumptions.append(f"Drawing unit from $INSUNITS={ins_units}: 1 unit = {UNIT_M} m.")
assumptions.append(f"Room height {H_M:.2f} m: the drawing (plan) does not give it, value assumed.")


# --- DXF helpers --------------------------------------------------------------------------------------------
def layer_ltype(name):
    try:
        return doc.layers.get(name).dxf.linetype
    except Exception:
        return "Continuous"


_HIDDEN = {}


def layer_hidden(name):
    if name not in _HIDDEN:
        try:
            lay = doc.layers.get(name)
            _HIDDEN[name] = lay.is_frozen() or lay.is_off()
        except Exception:
            _HIDDEN[name] = False
    return _HIDDEN[name]


def resolve_lt(e, layer, block_lt):
    lt = e.dxf.get("linetype", "BYLAYER") or "BYLAYER"
    if lt.upper() == "BYLAYER":
        lt = layer_ltype(layer)
    elif lt.upper() == "BYBLOCK":
        lt = block_lt or "Continuous"
    return lt


def solid_lt(lt):
    return lt.upper().startswith("CONT")  # Continuous, also the CONTINOUS typo found in files


def flat(e, tol):
    """Entity -> list of polylines (arcs and polyline bulges flattened to tolerance tol)."""
    t = e.dxftype()
    try:
        if t == "LINE":
            s, en = e.dxf.start, e.dxf.end
            return [[(s.x, s.y), (en.x, en.y)]]
        if t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            pts = [(v.x, v.y) for v in ezpath.make_path(e).flattening(tol)]
            return [pts] if len(pts) >= 2 else []
    except Exception:
        return []
    return []


def is_closed(e):
    t = e.dxftype()
    if t == "LWPOLYLINE":
        return bool(e.closed)
    if t == "POLYLINE":
        return bool(e.is_closed)
    return t == "CIRCLE"


def attribs(e):
    return {a.dxf.tag.strip().upper(): a.dxf.text.strip() for a in e.attribs}


def to_num(s):
    try:
        return float(str(s).replace(",", ".").replace(" ", "").replace(" ", ""))
    except Exception:
        return None


# --- 1. unit and room labels --------------------------------------------------------------------------------
unit_lbl, all_units = None, []
labels = []
for e in msp.query("INSERT"):
    name = e.dxf.name.upper()
    if name == UNIT_LABEL_BLOCK:
        a = attribs(e)
        all_units.append(a.get("NR_M", "?"))
        if a.get("NR_M", "").strip().upper() == args.unit.strip().upper():
            unit_lbl = {"at": (e.dxf.insert.x, e.dxf.insert.y), "attribs": a, "pow": to_num(a.get("POW", ""))}
    elif name == ROOM_LABEL_BLOCK:
        a = attribs(e)
        p = to_num(a.get("POW", ""))
        if p and p > 0 and not layer_hidden(e.dxf.layer):
            labels.append({"at": (e.dxf.insert.x, e.dxf.insert.y), "name": a.get("NAZ", "").strip(), "pow": p, "h": e.dxf.handle})
if unit_lbl is None:
    sys.exit(f"no {UNIT_LABEL_BLOCK} block with NR_M={args.unit}; units in file: {all_units}")
if not labels:
    sys.exit(f"no room labels ({ROOM_LABEL_BLOCK}) on visible layers")
print(f"unit {args.unit}: POW {unit_lbl['pow']} m2, room labels {len(labels)}")

# --- 2. room outlines ----------------------------------------------------------------------------------------
outlines = []
for e in msp:
    if e.dxf.get("layer") != OUTLINE_LAYER or e.dxftype() not in ("LWPOLYLINE", "POLYLINE"):
        continue
    fl = flat(e, 0.25 * CM)
    if not fl:
        continue
    pts = fl[0]
    if not (is_closed(e) or math.dist(pts[0], pts[-1]) < 1.0 * CM) or len(pts) < 4:
        continue
    poly = Polygon(pts)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    if poly.is_empty or poly.area <= 0:
        continue
    outlines.append({"h": e.dxf.handle, "poly": poly, "area": poly.area})

used, rooms = set(), []
for lab in sorted(labels, key=lambda l: l["pow"]):
    target = lab["pow"] / UNIT_M**2
    cands = []
    for i, o in enumerate(outlines):
        if i in used:
            continue
        rel = abs(o["area"] - target) / target
        dist = o["poly"].distance(Point(lab["at"]))
        if rel <= 0.01 and dist <= 300 * CM:
            cands.append((round(rel, 3), dist, i))
    if not cands:
        warn(f"room {lab['name']} {lab['pow']} m2: no outline with this area, skipped")
        continue
    rel, dist, i = min(cands)
    used.add(i)
    o = outlines[i]
    pair = [j for j, q in enumerate(outlines) if j != i and 1.0 < q["area"] / o["area"] < 1.05 and q["poly"].buffer(1.5 * CM).contains(o["poly"])]
    for j in pair:
        used.add(j)
    rooms.append({"name": lab["name"], "pow": lab["pow"], "poly": orient(o["poly"], 1.0), "h": o["h"], "pair": [outlines[j]["h"] for j in pair], "label_h": lab["h"], "label_at": lab["at"], "label_dist_cm": round(dist / CM, 1), "area_rel": rel})
if not rooms:
    sys.exit("no room has an outline")
rooms_union = unary_union([r["poly"] for r in rooms])
minx, miny, maxx, maxy = rooms_union.bounds
MAN = MARGIN_AN_M / UNIT_M
AX0, AY0, AX1, AY1 = minx - MAN, miny - MAN, maxx + MAN, maxy + MAN
region = box(AX0, AY0, AX1, AY1)
# foreign spaces: outlines of other units within the analysis frame (our rooms and their pairs are excluded)
foreign = []
for i, o in enumerate(outlines):
    if i in used or not o["poly"].intersects(region):
        continue
    if o["poly"].intersection(rooms_union).area > 0.05 * o["area"] or o["area"] * UNIT_M**2 > 1000:
        continue
    foreign.append(o)
print(f"outlines: {len(rooms)} rooms in the unit, {len(foreign)} foreign nearby")

# --- 3. entities in range (blocks exploded, layer 0 inside a block inherits from the INSERT) ------------------------------
PRIMS = []


def walk(e, parent_layer=None, parent_lt=None, root=None, depth=0, hidden=False):
    t = e.dxftype()
    layer = e.dxf.get("layer", "0")
    if layer == "0" and parent_layer is not None:
        layer = parent_layer
    hidden = hidden or layer_hidden(layer)  # the entity's layer, or the layer of its parent block, is frozen or off
    if t == "INSERT":
        if depth > 6:
            return
        lt_ins = resolve_lt(e, layer, parent_lt)
        try:
            for v in e.virtual_entities():
                walk(v, layer, lt_ins, root or e, depth + 1, hidden)
        except Exception as ex:
            warn(f"cannot explode block {e.dxf.name}: {ex}")
        return
    if t not in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
        return
    lt = resolve_lt(e, layer, parent_lt)
    for pts in flat(e, 0.3 * CM):
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        if max(xs) < AX0 or min(xs) > AX1 or max(ys) < AY0 or min(ys) > AY1:
            continue
        PRIMS.append({"layer": layer, "solid": solid_lt(lt), "lt": lt, "type": t, "pts": pts, "closed": is_closed(e), "root": root, "e": e, "vis": not hidden})


for e in msp:
    walk(e)
print(f"entities in range: {len(PRIMS)}")

# --- 4. raster: boundaries, rooms, outside ------------------------------------------------------------------
W = int(math.ceil((AX1 - AX0) / PXU)) + 1
H = int(math.ceil((AY1 - AY0) / PXU)) + 1


def P(x, y):
    """Drawing point -> raster pixel (pixel centres at integers, y down)."""
    return ((x - AX0) / PXU, (AY1 - y) / PXU)


PX2DXF = [PXU, 0.0, 0.0, -PXU, AX0, AY1]  # affine_transform: pixel -> drawing


def new_img(mode="1"):
    return Image.new(mode, (W, H), 0)


def fill_poly(dr, geom, val, hole_val=0):
    for g in getattr(geom, "geoms", [geom]):
        if g.is_empty or g.geom_type != "Polygon":
            continue
        dr.polygon([P(*q) for q in g.exterior.coords], fill=val)
        for hole in g.interiors:
            dr.polygon([P(*q) for q in hole.coords], fill=hole_val)


line_img = {k: new_img() for k in set(LINE_CLASS.values()) | {"obrys"}}
for pr in PRIMS:
    cls = LINE_CLASS.get(pr["layer"])
    if pr["layer"] == OUTLINE_LAYER:
        cls = "obrys"  # outlines (dashed ones too) are room boundaries
    elif cls is None or not pr["solid"]:
        continue
    ImageDraw.Draw(line_img[cls]).line([P(*q) for q in pr["pts"]], fill=1, width=1)
LINES = {k: np.array(v, bool) for k, v in line_img.items()}
BAR = np.zeros((H, W), bool)
for v in LINES.values():
    BAR |= v

room_img = new_img("I")
rdr = ImageDraw.Draw(room_img)
for o in foreign:
    fill_poly(rdr, o["poly"], -1)
for k, r in enumerate(rooms, 1):
    fill_poly(rdr, r["poly"], k)
ROOM = np.array(room_img, np.int32)

R_OPEN = int(round(OPEN_R_M / RES_M))
free = ~BAR & (ROOM == 0)
core = ndi.distance_transform_edt(free) >= R_OPEN
outside = (ndi.distance_transform_edt(~core) <= R_OPEN) & free
# geodesic reconstruction by R: corners of large spaces and window recesses from the outside (without crossing lines)
outside = ndi.binary_dilation(outside, ndi.generate_binary_structure(2, 1), iterations=R_OPEN, mask=free)
LBL = np.zeros((H, W), np.int16)  # 0 = wall material, k = room k, -1 = foreign unit, -2 = outside
LBL[outside] = -2
LBL[ROOM == -1] = -1
LBL[ROOM > 0] = ROOM[ROOM > 0]


def lbl_at(x, y):
    c, r = P(x, y)
    ci, ri = int(round(c)), int(round(r))
    return int(LBL[ri, ci]) if (0 <= ri < H and 0 <= ci < W) else -2


def march(x, y, nx, ny, own=None, smax=MAX_WALL_M / UNIT_M, start=0.5):
    """From (x, y) along (nx, ny) through wall material: (distance, what is beyond) or (None, 'brak' = nothing)."""
    step = 0.5 * PXU
    s = start * PXU
    in_wall = False
    while s <= smax:
        lab_ = lbl_at(x + nx * s, y + ny * s)
        if lab_ == 0:
            in_wall = True
        elif own is not None and lab_ == own:
            if in_wall:
                return s, "own"
        elif lab_ > 0:
            return s, lab_
        else:
            return s, ("out" if lab_ == -2 else "foreign")
        s += step
    return None, "brak"


# --- 5. unit footprint: a wall strip behind every room edge ------------------------------------------------------
def edge_points(a, b, spacing, gap):
    L = math.dist(a, b)
    if L <= 2 * gap + 1e-9:
        return [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)]
    n = max(1, int((L - 2 * gap) / spacing) + 1)
    return [(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f) for f in np.linspace(gap / L, 1 - gap / L, n)]


def line_x(p, d, q, e):
    """Intersection of lines p + s*d and q + t*e (None if parallel)."""
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-9:
        return None
    s = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return (p[0] + s * d[0], p[1] + s * d[1])


slab_img = new_img()
sdr = ImageDraw.Draw(slab_img)
edge_log = []
for k, r in enumerate(rooms, 1):
    ring = list(r["poly"].exterior.coords)[:-1]  # counter-clockwise (y up): outside is on the right
    n_ = len(ring)
    info = []
    for i in range(n_):
        a, b = ring[i], ring[(i + 1) % n_]
        L = math.dist(a, b)
        if L < 1e-9:
            info.append(None)
            continue
        d = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        nrm = (d[1], -d[0])
        dists, kinds, n_s = [], [], 0
        for q in edge_points(a, b, 4 * CM, 2 * CM):
            n_s += 1
            s, what = march(q[0], q[1], nrm[0], nrm[1], own=k)
            if s is not None:
                dists.append(s)
                kinds.append(what)
        ok = len(dists) >= 0.3 * n_s
        info.append({"a": a, "b": b, "d": d, "n": nrm, "t": float(np.percentile(dists, 75)) if ok else None, "L": L, "kinds": kinds})
    # edges whose rays run along the wall (short jogs at columns and chimneys):
    # thickness taken from the neighbouring edges, at most 60 cm (wall material limits the strip anyway)
    for i, e_ in enumerate(info):
        if e_ and e_["t"] is None:
            nb = [x["t"] for x in (info[i - 1], info[(i + 1) % n_]) if x and x["t"] is not None]
            e_["t"] = min(60 * CM, max(nb)) if nb else 0.0
            e_["fallback"] = True
    for e_ in info:
        if not e_:
            continue
        a, b, nrm, t = e_["a"], e_["b"], e_["n"], e_["t"]
        edge_log.append({"room": r["name"], "len_cm": round(e_["L"] / CM, 1), "t_cm": round(t / CM, 1), "promienie": len(e_["kinds"]), "z_sasiednich": bool(e_.get("fallback"))})
        eps = 1.0 * PXU
        quad = [(a[0] - nrm[0] * eps, a[1] - nrm[1] * eps), (b[0] - nrm[0] * eps, b[1] - nrm[1] * eps), (b[0] + nrm[0] * t, b[1] + nrm[1] * t), (a[0] + nrm[0] * t, a[1] + nrm[1] * t)]
        sdr.polygon([P(*q) for q in quad], fill=1)
    for i in range(n_):  # convex corners: mitre from the thickness of both walls
        e1, e2 = info[i - 1], info[i]
        if not e1 or not e2:
            continue
        cross = e1["d"][0] * e2["d"][1] - e1["d"][1] * e2["d"][0]
        if cross <= 1e-6:
            continue
        v = e2["a"]
        p1 = (v[0] + e1["n"][0] * e1["t"], v[1] + e1["n"][1] * e1["t"])
        p2 = (v[0] + e2["n"][0] * e2["t"], v[1] + e2["n"][1] * e2["t"])
        m = line_x(p1, e1["d"], p2, e2["d"])
        if m is None or math.dist(m, v) > 4 * max(e1["t"], e2["t"], 1e-9):
            corner = [v, p1, p2]
        else:
            corner = [v, p1, m, p2]
        sdr.polygon([P(*q) for q in corner], fill=1)
SLAB = np.array(slab_img, bool)

F = (SLAB & (LBL == 0)) | (LBL > 0)
lab8, _ = ndi.label(F, structure=np.ones((3, 3), bool))
keep = set(np.unique(lab8[LBL > 0]).tolist()) - {0}
F = np.isin(lab8, list(keep))
holes = ndi.binary_fill_holes(F) & ~F
hl, hn = ndi.label(holes)
if hn:
    sizes = ndi.sum(holes, hl, range(1, hn + 1))
    F |= np.isin(hl, [i + 1 for i, s_ in enumerate(sizes) if s_ * RES_M**2 < 2.0])


def mask_to_poly(mask):
    """Raster mask -> polygon in drawing units (row runs, merged vertically, then unioned)."""
    rects, open_ = [], {}
    for rr in range(mask.shape[0]):
        row = mask[rr]
        runs = set()
        if row.any():
            e = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(np.int8), [0]])))
            runs = set(zip(e[::2].tolist(), e[1::2].tolist()))
        for key in list(open_):
            if key not in runs:
                c0, c1 = key
                rects.append(box(c0 - 0.5, open_.pop(key) - 0.5, c1 - 0.5, rr - 0.5))
        for key in runs:
            open_.setdefault(key, rr)
    for (c0, c1), r0 in open_.items():
        rects.append(box(c0 - 0.5, r0 - 0.5, c1 - 0.5, mask.shape[0] - 0.5))
    if not rects:
        return Polygon()
    return affinity.affine_transform(unary_union(rects), PX2DXF)


def polys(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if g.geom_type in ("MultiPolygon", "GeometryCollection"):
        return [q for p in g.geoms for q in polys(p)]
    return []


def clean(g, min_area_cm2=20.0, opening_cm=0.25):
    """Remove slivers: morphological opening by a fraction of a centimetre (sharp corners) plus tiny pieces."""
    g = g.buffer(0)
    if opening_cm:
        g = g.buffer(-opening_cm * CM, join_style=2).buffer(opening_cm * CM, join_style=2).intersection(g)
    return unary_union([p for p in polys(g) if p.area >= min_area_cm2 * CM * CM])


foot_raw = mask_to_poly(F).simplify(1.5 * CM, preserve_topology=True)  # 1 cm raster steps -> straight edges
foot_u = unary_union([foot_raw, rooms_union]).buffer(0.2 * CM, join_style=2).buffer(-0.2 * CM, join_style=2)
parts = [p for p in polys(foot_u) if p.intersects(rooms_union)]
if len(parts) > 1:
    warn(f"unit footprint splits into {len(parts)} parts; keeping the largest")
footprint = Polygon(max(parts, key=lambda p: p.area).exterior).buffer(0)
missing = unary_union([r["poly"] for r in rooms]).difference(footprint).area
if missing > 1 * CM * CM:
    warn(f"rooms extend beyond the unit footprint by {missing * UNIT_M**2:.4f} m2")
print(f"unit footprint: {footprint.area * UNIT_M**2:.2f} m2 (rooms {rooms_union.area * UNIT_M**2:.2f} m2)")


def room_at(x, y):
    lab_ = lbl_at(x, y)
    return lab_ if lab_ > 0 else None


# columns (reinforced concrete, steel columns boxed in drywall): window openings never cut through them
posts = []
for pr in PRIMS:
    if pr["layer"] not in POST_LAYERS or not pr["closed"] or len(pr["pts"]) < 4:
        continue
    pg = Polygon(pr["pts"]).buffer(0)
    if pg.is_empty:
        continue
    x0, y0, x1, y1 = pg.bounds
    w_, h_ = (x1 - x0) * UNIT_M, (y1 - y0) * UNIT_M
    if 0.08 <= min(w_, h_) and max(w_, h_) <= 0.45 and max(w_, h_) / min(w_, h_) < 1.6 and pg.area / ((x1 - x0) * (y1 - y0)) > 0.85:
        posts.append(pg)
posts_u = unary_union(posts) if posts else Polygon()

# --- 6. doors (blocks with an arc) --------------------------------------------------------------------------
doors, cuts = [], []
skipped = {"drzwi": 0, "okna": 0}  # blocks of other units inside the analysis frame
for e in msp.query("INSERT"):
    if e.dxf.layer not in DOOR_LAYERS or not region.contains(Point(e.dxf.insert.x, e.dxf.insert.y)):
        continue
    blk = doc.blocks.get(e.dxf.name)
    arcs = [g for g in blk if g.dxftype() == "ARC"]
    if not arcs:
        warn(f"door block {e.dxf.name} ({e.dxf.handle}) has no arc, skipped")
        continue
    arc = max(arcs, key=lambda g: g.dxf.radius)
    c = Vec3(arc.dxf.center)
    rad = arc.dxf.radius
    q0 = c + Vec3(math.cos(math.radians(arc.dxf.start_angle)), math.sin(math.radians(arc.dxf.start_angle))) * rad
    q1 = c + Vec3(math.cos(math.radians(arc.dxf.end_angle)), math.sin(math.radians(arc.dxf.end_angle))) * rad
    # open leaf: the arc end reached by the leaf line coming out of the hinge
    leaf_end, closed_end = q1, q0
    for g in blk:
        if g.dxftype() != "LINE":
            continue
        ls = LineString([(g.dxf.start.x, g.dxf.start.y), (g.dxf.end.x, g.dxf.end.y)])
        if ls.distance(Point(c.x, c.y)) < 0.5 and ls.length > 0.5 * rad:
            if ls.distance(Point(q0.x, q0.y)) < 1.0:
                leaf_end, closed_end = q0, q1
            elif ls.distance(Point(q1.x, q1.y)) < 1.0:
                leaf_end, closed_end = q1, q0
    m44 = e.matrix44()
    hng, end, leaf = (m44.transform(v) for v in (c, closed_end, leaf_end))
    hng, end, leaf = (hng.x, hng.y), (end.x, end.y), (leaf.x, leaf.y)
    width = math.dist(hng, end)
    tdir = ((end[0] - hng[0]) / width, (end[1] - hng[1]) / width)
    nl = math.dist(hng, leaf)
    ndir = ((leaf[0] - hng[0]) / nl, (leaf[1] - hng[1]) / nl)
    mid = ((hng[0] + end[0]) / 2, (hng[1] + end[1]) / 2)
    swing = room_at(mid[0] + ndir[0] * 15 * CM, mid[1] + ndir[1] * 15 * CM)
    shift = 0.0
    if swing:  # hinge and opening end on the wall face on the swing side
        rp = rooms[swing - 1]["poly"]
        ln = LineString([(mid[0] - ndir[0] * 6 * CM, mid[1] - ndir[1] * 6 * CM), (mid[0] + ndir[0] * 6 * CM, mid[1] + ndir[1] * 6 * CM)])
        hit = ln.intersection(rp.exterior)
        pts_ = [hit] if hit.geom_type == "Point" else [g for g in getattr(hit, "geoms", []) if g.geom_type == "Point"]
        if pts_:
            shift = min(((p.x - mid[0]) * ndir[0] + (p.y - mid[1]) * ndir[1] for p in pts_), key=abs)
            hng, end, leaf, mid = ((p[0] + ndir[0] * shift, p[1] + ndir[1] * shift) for p in (hng, end, leaf, mid))
    else:  # leaf swings outside the unit: keep the door if our room is behind the wall
        o_chk = march(mid[0], mid[1], -ndir[0], -ndir[1], start=0.5)[1]
        if not (isinstance(o_chk, int) and o_chk > 0):
            skipped["drzwi"] += 1
            continue
        warn(f"door {e.dxf.handle}: leaf opens outside the unit")
    # what is beyond the opening: opening centre; wall thickness: next to the jambs (the entrance door opening merges with the stairwell)
    th_mid, other = march(mid[0], mid[1], -ndir[0], -ndir[1], own=swing, start=0.5)
    side = []
    for base, sg in ((hng, -1), (end, 1)):
        for off in (4, 8, 12):
            q = (base[0] + tdir[0] * sg * off * CM, base[1] + tdir[1] * sg * off * CM)
            s_ = march(q[0], q[1], -ndir[0], -ndir[1], own=swing, start=0.5)[0]
            if s_ is not None and s_ > 3 * CM:
                side.append(s_)
    if side:
        th = float(np.median(side))
    elif th_mid is not None:
        th = th_mid
    else:
        th = 13.45 * abs(e.dxf.yscale) * CM
        warn(f"door {e.dxf.handle}: other side of the wall not found, thickness taken from the block")
    if th_mid is not None and isinstance(other, int) and abs(th_mid - th) > 3 * CM:
        warn(f"door {e.dxf.handle}: thickness in the opening {th_mid / CM:.1f} cm, next to the jambs {th / CM:.1f} cm")
    opening = Polygon([hng, end, (end[0] - ndir[0] * th, end[1] - ndir[1] * th), (hng[0] - ndir[0] * th, hng[1] - ndir[1] * th)])
    cut = Polygon([(hng[0] + ndir[0] * 3 * CM, hng[1] + ndir[1] * 3 * CM), (end[0] + ndir[0] * 3 * CM, end[1] + ndir[1] * 3 * CM), (end[0] - ndir[0] * (th + 3 * CM), end[1] - ndir[1] * (th + 3 * CM)), (hng[0] - ndir[0] * (th + 3 * CM), hng[1] - ndir[1] * (th + 3 * CM))])
    cuts.append(cut)
    doors.append({"h": e.dxf.handle, "block": e.dxf.name, "scale": round(abs(e.dxf.xscale), 3), "mirrored": e.dxf.xscale * e.dxf.yscale < 0, "hinge": hng, "end": end, "leaf": leaf, "width": width, "th": th, "n": ndir, "t": tdir, "swing": swing, "other": other, "shift_cm": round(shift / CM, 2), "cut": cut, "opening": opening})
# door recesses belong to the unit (entrance door: the stairwell-side recess has no closing line)
footprint = Polygon(max(polys(unary_union([footprint] + [d["opening"].buffer(0.05 * CM, join_style=2) for d in doors])), key=lambda p: p.area).exterior).buffer(0)
print(f"doors: {len(doors)}")
# door height: WYD (cm) from the nearest door label at the opening; without a label build_scene's default applies
door_labels = []
for e in msp.query("INSERT"):
    if e.dxf.name.upper() == DOOR_LABEL_BLOCK and region.contains(Point(e.dxf.insert.x, e.dxf.insert.y)):
        door_labels.append({"at": Point(e.dxf.insert.x, e.dxf.insert.y), "a": attribs(e), "h": e.dxf.handle, "layer": e.dxf.layer, "hidden": layer_hidden(e.dxf.layer)})


def assign_labels(labels, items, seg_of):
    """Assign each label to the nearest opening (at most LABEL_MAX_M); an opening with several labels takes the closest."""
    best = {}
    for lab in labels:
        ds_ = [(seg_of(it).distance(lab["at"]), k) for k, it in enumerate(items)]
        if not ds_:
            continue
        dist, k = min(ds_)
        if dist <= LABEL_MAX_M / UNIT_M and (k not in best or dist < best[k][0]):
            best[k] = (dist, lab)
    return {k: v[1] for k, v in best.items()}


for k, lab in assign_labels(door_labels, doors, lambda d: LineString([d["hinge"], d["end"]])).items():
    wyd = to_num(lab["a"].get("WYD", ""))
    if wyd and 150 <= wyd <= 300:
        doors[k]["height"] = wyd / 100
        doors[k]["label"] = lab

# --- 7. block windows -----------------------------------------------------------------------------------------
windows = []
# window labels (TYP, SZE, WYS in cm), frozen layers included: the only source of window height in a plan
win_labels = []
for e in msp.query("INSERT"):
    if e.dxf.name.upper() == WINDOW_LABEL_BLOCK and region.contains(Point(e.dxf.insert.x, e.dxf.insert.y)):
        win_labels.append({"at": Point(e.dxf.insert.x, e.dxf.insert.y), "a": attribs(e), "h": e.dxf.handle, "layer": e.dxf.layer, "hidden": layer_hidden(e.dxf.layer)})
for e in msp.query("INSERT"):
    if e.dxf.layer not in WINDOW_LAYERS or not region.contains(Point(e.dxf.insert.x, e.dxf.insert.y)):
        continue
    blk = doc.blocks.get(e.dxf.name)
    pts = [q for g in blk for pl in flat(g, 0.5) for q in pl]
    if not pts:
        continue
    bx0, by0 = min(q[0] for q in pts), min(q[1] for q in pts)
    bx1, by1 = max(q[0] for q in pts), max(q[1] for q in pts)
    m44 = e.matrix44()
    long_y = by1 - by0 >= bx1 - bx0
    if long_y:  # longer side = window width, glass on the frame axis
        xm = (bx0 + bx1) / 2
        la, lb = Vec3(xm, by0), Vec3(xm, by1)
    else:
        ym = (by0 + by1) / 2
        la, lb = Vec3(bx0, ym), Vec3(bx1, ym)
    # frame posts: closed rectangles spanning the full frame depth, short along the window (ends and middle posts;
    # touching ones merged, e.g. a double post 2 x 8 cm)
    depth_b, len_b = (bx1 - bx0, by1 - by0) if long_y else (by1 - by0, bx1 - bx0)
    sq = []
    for g in blk:
        if g.dxftype() != "LWPOLYLINE" or not g.closed:
            continue
        gp = [(p[0], p[1]) for p in g.get_points()]
        al = [q[1] if long_y else q[0] for q in gp]
        ac = [q[0] if long_y else q[1] for q in gp]
        if max(ac) - min(ac) >= 0.6 * depth_b and max(al) - min(al) <= 0.25 * len_b:
            sq.append([min(al), max(al)])
    sq.sort()
    fclu = []
    for lo, hi in sq:
        if fclu and lo <= fclu[-1][1] + 0.5 * CM:
            fclu[-1][1] = max(fclu[-1][1], hi)
        else:
            fclu.append([lo, hi])
    sc_al = abs(e.dxf.yscale if long_y else e.dxf.xscale)
    sc_ac = abs(e.dxf.xscale if long_y else e.dxf.yscale)
    posts_pts = []
    for lo, hi in fclu:
        p3 = m44.transform(Vec3(xm, (lo + hi) / 2) if long_y else Vec3((lo + hi) / 2, ym))
        posts_pts.append(((p3.x, p3.y), (hi - lo) * sc_al))
    a3, b3 = m44.transform(la), m44.transform(lb)
    a, b = (a3.x, a3.y), (b3.x, b3.y)
    L = math.dist(a, b)
    t = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    nrm = (-t[1], t[0])
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    res = {sg: march(mid[0], mid[1], nrm[0] * sg, nrm[1] * sg, start=0.5) for sg in (1, -1)}
    room_side = [sg for sg in (1, -1) if isinstance(res[sg][1], int) and res[sg][1] > 0]
    out_side = [sg for sg in (1, -1) if res[sg][1] in ("out", "foreign")]
    if not room_side:
        skipped["okna"] += 1
        continue
    sg_in = room_side[0]
    d_in = res[sg_in][0]
    d_out = res[-sg_in][0] if res[-sg_in][0] is not None else 30 * CM
    if not out_side:
        warn(f"window {e.dxf.handle}: no outside on the other side ({res[-sg_in][1]})")
    o = (-nrm[0] * sg_in, -nrm[1] * sg_in)  # outward
    cut = Polygon([(a[0] - o[0] * (d_in + 3 * CM), a[1] - o[1] * (d_in + 3 * CM)), (b[0] - o[0] * (d_in + 3 * CM), b[1] - o[1] * (d_in + 3 * CM)), (b[0] + o[0] * (d_out + 5 * CM), b[1] + o[1] * (d_out + 5 * CM)), (a[0] + o[0] * (d_out + 5 * CM), a[1] + o[1] * (d_out + 5 * CM))]).difference(posts_u.buffer(0.3 * CM))
    cuts.append(cut)
    windows.append({"src": f"blok {e.dxf.name} ({e.dxf.handle})", "a": a, "b": b, "out": o, "room": res[sg_in][1], "d_in_cm": round(d_in / CM, 1), "d_out_cm": round(d_out / CM, 1), "cut": cut,
                    "posts_pts": posts_pts, "post_depth": depth_b * sc_ac, "post_off": 0.0, "d_in": d_in, "d_out": d_out})
# sill and head of block windows: height (WYS) from the window label, sill assumed; opening through the full wall thickness
win_lab = assign_labels(win_labels, windows, lambda w: LineString([w["a"], w["b"]]))
for k, w in enumerate(windows):
    lab = win_lab.get(k)
    wys = to_num(lab["a"].get("WYS", "")) if lab is not None else None
    if wys and 50 <= wys <= 300:
        w.update({"sill": SILL_M, "head": min(SILL_M + wys / 100, H_M - 0.05), "depth": w["d_in"] + w["d_out"], "reveal_in": w["d_in"], "label": lab})
    else:
        w["no_label"] = True

# --- 8. mullion-transom curtain wall from loose lines (layer 0) -----------------------------------------------------
facade_info = []
segs = []
for pr in PRIMS:
    if pr["layer"] not in FACADE_LAYERS or pr["root"] is not None or not pr["solid"]:
        continue
    for p, q in zip(pr["pts"][:-1], pr["pts"][1:]):
        if math.dist(p, q) >= 100 * CM:
            segs.append((p, q))
pool = sorted(segs, key=lambda s: -math.dist(*s))
while pool:
    ref = pool.pop(0)
    L0 = math.dist(*ref)
    u = ((ref[1][0] - ref[0][0]) / L0, (ref[1][1] - ref[0][1]) / L0)
    v = (-u[1], u[0])
    org = ref[0]
    S = lambda p: (p[0] - org[0]) * u[0] + (p[1] - org[1]) * u[1]
    O = lambda p: (p[0] - org[0]) * v[0] + (p[1] - org[1]) * v[1]
    grp, rest = [ref], []
    for s_ in pool:
        d_ = (s_[1][0] - s_[0][0], s_[1][1] - s_[0][1])
        ang = abs(math.degrees(math.atan2(d_[0] * u[1] - d_[1] * u[0], d_[0] * u[0] + d_[1] * u[1])))
        ang = min(ang, 180 - ang)
        lo, hi = sorted((S(s_[0]), S(s_[1])))
        if ang < 2 and abs(O(s_[0])) < 40 * CM and abs(O(s_[1])) < 40 * CM and hi > 0 and lo < L0:
            grp.append(s_)
        else:
            rest.append(s_)
    pool = rest
    offs = [O(p) for s_ in grp for p in s_]
    o_min, o_max = min(offs), max(offs)
    wid = o_max - o_min
    if len(grp) < 2 or not (8 * CM <= wid <= 40 * CM):
        continue
    s_min, s_max = min(S(p) for s_ in grp for p in s_), max(S(p) for s_ in grp for p in s_)
    at = lambda s, o_: (org[0] + u[0] * s + v[0] * o_, org[1] + u[1] * s + v[1] * o_)
    side = None
    for sg, o_ in ((-1, o_min - 30 * CM), (1, o_max + 30 * CM)):
        hits = sum(1 for s in np.linspace(s_min, s_max, 21) if room_at(*at(s, o_)))
        if hits >= 5:
            side = sg
    if side is None:
        continue
    o_in, o_out = (o_min, o_max) if side == -1 else (o_max, o_min)
    sgn_out = -side  # direction of v from the room to the outside
    # post axes: short elements across the strip (axis lines, profiles)
    axes = []
    for pr in PRIMS:
        if pr["layer"] not in FACADE_LAYERS or pr["root"] is not None:
            continue
        pts = pr["pts"]
        ss, oo = [S(p) for p in pts], [O(p) for p in pts]
        span_o, span_s = max(oo) - min(oo), max(ss) - min(ss)
        if not (s_min - 5 * CM <= (max(ss) + min(ss)) / 2 <= s_max + 5 * CM and o_min - 8 * CM <= (max(oo) + min(oo)) / 2 <= o_max + 8 * CM):
            continue
        if pr["type"] in ("LINE", "LWPOLYLINE") and 0.6 * wid <= span_o <= 1.5 * wid and span_s <= 25 * CM:
            axes.append((max(ss) + min(ss)) / 2)
    axes.sort()
    merged = []
    for s in axes:
        if merged and s - merged[-1][-1] < 8 * CM:
            merged[-1].append(s)
        else:
            merged.append([s])
    axes = [sum(m) / len(m) for m in merged]
    # extent of the rooms behind the facade (samples every 2 cm, 30 cm deep)
    room_s = [s for s in np.arange(s_min, s_max, 2 * CM) if room_at(*at(s, o_in + side * 30 * CM))]
    if not room_s or len(axes) < 2:
        warn("layer-0 facade without post axes or without rooms behind it, skipped")
        continue
    r_lo, r_hi = min(room_s), max(room_s)
    # glass plane: long lines inside the strip (excluding the outermost lines), densest spot +-1.5 cm
    inner = [((O(s_[0]) + O(s_[1])) / 2, math.dist(*s_)) for s_ in grp if o_min + 1.5 * CM < (O(s_[0]) + O(s_[1])) / 2 < o_max - 1.5 * CM]
    if inner:
        score = lambda o_: sum(L_ for om, L_ in inner if abs(om - o_) <= 1.5 * CM)
        best = max((om for om, _ in inner), key=score)
        near = [(om, L_) for om, L_ in inner if abs(om - best) <= 1.5 * CM]
        o_glass = sum(om * L_ for om, L_ in near) / sum(L_ for _, L_ in near)
    else:
        o_glass = (o_min + o_max) / 2
    # balcony doors in the facade: arcs (usually dashed) with the hinge in the strip; the closed leaf lies along the strip
    arcs = []
    for pr in PRIMS:
        if pr["layer"] in FACADE_LAYERS and pr["root"] is None and pr["type"] == "ARC":
            ed = pr["e"].dxf
            ce = (ed.center.x, ed.center.y)
            if not (o_min - 8 * CM <= O(ce) <= o_max + 8 * CM):
                continue
            ends = [(ce[0] + ed.radius * math.cos(math.radians(a_)), ce[1] + ed.radius * math.sin(math.radians(a_))) for a_ in (ed.start_angle, ed.end_angle)]
            closed = max(ends, key=lambda p: abs(S(p) - S(ce)))
            open_end = min(ends, key=lambda p: abs(S(p) - S(ce)))
            arcs.append({"s0": min(S(ce), S(closed)), "s1": max(S(ce), S(closed)), "r_cm": round(ed.radius / CM, 1), "c": ce, "r": ed.radius, "s_h": S(ce), "in": (O(open_end) - O(ce)) * side > 0})
    # post profiles, cover caps and sashes from rectangles on layer 0: profile = up to 12 cm along the facade and across
    # >= 60% of the strip; cap = up to 12 cm along, up to 25% of the strip, at the outer face; sash (door frame, sliding
    # sash) = >= 50 cm along, 5-11 cm deep; sash stile = a 5-9 cm square
    profs, sash_r, stiles = [], [], []
    for pr in PRIMS:
        if pr["layer"] not in FACADE_LAYERS or pr["root"] is not None or not pr["solid"] or pr["type"] not in ("LWPOLYLINE", "POLYLINE"):
            continue
        ss, oo = [S(p) for p in pr["pts"]], [O(p) for p in pr["pts"]]
        s_lo, s_hi, o_lo, o_hi = min(ss), max(ss), min(oo), max(oo)
        if s_hi < s_min - 5 * CM or s_lo > s_max + 5 * CM or o_lo < o_min - 2 * CM or o_hi > o_max + 2 * CM:
            continue
        ds, do = s_hi - s_lo, o_hi - o_lo
        if ds <= 12 * CM and (do >= 0.6 * wid or (do <= 0.25 * wid and min(abs(o_lo - o_out), abs(o_hi - o_out)) <= 1 * CM)):
            profs.append([s_lo, s_hi, o_lo, o_hi])
        elif ds >= 50 * CM and 5 * CM <= do <= 11 * CM:
            sash_r.append((s_lo, s_hi, o_lo, o_hi))
        elif 5 * CM <= ds <= 9 * CM and 5 * CM <= do <= 9 * CM:
            stiles.append((s_lo, s_hi, o_lo, o_hi))
    profs.sort()
    pclu = []  # posts: touching profiles and caps merged (double profile at a door frame = one 10 cm post)
    for q in profs:
        if pclu and q[0] <= pclu[-1][1] + 0.5 * CM:
            c_ = pclu[-1]
            c_[1], c_[2], c_[3] = max(c_[1], q[1]), min(c_[2], q[2]), max(c_[3], q[3])
        else:
            pclu.append(list(q))
    pclu = [c_ for c_ in pclu if c_[3] - c_[2] >= 0.6 * wid]
    post_depth = float(np.median([c_[3] - c_[2] for c_ in pclu])) if pclu else 9 * CM
    post_off = float(np.median([((c_[2] + c_[3]) / 2 - o_glass) * side for c_ in pclu])) if pclu else 0.0  # from the glass towards the room
    sashes = []  # sash extent from the sash stiles (the rectangle is sometimes drawn oversized)
    for s_lo, s_hi, o_lo, o_hi in sash_r:
        st = [q for q in stiles if q[2] >= o_lo - 1 * CM and q[3] <= o_hi + 1 * CM and q[1] >= s_lo - 1 * CM and q[0] <= s_hi + 1 * CM]
        if len(st) >= 2:
            s_lo, s_hi = min(q[0] for q in st), max(q[1] for q in st)
        sashes.append({"s0": s_lo, "s1": s_hi, "off": ((o_lo + o_hi) / 2 - o_glass) * side, "depth": o_hi - o_lo, "frame": float(np.median([q[1] - q[0] for q in st])) if st else 7 * CM})
    used_posts = set()
    n_before = len(windows)
    for s0, s1 in zip(axes[:-1], axes[1:]):
        sa, sb = max(s0, r_lo), min(s1, r_hi)
        if sb - sa < 20 * CM or not room_at(*at((sa + sb) / 2, o_in + side * 30 * CM)):
            continue
        sm = (sa + sb) / 2
        gaps = [march(*at(s, o_in), side * v[0], side * v[1], start=0.5) for s in np.linspace(sa + 5 * CM, sb - 5 * CM, 7)]
        gaps = [g[0] for g in gaps if g[0] is not None and isinstance(g[1], int)]
        gap = float(np.median(gaps)) if gaps else 10 * CM
        a, b = at(sa, o_glass), at(sb, o_glass)
        o_room = o_in + side * (gap + 1 * CM)
        o_far = o_out + sgn_out * 5 * CM
        cut = Polygon([at(sa, o_room), at(sb, o_room), at(sb, o_far), at(sa, o_far)]).difference(posts_u.buffer(0.3 * CM))
        cuts.append(cut)
        doors_here = [x for x in arcs if min(sb, x["s1"]) - max(sa, x["s0"]) > 0.5 * (x["s1"] - x["s0"])]
        outv = (v[0] * sgn_out, v[1] * sgn_out)
        # posts only where profiles exist (an axis without a profile = where sliding sashes meet); a post between two
        # bays goes to one bay only, so there are never two solids in the same place
        w_posts = []
        for k_, c_ in enumerate(pclu):
            if k_ not in used_posts and sa - 3 * CM <= (c_[0] + c_[1]) / 2 <= sb + 3 * CM:
                used_posts.add(k_)
                w_posts.append(c_)
        w_sash = []
        for x in sashes:
            if sa <= (x["s0"] + x["s1"]) / 2 <= sb:
                w_sash.append({"p0": at(x["s0"], o_glass), "p1": at(x["s1"], o_glass), "len": x["s1"] - x["s0"], "s0": x["s0"], "s1": x["s1"], "off": x["off"], "depth": x["depth"], "frame": x["frame"]})
        door = None
        if doors_here:  # swing door: handle on the sash matching the arc width, at the end farther from the hinge
            dh = doors_here[0]
            door = {"type": "turn", "hinge": dh["c"], "width": dh["r"], "opens": "in" if dh["in"] else "out"}
            leaf = min(w_sash, key=lambda x: abs(x["len"] - dh["r"]), default=None)
            if leaf is not None and abs(leaf["len"] - dh["r"]) <= 5 * CM:
                far = leaf["s0"] if abs(leaf["s0"] - dh["s_h"]) > abs(leaf["s1"] - dh["s_h"]) else leaf["s1"]
                leaf["handle_pt"] = at(far, o_glass)
        elif w_sash:
            door = {"type": "sliding"}  # sash without an arc: sliding (e.g. a lift-and-slide door with two sashes on two tracks)
        # the "fasada" / "blok" prefixes of "src" are tags matched with startswith() below: keep them
        src_ = "fasada (curtain wall, layer 0)" + (f", balcony door {doors_here[0]['r_cm']:.0f} cm" if doors_here else (", sliding sash" if w_sash else ""))
        windows.append({"src": src_, "a": a, "b": b, "out": outv, "room": room_at(*at(sm, o_in + side * 30 * CM)), "d_in_cm": round((abs(o_glass - o_in) + gap) / CM, 1), "d_out_cm": round(abs(o_out - o_glass) / CM, 1), "cut": cut,
                        "mullions": "ends", "posts_pts": [(at((c_[0] + c_[1]) / 2, o_glass), c_[1] - c_[0]) for c_ in w_posts], "post_depth": post_depth, "post_off": post_off, "sash": w_sash, "door": door})
    facade_info.append({"pas_cm": round(wid / CM, 1), "szyba_od_lica_zewn_cm": round(abs(o_out - o_glass) / CM, 1), "dlugosc_m": round((s_max - s_min) * UNIT_M, 2), "osie_slupkow": len(axes), "slupki_z_profili": len(pclu), "profil_glebokosc_cm": round(post_depth / CM, 1), "profil_od_szyby_do_pokoju_cm": round(post_off / CM, 1), "skrzydla": len(sashes), "okna": len(windows) - n_before, "drzwi_balkonowe": len(arcs)})
print(f"windows: {len(windows)} (facade: {facade_info})")

# --- 9. walls: footprint - rooms - openings, split into partition and structural ------------------------------
cuts_u = unary_union([c for c in cuts if not c.is_empty])


def tidy(g, tol=0.25 * CM):
    """Edges shorter than a few millimetres and collinear vertices break the skirting in build_scene: simplify by 2.5 mm
    (before splitting by kind, so the shared structural/partition boundary is identical, with no gaps)."""
    g = g.simplify(tol, preserve_topology=True).buffer(0)
    return unary_union([p for p in polys(g) if p.area >= 20 * CM * CM])


walls = tidy(clean(footprint.difference(rooms_union).difference(cuts_u)))
# walls with no lines in the drawing: a component whose boundary barely lies on visible solid wall-face lines is a gap
# between room outlines (e.g. an element from an older design revision that left only a cut-out in frozen outlines),
# not a wall; components containing a column are always kept
vis_wall_lines = [LineString(pr["pts"]) for pr in PRIMS if pr["vis"] and pr["solid"] and LINE_CLASS.get(pr["layer"]) in WALL_LINE_CLASSES and len(pr["pts"]) >= 2]
vis_zone = unary_union(vis_wall_lines).buffer(3 * CM) if vis_wall_lines else Polygon()
kept_walls, phantom_walls, wall_cover = [], [], []
for p in polys(walls):
    bnd = p.boundary
    cov = bnd.intersection(vis_zone).length / bnd.length if bnd.length > 0 else 0.0
    has_post = any(p.buffer(1 * CM).contains(q) for q in posts)
    if cov < MIN_LINE_COVER and not has_post:
        phantom_walls.append({"poly": p, "cover": cov})
    else:
        kept_walls.append(p)
        wall_cover.append((cov, has_post))
walls = unary_union(kept_walls) if kept_walls else Polygon()
if phantom_walls:
    print(f"walls with no lines in the drawing (dropped): {len(phantom_walls)}, coverage {[round(100 * ph['cover'], 1) for ph in phantom_walls]}%")
# partitions: faces between wall-face lines whose boundary lies mostly on drywall lines (boundaries at drywall band ends, no diagonals)
near_foot = footprint.buffer(5 * CM)
lines_all, lines_gk, lines_mur = [], [], []
for pr in PRIMS:
    cls = LINE_CLASS.get(pr["layer"])
    if cls is None or not pr["solid"]:
        continue
    ls = LineString(pr["pts"])
    if ls.length <= 0 or not ls.intersects(near_foot):
        continue
    lines_all.append(ls)
    if cls == "gk":
        lines_gk.append(ls)
    elif cls in ("mur", "fasada", "okno"):
        lines_mur.append(ls)
lines_all += [r["poly"].exterior for r in rooms]
faces = list(polygonize(unary_union(lines_all)))
gk_zone = unary_union(lines_gk).buffer(0.4 * CM) if lines_gk else Polygon()
mur_zone = unary_union(lines_mur).buffer(0.4 * CM) if lines_mur else Polygon()
part_faces = []
for f in faces:
    if f.area < 1 * CM * CM or f.intersection(walls).area < 0.5 * f.area:
        continue
    bnd = f.exterior
    lg, lm = bnd.intersection(gk_zone).length, bnd.intersection(mur_zone).length
    if lg > lm and lg > 0.25 * bnd.length:
        part_faces.append(f)
partition = clean(walls.intersection(unary_union(part_faces)).difference(posts_u.buffer(0.5 * CM)), min_area_cm2=40) if part_faces else Polygon()
structural = clean(walls.difference(partition), min_area_cm2=20)
# thin "structural" slivers stuck to partitions (drywall face millimetres from the outline) -> partition
thin = [p for p in polys(structural) if p.buffer(-1.0 * CM).is_empty and p.intersects(partition.buffer(0.1 * CM))]
if thin:
    partition = clean(unary_union([partition] + thin), min_area_cm2=40)
    structural = clean(walls.difference(partition), min_area_cm2=20)
print(f"walls: structural {structural.area * UNIT_M**2:.2f} m2, partition {partition.area * UNIT_M**2:.2f} m2 (faces from lines: {len(faces)}, partition faces {len(part_faces)})")

# --- 10. output frame and plan coordinates (m, y down) --------------------------------------------------------------
fx0, fy0, fx1, fy1 = footprint.bounds
MO = MARGIN_OUT_M / UNIT_M
FX0, FY0, FX1, FY1 = fx0 - MO, fy0 - MO, fx1 + MO, fy1 + MO


def T(x, y):
    return [round((x - FX0) * UNIT_M, 4), round((FY1 - y) * UNIT_M, 4)]


TO_PLAN = [UNIT_M, 0.0, 0.0, -UNIT_M, -FX0 * UNIT_M, FY1 * UNIT_M]


def plan_geom(g):
    return affinity.affine_transform(g, TO_PLAN)


def ring_out(coords, nd=4):
    pts = []
    for x, y in coords:
        q = [round(v, nd) for v in T(x, y)]
        if not pts or q != pts[-1]:  # no repeated points after rounding
            pts.append(q)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def rings_out(g, nd=4):
    """Polygons -> plan rings; walls on a 1 mm grid (shared vertices of both kinds land on the same point)."""
    res = []
    for p in polys(g):
        rr = [ring_out(p.exterior.coords, nd)] + [ring_out(h.coords, nd) for h in p.interiors]
        if not Polygon(rr[0], rr[1:]).is_valid:  # rounding broke the polygon: fall back to 0.1 mm precision
            rr = [ring_out(p.exterior.coords)] + [ring_out(h.coords) for h in p.interiors]
        res.append(rr)
    return res


def poly_rects(g, err=0.005, hmin=0.01):
    """Polygon in plan metres -> rectangles [x0, y0, x1, y1]: bands between vertices, diagonals as steps <= 5 mm."""
    res = []
    for p in polys(g):
        rings_ = [p.exterior, *p.interiors]
        edges = [(q1, q2) for rg in rings_ for q1, q2 in zip(rg.coords[:-1], rg.coords[1:])]
        ys = sorted({y for rg in rings_ for _, y in rg.coords})
        for y0, y1 in zip(ys[:-1], ys[1:]):
            hh = y1 - y0
            if hh < 1e-7:
                continue
            smax = 0.0
            for (xa, ya), (xb, yb) in edges:
                lo, hi = min(ya, yb), max(ya, yb)
                if lo <= y0 + 1e-9 and hi >= y1 - 1e-9 and hi - lo > 1e-9:
                    smax = max(smax, abs(xb - xa) / (hi - lo))
            k = 1 if smax < 1e-6 else max(1, math.ceil(hh / max(hmin, min(hh, 2 * err / smax))))
            for j in range(k):
                ya_, yb_ = y0 + hh * j / k, y0 + hh * (j + 1) / k
                ym = (ya_ + yb_) / 2
                xs = sorted(xa + (ym - ya) * (xb - xa) / (yb - ya) for (xa, ya), (xb, yb) in edges if (ya <= ym < yb) or (yb <= ym < ya))
                for xa, xb in zip(xs[::2], xs[1::2]):
                    if xb - xa > 1e-6:
                        res.append([xa, ya_, xb, yb_])
    merged, open_ = [], {}  # merge identical spans vertically
    for x0, y0, x1, y1 in sorted(res, key=lambda q: (q[1], q[0])):
        key = (round(x0, 6), round(x1, 6))
        if key in open_ and abs(open_[key][3] - y0) < 1e-7:
            open_[key][3] = y1
        else:
            if key in open_:
                merged.append(open_[key])
            open_[key] = [x0, y0, x1, y1]
    merged += list(open_.values())
    # drop strips <= 0.1 mm wide after rounding (degenerate mesh walls if a room got its own floor)
    return [[round(v, 4) for v in q] for q in merged if round(q[2] * 1e4) - round(q[0] * 1e4) >= 2 and round(q[3] * 1e4) - round(q[1] * 1e4) >= 2]


def rects_area(rs):
    return sum((q[2] - q[0]) * (q[3] - q[1]) for q in rs)


def room_name(naz):
    """Name from NAZ in lower case with known Polish abbreviations expanded (p.pokój -> przedpokój); the original stays in the report."""
    s = re.sub(r"\s+", " ", naz.strip().lower())
    for pat, full in NAME_ABBR:
        s = re.sub(pat, full, s)
    return s


# room order: rows from the top, left to right within a row
order = sorted(range(len(rooms)), key=lambda i: (round((FY1 - rooms[i]["poly"].bounds[3]) * UNIT_M), rooms[i]["poly"].bounds[0]))
renum = {old + 1: new + 1 for new, old in enumerate(order)}
out_rooms = []
for new, old in enumerate(order, start=1):
    r = rooms[old]
    pg = plan_geom(r["poly"])
    rs = poly_rects(pg)
    comp = round(r["poly"].area * UNIT_M**2, 2)
    c = pg.centroid
    bx = pg.bounds
    out_rooms.append({"n": new, "label": new, "name": room_name(r["name"]), "stated_m2": r["pow"], "outdoor": bool(re.search(OUTDOOR_RE, r["name"], re.I)), "computed_m2": comp, "error_pct": round(100 * (comp - r["pow"]) / r["pow"], 1), "floor_rects": rs, "centroid": [round(c.x, 3), round(c.y, 3)], "bbox": [round(v, 3) for v in bx]})
    r["n"] = new
    r["plan"] = pg
    r["rects"] = rs

out_doors = []
for d in doors:
    od_ = {"hinge": T(*d["hinge"]), "end": T(*d["end"]), "leaf": T(*d["leaf"]), "width": round(d["width"] * UNIT_M, 3), "wall_thickness": round(d["th"] * UNIT_M, 3)}
    if d.get("height"):
        od_["height_m"] = round(d["height"], 3)  # from the door label (WYD); without this field build_scene assumes 2.05 m
    out_doors.append(od_)


def s_along(a_pl, tu, p):
    """Drawing point -> distance from the window start a along a->b (plan metres)."""
    q = T(*p)
    return round((q[0] - a_pl[0]) * tu[0] + (q[1] - a_pl[1]) * tu[1], 3) + 0.0  # avoid -0.0


# windows; optional fields (without them build_scene uses floor-to-ceiling glass, posts every <= 1.25 m, 5 x 9 cm on the glass axis):
#  sill_m, head_m: sill and head (glass, posts, rails and light portal only between them; wall below the sill and
#  above the head), depth_m: depth of the wall opening, reveal_in_m: from the glass to the room-side wall face;
#  mullions "ends": no intermediate posts; posts [[s, width], ...]: posts from the drawing (s = from a along a->b),
#  post_depth_m, post_offset_m: profile depth and offset of its centre from the glass towards the room;
#  sash [{s: [s0, s1], offset_m, depth_m, frame_m, handle: s0|s1}]: sash frames (handle in the closed position);
#  door {type: turn|sliding, hinge, width, opens}: balcony door in a facade bay
out_windows = []
for w in windows:
    a, b = T(*w["a"]), T(*w["b"])
    o = (w["out"][0], -w["out"][1])  # outward direction in plan coordinates (y down)
    tx, ty = b[0] - a[0], b[1] - a[1]
    if -ty * o[0] + tx * o[1] < 0:  # build_scene's normal (-t.y, t.x) must point outward
        a, b = b, a
    w["plan_a"], w["plan_b"] = a, b
    L_ = math.dist(a, b)
    tu = ((b[0] - a[0]) / L_, (b[1] - a[1]) / L_)
    ow = {"a": a, "b": b, "length": round(L_, 2), "to_outdoor": False}
    if "sill" in w:
        ow.update({"sill_m": round(w["sill"], 3), "head_m": round(w["head"], 3), "depth_m": round(w["depth"] * UNIT_M, 3), "reveal_in_m": round(w["reveal_in"] * UNIT_M, 3)})
    if w.get("mullions"):
        ow["mullions"] = w["mullions"]
    if w.get("posts_pts") is not None:
        ow["posts"] = [[s_along(a, tu, p), round(wd * UNIT_M, 3)] for p, wd in w["posts_pts"]]
        ow["post_depth_m"] = round(w["post_depth"] * UNIT_M, 3)
        ow["post_offset_m"] = round(w["post_off"] * UNIT_M, 3)
    if w.get("sash"):
        lst = []
        for sh in w["sash"]:
            s0, s1 = sorted((s_along(a, tu, sh["p0"]), s_along(a, tu, sh["p1"])))
            ent = {"s": [s0, s1], "offset_m": round(sh["off"] * UNIT_M, 3), "depth_m": round(sh["depth"] * UNIT_M, 3), "frame_m": round(sh["frame"] * UNIT_M, 3)}
            if sh.get("handle_pt") is not None:
                sh_ = s_along(a, tu, sh["handle_pt"])
                ent["handle"] = "s0" if abs(sh_ - s0) <= abs(sh_ - s1) else "s1"
            lst.append(ent)
        ow["sash"] = lst
    if w.get("door"):
        dd = dict(w["door"])
        if "hinge" in dd:
            dd["hinge"] = T(*dd["hinge"])
            dd["width"] = round(dd["width"] * UNIT_M, 3)
        ow["door"] = dd
    out_windows.append(ow)

# fixtures from the plan: blocks and closed outlines on the bathroom, kitchen and furniture layers
groups = {}
for pr in PRIMS:
    if pr["layer"] not in FIXTURE_LAYERS:
        continue
    if pr["root"] is not None:
        key = ("blok", pr["root"].dxf.handle, pr["root"].dxf.name)
    elif pr["closed"]:
        key = ("obrys", pr["e"].dxf.handle, pr["layer"])
    else:
        continue
    groups.setdefault(key, []).extend(pr["pts"])
fixtures = []
for (kind, hnd, nm), pts in groups.items():
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    if (x1 - x0) * (y1 - y0) * UNIT_M**2 < 0.05:
        continue
    rm = room_at((x0 + x1) / 2, (y0 + y1) / 2)
    if not rm:
        continue
    bb = box(x0, y0, x1, y1)
    if any(bb.intersection(f["bb"]).area > 0.8 * min(bb.area, f["bb"].area) for f in fixtures):
        continue
    fixtures.append({"bb": bb, "kind": kind, "name": nm, "room": rooms[rm - 1]["n"], "text": ""})
# single-letter plan labels (L fridge, Z dishwasher, P washing machine) inside a box
for e in msp.query("TEXT MTEXT"):
    if e.dxf.layer not in FIXTURE_LAYERS:
        continue
    txt = (e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()).strip()
    pt = Point(e.dxf.insert.x, e.dxf.insert.y)
    for f in fixtures:
        if f["bb"].buffer(2 * CM).contains(pt):
            f["text"] = txt
FIXTURE_KINDS = [(r"wann|bathtub", "bathtub"), (r"umyw", "washbasin"), (r"sedes|miska", "WC"), (r"zlew", "kitchen sink"), (r"^ku\d|kuchenk|plyt|płyt", "hob")]  # patterns match Polish block names
FIXTURE_TEXT = {"L": "fridge", "Z": "dishwasher", "P": "washing machine"}  # Polish single-letter plan codes


def fixture_kind(f):
    if f["text"].upper() in FIXTURE_TEXT:
        return FIXTURE_TEXT[f["text"].upper()]
    for pat, k in FIXTURE_KINDS:
        if f["kind"] == "blok" and re.search(pat, f["name"], re.I):
            return k
    return {"A-meble": "wardrobe", "A-widok sanitariaty": "shower tray / shower", "A-widok_kuchnia": "kitchen cabinet"}.get(f["name"], "?")
out_furn = []
for i, f in enumerate(fixtures):
    x0, y0, x1, y1 = f["bb"].bounds
    p0, p1 = T(x0, y1), T(x1, y0)
    out_furn.append({"id": i, "box": [round(p0[0], 2), round(p0[1], 2), round(p1[0], 2), round(p1[1], 2)], "size": [round((x1 - x0) * UNIT_M, 2), round((y1 - y0) * UNIT_M, 2)], "room": f["room"]})

phantom_out = []
for ph in phantom_walls:
    x0, y0, x1, y1 = plan_geom(ph["poly"]).bounds
    phantom_out.append({"bbox_m": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)], "wymiary_m": [round(x1 - x0, 2), round(y1 - y0, 2)], "pole_m2": round(ph["poly"].area * UNIT_M**2, 3), "linie_lic_na_obwodzie_pct": round(100 * ph["cover"], 1)})
    what_ = "narrow slit between room outlines, not a wall" if min(x1 - x0, y1 - y0) < 0.05 else "gap between room outlines (element from an earlier design revision?), confirm with the architect"
    warn(f"wall with no lines in the drawing dropped: x {x0:.3f}-{x1:.3f}, y {y0:.3f}-{y1:.3f} plan m ({x1 - x0:.2f} x {y1 - y0:.2f} m, {ph['poly'].area * UNIT_M**2:.2f} m2); wall-face lines on {100 * ph['cover']:.0f}% of the boundary, no column; {what_}; floor kept")
for i, w in enumerate(windows):
    lab = w.get("label")
    if lab is not None:
        sze = to_num(lab["a"].get("SZE", ""))
        L_m = math.dist(w["a"], w["b"]) * UNIT_M
        wys_ = to_num(lab["a"].get("WYS", ""))
        if sze and abs(sze / 100 - L_m) > 0.05:
            swap_ = wys_ is not None and abs(wys_ / 100 - L_m) <= 0.05
            warn((f"window O{i}: window label ({lab['h']}) gives SZE {sze:.0f} cm and WYS {wys_:.0f} cm, but the block and the wall opening are {100 * L_m:.0f} cm wide; "
                 + (f"WYS repeats the width, so the attributes may be swapped (then the window is {sze:.0f} cm tall, and with a {H_M:.2f} m room height the sill is at most {H_M - sze / 100:.2f} m); " if swap_ else "")
                 + f"using WYS {wys_:.0f} cm (sill {w['sill']:.2f}, head {w['head']:.2f} m), confirm in the joinery schedule").replace(".", ","))
    elif w.get("no_label"):
        warn(f"window O{i} ({w['src']}): no window label within {LABEL_MAX_M:.1f} m, window stays floor-to-ceiling")

foot_plan = plan_geom(footprint)
plan = {
    "source": src.name,
    "scale_pt_per_m": None,
    "size_m": [round((FX1 - FX0) * UNIT_M, 2), round((FY1 - FY0) * UNIT_M, 2)],
    "height_m": H_M,
    "walls": {"structural": rings_out(structural, 3), "partition": rings_out(partition, 3)},
    "doors": out_doors,
    "windows": out_windows,
    "rooms": out_rooms,
    "plan_furniture": out_furn,
    "footprint_rects": poly_rects(foot_plan),
}
(out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False))

# --- 11. checks (build_scene.py logic without Blender) ------------------------------------------------------------
checks = {}
walls_plan = unary_union([plan_geom(structural), plan_geom(partition)])
walls_from_json = unary_union([Polygon(p[0], p[1:]).buffer(0) for k in ("structural", "partition") for p in plan["walls"][k]])
rooms_plan_u = unary_union([r["plan"] for r in rooms])
fr_area = sum(rects_area(r["floor_rects"]) for r in out_rooms)
checks["pola"] = {
    "suma_POW_pomieszczen": round(sum(r["stated_m2"] for r in out_rooms), 2),
    "suma_obrysow": round(sum(r["computed_m2"] for r in out_rooms), 2),
    "suma_floor_rects": round(fr_area, 3),
    "suma_floor_rects_vs_obrysy_pct": round(100 * (fr_area - rooms_plan_u.area) / rooms_plan_u.area, 3),
    "POW_lokalu_OPIS_M": unit_lbl["pow"],
    "suma_POW_vs_lokal_pct": round(100 * (sum(r["stated_m2"] for r in out_rooms) - unit_lbl["pow"]) / unit_lbl["pow"], 2) if unit_lbl["pow"] else None,
    "max_blad_pomieszczenia_pct": max(abs(r["error_pct"]) for r in out_rooms),
    "pomieszczenia_w_3pct": all(abs(r["error_pct"]) <= 3 for r in out_rooms),
    "footprint_rects_m2": round(rects_area(plan["footprint_rects"]), 3),
    "obrys_lokalu_m2": round(foot_plan.area, 3),
    "sciany_m2": round(walls_plan.area, 3),
    "sciany_z_json_m2": round(walls_from_json.area, 3),
}
# doors: hinge and end on the wall face, lintel inside the opening
dchk = []
for i, (d, od) in enumerate(zip(doors, out_doors)):
    C, Pn, Lf = np.array(od["hinge"]), np.array(od["end"]), np.array(od["leaf"])
    t_ = (Pn - C) / np.linalg.norm(Pn - C)
    n_ = (Lf - C) / np.linalg.norm(Lf - C)
    th = max(od["wall_thickness"], 0.08)
    mid_hdr = (C + Pn) / 2 - n_ * od["wall_thickness"] / 2
    far = (C + Pn) / 2 - n_ * (od["wall_thickness"] + 0.05)
    other = d["other"]
    dchk.append({
        "drzwi": i,
        "pokoj_otwierania": rooms[d["swing"] - 1]["n"] if d["swing"] else None,
        "druga_strona": rooms[other - 1]["n"] if isinstance(other, int) and other > 0 else {"out": "outside the unit (exterior, stairwell)", "foreign": "another unit"}.get(other, other),
        "zawias_do_sciany_cm": round(100 * walls_plan.distance(Point(*C)), 2),
        "koniec_do_sciany_cm": round(100 * walls_plan.distance(Point(*Pn)), 2),
        "prostopadle": round(abs(float(t_ @ n_)), 4) < 0.01,
        "otwor_wolny": not walls_plan.buffer(-0.002).contains(Point(*mid_hdr)),
        "za_sciana": "room" if rooms_plan_u.contains(Point(*far)) else ("outside the unit" if not foot_plan.contains(Point(*far)) else "wall/opening"),
        "przesuniecie_na_lico_cm": d["shift_cm"],
        "szerokosc_m": od["width"],
        "grubosc_sciany_m": od["wall_thickness"],
        "wysokosc_m": od.get("height_m", "no label (build_scene: 2.05)"),
        "opis_dxf": {"blok": d["label"]["h"], "warstwa": d["label"]["layer"], "zamrozona": d["label"]["hidden"], **d["label"]["a"]} if d.get("label") else None,
    })
checks["drzwi"] = dchk
checks["drzwi_zawias_koniec_ponizej_3cm"] = all(c_["zawias_do_sciany_cm"] < 3 and c_["koniec_do_sciany_cm"] < 3 for c_ in dchk)


def in_rooms(x, y):
    """Same as build_scene.in_rooms: tests the floor rectangles of indoor rooms."""
    for r in out_rooms:
        if r["outdoor"]:
            continue
        for x0, y0, x1, y1 in r["floor_rects"]:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return r
    return None


wchk = []
fb = foot_plan.exterior
for i, (w, ow) in enumerate(zip(windows, out_windows)):
    a, b = np.array(ow["a"]), np.array(ow["b"])
    m = (a + b) / 2
    t_ = (b - a) / np.linalg.norm(b - a)
    nrm = np.array([-t_[1], t_[0]])
    inward_bs = nrm if in_rooms(*(m + nrm * 0.3)) else -nrm
    true_out = np.array([w["out"][0], -w["out"][1]])
    wchk.append({
        "okno": i,
        "zrodlo": w["src"],
        "pokoj": rooms[w["room"] - 1]["n"] if isinstance(w["room"], int) and w["room"] > 0 else None,
        "dlugosc_m": ow["length"],
        "srodek_do_obrysu_lokalu_cm": round(100 * fb.distance(Point(*m)), 1),
        "konce_do_obrysu_cm": [round(100 * fb.distance(Point(*a)), 1), round(100 * fb.distance(Point(*b)), 1)],
        "szyba_od_lica_wewn_cm": w["d_in_cm"],
        "szyba_od_lica_zewn_cm": w["d_out_cm"],
        "w_obrysie_lokalu": foot_plan.buffer(0.005).contains(Point(*m)),
        "portal_do_wnetrza_build_scene": bool(float(inward_bs @ true_out) < 0),
        "parapet_m": ow.get("sill_m", 0.0),
        "nadproze_m": ow.get("head_m", H_M),
        "glebokosc_otworu_m": ow.get("depth_m"),
        "slupki": [q[0] for q in ow["posts"]] if "posts" in ow else "every <= 1.25 m (build_scene)",
        "slupki_szerokosc_m": [q[1] for q in ow["posts"]] if "posts" in ow else None,
        "skrzydla": len(ow.get("sash", [])),
        "drzwi": (ow.get("door") or {}).get("type"),
        "opis_dxf": {"blok": w["label"]["h"], "warstwa": w["label"]["layer"], "zamrozona": w["label"]["hidden"], **w["label"]["a"]} if w.get("label") else None,
    })
checks["okna"] = wchk
checks["okna_10cm_od_obrysu"] = all(c_["srodek_do_obrysu_lokalu_cm"] <= 10 for c_ in wchk)
checks["okna_w_pasie_sciany_zewn"] = all(c_["w_obrysie_lokalu"] and c_["srodek_do_obrysu_lokalu_cm"] <= c_["szyba_od_lica_zewn_cm"] + 2 for c_ in wchk)
checks["portale_okien_poprawne"] = all(c_["portal_do_wnetrza_build_scene"] for c_ in wchk)

# watertightness on plan.json data (1 cm raster in the plan frame): walls from rings, floors from floor_rects,
# closed windows and exit doors; a flood fill from the floors must not escape footprint_rects
SPX = 100
SW_, SH_ = int(plan["size_m"][0] * SPX) + 2, int(plan["size_m"][1] * SPX) + 2


def plan_mask(geoms):
    im = Image.new("1", (SW_, SH_), 0)
    d_ = ImageDraw.Draw(im)
    for g in geoms:
        for p in polys(g):
            d_.polygon([(x * SPX, y * SPX) for x, y in p.exterior.coords], fill=1)
            for h in p.interiors:
                d_.polygon([(x * SPX, y * SPX) for x, y in h.coords], fill=0)
    return np.array(im, bool)


exits = [d for d in doors if not (isinstance(d["other"], int) and d["other"] > 0)]
st4 = ndi.generate_binary_structure(2, 1)
WALL_J = plan_mask([walls_from_json])
WIN_J = plan_mask([plan_geom(w["cut"]) for w in windows])
EXIT_J = plan_mask([plan_geom(d["cut"]) for d in exits])
FLOOR_J = plan_mask([box(*q) for r in out_rooms for q in r["floor_rects"]])
FOOT_J = ndi.binary_dilation(plan_mask([box(*q) for q in plan["footprint_rects"]]), iterations=1)
closed_ = WALL_J | WIN_J | EXIT_J
flood = ndi.binary_propagation(FLOOR_J & ~closed_, structure=st4, mask=~closed_)
leak = flood & ~FOOT_J
open_ = WALL_J | EXIT_J  # windows open: the flood fill must escape the unit
flood2 = ndi.binary_propagation(FLOOR_J & ~open_, structure=st4, mask=~open_)
leak_px = int(leak.sum())
ly, lx = np.nonzero(leak)
checks["szczelnosc"] = {
    "zamkniete_okna_i_wejscie_bez_przecieku": leak_px == 0,
    "przeciek_px": leak_px,
    "przeciek_przyklad_m": [round(lx[0] / SPX, 2), round(ly[0] / SPX, 2)] if leak_px else None,
    "wnetrze_m2": round(float(flood.sum()) / SPX**2, 2),
    "przez_okna_na_zewnatrz": bool((flood2 & ~FOOT_J).any()),
    "drzwi_wyjsciowe": len(exits),
}
# build_scene cameras: every room >= 4 m2 has a candidate
cams = {}
for r in out_rooms:
    if r["outdoor"] or r["computed_m2"] < 4:
        continue
    x0, y0, x1, y1 = r["bbox"]
    cx, cy = r["centroid"]
    n_c = 0
    for qx, qy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        for f in (0.45, 0.8, 1.2):
            if in_rooms(qx + math.copysign(f, cx - qx), qy + math.copysign(f, cy - qy)) is r:
                n_c += 1
                break
    cams[r["n"]] = n_c
checks["kamery_build_scene"] = cams
# room boundaries: behind every outline segment there is a wall, an opening (door, window) or a neighbouring room
open_buf = unary_union([d["cut"] for d in doors] + [w["cut"] for w in windows]).buffer(1.5 * CM)
wall_buf = walls.buffer(1.5 * CM)
# space left by a dropped line-less wall: floor without a room (floor_base), counted apart from boundary holes
phantom_buf = unary_union([ph["poly"] for ph in phantom_walls]).buffer(1.5 * CM) if phantom_walls else Polygon()
bounds_ = {}
for r in rooms:
    ring = r["poly"].exterior
    others = unary_union([q["poly"] for q in rooms if q is not r]).buffer(1.5 * CM)
    rest = ring.difference(wall_buf)
    rest2 = rest.difference(open_buf)
    rest3 = rest2.difference(others)
    bounds_[r["n"]] = {
        "obwod_m": round(ring.length * UNIT_M, 2),
        "sciana_m": round(ring.intersection(wall_buf).length * UNIT_M, 2),
        "otwory_m": round(rest.intersection(open_buf).length * UNIT_M, 2),
        "sasiednie_pomieszczenie_m": round(rest2.intersection(others).length * UNIT_M, 2),
        "pusta_podloga_m": round(rest3.intersection(phantom_buf).length * UNIT_M, 2),
        "nic_m": round(rest3.difference(phantom_buf).length * UNIT_M, 3),
    }
checks["granice_pomieszczen"] = bounds_
checks["granice_bez_dziur"] = all(v["nic_m"] < 0.05 for v in bounds_.values())
# line-less walls: every remaining wall has >= 20% of its boundary on visible wall-face lines or contains a column
checks["sciany_bez_linii"] = {
    "prog_pokrycia_pct": round(100 * MIN_LINE_COVER),
    "odrzucone": phantom_out,
    "odrzucone_szt": len(phantom_out),
    "pozostale_min_pokrycie_pct": round(100 * min(c_ for c_, _ in wall_cover), 1) if wall_cover else None,
    "pozostale_pokrycie_pct": sorted(round(100 * c_, 1) for c_, _ in wall_cover),
    "pozostale_ponizej_progu_ze_slupem": sum(1 for c_, hp in wall_cover if c_ < MIN_LINE_COVER and hp),
}
checks["liczby"] = {"drzwi": len(doors), "okna": len(windows), "okna_z_blokow": sum(1 for w in windows if w["src"].startswith("blok")), "okna_fasady": sum(1 for w in windows if w["src"].startswith("fasada")), "drzwi_balkonowe_w_fasadzie": sum(f["drzwi_balkonowe"] for f in facade_info), "pominiete_bloki_innych_lokali": skipped}

# --- 12. preview ------------------------------------------------------------------------------------------------
PXM = 100  # px per metre
IW, IH = int(plan["size_m"][0] * PXM) + 1, int(plan["size_m"][1] * PXM) + 1
img = Image.new("RGB", (IW, IH), (255, 255, 255))
dr = ImageDraw.Draw(img)


def font(size):
    for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            continue
    return ImageFont.load_default()


F_S, F_M, F_B = font(13), font(15), font(17)
Q = lambda p: (p[0] * PXM, p[1] * PXM)
pal = [(229, 196, 160), (170, 205, 225), (200, 225, 170), (235, 200, 215), (215, 210, 170), (190, 190, 230), (230, 220, 150), (180, 220, 210), (225, 180, 180), (205, 205, 205)]


def draw_geom(g, fill, outline=None):
    for p in polys(g):
        dr.polygon([Q(q) for q in p.exterior.coords], fill=fill, outline=outline)
        for h in p.interiors:
            dr.polygon([Q(q) for q in h.coords], fill=(255, 255, 255))


draw_geom(foot_plan, (236, 236, 236))
for r in rooms:
    draw_geom(r["plan"], pal[(r["n"] - 1) % len(pal)])
for d in doors:
    draw_geom(plan_geom(d["cut"].intersection(footprint).difference(rooms_union)), (255, 225, 200))
for w in windows:
    draw_geom(plan_geom(w["cut"].intersection(footprint).difference(rooms_union)), (205, 225, 255))
draw_geom(plan_geom(structural), (50, 60, 62))
draw_geom(plan_geom(partition), (110, 140, 170))
for f in out_furn:
    dr.rectangle([Q(f["box"][:2]), Q(f["box"][2:])], outline=(200, 0, 160), width=1)
for od in out_doors:
    C, Pn, Lf = od["hinge"], od["end"], od["leaf"]
    dr.line([Q(C), Q(Pn)], fill=(255, 106, 19), width=5)
    dr.line([Q(C), Q(Lf)], fill=(255, 150, 70), width=2)
    rr = od["width"] * PXM
    a0 = math.degrees(math.atan2(Pn[1] - C[1], Pn[0] - C[0]))
    a1 = math.degrees(math.atan2(Lf[1] - C[1], Lf[0] - C[0]))
    lo_, hi_ = (a0, a1) if (a1 - a0) % 360 <= 180 else (a1, a0)
    dr.arc([C[0] * PXM - rr, C[1] * PXM - rr, C[0] * PXM + rr, C[1] * PXM + rr], lo_, hi_ if hi_ > lo_ else hi_ + 360, fill=(255, 150, 70), width=1)
for ow in out_windows:
    dr.line([Q(ow["a"]), Q(ow["b"])], fill=(30, 120, 255), width=6)


def win_quad(ow, s0, s1, off, dep):
    """Rectangle in the window strip: s0 to s1 along a->b, centre off from the glass towards the room, depth dep (plan m)."""
    a_, b_ = np.array(ow["a"]), np.array(ow["b"])
    tu = (b_ - a_) / np.linalg.norm(b_ - a_)
    inw = -np.array([-tu[1], tu[0]])  # a, b ordered so that the normal (-t.y, t.x) points outward
    return [Q(a_ + tu * s + inw * (off + k * dep / 2)) for s, k in ((s0, -1), (s1, -1), (s1, 1), (s0, 1))]


for ow in out_windows:  # posts from the drawing (dark), sash frames (brown), handles (red dots)
    for s, w_ in ow.get("posts", []):
        dr.polygon(win_quad(ow, s - w_ / 2, s + w_ / 2, ow["post_offset_m"], ow["post_depth_m"]), fill=(25, 25, 30))
    for sh in ow.get("sash", []):
        dr.polygon(win_quad(ow, sh["s"][0], sh["s"][1], sh["offset_m"], sh["depth_m"]), outline=(150, 80, 20))
        if sh.get("handle"):
            s_h = sh["s"][0] + sh["frame_m"] / 2 if sh["handle"] == "s0" else sh["s"][1] - sh["frame_m"] / 2
            cx_, cy_ = np.mean(win_quad(ow, s_h, s_h, sh["offset_m"] + sh["depth_m"] / 2 + 0.03, 0.0)[:2], axis=0)
            dr.ellipse([cx_ - 4, cy_ - 4, cx_ + 4, cy_ + 4], fill=(220, 30, 30))
for ph in phantom_walls:  # dropped line-less walls: red outline with diagonals
    for pg_ in polys(plan_geom(ph["poly"])):
        ring_ = [Q(q) for q in pg_.exterior.coords]
        dr.line(ring_, fill=(220, 30, 30), width=2)
        bx_ = pg_.bounds
        dr.line([Q(bx_[:2]), Q(bx_[2:])], fill=(220, 30, 30), width=1)
        dr.line([Q((bx_[0], bx_[3])), Q((bx_[2], bx_[1]))], fill=(220, 30, 30), width=1)
for x_, y_ in zip(lx.tolist(), ly.tolist()):  # leak from the watertightness check (red)
    if x_ < IW and y_ < IH:
        img.putpixel((x_, y_), (255, 0, 0))


def tag(txt, p, col):
    """Door (D) or window (O) number as in the report: a white tag next to the element."""
    tw = dr.textlength(txt, font=F_S)
    x, y = min(max(p[0] * PXM - tw / 2, 4), IW - tw - 4), p[1] * PXM - 8  # keep the tag inside the image
    dr.rectangle([x - 3, y - 1, x + tw + 3, y + 15], fill=(255, 255, 255), outline=col)
    dr.text((x, y), txt, fill=col, font=F_S)


for i, od in enumerate(out_doors):
    C, Pn, Lf = (np.array(od[k]) for k in ("hinge", "end", "leaf"))
    tag(f"D{i}" + (f" {od['height_m']:.2f} m".replace(".", ",") if "height_m" in od else ""), (C + Pn) / 2 + (Lf - C) / np.linalg.norm(Lf - C) * 0.25, (200, 80, 0))
for i, (w, ow) in enumerate(zip(windows, out_windows)):
    m = (np.array(ow["a"]) + np.array(ow["b"])) / 2
    extra = f" {ow['sill_m']:.2f}–{ow['head_m']:.2f} m".replace(".", ",") if "sill_m" in ow else ""
    extra += {"turn": " door", "sliding": " sliding"}.get((ow.get("door") or {}).get("type"), "")
    vertical = abs(ow["b"][1] - ow["a"][1]) > abs(ow["b"][0] - ow["a"][0])  # the tag grows horizontally: push it away from a vertical window
    tag(f"O{i}{extra}", m + np.array([w["out"][0], -w["out"][1]]) * (0.32 + (0.035 * len(extra) if vertical else 0.0)), (20, 90, 220))
for ph in phantom_out:
    x0_, y0_, x1_, y1_ = ph["bbox_m"]
    tag("line-less wall, dropped", ((x0_ + x1_) / 2, y0_ - 0.18), (220, 30, 30))
for r in rooms:
    pg = r["plan"]
    lp = polylabel(pg, tolerance=0.05)
    o_ = next(x for x in out_rooms if x["n"] == r["n"])
    lines_ = [(f"{o_['n']} {o_['name'].upper()}", F_B), (f"{o_['computed_m2']:.2f} vs {o_['stated_m2']:.2f} m²", F_M), (f"error {o_['error_pct']:+.1f}%", F_M)]
    yy = lp.y * PXM - 26
    for txt, fnt in lines_:
        tw = dr.textlength(txt, font=fnt)
        dr.text((lp.x * PXM - tw / 2, yy), txt, fill=(0, 0, 0), font=fnt)
        yy += fnt.size + 3
tot_s, tot_c = checks["pola"]["suma_POW_pomieszczen"], checks["pola"]["suma_obrysow"]
head = [
    f"{src.name}  unit {args.unit}  (DXF, 1 px = 1 cm)",
    f"rooms {tot_c:.2f} vs {tot_s:.2f} m² (OPIS_M {unit_lbl['pow']}), doors {len(out_doors)}, windows {len(out_windows)}, height {H_M:.2f} m (assumed)",
    "walls: structural dark, partition blue; doors orange; windows blue, posts black, sash frames brown, handles red",
    f"windows with a sill {sum(1 for ow in out_windows if 'sill_m' in ow)}, facade doors {sum(1 for ow in out_windows if ow.get('door'))}, line-less walls dropped {len(phantom_out)} (red outline)",
]
for i, txt in enumerate(head):
    dr.text((10, 8 + i * 19), txt, fill=(20, 20, 20), font=F_M if i else F_B)
img.save(out / "plan_check.png")

# analysis raster (like debug_outside.png in parse_plan.py): outside blue, foreign units pink, rooms beige,
# wall material inside the footprint dark grey, outside it light grey, wall-face lines black
dbg = np.full((H, W, 3), 255, np.uint8)
dbg[LBL == -2] = (225, 235, 255)
dbg[LBL == -1] = (255, 225, 225)
dbg[(LBL == 0) & F] = (120, 120, 120)
dbg[(LBL == 0) & ~F] = (215, 215, 215)
dbg[LBL > 0] = (235, 220, 190)
dbg[BAR] = (0, 0, 0)
Image.fromarray(dbg).save(out / "debug_raster.png")

# --- 13. report -----------------------------------------------------------------------------------------------
def label_txt(lab):
    return ", ".join(f"{k} {v}" for k, v in lab["a"].items() if v) + (" (frozen layer)" if lab["hidden"] else "")


door_h = [f"D{i} {d['height']:.2f} m from label {d['label']['h']} ({label_txt(d['label'])})".replace(".", ",", 1) for i, d in enumerate(doors) if d.get("height")]
win_h = [f"O{i} {100 * (w['head'] - w['sill']):.0f} cm from label {w['label']['h']} ({label_txt(w['label'])})" for i, w in enumerate(windows) if "sill" in w]
fac = facade_info[0] if facade_info else None
assumptions += [
    "Rooms = inner outlines on layer \"A-obrys pomieszczeń\" (finished face, area = POW); the outer outline of each pair is the masonry face.",
    "Room names: NAZ in lower case with known Polish abbreviations expanded (e.g. P.POKÓJ -> przedpokój); original under pomieszczenia -> nazwa_dxf.",
    "Unit footprint = rooms + the walls behind their edges up to the outside, a foreign unit or the neighbouring room (full thickness of walls between units); other units' walls glued to ours are cut off.",
    f"Walls with no lines in the drawing: a wall component with less than {100 * MIN_LINE_COVER:.0f}% of its boundary on visible solid wall-face lines (A-mur, A-ocieplenie, K_ZELBET, A-hatch, 00-ściany g-k, layer 0, A-okna; +-3 cm) and no column is dropped: it is a gap between room outlines; the floor (floor_base) and ceiling stay.",
    "Doors: wall opening from the hinge to the end of the closed leaf (leaf clear width from the block x scale); the block's jambs stay wall. Height (height_m) from the door label (WYD) at most 1 m from the opening: " + ("; ".join(door_h) if door_h else "no labels") + "; doors without a label: build_scene assumes 2.05 m.",
    f"Block windows on A-okna: glass on the block's frame axis, posts from the frame squares (posts, frame {100 * windows[0]['post_depth'] * UNIT_M:.0f} cm deep). Height from the window label (WYS) at most 1 m from the window: " + ("; ".join(win_h) if win_h else "no labels") + f". Sill {str(round(SILL_M, 2)).replace('.', ',')} m assumed (the drawing does not give it; the bedroom render shows a sill of about 0.8 m), head = sill + WYS; wall below the sill and above the head across the full opening depth (depth_m, reveal_in_m from the window cut). Confirm in the joinery schedule." if windows and windows[0]["src"].startswith("blok") else "Block windows on A-okna: none.",
    (f"Mullion-transom curtain wall (layer 0): windows between axes; posts only where the drawing has a profile ({fac['profil_glebokosc_cm']:.0f} cm deep including the cap, centre {fac['profil_od_szyby_do_pokoju_cm']:.0f} cm from the glass towards the room), no intermediate posts (an axis without a profile = where sliding sashes meet). "
     "Balcony doors from arcs: hinge, leaf width, opening inward; sash frames from the drawing's rectangles, handle in the closed position at the end farther from the hinge. Sashes without an arc on two tracks = sliding door (lift-and-slide), frames without a handle. "
     "Sashes span the full glazing height (the drawing shows no transom lights). The strip in front of the facade (drywall line, outside the room area) is cut together with the window.") if fac else "Mullion-transom curtain wall: none.",
    "Columns (reinforced concrete, and steel boxed in drywall) stay structural wall, including inside the facade strip.",
    "Window orientation: the normal (-t.y, t.x) points outward, so the light portal in build_scene always shines inward.",
]
rep_rooms = []
for o_ in out_rooms:
    r = next(x for x in rooms if x["n"] == o_["n"])
    rep_rooms.append({"n": o_["n"], "nazwa": o_["name"], "nazwa_dxf": r["name"], "POW": o_["stated_m2"], "obrys_m2": round(r["poly"].area * UNIT_M**2, 3), "floor_rects_m2": round(rects_area(o_["floor_rects"]), 3), "blad_pct": o_["error_pct"], "floor_rects": len(o_["floor_rects"]), "obrys_dxf": r["h"], "para_obrysu": r["pair"], "opis_dxf": r["label_h"], "opis_od_obrysu_cm": r["label_dist_cm"]})
report = {
    "zrodlo": str(src.name),
    "lokal": {"NR_M": args.unit, **unit_lbl["attribs"]},
    "jednostka_m": UNIT_M,
    "ramka_dxf": {"x0": round(FX0, 2), "y0": round(FY0, 2), "x1": round(FX1, 2), "y1": round(FY1, 2), "uwaga": "plan (m) = ((x - x0) * unit, (y1 - y) * unit)"},
    "zalozenia": assumptions,
    "ostrzezenia": warnings,
    "pomieszczenia": rep_rooms,
    "sumy": checks["pola"],
    "drzwi": [{**c_, "blok": d["block"], "skala": d["scale"], "lustro": d["mirrored"], "dxf": d["h"]} for c_, d in zip(checks["drzwi"], doors)],
    "okna": checks["okna"],
    "fasady": facade_info,
    "sciany": {"konstrukcyjne_m2": round(structural.area * UNIT_M**2, 3), "dzialowe_m2": round(partition.area * UNIT_M**2, 3), "wielokaty_konstrukcyjne": len(plan["walls"]["structural"]), "wielokaty_dzialowe": len(plan["walls"]["partition"]), "slupy": len(posts)},
    "kontrole": {k: v for k, v in checks.items() if k not in ("pola", "drzwi", "okna")},
    "wyposazenie": [{"id": i, "co": fixture_kind(f), "zrodlo": f["kind"], "nazwa": f["name"], "opis": f["text"], "pokoj": f["room"]} for i, f in enumerate(fixtures)],
    "krawedzie_scian": edge_log,
}
(out / "import_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))

print(f"{'no':>3} {'name':24} {'POW':>7} {'outline':>8} {'error':>7}")
for o_ in out_rooms:
    print(f"{o_['n']:>3} {o_['name'][:24]:24} {o_['stated_m2']:7.2f} {o_['computed_m2']:8.2f} {o_['error_pct']:+6.1f}%")
print(f"total {tot_s:.2f} vs {tot_c:.2f} m2, unit (OPIS_M) {unit_lbl['pow']}; doors {len(out_doors)}, windows {len(out_windows)}, fixtures {len(out_furn)}; watertightness: {checks['szczelnosc']}")
