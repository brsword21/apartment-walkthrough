"""Modular UE 5.8 ArchViz Apartment Exporter (runs on Blender 5.3 RTX 4060).

Builds the full architectural shell + procedural kitchen + AI-generated PBR furniture
from plan.json + furniture.json + furniture_spec.json, upgrades architectural details
(crown moldings, baseboards, switches/outlets, hinged door pivots, clean marble),
and exports cleanly separated GLB modules directly to C:\\work\\ue5\\apartments\\<apt_id>\\
alongside scene_manifest.json for headless UE 5.8 Interchange import.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

T0 = time.time()
OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
IN = Path(os.environ.get("PC_IN_DIR", "."))
OUT.mkdir(parents=True, exist_ok=True)
CACHE = Path("C:/work/cache/polyhaven") if os.name == "nt" else Path.home() / ".cache" / "polyhaven"
CACHE.mkdir(parents=True, exist_ok=True)

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []


def arg(name: str, default):
    return type(default)(argv[argv.index(name) + 1]) if name in argv else default


APT_ID = arg("--apt", "a27")
MOOD_ID = arg("--mood", "warm_walnut_boucle")
CROWN = "--crown" in argv or MOOD_ID in ("kora_soft_loft", "dark_editorial")
SKIRTING_H = arg("--skirting", 0.09 if CROWN else 0.08)
UE_APT_DIR = Path(arg("--ue-out", rf"C:\work\ue5\apartments\{APT_ID}"))
UE_TEX_DIR = Path(r"C:\work\ue5\textures")
UE_APT_DIR.mkdir(parents=True, exist_ok=True)
(UE_APT_DIR / "doors").mkdir(parents=True, exist_ok=True)
UE_TEX_DIR.mkdir(parents=True, exist_ok=True)


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


UA = {"User-Agent": "archviz-ue5-pipeline/1.0"}


def fetch(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        dest.write_bytes(r.read())
    return dest


def ph_files(asset: str) -> dict:
    p = CACHE / asset / "files.json"
    fetch(f"https://api.polyhaven.com/files/{asset}", p)
    return json.loads(p.read_text(encoding="utf-8"))


def acg_texture(asset: str, res: str = "2K") -> dict:
    import zipfile

    d = CACHE.parent / "ambientcg" / f"{asset}_{res}"
    if not (d / "ok").exists():
        z = fetch(f"https://ambientcg.com/get?file={asset}_{res}-JPG.zip", CACHE.parent / "ambientcg" / f"{asset}_{res}.zip")
        d.mkdir(parents=True, exist_ok=True)
        zipfile.ZipFile(z).extractall(d)
        (d / "ok").write_text("1", encoding="utf-8")
    maps = {}
    for f in d.iterdir():
        n = f.name.lower()
        if n.endswith("_color.jpg"):
            maps["color"] = f
        elif n.endswith("_normalgl.jpg"):
            maps["normal"] = f
        elif n.endswith("_roughness.jpg"):
            maps["rough"] = f
        elif n.endswith("_ambientocclusion.jpg"):
            maps["ao"] = f
    return maps


def ph_texture(asset: str, res: str = "2k") -> dict:
    if asset.startswith("acg:"):
        return acg_texture(asset[4:], {"1k": "1K", "2k": "2K", "4k": "4K"}.get(res, res))
    f = ph_files(asset)
    maps = {}
    for key, name in (("Diffuse", "color"), ("nor_gl", "normal"), ("Rough", "rough"), ("AO", "ao")):
        if key in f:
            r = f[key].get(res) or f[key][sorted(f[key])[0]]
            fmt = "jpg" if "jpg" in r else sorted(r)[0]
            maps[name] = fetch(r[fmt]["url"], CACHE / asset / f"{name}_{res}.{fmt}")
    return maps


def ph_model(asset: str, res: str = "1k") -> Path:
    f = ph_files(asset)["gltf"]
    r = f.get(res) or f[sorted(f)[0]]
    g = r["gltf"]
    d = CACHE / asset / f"gltf_{res}"
    main = fetch(g["url"], d / Path(g["url"]).name)
    for rel, inc in g.get("include", {}).items():
        fetch(inc["url"], d / rel)
    return main


def stage_ue_textures():
    """Ensure clean 2K PBR texture maps for all swappable UE 5.8 floor/wall materials sit in C:\\work\\ue5\\textures."""
    assets = [
        "laminate_floor_02",
        "wood_floor",
        "white_oak_veneer",
        "smooth_concrete_floor",
        "painted_plaster_wall",
        "marble_01",
        "rough_linen",
    ]
    staged = {}
    for a in assets:
        try:
            maps = ph_texture(a, "2k")
            dest_dir = UE_TEX_DIR / a
            dest_dir.mkdir(parents=True, exist_ok=True)
            out_maps = {}
            for k, src in maps.items():
                dst = dest_dir / f"{k}{src.suffix.lower()}"
                if not dst.exists():
                    shutil.copy2(src, dst)
                out_maps[k] = str(dst)
            staged[a] = out_maps
        except Exception as e:
            log(f"stage texture {a} failed:", e)
    return staged


# --- Scene Init ----------------------------------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
plan = json.loads((IN / "plan.json").read_text(encoding="utf-8"))
H = float(plan.get("height_m") or 2.85)
SX, SY = plan["size_m"]
CX, CY = SX / 2.0, SY / 2.0


def P(x: float, y: float, z: float = 0.0) -> Vector:
    return Vector((x - CX, -(y - CY), z))


def link(ob, col=None):
    (col or scene.collection).objects.link(ob)
    return ob


def box_uv(me, size: float = 1.0, rot: float = 0.0):
    bm = bmesh.new()
    bm.from_mesh(me)
    uv = bm.loops.layers.uv.verify()
    c, s = math.cos(rot), math.sin(rot)
    for f in bm.faces:
        n = f.normal
        ax = max(range(3), key=lambda i: abs(n[i]))
        for lp in f.loops:
            v = lp.vert.co
            u_, v_ = (v.x, v.y) if ax == 2 else ((v.y, v.z) if ax == 0 else (v.x, v.z))
            lp[uv].uv = ((c * u_ - s * v_) / size, (s * u_ + c * v_) / size)
    bm.to_mesh(me)
    bm.free()


MATS: dict[str, bpy.types.Material] = {}


def pbr(name, asset=None, color=(0.8, 0.8, 0.8), rough=0.5, tint=None, normal=1.0, metal=0.0, res="2k", color_map=True):
    if name in MATS:
        return MATS[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    if asset:
        try:
            maps = ph_texture(asset, res)
        except Exception as e:
            log("missing texture", asset, e)
            maps = {}
        if "color" in maps and color_map:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = bpy.data.images.load(str(maps["color"]))
            if tint:
                mix = nt.nodes.new("ShaderNodeMix")
                mix.data_type = "RGBA"
                mix.blend_type = "MULTIPLY"
                mix.inputs["Factor"].default_value = 1.0
                nt.links.new(t.outputs["Color"], mix.inputs[6])
                mix.inputs[7].default_value = (*tint, 1)
                nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
            else:
                nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
        if "rough" in maps and color_map:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = bpy.data.images.load(str(maps["rough"]))
            t.image.colorspace_settings.name = "Non-Color"
            nt.links.new(t.outputs["Color"], bsdf.inputs["Roughness"])
        if "normal" in maps and normal > 0:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = bpy.data.images.load(str(maps["normal"]))
            t.image.colorspace_settings.name = "Non-Color"
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.inputs["Strength"].default_value = normal
            nt.links.new(t.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    MATS[name] = m
    return m


def glass_mat():
    if "glass" in MATS:
        return MATS["glass"]
    m = bpy.data.materials.new("ArchGlass")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.85, 0.90, 0.92, 1)
    b.inputs["Roughness"].default_value = 0.03
    b.inputs["Alpha"].default_value = 0.14
    try:
        m.surface_render_method = "BLENDED"
    except Exception:
        pass
    MATS["glass"] = m
    return m


def mesh_obj(name, verts, faces, mat=None, uv=1.0, col=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    me.validate()
    ob = link(bpy.data.objects.new(name, me), col)
    if mat:
        me.materials.append(mat)
    if uv:
        box_uv(me, uv)
    return ob


def cuboid(name, center, size, angle, mat, uv=1.0, col=None):
    sx, sy, sz = (s / 2 for s in size)
    R = Matrix.Rotation(angle, 4, "Z")
    vs = [center + (R @ Vector((x * sx, y * sy, z * sz))) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)]
    # Counter-clockwise vertex order seen from outside: normals point outward.
    # (Previously every face pointed inward: a wardrobe back against a wall flickered with it, and the QA "inside solid" tests lied.)
    fs = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return mesh_obj(name, vs, fs, mat, uv, col)


def extrude_rings(name, rings_list, z0, z1, mat, uv=1.0, col=None):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "2D"
    cu.fill_mode = "BOTH"
    cu.extrude = (z1 - z0) / 2
    for rings in rings_list:
        for ring in rings:
            sp = cu.splines.new("POLY")
            sp.points.add(len(ring) - 1)
            for i, (x, y) in enumerate(ring):
                v = P(x, y)
                sp.points[i].co = (v.x, v.y, 0, 1)
            sp.use_cyclic_u = True
    tmp = link(bpy.data.objects.new(name + "_c", cu))
    tmp.location.z = (z0 + z1) / 2
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
    me.transform(tmp.matrix_world)
    bpy.data.objects.remove(tmp)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    ob = link(bpy.data.objects.new(name, me), col)
    me.materials.append(mat)
    box_uv(me, uv)
    return ob


def rects_mesh(name, rects, z, mat, uv=1.0, flip=False, col=None):
    bm = bmesh.new()
    for x0, y0, x1, y1 in rects:
        vs = [bm.verts.new(P(x, y, z)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        bm.faces.new(vs if flip else vs[::-1])
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
    bmesh.ops.dissolve_limit(bm, angle_limit=0.01, verts=bm.verts, edges=bm.edges)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = link(bpy.data.objects.new(name, me), col)
    me.materials.append(mat)
    if uv:
        box_uv(me, uv)
    return ob


def make_col(name: str):
    c = bpy.data.collections.new(name)
    scene.collection.children.link(c)
    return c


# Cleanly separated UE5 collections
C_FLOOR_WOOD = make_col("shell_floor_wood")
C_FLOOR_BATH = make_col("shell_floor_bath")
C_FLOOR_TERR = make_col("shell_floor_terrace")
C_WALLS = make_col("shell_walls")
C_CEIL = make_col("shell_ceiling")
C_TRIM = make_col("shell_trim")
C_WIN_FRAME = make_col("shell_windows_frame")
C_WIN_GLASS = make_col("shell_windows_glass")
C_FURN = make_col("furniture")
C_DOORS: list[tuple[str, bpy.types.Collection, dict]] = []

staged_textures = stage_ue_textures()

# Load optional scene_style from furniture.json (allows apartment-specific stone floors, frame finish, etc.)
_fj_early = IN / "furniture.json"
SCENE_STYLE = json.loads(_fj_early.read_text(encoding="utf-8")).get("scene_style", {}) if _fj_early.exists() else {}

def img_mat(name: str, rel_img: str, rough: float = 0.22, metal: float = 0.0, tint=None, ph_relief: str | None = "marble_01", normal_strength: float = 0.28):
    if name in MATS:
        return MATS[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bs = nt.nodes["Principled BSDF"]
    bs.inputs["Roughness"].default_value = rough
    bs.inputs["Metallic"].default_value = metal
    p_ = IN / rel_img
    if p_.exists():
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = bpy.data.images.load(str(p_))
        if tint:
            mx = nt.nodes.new("ShaderNodeMix")
            mx.data_type = "RGBA"
            mx.blend_type = "MULTIPLY"
            mx.inputs["Factor"].default_value = 1.0
            nt.links.new(tx.outputs["Color"], mx.inputs[6])
            mx.inputs[7].default_value = (*tint, 1.0)
            nt.links.new(mx.outputs[2], bs.inputs["Base Color"])
        else:
            nt.links.new(tx.outputs["Color"], bs.inputs["Base Color"])
    # Pair bespoke albedo with Poly Haven CC0 photogrammetry Normal + Roughness micro-relief!
    if ph_relief:
        try:
            pmaps = ph_texture(ph_relief, "2k")
            if "normal" in pmaps and normal_strength > 0:
                tn = nt.nodes.new("ShaderNodeTexImage")
                tn.image = bpy.data.images.load(str(pmaps["normal"]))
                tn.image.colorspace_settings.name = "Non-Color"
                nm = nt.nodes.new("ShaderNodeNormalMap")
                nm.inputs["Strength"].default_value = normal_strength
                nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
                nt.links.new(nm.outputs["Normal"], bs.inputs["Normal"])
        except Exception as e:
            log("ph_relief note:", ph_relief, e)
    MATS[name] = m
    return m

# Materials
M_WALL = pbr("ArchWallPaint", "painted_plaster_wall", color=tuple(SCENE_STYLE.get("wall_color", (0.87, 0.85, 0.81))), rough=0.86, normal=0.2, color_map=False)
M_CEIL = pbr("ArchCeilingPaint", "painted_plaster_wall", color=(0.91, 0.90, 0.88), rough=0.9, normal=0.12, color_map=False)
M_OAK = pbr("ArchFloorWood", "laminate_floor_02", rough=0.42, normal=0.55)
M_TILE = (
    img_mat("ArchFloorBathCustom", SCENE_STYLE["bath_tile_image"], rough=0.26)
    if SCENE_STYLE.get("bath_tile_image") and (IN / SCENE_STYLE["bath_tile_image"]).exists()
    else pbr("ArchFloorBath", "marble_01", rough=0.22, normal=0.28)
)
M_DECK = (
    pbr("ArchFloorTerraceWood", "wood_floor", tint=(0.68, 0.56, 0.44), rough=0.55, normal=0.55)
    if SCENE_STYLE.get("terrace_wood")
    else pbr("ArchFloorTerrace", "smooth_concrete_floor", rough=0.7, normal=0.55)
)
M_WHITE = pbr("ArchTrimWhite", color=(0.88, 0.87, 0.85), rough=0.35)
M_FRAME = pbr("ArchFrameAnthracite", color=tuple(SCENE_STYLE.get("frame_color", (0.055, 0.06, 0.065))), rough=0.32, metal=0.65)
M_DOOR = pbr("ArchDoorWhite", color=(0.88, 0.87, 0.85), rough=0.4)
M_STEEL = pbr("ArchSteel", color=(0.65, 0.65, 0.67), rough=0.22, metal=0.95)
M_GLASS = glass_mat()
M_LAMP = pbr("ArchDownlightEmissive", color=(1.0, 0.94, 0.84), rough=0.2)
M_LAMP.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1.0, 0.86, 0.68, 1)
M_LAMP.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 6.0

# 1. Walls + Baseboards + Crown Moldings
wall_objs = []
for kind, polys in plan["walls"].items():
    for i_, poly in enumerate(polys):
        ob = extrude_rings(f"walls_{kind}_{i_:03d}", [poly], 0.0, H, M_WALL, uv=1.5, col=C_WALLS)
        wall_objs.append(ob)


def make_trim_band(src, z_low: float, z_high: float, thickness: float, suffix: str):
    if max(src.dimensions.x, src.dimensions.y) < 0.35:
        return None
    me = src.data.copy()
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    if z_low > 0.001:
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, z_low), plane_no=(0, 0, 1), clear_inner=True)
    if z_high < H - 0.001:
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, z_high), plane_no=(0, 0, 1), clear_outer=True)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if abs(f.normal.z) > 0.5], context="FACES")
    bm.to_mesh(me)
    bm.free()
    me.materials.clear()
    me.materials.append(M_WHITE)
    ob = link(bpy.data.objects.new(src.name + suffix, me), C_TRIM)
    sd = ob.modifiers.new("solid", "SOLIDIFY")
    sd.thickness, sd.offset, sd.use_even_offset, sd.use_rim = thickness, 1.0, False, True
    sd.use_quality_normals = True
    sd.thickness_clamp = 0.25
    return ob


for wo in wall_objs:
    make_trim_band(wo, 0.0, SKIRTING_H, 0.014, "_skirting")
    if CROWN:
        # Two-stepped crown molding profile near ceiling (classic Kora Visuals silhouette!)
        make_trim_band(wo, H - 0.095, H, 0.022, "_crown_low")
        make_trim_band(wo, H - 0.050, H, 0.042, "_crown_top")

# 2. Floors & Ceiling & Light-blocking slabs
floor_wood_ob = rects_mesh("floor_wood", plan["footprint_rects"], -0.002, M_OAK, uv=2.0, col=C_FLOOR_WOOD)
rooms = plan["rooms"]
for r in rooms:
    nm = r["name"].lower()
    if any(k in nm for k in ("łazien", "wc", "toalet", "bath", "toilet")):  # Polish + English room names
        rects_mesh(f"floor_bath_{r['n']}", r["floor_rects"], 0.003, M_TILE, uv=1.2, col=C_FLOOR_BATH)
    elif r["outdoor"]:
        rects_mesh(f"floor_terrace_{r['n']}", r["floor_rects"], -0.01, M_DECK, uv=1.5, col=C_FLOOR_TERR)

rects_mesh("ceiling", plan["footprint_rects"], H, M_CEIL, uv=2.0, flip=True, col=C_CEIL)
xs = [q for r in plan["footprint_rects"] for q in (r[0], r[2])]
ys = [q for r in plan["footprint_rects"] for q in (r[1], r[3])]
slab = [[min(xs) - 0.35, min(ys) - 0.35, max(xs) + 0.35, max(ys) + 0.35]]
# Thick ceiling + floor backing slab so UE 5.8 Lumen has zero exterior light leaks!
rects_mesh("slab_top", slab, H + 0.25, M_WHITE, uv=0, col=C_CEIL)
rects_mesh("slab_bottom", slab, -0.20, M_WHITE, uv=0, flip=True, col=C_CEIL)


def in_rooms(x: float, y: float, indoor_only: bool = True):
    for r in rooms:
        if indoor_only and r["outdoor"]:
            continue
        for x0, y0, x1, y1 in r["floor_rects"]:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return r
    return None


# 3. Doors: Jambs in C_TRIM, Headers in C_WALLS, Hinged Leaves exported individually at Hinge=(0,0,0)!
DOOR_H_DEFAULT = 2.08
doors_manifest = []
for i, d in enumerate(plan["doors"]):
    DOOR_H = min(d.get("height_m", DOOR_H_DEFAULT), H - 0.05)
    C_pt, Pn, L_pt = Vector((*d["hinge"], 0)), Vector((*d["end"], 0)), Vector((*d["leaf"], 0))
    t = (Pn - C_pt).normalized()
    n = (L_pt - C_pt).normalized()
    w = (Pn - C_pt).length
    th = max(d["wall_thickness"], 0.08)
    mid = (C_pt + Pn) / 2 - n * th / 2
    ang = math.atan2(-t.y, t.x)
    cb = P(mid.x, mid.y)
    cuboid(f"door{i}_header", cb + Vector((0, 0, (DOOR_H + H) / 2)), (w + 0.02, th, H - DOOR_H), ang, M_WALL, 1.5, C_WALLS)
    for j, end in enumerate((C_pt, Pn)):
        jc = end + t * (0.025 if j == 0 else -0.025) - n * th / 2
        cuboid(f"door{i}_jamb{j}", P(jc.x, jc.y) + Vector((0, 0, DOOR_H / 2)), (0.055, th + 0.04, DOOR_H), ang, M_WHITE, 0, C_TRIM)
    cuboid(f"door{i}_top", cb + Vector((0, 0, DOOR_H - 0.025)), (w + 0.06, th + 0.04, 0.055), ang, M_WHITE, 0, C_TRIM)

    # Light switch beside latch side of every interior door (ArchViz micro-detail!)
    if w <= 1.2:
        sw_pos = Pn + t * 0.14 + n * (th * 0.05 + 0.008)
        cuboid(f"switch_door{i}", P(sw_pos.x, sw_pos.y) + Vector((0, 0, 1.05)), (0.085, 0.012, 0.085), ang, M_WHITE, 0, C_TRIM)

    if w > 1.2:
        continue

    # Build hinged door leaf in LOCAL space with hinge at (0,0,0), closed along +X!
    dcol = make_col(f"door_{i}")
    leaf_w = w - 0.05
    leaf_h = DOOR_H - 0.04
    cuboid(f"door{i}_leaf", Vector((leaf_w / 2, 0.0, leaf_h / 2 + 0.005)), (leaf_w, 0.042, leaf_h), 0.0, M_DOOR, 1.0, dcol)
    # Recessed decorative panel moldings on both faces (Kora door detail!)
    for side in (-1, 1):
        py = side * 0.023
        for z_mid, ph in ((0.52, 0.58), (1.42, 0.82)):
            pw = max(0.22, leaf_w - 0.24)
            cx_l = leaf_w / 2
            for dx, dz, sx_, sz_ in (
                (0, ph / 2, pw, 0.022),
                (0, -ph / 2, pw, 0.022),
                (-pw / 2, 0, 0.022, ph),
                (pw / 2, 0, 0.022, ph),
            ):
                cuboid(f"door{i}_m_{side}_{int(z_mid*10)}_{int(dx*100)}", Vector((cx_l + dx, py, z_mid + dz)), (sx_, 0.006, sz_), 0.0, M_WHITE, 0, dcol)
    # Lever handle on both sides
    for side in (-1, 1):
        cuboid(f"door{i}_rosette_{side}", Vector((leaf_w - 0.08, side * 0.025, 1.02)), (0.045, 0.01, 0.045), 0.0, M_STEEL, 0, dcol)
        cuboid(f"door{i}_lever_{side}", Vector((leaf_w - 0.13, side * 0.055, 1.02)), (0.12, 0.018, 0.018), 0.0, M_STEEL, 0, dcol)

    hinge_bl = P(C_pt.x, C_pt.y, 0.0)
    # Determine swing sign in Blender XY (cross product of closed tangent t_bl and open normal n_bl)
    t_bl = Vector((t.x, -t.y, 0)).normalized()
    n_bl = Vector((n.x, -n.y, 0)).normalized()
    closed_yaw_deg = math.degrees(math.atan2(t_bl.y, t_bl.x))
    cross_z = t_bl.x * n_bl.y - t_bl.y * n_bl.x
    swing_sign = 1.0 if cross_z >= 0 else -1.0
    # Start interior doors nicely ajar (65 deg) so camera sees through rooms (like Kora Visuals!)
    open_yaw_deg = closed_yaw_deg + swing_sign * 72.0
    # Detect perimeter entry door (one side is outside indoor rooms): keep CLOSED + seal exterior hallway vestibule!
    side_a = in_rooms(*(mid + n * 0.45).xy, indoor_only=True)
    side_b = in_rooms(*(mid - n * 0.45).xy, indoor_only=True)
    is_entry_door = (side_a is None) or (side_b is None)
    if is_entry_door:
        out_dir = n if side_a is None else -n
        vest_c = mid + out_dir * 0.85
        # Seal exterior corridor vestibule behind entrance door so you never see sky void!
        cuboid(f"door{i}_vestibule_back", P(vest_c.x, vest_c.y) + Vector((0, 0, H / 2)), (w + 1.2, 0.16, H), ang, M_WALL, 1.5, C_WALLS)
        for sgn_v in (-1, 1):
            sv = mid + out_dir * 0.42 + t * (sgn_v * (w / 2 + 0.5))
            cuboid(f"door{i}_vestibule_s{sgn_v}", P(sv.x, sv.y) + Vector((0, 0, H / 2)), (0.16, 0.95, H), ang, M_WALL, 1.5, C_WALLS)

    dinfo = {
        "id": f"door_{i}",
        "glb": f"doors/door_{i}.glb",
        "hinge_bl": [round(hinge_bl.x, 4), round(hinge_bl.y, 4), 0.0],
        "closed_yaw_bl_deg": round(closed_yaw_deg, 2),
        "open_yaw_bl_deg": round(open_yaw_deg, 2),
        "default_open": (not is_entry_door),
        "is_entry": is_entry_door,
        "width_m": round(w, 3),
    }
    doors_manifest.append(dinfo)
    C_DOORS.append((f"door_{i}", dcol, dinfo))

# 4. Windows: Frames in C_WIN_FRAME, Glass in C_WIN_GLASS, Sill/Head walls in C_WALLS
kept = []
for wn in sorted(plan["windows"], key=lambda w_: -w_["length"]):
    a, b = Vector((*wn["a"], 0)), Vector((*wn["b"], 0))
    dup = False
    for k in kept:
        ka, kb = Vector((*k["a"], 0)), Vector((*k["b"], 0))
        kt = (kb - ka).normalized()
        nk = Vector((-kt.y, kt.x, 0))
        m = (a + b) / 2
        if abs((m - ka).dot(nk)) < 0.15 and -0.1 < (m - ka).dot(kt) < (kb - ka).length + 0.1:
            dup = True
            break
    if not dup:
        kept.append(wn)
plan["windows"] = kept

for i, wn in enumerate(plan["windows"]):
    a, b = Vector((*wn["a"], 0)), Vector((*wn["b"], 0))
    L_ = (b - a).length
    if L_ < 0.4:
        continue
    t = (b - a).normalized()
    nrm = Vector((-t.y, t.x, 0))
    m = (a + b) / 2
    inward = nrm if in_rooms(*(m + nrm * 0.3).xy) else -nrm
    ang = math.atan2(-t.y, t.x)
    z0, z1 = wn.get("sill_m", 0.0), min(wn.get("head_m", H), H)
    zm, zh = (z0 + z1) / 2, z1 - z0
    sashes = wn.get("sash", [])
    g_off = max((sh.get("offset_m", 0.0) for sh in sashes), default=0.0)
    cg = m + inward * g_off
    pd, po_ = wn.get("post_depth_m", 0.09), wn.get("post_offset_m", 0.0)
    if "posts" in wn:
        posts_ = [(s, pw) for s, pw in wn["posts"]]
    else:
        k = 1 if wn.get("mullions") == "ends" else max(1, math.ceil(L_ / 1.25))
        posts_ = [(L_ * j / k, 0.05) for j in range(k + 1)]
    # Sliding doors to the terrace/loggia (scene_style.terrace_doors: [x, y] points on the plan): the bay between posts
    # nearest that point is left open, and its glass is slid behind the neighbouring bay like an open leaf.
    door_bay = None
    for dp_ in SCENE_STYLE.get("terrace_doors", []):
        q_ = Vector((dp_[0], dp_[1], 0))
        s_q = (q_ - a).dot(t)
        if abs((q_ - a).dot(nrm)) < 0.3 and 0 < s_q < L_:
            ss_ = sorted(sp for sp, _ in posts_)
            for s0_, s1_ in zip(ss_, ss_[1:]):
                if s0_ <= s_q <= s1_:
                    door_bay = (s0_, s1_)
    if door_bay is None:
        cuboid(f"win{i}_glass", P(cg.x, cg.y) + Vector((0, 0, zm)), (L_, 0.010, zh), ang, M_GLASS, 0, C_WIN_GLASS)
    else:
        s0_, s1_ = door_bay
        for gi_, (ga_, gb_) in enumerate(((0.0, s0_), (s1_, L_))):
            if gb_ - ga_ > 0.02:
                gc_ = a + t * ((ga_ + gb_) / 2) + inward * g_off
                cuboid(f"win{i}_glass{gi_}", P(gc_.x, gc_.y) + Vector((0, 0, zm)), (gb_ - ga_, 0.010, zh), ang, M_GLASS, 0, C_WIN_GLASS)
        bw_ = s1_ - s0_
        side_ = 1.0 if s1_ + bw_ <= L_ + 0.01 else -1.0
        sc_ = (s1_ + bw_ / 2 - 0.04) if side_ > 0 else (s0_ - bw_ / 2 + 0.04)
        gc_ = a + t * sc_ - inward * 0.07
        cuboid(f"win{i}_slider_glass", P(gc_.x, gc_.y) + Vector((0, 0, zm)), (bw_, 0.010, zh - 0.02), ang, M_GLASS, 0, C_WIN_GLASS)
        for j_, se_ in enumerate((sc_ - bw_ / 2 + 0.03, sc_ + bw_ / 2 - 0.03)):
            q_ = a + t * se_ - inward * 0.07
            cuboid(f"win{i}_slider_stile{j_}", P(q_.x, q_.y) + Vector((0, 0, zm)), (0.06, 0.05, zh - 0.02), ang, M_FRAME, 0, C_WIN_FRAME)
        for j_, zc_ in enumerate((z0 + 0.04, z1 - 0.04)):
            q_ = a + t * sc_ - inward * 0.07
            cuboid(f"win{i}_slider_rail{j_}", P(q_.x, q_.y) + Vector((0, 0, zc_)), (bw_, 0.05, 0.06), ang, M_FRAME, 0, C_WIN_FRAME)
    for j, (s, pw) in enumerate(posts_):
        q = a + t * s + inward * po_
        cuboid(f"win{i}_post{j}", P(q.x, q.y) + Vector((0, 0, zm)), (pw, pd, zh), ang, M_FRAME, 0, C_WIN_FRAME)
    cr = m + inward * po_
    for j, zc in enumerate((z0 + 0.03, z1 - 0.03)):
        cuboid(f"win{i}_rail{j}", P(cr.x, cr.y) + Vector((0, 0, zc)), (L_, pd, 0.06), ang, M_FRAME, 0, C_WIN_FRAME)
    for k_, sh in enumerate(sashes):
        s0, s1 = sh["s"]
        fw, fd, fo = sh.get("frame_m", 0.07), sh.get("depth_m", 0.07), sh.get("offset_m", 0.0)
        sz0, sz1 = z0 + 0.06, z1 - 0.06
        for j, sc in enumerate((s0 + fw / 2, s1 - fw / 2)):
            q = a + t * sc + inward * fo
            cuboid(f"win{i}_sash{k_}_stile{j}", P(q.x, q.y) + Vector((0, 0, (sz0 + sz1) / 2)), (fw, fd, sz1 - sz0), ang, M_FRAME, 0, C_WIN_FRAME)
        q = a + t * ((s0 + s1) / 2) + inward * fo
        for j, zc in enumerate((sz0 + fw / 2, sz1 - fw / 2)):
            cuboid(f"win{i}_sash{k_}_rail{j}", P(q.x, q.y) + Vector((0, 0, zc)), (max(s1 - s0 - 2 * fw, 0.01), fd, fw), ang, M_FRAME, 0, C_WIN_FRAME)
    if z0 > 0.005 or z1 < H - 0.005:
        dp = wn.get("depth_m", 0.25)
        cs = m + inward * (wn.get("reveal_in_m", dp / 2) - dp / 2)
        for nm_, za, zb in (("sill", 0.0, z0), ("head", z1, H)):
            if zb - za > 0.005:
                ob_ = cuboid(f"win{i}_{nm_}_wall", P(cs.x, cs.y) + Vector((0, 0, (za + zb) / 2)), (L_ + 0.01, dp, zb - za), ang, M_WALL, 1.5, C_WALLS)
                if nm_ == "sill":
                    make_trim_band(ob_, 0.0, SKIRTING_H, 0.014, "_skirting")
                    # Projecting window sill board!
                    sb_c = m + inward * (dp * 0.35)
                    cuboid(f"win{i}_sillboard", P(sb_c.x, sb_c.y) + Vector((0, 0, z0 + 0.015)), (L_ + 0.08, dp + 0.06, 0.03), ang, M_WHITE, 0, C_TRIM)

log(f"Shell built: {len(wall_objs)} walls, {len(doors_manifest)} hinged doors, {len(plan['windows'])} windows")

# 5. Recessed Ceiling Downlights (trim meshes + light manifest for UE 5.8!)
lights_manifest = []
for r in rooms:
    if r["outdoor"]:
        continue
    x0, y0, x1, y1 = r["bbox"]
    nx, ny = max(1, round((x1 - x0) / 1.9)), max(1, round((y1 - y0) / 1.9))
    for ix in range(nx):
        for iy in range(ny):
            x, y = x0 + (ix + 0.5) * (x1 - x0) / nx, y0 + (iy + 0.5) * (y1 - y0) / ny
            if in_rooms(x, y) is not r:
                continue
            loc = P(x, y, H - 0.006)
            bm = bmesh.new()
            bmesh.ops.create_cone(bm, cap_ends=True, segments=20, radius1=0.048, radius2=0.048, depth=0.012)
            fme = bpy.data.meshes.new(f"downlight_{r['n']}_{ix}_{iy}")
            bm.to_mesh(fme)
            bm.free()
            fme.materials.append(M_LAMP)
            fo = link(bpy.data.objects.new(f"downlight_{r['n']}_{ix}_{iy}", fme), C_TRIM)
            fo.location = loc
            lights_manifest.append({
                "id": f"spot_{r['n']}_{ix}_{iy}",
                "group": "ceiling",
                "type": "spot",
                "room": r["name"],
                "pos_bl": [round(loc.x, 4), round(loc.y, 4), round(H - 0.04, 4)],
                "intensity": 12.0,
                "kelvin": 3100,
            })

# 6. Procedural Furniture Generation + AI PBR Furniture Placement
spec = IN / "furniture_spec.json"
if spec.exists():
    gen = IN / "scripts" / "photoroom" / "blender" / "generate.py"
    if gen.exists():
        t1 = time.time()
        r_ = subprocess.run([bpy.app.binary_path, "-b", "--factory-startup", "-P", str(gen), "--", str(spec), str(IN / "glb")], capture_output=True, text=True)
        log(f"Procedural furniture generated: rc={r_.returncode}, {time.time() - t1:.1f}s")

fj = IN / "furniture.json"
EXTRA_CAMS = []
macro_target_bl = None
if fj.exists():
    fdata = json.loads(fj.read_text(encoding="utf-8"))
    EXTRA_CAMS = fdata.get("cameras", [])
    for it in fdata["items"]:
        if it.get("primitive") == "tiered_chandelier":
            # Iconic 3-tier fluted frosted-glass drum chandelier with champagne-nickel rings!
            nm_ = it.get("name", "chandelier")
            drop = float(it.get("drop", 0.72))
            sc_ = float(it.get("scale", 1.0))
            cx_, cy_ = it["x"], it["y"]
            m_ring = pbr("champagne_nickel", color=(0.68, 0.64, 0.58), rough=0.18, metal=0.92)
            m_flute = pbr("fluted_frosted_glow", color=(0.94, 0.89, 0.82), rough=0.38)
            m_flute.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1.0, 0.84, 0.60, 1.0)
            m_flute.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 0.95
            # Ceiling canopy + 6 suspension rods
            c_top = P(cx_, cy_, H - 0.015)
            bm_c = bmesh.new()
            bmesh.ops.create_cone(bm_c, cap_ends=True, segments=32, radius1=0.12 * sc_, radius2=0.12 * sc_, depth=0.03)
            me_c = bpy.data.meshes.new(nm_ + "_canopy")
            bm_c.to_mesh(me_c); bm_c.free()
            me_c.materials.append(m_ring)
            ob_c = link(bpy.data.objects.new(nm_ + "_canopy", me_c), C_FURN)
            ob_c.location = c_top
            tiers = [
                (0.24 * sc_, 0.07 * sc_, H - drop + 0.24 * sc_),
                (0.42 * sc_, 0.34 * sc_, H - drop),
                (0.25 * sc_, 0.16 * sc_, H - drop - 0.18 * sc_),
            ]
            for ti, (rad, hh, zc) in enumerate(tiers):
                # Deep crisp 48-flute frosted glass cylinder so vertical ribs catch grazing light instead of clipping white!
                bm_d = bmesh.new()
                segs = 96
                v_bot, v_top = [], []
                for k in range(segs):
                    a_ = 2.0 * math.pi * k / segs
                    rr = rad * (1.0 + 0.042 * math.cos(48 * a_))
                    v_bot.append(bm_d.verts.new((rr * math.cos(a_), rr * math.sin(a_), -hh / 2)))
                    v_top.append(bm_d.verts.new((rr * math.cos(a_), rr * math.sin(a_), hh / 2)))
                for k in range(segs):
                    kn = (k + 1) % segs
                    bm_d.faces.new((v_bot[k], v_bot[kn], v_top[kn], v_top[k]))
                me_d = bpy.data.meshes.new(f"{nm_}_tier{ti}")
                bm_d.to_mesh(me_d); bm_d.free()
                for pl in me_d.polygons:
                    pl.use_smooth = True
                me_d.materials.append(m_flute)
                ob_d = link(bpy.data.objects.new(f"{nm_}_tier{ti}", me_d), C_FURN)
                ob_d.location = P(cx_, cy_, zc)
                # Recessed warm frosted alabaster diffuser disc on bottom of tier
                bm_cap = bmesh.new()
                bmesh.ops.create_cone(bm_cap, cap_ends=True, segments=48, radius1=rad * 0.96, radius2=rad * 0.96, depth=0.008)
                me_cap = bpy.data.meshes.new(f"{nm_}_cap{ti}")
                bm_cap.to_mesh(me_cap); bm_cap.free()
                me_cap.materials.append(m_flute)
                ob_cap = link(bpy.data.objects.new(f"{nm_}_cap{ti}", me_cap), C_FURN)
                ob_cap.location = P(cx_, cy_, zc - hh * 0.44)
                # Top & bottom metallic trim rings (wrap cleanly outside 1.042 flute crests!)
                for sgn_z in (-1, 1):
                    bm_r = bmesh.new()
                    bmesh.ops.create_cone(bm_r, cap_ends=False, segments=64, radius1=rad * 1.054, radius2=rad * 1.054, depth=0.032 * sc_)
                    me_r = bpy.data.meshes.new(f"{nm_}_ring{ti}_{sgn_z}")
                    bm_r.to_mesh(me_r); bm_r.free()
                    for pl in me_r.polygons:
                        pl.use_smooth = True
                    me_r.materials.append(m_ring)
                    ob_r = link(bpy.data.objects.new(f"{nm_}_ring{ti}_{sgn_z}", me_r), C_FURN)
                    ob_r.location = P(cx_, cy_, zc + sgn_z * (hh / 2))
            for k in range(6):
                a_ = 2.0 * math.pi * k / 6.0
                rx_, ry_ = 0.22 * sc_ * math.cos(a_), 0.22 * sc_ * math.sin(a_)
                rod_h = drop - 0.16 * sc_
                cuboid(f"{nm_}_wire{k}", P(cx_, cy_, H - rod_h / 2) + Vector((rx_, ry_, 0)), (0.006, 0.006, rod_h), 0, m_ring, 0, C_FURN)
            lp = P(cx_, cy_, H - drop - 0.08)
            lights_manifest.append({
                "id": f"chandelier_{nm_}",
                "group": "pendant",
                "type": "point",
                "pos_bl": [round(lp.x, 4), round(lp.y, 4), round(lp.z, 4)],
                "intensity": 20.0,
                "kelvin": 2800,
                "gain": 3.0,
            })
            continue

        if it.get("primitive") == "fluted_lamp":
            # Matching 24-flute ribbed glass + dark bronze collar sconce or bedside/console table lamp!
            nm_ = it.get("name", "fluted_lamp")
            rad = float(it.get("radius", 0.095))
            hh = float(it.get("height", 0.34))
            z0_ = float(it.get("z", 0.55))
            c_ = P(it["x"], it["y"], z0_ + hh / 2)
            m_brz = pbr("dark_bronze", color=(0.14, 0.12, 0.10), rough=0.25, metal=0.88)
            m_flute = pbr("fluted_lamp_glow", color=(0.94, 0.89, 0.82), rough=0.38)
            m_flute.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1.0, 0.84, 0.58, 1.0)
            m_flute.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 1.20
            bm_f = bmesh.new()
            segs = 48
            gh = hh * 0.72
            vb, vt = [], []
            for k in range(segs):
                a_ = 2.0 * math.pi * k / segs
                rr = rad * (1.0 + 0.048 * math.cos(24 * a_))
                vb.append(bm_f.verts.new((rr * math.cos(a_), rr * math.sin(a_), -gh / 2)))
                vt.append(bm_f.verts.new((rr * math.cos(a_), rr * math.sin(a_), gh / 2)))
            for k in range(segs):
                kn = (k + 1) % segs
                bm_f.faces.new((vb[k], vb[kn], vt[kn], vt[k]))
            me_f = bpy.data.meshes.new(nm_ + "_glass")
            bm_f.to_mesh(me_f); bm_f.free()
            for pl in me_f.polygons:
                pl.use_smooth = True
            me_f.materials.append(m_flute)
            ob_f = link(bpy.data.objects.new(nm_ + "_glass", me_f), C_FURN)
            ob_f.location = c_
            for sgn_z in (-1, 1):
                bm_b = bmesh.new()
                bmesh.ops.create_cone(bm_b, cap_ends=True, segments=32, radius1=rad * 1.06, radius2=rad * 1.06, depth=0.022)
                me_b = bpy.data.meshes.new(f"{nm_}_cap{sgn_z}")
                bm_b.to_mesh(me_b); bm_b.free()
                me_b.materials.append(m_brz)
                ob_b = link(bpy.data.objects.new(f"{nm_}_cap{sgn_z}", me_b), C_FURN)
                ob_b.location = c_ + Vector((0, 0, sgn_z * hh * 0.37))
            lights_manifest.append({
                "id": f"lamp_{nm_}",
                "group": "accent",
                "type": "point",
                "pos_bl": [round(c_.x, 4), round(c_.y, 4), round(c_.z, 4)],
                "intensity": 9.0,
                "kelvin": 2700,
            })
            continue

        if it.get("primitive") == "marble_dining_table":
            nm_ = it.get("name", "dining_table_calacatta")
            tw, td, th = it.get("size", [2.28, 1.02, 0.75])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], 0.0)
            m_cal = img_mat("calacatta_gold_slab", it.get("image", "higgsfield_assets/textures/tex_calacatta_gold.jpg"), rough=0.14)
            m_chr = pbr("brushed_steel_ped", color=(0.56, 0.55, 0.54), rough=0.22, metal=0.92)
            # Beveled marble top slab
            top_ob = cuboid(nm_ + "_top", c_ + Vector((0, 0, th - 0.022)), (tw, td, 0.044), ang_, m_cal, 1.8, C_FURN)
            # Twin sculptural monolithic marble + curved steel pedestals
            for sgn_x in (-1, 1):
                po = c_ + R_ @ Vector((sgn_x * tw * 0.27, 0.0, (th - 0.044) / 2))
                cuboid(f"{nm_}_ped_m{sgn_x}", po, (0.28, 0.52, th - 0.044), ang_, m_cal, 1.4, C_FURN)
                bm_p = bmesh.new()
                # cylinder starts 3 mm above the floor so its bottom is not coplanar with the bottom of the marble block next to it (QA threshold 1.5 mm)
                bmesh.ops.create_cone(bm_p, cap_ends=True, segments=32, radius1=0.21, radius2=0.21, depth=th - 0.049)
                me_p = bpy.data.meshes.new(f"{nm_}_ped_s{sgn_x}")
                bm_p.to_mesh(me_p); bm_p.free()
                for pl in me_p.polygons:
                    pl.use_smooth = True
                me_p.materials.append(m_chr)
                ob_p = link(bpy.data.objects.new(f"{nm_}_ped_s{sgn_x}", me_p), C_FURN)
                ob_p.location = c_ + R_ @ Vector((sgn_x * (tw * 0.27 + 0.14), 0.0, (th - 0.043) / 2))
            continue

        if it.get("primitive") == "marble_console":
            nm_ = it.get("name", "hall_console")
            cw, cd, ch = it.get("size", [1.05, 0.36, 0.84])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], 0.0)
            m_cal = img_mat("calacatta_gold_slab", it.get("image", "higgsfield_assets/textures/tex_calacatta_gold.jpg"), rough=0.16)
            m_brz = pbr("brushed_bronze_console", color=(0.30, 0.26, 0.22), rough=0.22, metal=0.88)
            cuboid(nm_ + "_top", c_ + Vector((0, 0, ch - 0.025)), (cw, cd, 0.05), ang_, m_cal, 1.2, C_FURN)
            cuboid(nm_ + "_cheek", c_ + R_ @ Vector((cw * 0.42, 0.0, (ch - 0.05) / 2)), (0.14, cd, ch - 0.05), ang_, m_cal, 1.2, C_FURN)
            cuboid(nm_ + "_body", c_ + R_ @ Vector((-cw * 0.12, 0.0, (ch - 0.05) / 2)), (cw * 0.62, cd * 0.82, ch - 0.05), ang_, m_brz, 1.0, C_FURN)
            continue

        if it.get("primitive") == "ribbed_wood_panel":
            # True 3D architectural fluted walnut vertical slat wall (vertical grain + grazing Lumen shadows!)
            nm_ = it.get("name", "walnut_ribbed")
            pw, pd, ph = it.get("size", [2.4, 0.04, H])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], it.get("z", 0.0))
            m_wal = pbr("ribbed_walnut_mat", "dark_wood", tint=(0.80, 0.78, 0.62), rough=0.34, normal=0.45)
            m_gap = pbr("ribbed_walnut_gap", color=(0.06, 0.045, 0.038), rough=0.78)
            cuboid(nm_ + "_back", c_ + Vector((0, 0, ph / 2)), (pw, pd * 0.5, ph), ang_, m_gap, 1.2, C_FURN)
            n_slats = max(12, int(pw / 0.065))
            pitch_x = pw / n_slats
            for si in range(n_slats):
                ox_ = -pw / 2 + (si + 0.5) * pitch_x
                sl_ob = cuboid(f"{nm_}_s{si}", c_ + R_ @ Vector((ox_, pd * 0.35, ph / 2)), (pitch_x * 0.78, pd * 0.55, ph), ang_, m_wal, 0, C_FURN)
                box_uv(sl_ob.data, 1.2, math.pi / 2)
            continue

        if it.get("primitive") == "backlit_pill_mirror":
            # Pill-shaped dark-framed HWRT mirror + warm 2700K LED halo backlight!
            nm_ = it.get("name", "backlit_mirror")
            mw, mh = it.get("size", [0.80, 1.10])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], it.get("z", 1.50))
            m_mir = pbr("hwrt_mirror_glass", color=(0.96, 0.96, 0.96), rough=0.012, metal=1.0)
            m_frm = pbr("mirror_dark_frame", color=(0.06, 0.06, 0.065), rough=0.30, metal=0.65)
            m_led = pbr("mirror_warm_halo", color=(1.0, 0.88, 0.68), rough=0.2)
            m_led.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1.0, 0.82, 0.58, 1.0)
            m_led.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 9.0
            cuboid(nm_ + "_led", c_ + R_ @ Vector((0, 0.008, 0)), (mw + 0.03, 0.012, mh + 0.03), ang_, m_led, 0, C_FURN)
            cuboid(nm_ + "_frame", c_ + R_ @ Vector((0, -0.006, 0)), (mw + 0.025, 0.024, mh + 0.025), ang_, m_frm, 0, C_FURN)
            cuboid(nm_ + "_glass", c_ + R_ @ Vector((0, -0.020, 0)), (mw - 0.03, 0.008, mh - 0.03), ang_, m_mir, 0, C_FURN)
            lp = c_ + R_ @ Vector((0, -0.14, 0))
            lights_manifest.append({
                "id": f"mirror_led_{nm_}",
                "group": "accent",
                "type": "point",
                "pos_bl": [round(lp.x, 4), round(lp.y, 4), round(lp.z, 4)],
                "intensity": 10.0,
                "kelvin": 2900,
            })
            continue

        if it.get("primitive") == "glossy_kitchen_run":
            # Ultra-luxury glossy taupe handleless kitchen + Nero Marquina marble backsplash + under-cabinet LED!
            nm_ = it.get("name", "luxury_kitchen")
            kw = float(it.get("width", 4.0))
            kd = float(it.get("depth", 0.62))
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], 0.0)
            m_taupe = pbr("kitchen_gloss_taupe", color=(0.44, 0.39, 0.35), rough=0.14, metal=0.05)
            m_cnt = pbr("kitchen_black_quartz", color=(0.035, 0.035, 0.038), rough=0.16, metal=0.05)
            m_nero = img_mat("nero_marquina_bs", it.get("backsplash_image", "higgsfield_assets/textures/tex_nero_marquina.jpg"), rough=0.12)
            m_oven = pbr("oven_glass", color=(0.02, 0.02, 0.025), rough=0.08, metal=0.2)
            m_oven_trim = pbr("oven_white", color=(0.88, 0.87, 0.85), rough=0.22)
            m_gun = pbr("gunmetal_faucet", color=(0.24, 0.23, 0.22), rough=0.20, metal=0.92)
            m_sink = pbr("sink_graphite", color=(0.06, 0.06, 0.065), rough=0.28, metal=0.85)
            m_led = pbr("kitchen_led_strip", color=(1.0, 0.92, 0.78), rough=0.2)
            m_led.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (1.0, 0.86, 0.66, 1.0)
            m_led.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 12.0
            # Left tall appliance towers (1.25m wide, full ceiling height H!)
            tw_ = 1.25
            rw_ = kw - tw_
            tx_ = -kw / 2 + tw_ / 2
            rx_ = kw / 2 - rw_ / 2
            # back 2 mm off the wall: otherwise it is coplanar with the back of the skirting boards and crown molding (flicker)
            cuboid(nm_ + "_tall", c_ + R_ @ Vector((tx_, 0.001, H / 2)), (tw_ - 0.01, kd - 0.002, H - 0.01), ang_, m_taupe, 1.0, C_FURN)
            # Handleless fronts: dark shadow gap underneath + separate front panels (split like real cabinetry)
            m_gap = pbr("kitchen_shadow_gap", color=(0.022, 0.02, 0.019), rough=0.7)
            m_inox = pbr("kitchen_inox", color=(0.62, 0.61, 0.60), rough=0.24, metal=0.95)

            def k_fronts(tag, x0, x1, yf, z_lo, z_hi, cols_rows, mat=None):
                cuboid(f"{nm_}_{tag}_gap", c_ + R_ @ Vector(((x0 + x1) / 2, yf + 0.002, (z_lo + z_hi) / 2)), (x1 - x0, 0.004, z_hi - z_lo), ang_, m_gap, 0, C_FURN)
                cw_ = (x1 - x0) / len(cols_rows)
                for ci, rows_ in enumerate(cols_rows):
                    for ri, (za, zb) in enumerate(rows_):
                        cuboid(f"{nm_}_{tag}_{ci}_{ri}", c_ + R_ @ Vector((x0 + cw_ * (ci + 0.5), yf + 0.013, (za + zb) / 2)), (cw_ - 0.005, 0.018, zb - za - 0.005), ang_, mat or m_taupe, 0, C_FURN)

            tx0 = -kw / 2 + 0.005
            # fridge tower (2 fronts) + oven tower (drawer, oven, compact oven, top front)
            k_fronts("tall", tx0, tx0 + tw_ - 0.01, kd / 2, 0.0, H - 0.012, [[(0.10, 1.42), (1.42, H - 0.014)], [(0.10, 0.585), (1.70, H - 0.014)]])
            ox_c = tx0 + (tw_ - 0.01) * 0.75
            for tag_o, za, zb in (("oven", 0.60, 1.195), ("oven_compact", 1.215, 1.685)):
                cuboid(f"{nm_}_{tag_o}", c_ + R_ @ Vector((ox_c, kd / 2 + 0.013, (za + zb) / 2)), (0.595, 0.02, zb - za - 0.006), ang_, m_oven, 0, C_FURN)
                cuboid(f"{nm_}_{tag_o}_handle", c_ + R_ @ Vector((ox_c, kd / 2 + 0.045, zb - 0.07)), (0.46, 0.014, 0.014), ang_, m_inox, 0, C_FURN)
                for hx in (-0.2, 0.2):
                    cuboid(f"{nm_}_{tag_o}_hs{hx}", c_ + R_ @ Vector((ox_c + hx, kd / 2 + 0.032, zb - 0.07)), (0.012, 0.03, 0.012), ang_, m_inox, 0, C_FURN)
                cuboid(f"{nm_}_{tag_o}_panel", c_ + R_ @ Vector((ox_c, kd / 2 + 0.0235, zb - 0.03)), (0.22, 0.002, 0.016), ang_, m_inox, 0, C_FURN)
            bx0, bx1 = rx_ - rw_ / 2 + 0.003, rx_ + rw_ / 2 - 0.003
            dr3 = [(0.10, 0.345), (0.345, 0.59), (0.59, 0.832)]
            k_fronts("base", bx0, bx1, (kd - 0.02) / 2, 0.0, 0.86, [dr3, [(0.10, 0.832)], [(0.10, 0.832)], dr3])
            k_fronts("upper", bx0, bx1, 0.10, 1.585, H - 0.012, [[(1.60, 2.27), (2.27, H - 0.014)]] * 4)
            # Lower base run + black stone countertop + inset sink + cooktop + gooseneck faucet
            cuboid(nm_ + "_base", c_ + R_ @ Vector((rx_, 0, 0.43)), (rw_, kd - 0.02, 0.86), ang_, m_taupe, 1.0, C_FURN)
            cuboid(nm_ + "_counter", c_ + R_ @ Vector((rx_, 0.01, 0.88)), (rw_, kd + 0.01, 0.04), ang_, m_cnt, 1.0, C_FURN)
            cuboid(nm_ + "_sink", c_ + R_ @ Vector((rx_ - 0.15, 0.02, 0.902)), (0.58, 0.44, 0.012), ang_, m_sink, 0, C_FURN)
            cuboid(nm_ + "_faucet_v", c_ + R_ @ Vector((rx_ - 0.15, -0.22, 1.06)), (0.024, 0.024, 0.30), ang_, m_gun, 0, C_FURN)
            cuboid(nm_ + "_faucet_h", c_ + R_ @ Vector((rx_ - 0.15, -0.11, 1.20)), (0.022, 0.22, 0.022), ang_, m_gun, 0, C_FURN)
            cuboid(nm_ + "_hob", c_ + R_ @ Vector((rx_ + 0.72, 0.02, 0.903)), (0.64, 0.50, 0.008), ang_, m_oven, 0, C_FURN)
            # Dramatic Nero Marquina marble backsplash (z=0.90..1.58)
            cuboid(nm_ + "_backsplash", c_ + R_ @ Vector((rx_, -kd / 2 + 0.02, 1.24)), (rw_, 0.02, 0.68), ang_, m_nero, 1.8, C_FURN)
            # Upper glossy cabinets (z=1.58..H) + continuous glowing under-cabinet LED bar!
            cuboid(nm_ + "_upper", c_ + R_ @ Vector((rx_, -0.10, (1.58 + H) / 2)), (rw_, 0.40, H - 1.58), ang_, m_taupe, 1.0, C_FURN)
            cuboid(nm_ + "_led", c_ + R_ @ Vector((rx_, -kd / 2 + 0.08, 1.572)), (rw_ - 0.08, 0.025, 0.012), ang_, m_led, 0, C_FURN)
            lp = c_ + R_ @ Vector((rx_, 0.05, 1.50))
            lights_manifest.append({
                "id": f"led_{nm_}",
                "group": "kitchen_led",
                "type": "rect",
                "pos_bl": [round(lp.x, 4), round(lp.y, 4), round(lp.z, 4)],
                "width_m": rw_ * 0.85,
                "height_m": 0.16,
                "intensity": 18.0,
                "kelvin": 3100,
            })
            continue

        if it.get("primitive") == "vessel_vanity":
            # Luxury matte navy-slate or charcoal bathroom vanity + white marble top + rectangular vessel basin + chrome faucet!
            nm_ = it.get("name", "vessel_vanity")
            vw, vd, vh = it.get("size", [1.05, 0.50, 0.82])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], it.get("z", 0.0))
            cab_rgb = tuple(it.get("color", (0.14, 0.20, 0.26)))
            m_cab = pbr(f"{nm_}_cab", color=cab_rgb, rough=0.38)
            m_top = pbr(f"{nm_}_top", color=(0.92, 0.91, 0.89), rough=0.14)
            m_porc = pbr("vessel_porcelain", color=(0.96, 0.96, 0.95), rough=0.08)
            m_chr = pbr("bath_chrome", color=(0.82, 0.83, 0.85), rough=0.12, metal=0.96)
            base_z = 0.20 if it.get("floating", True) else 0.0
            cab_h = vh - base_z - 0.035
            cuboid(nm_ + "_cab", c_ + Vector((0, 0, base_z + cab_h / 2)), (vw, vd, cab_h), ang_, m_cab, 1.0, C_FURN)
            cuboid(nm_ + "_top", c_ + Vector((0, 0, vh - 0.018)), (vw + 0.02, vd + 0.02, 0.036), ang_, m_top, 1.0, C_FURN)
            # Rectangular vessel basin (4 thin porcelain walls + bottom)
            bw, bd, bh = min(0.56, vw * 0.58), 0.36, 0.13
            bz = vh + bh / 2
            # bottom rotated together with the basin (previously without R_ and offset by 2–4 cm) and recessed 2 mm into the walls instead of sharing their outer planes
            cuboid(nm_ + "_b_bot", c_ + R_ @ Vector((0, 0.02, vh + 0.015)), (bw - 0.044, bd - 0.044, 0.03), ang_, m_porc, 0, C_FURN)
            cuboid(nm_ + "_b_f", c_ + R_ @ Vector((0, 0.02 + bd / 2 - 0.012, bz)), (bw, 0.024, bh), ang_, m_porc, 0, C_FURN)
            cuboid(nm_ + "_b_b", c_ + R_ @ Vector((0, 0.02 - bd / 2 + 0.012, bz)), (bw, 0.024, bh), ang_, m_porc, 0, C_FURN)
            cuboid(nm_ + "_b_l", c_ + R_ @ Vector((-bw / 2 + 0.012, 0.02, bz)), (0.024, bd, bh), ang_, m_porc, 0, C_FURN)
            cuboid(nm_ + "_b_r", c_ + R_ @ Vector((bw / 2 - 0.012, 0.02, bz)), (0.024, bd, bh), ang_, m_porc, 0, C_FURN)
            # Chrome architectural faucet + twin side levers
            cuboid(nm_ + "_f_stem", c_ + R_ @ Vector((0, -bd / 2 - 0.03, vh + 0.11)), (0.032, 0.032, 0.22), ang_, m_chr, 0, C_FURN)
            cuboid(nm_ + "_f_spout", c_ + R_ @ Vector((0, -bd / 2 + 0.05, vh + 0.20)), (0.028, 0.16, 0.022), ang_, m_chr, 0, C_FURN)
            for sx_ in (-0.11, 0.11):
                cuboid(f"{nm_}_knob_{sx_}", c_ + R_ @ Vector((sx_, -bd / 2 - 0.03, vh + 0.035)), (0.035, 0.035, 0.07), ang_, m_chr, 0, C_FURN)
            continue

        if it.get("primitive") == "sheer_curtain":
            # Soft pleated architectural drapery (sheer white voile or rich terracotta velvet!)
            nm_ = it.get("name", "curtain")
            cw = float(it.get("width", 1.2))
            ch = float(it.get("height", H - 0.03))
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], 0.0)
            col_ = tuple(it.get("color", (0.94, 0.93, 0.90)))
            m_drp = pbr(f"{nm_}_mat", "fabric_pattern_07", color=col_, rough=0.88, normal=0.45, color_map=False)
            bm_w = bmesh.new()
            n_seg = max(24, int(cw * 28))
            v_b, v_t = [], []
            for k in range(n_seg + 1):
                u_ = -cw / 2 + cw * k / n_seg
                wave = 0.048 * math.sin(k * 1.35)
                pt_b = c_ + R_ @ Vector((u_, wave, 0.01))
                pt_t = c_ + R_ @ Vector((u_, wave * 0.7, ch))
                v_b.append(bm_w.verts.new(pt_b))
                v_t.append(bm_w.verts.new(pt_t))
            for k in range(n_seg):
                bm_w.faces.new((v_b[k], v_b[k + 1], v_t[k + 1], v_t[k]))
            me_w = bpy.data.meshes.new(nm_)
            bm_w.to_mesh(me_w); bm_w.free()
            for pl in me_w.polygons:
                pl.use_smooth = True
            me_w.materials.append(m_drp)
            box_uv(me_w, 0.45)
            ob_w = link(bpy.data.objects.new(nm_, me_w), C_FURN)
            sd_w = ob_w.modifiers.new("solid", "SOLIDIFY")
            sd_w.thickness = 0.012
            continue

        if it.get("primitive") == "planter_hedge":
            # Sleek architectural limestone/travertine loggia planter trough with recessed dark soil bed!
            # (Real 3D Poly Haven CC0 botanical foliage is planted inside via furniture.json — zero fake icospheres!)
            nm_ = it.get("name", "loggia_planter")
            pw, pd, ph = it.get("size", [8.8, 0.38, 0.48])
            ang_ = math.radians(it.get("rot", 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            c_ = P(it["x"], it["y"], 0.0)
            m_box = pbr("planter_stone", "marble_01", color=(0.56, 0.53, 0.49), rough=0.68, normal=0.35, color_map=False)
            m_soil = pbr("planter_mulch_soil", color=(0.09, 0.07, 0.05), rough=0.95)
            rim = 0.045
            cuboid(nm_ + "_base", c_ + Vector((0, 0, (ph - 0.06) / 2)), (pw, pd, ph - 0.06), ang_, m_box, 1.2, C_FURN)
            # Top limestone lip rim (4 sides) enclosing recessed dark bark mulch bed
            cuboid(nm_ + "_rim_f", c_ + R_ @ Vector((0, pd / 2 - rim / 2, ph - 0.03)), (pw, rim, 0.06), ang_, m_box, 1.0, C_FURN)
            cuboid(nm_ + "_rim_b", c_ + R_ @ Vector((0, -pd / 2 + rim / 2, ph - 0.03)), (pw, rim, 0.06), ang_, m_box, 1.0, C_FURN)
            cuboid(nm_ + "_rim_l", c_ + R_ @ Vector((-pw / 2 + rim / 2, 0, ph - 0.03)), (rim, pd - 2 * rim, 0.06), ang_, m_box, 1.0, C_FURN)
            cuboid(nm_ + "_rim_r", c_ + R_ @ Vector((pw / 2 - rim / 2, 0, ph - 0.03)), (rim, pd - 2 * rim, 0.06), ang_, m_box, 1.0, C_FURN)
            cuboid(nm_ + "_soil", c_ + Vector((0, 0, ph - 0.045)), (pw - 2 * rim, pd - 2 * rim, 0.03), ang_, m_soil, 1.0, C_FURN)
            continue

        if it.get("primitive") == "pendant_globe":
            r_, drop = it.get("radius", 0.14), it.get("drop", 0.95)
            c_ = P(it["x"], it["y"], H - drop)
            bm = bmesh.new()
            bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=r_)
            gme = bpy.data.meshes.new("globe")
            bm.to_mesh(gme)
            bm.free()
            for pl in gme.polygons:
                pl.use_smooth = True
            gme.materials.append(M_GLASS)
            go = link(bpy.data.objects.new(it.get("name", "globe"), gme), C_WIN_GLASS)
            go.location = c_
            rod_len = drop - r_
            cuboid(it.get("name", "globe") + "_rod", P(it["x"], it["y"], H - rod_len / 2), (0.012, 0.012, rod_len), 0, pbr("black_metal", color=(0.02, 0.02, 0.022), rough=0.35, metal=0.8), 0, C_FURN)
            cuboid(it.get("name", "globe") + "_cap", P(it["x"], it["y"], H - 0.01), (0.09, 0.09, 0.02), 0, pbr("black_metal"), 0, C_FURN)
            bm = bmesh.new()
            bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=0.028)
            bme = bpy.data.meshes.new("bulb")
            bm.to_mesh(bme)
            bm.free()
            bme.materials.append(M_LAMP)
            bo = link(bpy.data.objects.new(it.get("name", "globe") + "_bulb", bme), C_FURN)
            bo.location = c_
            lights_manifest.append({
                "id": f"pendant_{it.get('name', 'globe')}",
                "group": "pendant",
                "type": "point",
                "pos_bl": [round(c_.x, 4), round(c_.y, 4), round(c_.z, 4)],
                "intensity": 18.0,
                "kelvin": 2800,
            })
            continue
        if it.get("primitive") == "art":
            w_, h_ = it["size"]
            ang_ = math.radians(it.get("rot", 0))
            c_ = P(it["x"], it["y"], it.get("z", 1.45))
            has_mat = bool(it.get("mat_border", True))
            # Crisp black architectural gallery frame + optional passe-partout mat (zero coplanar z-fighting!)
            cuboid(it.get("name", "art") + "_frame", c_, (w_ + 0.05, 0.032, h_ + 0.05), ang_, pbr("frame_black", color=(0.025, 0.025, 0.028), rough=0.35, metal=0.2), 0, C_FURN)
            fwd = Matrix.Rotation(ang_, 4, "Z") @ Vector((0, -1, 0))
            R_ = Matrix.Rotation(ang_, 4, "Z")
            if has_mat:
                # White passe-partout sits cleanly 2.5mm proud of frame front (+0.016) so zero z-fighting!
                cuboid(it.get("name", "art") + "_mat", c_ + fwd * 0.019, (w_, 0.004, h_), ang_, M_WHITE, 0, C_FURN)
            src_img = IN / it["image"] if it.get("image") else fetch(it["url"], CACHE.parent / "art" / Path(it["url"]).name)
            am = bpy.data.materials.new(it.get("name", "art") + "_canvas")
            am.use_nodes = True
            tx = am.node_tree.nodes.new("ShaderNodeTexImage")
            tx.image = bpy.data.images.load(str(src_img))
            bs_ = am.node_tree.nodes["Principled BSDF"]
            am.node_tree.links.new(tx.outputs["Color"], bs_.inputs["Base Color"])
            bs_.inputs["Roughness"].default_value = 0.85
            cc = c_ + fwd * (0.023 if has_mat else 0.019)
            iw, ih = (w_ * 0.82, h_ * 0.82) if has_mat else (w_ * 0.99, h_ * 0.99)
            vs_ = [cc + R_ @ Vector((x_ * iw / 2, 0, z_ * ih / 2)) for z_ in (-1, 1) for x_ in (-1, 1)]
            ob_ = mesh_obj(it.get("name", "art") + "_canvas", vs_, [(0, 1, 3, 2)], am, 0, C_FURN)
            uvl = ob_.data.uv_layers.new(name="UVMap")
            for poly in ob_.data.polygons:
                for li, vi in zip(poly.loop_indices, poly.vertices):
                    uvl.data[li].uv = ((vi % 2), (vi // 2))
            continue
        if it.get("primitive") == "box":
            w, dpt, hh = it["size"]
            # Fix dirty bath marble photo tile: use clean Poly Haven marble_01 for bath walls!
            is_dirty_bath = it.get("mat") == "bath_wall_photomarble"
            if it.get("glass"):
                bx = cuboid(it.get("name", "glass_box"), P(it["x"], it["y"], it.get("z", 0) + hh / 2), (w, dpt, hh), math.radians(it.get("rot", 0)), M_GLASS, 0, C_WIN_GLASS)
                continue
            elif is_dirty_bath:
                mt_ = pbr("bath_wall_clean_marble", "marble_01", color=(0.86, 0.84, 0.80), rough=0.22, normal=0.25)
            elif it.get("image") and (IN / it["image"]).exists():
                mt_ = img_mat(it["mat"], it["image"], rough=it.get("rough", 0.22), ph_relief=it.get("ph_relief", "marble_01"), normal_strength=0.25)
            else:
                mt_ = pbr(it["mat"], it.get("asset"), color=tuple(it.get("color", (0.02, 0.02, 0.02))), rough=it.get("rough", 0.2), tint=tuple(it["tint"]) if it.get("tint") else None, color_map=it.get("color_map", True), metal=it.get("metal", 0.0))
            bx = cuboid(it.get("name", "box"), P(it["x"], it["y"], it.get("z", 0) + hh / 2), (w, dpt, hh), math.radians(it.get("rot", 0)), mt_, 0, C_FURN)
            if it.get("uv", 1.0 if (it.get("asset") or it.get("image") or is_dirty_bath) else 0):
                box_uv(bx.data, it.get("uv", 1.2), math.radians(it.get("uv_rot", 0)))
            if it.get("fronts"):
                # Split built-in cabinetry into fronts: {"faces": ["+x"], "cols": 4, "z0": 0.08, "rows": [[0.08, 2.2], [2.2, 2.9]]}
                fr_ = it["fronts"]
                angb_ = math.radians(it.get("rot", 0))
                Rb_ = Matrix.Rotation(angb_, 4, "Z")
                cb_ = P(it["x"], it["y"], it.get("z", 0))
                m_gapb = pbr("joinery_shadow_gap", color=(0.022, 0.02, 0.019), rough=0.7)
                zlo = float(fr_.get("z0", 0.08))
                rows_ = fr_.get("rows") or [[zlo, hh - 0.012]]
                for face in fr_.get("faces", ["+y"]):
                    sgn = 1.0 if face[0] == "+" else -1.0
                    along_x = face[1] == "y"  # a front on the ±y face runs along the local x axis
                    run = w if along_x else dpt
                    off = (dpt if along_x else w) / 2
                    ncol = int(fr_.get("cols", max(1, round(run / 0.5))))
                    cw_ = run / ncol

                    def lv(u, d, z):
                        return Vector((u, sgn * d, z)) if along_x else Vector((sgn * d, u, z))

                    def sz(u, d, z):
                        return (u, d, z) if along_x else (d, u, z)

                    cuboid(f"{it.get('name')}_gap{face}", cb_ + Rb_ @ lv(0, off + 0.002, hh / 2), sz(run, 0.004, hh), angb_, m_gapb, 0, C_FURN)
                    for ci in range(ncol):
                        for ri, (za, zb) in enumerate(rows_):
                            cuboid(f"{it.get('name')}_f{face}{ci}_{ri}", cb_ + Rb_ @ lv(-run / 2 + cw_ * (ci + 0.5), off + 0.013, (za + zb) / 2), sz(cw_ - 0.005, 0.018, zb - za - 0.005), angb_, mt_, 0, C_FURN)
            continue

        # Asset quality upgrade: replace blobby AI appliances & flat low-poly plant cards with real 3D scans!
        item_name = str(it.get("name", "")).lower()
        glb_str = str(it.get("glb", "")).lower()
        if "appliances" in item_name:
            # Replace melted Tripo counter lumps with crisp matte-black architectural espresso machine + brushed steel kettle!
            cx_a, cy_a = it["x"], it["y"]
            ang_a = math.radians(it.get("rot", 0))
            m_blk = pbr("arch_espresso_black", color=(0.035, 0.035, 0.04), rough=0.20, metal=0.65)
            m_chr = pbr("arch_espresso_chrome", color=(0.82, 0.83, 0.85), rough=0.14, metal=0.95)
            cuboid("arch_espresso_body", P(cx_a - 0.16, cy_a, 1.09), (0.26, 0.30, 0.36), ang_a, m_blk, 0, C_FURN)
            cuboid("arch_espresso_group", P(cx_a - 0.16, cy_a - 0.15, 1.15), (0.14, 0.08, 0.10), ang_a, m_chr, 0, C_FURN)
            cuboid("arch_kettle_body", P(cx_a + 0.18, cy_a, 1.03), (0.15, 0.15, 0.24), ang_a, m_blk, 0, C_FURN)
            cuboid("arch_kettle_lid", P(cx_a + 0.18, cy_a, 1.16), (0.13, 0.13, 0.02), ang_a, m_chr, 0, C_FURN)
            continue

        if any(pk in glb_str for pk in ("strelitzia", "monstera", "ficus")):
            ph_map = {"strelitzia": ("pachira_aquatica_01", 1.45), "monstera": ("calathea_orbifolia_01", 0.95), "ficus": ("pachira_aquatica_01", 1.55)}
            for pk, (ph_id, ph_h) in ph_map.items():
                if pk in glb_str:
                    it = {**it, "ph": ph_id, "fit": "height", "fit_size": ph_h, "decimate": 32000}
                    it.pop("glb", None)
                    break

        src = None
        if it.get("local_glb") and (IN / it["local_glb"]).exists():
            src = IN / it["local_glb"]
            it.setdefault("glb", it.get("name", Path(it["local_glb"]).stem))
        elif it.get("url"):
            try:
                src = fetch(it["url"], CACHE.parent / "gen3d" / (hashlib.md5(it["url"].encode()).hexdigest()[:16] + ".glb"))
                it.setdefault("glb", it.get("name", "gen"))
            except Exception as e:
                log("fetch model error", it.get("name"), e)
        elif it.get("ph"):
            try:
                src = ph_model(it["ph"], it.get("res", "1k"))
            except Exception as e:
                log("ph model error", it["ph"], e)
        elif (IN / it["glb"]).exists():
            src = IN / it["glb"]
        if src is None:
            continue
        it.setdefault("glb", it.get("ph", "x"))
        before = set(bpy.data.objects)
        imgs_before = set(bpy.data.images)
        bpy.ops.import_scene.gltf(filepath=str(src))
        new = [o for o in bpy.data.objects if o not in before]
        # Small props: smaller textures ("tex_max": 1024) so dozens of models do not eat up GPU memory
        if it.get("tex_max"):
            for im_ in set(bpy.data.images) - imgs_before:
                try:
                    w_i, h_i = im_.size
                    if max(w_i, h_i) > int(it["tex_max"]):
                        k_i = int(it["tex_max"]) / max(w_i, h_i)
                        im_.scale(max(1, int(w_i * k_i)), max(1, int(h_i * k_i)))
                except Exception as e:
                    log("tex_max", it.get("name"), e)
        # Remove junk objects from the model package (e.g. a ground plane): "drop": ["Plane"]
        for dn in it.get("drop", []):
            for o in [o for o in new if o.name.split(".")[0] == dn or o.name == dn]:
                new.remove(o)
                bpy.data.objects.remove(o, do_unlink=True)
        roots = [o for o in new if o.parent is None]
        for o in new:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            C_FURN.objects.link(o)
        if not roots or not any(o.type == "MESH" for o in new):
            continue
        root = roots[0] if len(roots) == 1 else None
        if root is None:
            root = bpy.data.objects.new(it["glb"], None)
            C_FURN.objects.link(root)
            for o in roots:
                o.parent = root

        def bbox():
            bpy.context.view_layer.update()
            pts = [o.matrix_world @ Vector(c) for o in new if o.type == "MESH" for c in o.bound_box]
            return (
                Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))),
                Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))),
            )

        if it.get("yaw"):
            root.matrix_world = Matrix.Rotation(math.radians(it["yaw"]), 4, "Z") @ root.matrix_world
            bpy.context.view_layer.update()
        if it.get("orient") in ("auto", "bed", "back"):
            arrs = []
            for o in new:
                if o.type != "MESH":
                    continue
                co = np.empty(len(o.data.vertices) * 3, np.float32)
                o.data.vertices.foreach_get("co", co)
                co = co.reshape(-1, 3)[:: max(1, len(o.data.vertices) // 60000)]
                m = np.array(o.matrix_world)
                arrs.append(co @ m[:3, :3].T + m[:3, 3])
            V = np.concatenate(arrs)
            ext = V.max(0) - V.min(0)
            c_xy = (V.max(0)[:2] + V.min(0)[:2]) / 2
            top = V[V[:, 2] >= np.percentile(V[:, 2], 90)]
            v = top[:, :2].mean(0) - c_xy
            flat_top = (top[:, 2].max() - top[:, 2].min()) < 0.04 * ext[2] + 0.005
            if not flat_top and np.linalg.norm(v) > 0.10 * max(ext[0], ext[1]):
                ang = math.atan2(v[1], v[0])
                turn = math.pi / 2 - ang
                q = round(turn / (math.pi / 2)) * (math.pi / 2)
                if abs(turn - q) < math.radians(12):
                    turn = q
                root.matrix_world = Matrix.Rotation(turn, 4, "Z") @ root.matrix_world
            elif it.get("orient") == "auto" and ext[1] > ext[0] * 1.15:
                root.matrix_world = Matrix.Rotation(math.pi / 2, 4, "Z") @ root.matrix_world
            bpy.context.view_layer.update()

        if it.get("fabric"):
            for o in new:
                for slot in getattr(o, "material_slots", []):
                    mt = slot.material
                    if not mt or not mt.use_nodes:
                        continue
                    b_ = next((n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if not b_:
                        continue
                    for lk in list(b_.inputs["Roughness"].links):
                        mt.node_tree.links.remove(lk)
                    b_.inputs["Roughness"].default_value = it.get("roughness", 0.9)
                    for lk in list(b_.inputs["Metallic"].links):
                        mt.node_tree.links.remove(lk)
                    b_.inputs["Metallic"].default_value = 0.0
                    for n_ in mt.node_tree.nodes:
                        if n_.type == "NORMAL_MAP":
                            n_.inputs["Strength"].default_value = it.get("normal", 0.35)
        if it.get("flat"):
            fc_ = it["flat"]
            for o in new:
                for slot in getattr(o, "material_slots", []):
                    mt = slot.material
                    if not mt or not mt.use_nodes:
                        continue
                    b_ = next((n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if not b_:
                        continue
                    for key_, val_ in (("Base Color", (*fc_.get("color", [0.9, 0.9, 0.9]), 1)), ("Roughness", fc_.get("roughness", 0.12)), ("Metallic", 0.0)):
                        for lk in list(b_.inputs[key_].links):
                            mt.node_tree.links.remove(lk)
                        b_.inputs[key_].default_value = val_
        if it.get("tint"):
            for o in new:
                for slot in getattr(o, "material_slots", []):
                    mt = slot.material
                    if not mt or not mt.use_nodes or mt.get("tinted"):
                        continue
                    b_ = next((n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if b_ and b_.inputs["Base Color"].is_linked:
                        src_ = b_.inputs["Base Color"].links[0].from_socket
                        mx_ = mt.node_tree.nodes.new("ShaderNodeMix")
                        mx_.data_type = "RGBA"
                        mx_.blend_type = "MULTIPLY"
                        mx_.inputs["Factor"].default_value = 1.0
                        mt.node_tree.links.new(src_, mx_.inputs[6])
                        mx_.inputs[7].default_value = (*it["tint"], 1)
                        mt.node_tree.links.new(mx_.outputs[2], b_.inputs["Base Color"])
                        mt["tinted"] = 1
        # Keep RTX 4060 8GB VRAM happy: decimate overly dense AI meshes to <= 45k tris
        cap_tris = min(int(it.get("decimate", 45000)), 50000)
        for o in new:
            if o.type == "MESH":
                nt_ = sum(len(f_.vertices) - 2 for f_ in o.data.polygons)
                if nt_ > cap_tris * 1.2:
                    dm = o.modifiers.new("dec", "DECIMATE")
                    dm.ratio = cap_tris / nt_

        mn, mx = bbox()
        if it.get("fit") in ("width", "depth", "height"):
            ax = {"width": 0, "depth": 1, "height": 2}[it["fit"]]
            k = it["fit_size"] / max((mx - mn)[ax], 1e-3)
            root.scale = (root.scale.x * k, root.scale.y * k, root.scale.z * k)
            mn, mx = bbox()
        if it.get("size"):
            dims = mx - mn
            w, dpt, hh = it["size"]
            sc = [w / max(dims.x, 1e-3), dpt / max(dims.y, 1e-3), (hh / max(dims.z, 1e-3)) if hh else 1.0]
            root.scale = (root.scale.x * sc[0], root.scale.y * sc[1], root.scale.z * sc[2])
            mn, mx = bbox()
        root.location -= Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
        # Draw closed curtains open into sleek side drapes so sunlight & Warsaw skyline pour through the glass!
        if "curtain" in str(it.get("glb", "")).lower():
            dims_c = mx - mn
            if dims_c.x >= dims_c.y:
                root.scale.x *= 0.22
                root.location.x += dims_c.x * 0.39
            else:
                root.scale.y *= 0.22
                root.location.y += dims_c.y * 0.39
        bpy.context.view_layer.update()
        pivot = bpy.data.objects.new("pivot_" + (it.get("name") or Path(it["glb"]).stem), None)
        C_FURN.objects.link(pivot)
        mw = root.matrix_world.copy()
        root.parent = pivot
        root.matrix_world = mw
        pivot.rotation_euler.z = math.radians(it.get("rot", 0))
        pivot.location = P(it["x"], it["y"], it.get("z", 0.0))
        if it.get("hang"):
            mn2, mx2 = bbox()
            pivot.location.z = H - (mx2.z - mn2.z) - 0.002
        if it.get("light_inside") or "floor-lamp" in str(it.get("glb", "")) or "table-lamp" in str(it.get("glb", "")):
            mn2, mx2 = bbox()
            lz = mn2.z + (mx2.z - mn2.z) * (0.3 if it.get("hang") else 0.82)
            lights_manifest.append({
                "id": f"lamp_{it.get('name') or Path(it['glb']).stem}_{len(lights_manifest)}",
                "group": "pendant" if it.get("hang") else "accent",
                "type": "point",
                "pos_bl": [round((mn2.x + mx2.x) / 2, 4), round((mn2.y + mx2.y) / 2, 4), round(lz, 4)],
                "intensity": 14.0 if it.get("hang") else 8.0,
                "kelvin": 2700,
            })
        if it.get("name") == "gen_table_setting":
            macro_target_bl = P(it["x"], it["y"], 0.85)
        # Add under-cabinet kitchen LED RectLight for kitchen runs!
        if "kitchen-" in str(it.get("glb", "")):
            kc = P(it["x"], it["y"], 1.44)
            lights_manifest.append({
                "id": f"led_{Path(it['glb']).stem}",
                "group": "kitchen_led",
                "type": "rect",
                "pos_bl": [round(kc.x, 4), round(kc.y, 4), round(kc.z, 4)],
                "width_m": 1.4,
                "height_m": 0.15,
                "intensity": 16.0,
                "kelvin": 3200,
            })
        pivot["item"] = json.dumps({k: it[k] for k in ("snap", "name", "snap_from", "z", "rot") if k in it})

    # Snap tabletop props to surface below
    def descendants(ob):
        out_ = [ob]
        for c in ob.children:
            out_ += descendants(c)
        return out_

    def obj_bbox(objs):
        bpy.context.view_layer.update()
        pts = [o.matrix_world @ Vector(c) for o in objs if o.type == "MESH" for c in o.bound_box]
        if not pts:
            return None
        return (
            Vector((min(q.x for q in pts), min(q.y for q in pts), min(q.z for q in pts))),
            Vector((max(q.x for q in pts), max(q.y for q in pts), max(q.z for q in pts))),
        )

    def ray_down(x, y, z0, skip):
        for o in skip:
            o.hide_set(True)
        bpy.context.view_layer.update()
        dg_ = bpy.context.evaluated_depsgraph_get()
        hit, loc, *_ = scene.ray_cast(dg_, Vector((x, y, z0)), Vector((0, 0, -1)))
        for o in skip:
            o.hide_set(False)
        return loc.z if hit else None

    for pv in [o for o in C_FURN.objects if o.name.startswith("pivot_")]:
        meta_ = json.loads(pv.get("item", "{}"))
        if not meta_.get("snap"):
            continue
        objs_ = descendants(pv)
        bb = obj_bbox(objs_)
        if not bb:
            continue
        cx_, cy_ = (bb[0].x + bb[1].x) / 2, (bb[0].y + bb[1].y) / 2
        z0_ = meta_.get("snap_from", (meta_["z"] + 0.5) if "z" in meta_ else H - 0.05)
        z_hit = ray_down(cx_, cy_, z0_, objs_)
        if z_hit is not None:
            pv.location.z += (z_hit + 0.001) - bb[0].z

# Downscale any oversized packed image > 2048px to protect RTX 4060 8GB VRAM
for img in bpy.data.images:
    try:
        w, h = img.size
        if max(w, h) > 2048:
            scale = 2048 / max(w, h)
            img.scale(max(1, int(w * scale)), max(1, int(h * scale)))
    except Exception:
        pass


def export_collection_glb(col: bpy.types.Collection, filepath: Path) -> bool:
    objs = list(col.all_objects)
    if not any(o.type == "MESH" for o in objs):
        return False
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(filepath),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_lights=False,
        export_cameras=False,
        export_image_format="JPEG",
        export_image_quality=88,
    )
    log(f"Exported {filepath.name}: {filepath.stat().st_size // 1024} KB ({len(objs)} objs)")
    return True


# Build 64-segment smooth curved 360° photographic Window View Backdrop Cylinder (r=45m, h=39.6m, centered at eye z=1.65m)
C_BACKDROP = make_col("shell_window_backdrop")
bm_bg = bmesh.new()
SEGS = 64
BG_R = 45.0
BG_Z0 = 1.65 - 19.8
BG_Z1 = 1.65 + 19.8
bot_v = []
top_v = []
for k in range(SEGS + 1):
    # Start angle so tile 0 center faces +Y (living room main windows in Blender!)
    ang = (2.0 * math.pi * k) / SEGS + math.pi * 0.25
    vx, vy = BG_R * math.cos(ang), BG_R * math.sin(ang)
    bot_v.append(bm_bg.verts.new((vx, vy, BG_Z0)))
    top_v.append(bm_bg.verts.new((vx, vy, BG_Z1)))
uv_bg = bm_bg.loops.layers.uv.new("UVMap")
for k in range(SEGS):
    # Winding order so normals point INWARD toward the apartment!
    f = bm_bg.faces.new((bot_v[k], top_v[k], top_v[k + 1], bot_v[k + 1]))
    # 4 seamlessly mirrored 90° panoramic tiles around 360° (16:9 aspect preserved 1:1!)
    def mirror_u(t_: float) -> float:
        s_ = t_ * 4.0
        q = int(math.floor(s_))
        frac = s_ - q
        return frac if (q % 2 == 0) else (1.0 - frac)
    u0 = mirror_u(k / SEGS)
    u1 = mirror_u((k + 1) / SEGS)
    uvs = [(u0, 0.0), (u0, 1.0), (u1, 1.0), (u1, 0.0)]
    for lp, uv_val in zip(f.loops, uvs):
        lp[uv_bg].uv = uv_val
me_bg = bpy.data.meshes.new("window_backdrop_cyl")
bm_bg.to_mesh(me_bg)
bm_bg.free()
me_bg.materials.append(M_WHITE)
link(bpy.data.objects.new("window_backdrop_cyl", me_bg), C_BACKDROP)

# Stage real Warsaw Window View panoramas if bundled in IN/window_views/
staged_window_views = {}
win_src_dir = IN / "window_views"
win_dst_dir = UE_TEX_DIR / "window_views" / APT_ID  # separate folder per apartment: the view from one address never overwrites another
win_dst_dir.mkdir(parents=True, exist_ok=True)
if win_src_dir.exists():
    for jpg in sorted(win_src_dir.glob("*.jpg")):
        dst_w = win_dst_dir / jpg.name
        shutil.copy2(jpg, dst_w)
        staged_window_views[jpg.stem] = str(dst_w)
    log(f"Staged real window views: {list(staged_window_views.keys())}")

modules = {}
for name, col in [
    ("shell_floor_wood", C_FLOOR_WOOD),
    ("shell_floor_bath", C_FLOOR_BATH),
    ("shell_floor_terrace", C_FLOOR_TERR),
    ("shell_walls", C_WALLS),
    ("shell_ceiling", C_CEIL),
    ("shell_trim", C_TRIM),
    ("shell_windows_frame", C_WIN_FRAME),
    ("shell_windows_glass", C_WIN_GLASS),
    ("shell_window_backdrop", C_BACKDROP),
    ("furniture", C_FURN),
]:
    fp = UE_APT_DIR / f"{name}.glb"
    if export_collection_glb(col, fp):
        modules[name] = str(fp)

exported_doors = []
for did, dcol, dinfo in C_DOORS:
    fp = UE_APT_DIR / "doors" / f"{did}.glb"
    if export_collection_glb(dcol, fp):
        dinfo["glb_abs"] = str(fp)
        exported_doors.append(dinfo)

# Compute floor wood bounding box in Blender coords for exact UE5 coordinate calibration
bpy.context.view_layer.update()
fpts = [floor_wood_ob.matrix_world @ Vector(c) for c in floor_wood_ob.bound_box]
floor_bbox = {
    "min": [round(min(p.x for p in fpts), 4), round(min(p.y for p in fpts), 4), round(min(p.z for p in fpts), 4)],
    "max": [round(max(p.x for p in fpts), 4), round(max(p.y for p in fpts), 4), round(max(p.z for p in fpts), 4)],
}

# Build cinematic camera list (in Blender coords)
cameras_manifest = []
for ec in EXTRA_CAMS:
    pos = P(*ec["pos"])
    tgt = P(*ec["target"])
    cameras_manifest.append({
        "name": ec["name"],
        "pos_bl": [round(pos.x, 4), round(pos.y, 4), round(pos.z, 4)],
        "target_bl": [round(tgt.x, 4), round(tgt.y, 4), round(tgt.z, 4)],
        "lens_mm": ec.get("lens", 24),
        "dof_macro": False,
    })
# Add signature Kora-style macro DoF shot on dining table setting!
if macro_target_bl is not None:
    mpos = macro_target_bl + Vector((-0.85, 0.45, 0.22))
    cameras_manifest.append({
        "name": "macro_table_detail",
        "pos_bl": [round(mpos.x, 4), round(mpos.y, 4), round(mpos.z, 4)],
        "target_bl": [round(macro_target_bl.x, 4), round(macro_target_bl.y, 4), round(macro_target_bl.z, 4)],
        "lens_mm": 65,
        "dof_macro": True,
    })

# Walk start: scene_style.walk_start (a point with a clear path ahead), otherwise the first camera or the living room centre
if SCENE_STYLE.get("walk_start"):
    ws_ = SCENE_STYLE["walk_start"]
    p_s, p_t = P(*ws_["pos"], 1.62), P(*ws_["target"], 1.4)
    spawn = {"pos_bl": [round(p_s.x, 4), round(p_s.y, 4), 1.62], "target_bl": [round(p_t.x, 4), round(p_t.y, 4), 1.4]}
elif cameras_manifest:
    c0 = cameras_manifest[0]
    spawn = {
        "pos_bl": [c0["pos_bl"][0], c0["pos_bl"][1], 1.62],
        "target_bl": c0["target_bl"],
    }
else:
    r0 = max((r for r in rooms if not r["outdoor"]), key=lambda r: r["computed_m2"])
    c0 = P(r0["centroid"][0], r0["centroid"][1], 1.62)
    spawn = {"pos_bl": [round(c0.x, 4), round(c0.y, 4), 1.62], "target_bl": [round(c0.x + 1.0, 4), round(c0.y, 4), 1.4]}

# Convert all indoor walkable floor rects into Blender meters for the walk's wall-sliding physics.
walk_rects_bl = []
for r_ in rooms:
    if r_.get("outdoor"):
        continue
    for x0_, y0_, x1_, y1_ in r_.get("floor_rects", []):
        p0 = P(x0_, y0_)
        p1 = P(x1_, y1_)
        walk_rects_bl.append([
            round(min(p0.x, p1.x), 3),
            round(min(p0.y, p1.y), 3),
            round(max(p0.x, p1.x), 3),
            round(max(p0.y, p1.y), 3),
        ])

# The walk map (walkthrough collisions) is computed separately by pipeline/walk_grid.py from the exported GLB modules.

manifest = {
    "apt_id": APT_ID,
    "mood": MOOD_ID,
    "source": plan.get("source", ""),
    "height_m": H,
    "size_m": [SX, SY],
    "floor_bbox_bl": floor_bbox,
    "walk_rects_bl": walk_rects_bl,
    "ue_apt_dir": str(UE_APT_DIR),
    "modules": modules,
    "doors": exported_doors,
    "lights": lights_manifest,
    "cameras": cameras_manifest,
    "spawn": spawn,
    "staged_textures": staged_textures,
    "window_views": staged_window_views,
    "rooms": [{"n": r["n"], "name": r["name"], "m2": r["computed_m2"], "outdoor": r["outdoor"]} for r in rooms],
}

(UE_APT_DIR / "scene_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
(OUT / "scene_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
log(f"DONE! Modular UE5 apartment exported to {UE_APT_DIR}")
