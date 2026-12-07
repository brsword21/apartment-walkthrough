"""Downloads models from Sketchfab through the blender_mcp add-on in the running Blender on the PC (the API key lives there)
and saves each one as a separate GLB. Run ON THE PC through pc-blender:

  pc-blender run -o data/apartments/<apt>/props/glb pipeline/sketchfab_fetch.py -- --items '[{"name":"espresso","uid":"..."}]'

Output in PC_OUT_DIR: <name>.glb + fetch_report.json (dimensions in metres, triangle count, errors).
The script only talks to the 127.0.0.1:9876 socket; the running Blender does the import and export.
"""
import json
import os
import socket
import sys
from pathlib import Path

OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
OUT.mkdir(parents=True, exist_ok=True)
argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
ITEMS = json.loads(argv[argv.index("--items") + 1]) if "--items" in argv else json.loads((Path(os.environ.get("PC_IN_DIR", ".")) / "items.json").read_text(encoding="utf-8"))


def call(typ, params, timeout=420):
    s = socket.create_connection(("127.0.0.1", 9876), timeout=10)
    s.settimeout(timeout)
    s.sendall(json.dumps({"type": typ, "params": params}).encode())
    buf = b""
    while True:
        ch = s.recv(1 << 16)
        if not ch:
            break
        buf += ch
        try:
            return json.loads(buf.decode())
        except Exception:
            continue
    return {"status": "error", "message": buf.decode(errors="replace")[:500]}


EXPORT = r'''
import bpy, json
from mathutils import Vector
names = json.loads(%r)
objs = [bpy.data.objects[n] for n in names if n in bpy.data.objects]
all_ = set(objs)
for o in list(objs):
    all_.update(o.children_recursive)
bpy.ops.object.select_all(action="DESELECT")
pts, tris = [], 0
dg = bpy.context.evaluated_depsgraph_get()
for o in all_:
    o.hide_set(False); o.select_set(True)
    if o.type == "MESH":
        pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
        tris += sum(len(p.vertices) - 2 for p in o.data.polygons)
dims = [round(max(p[i] for p in pts) - min(p[i] for p in pts), 4) for i in range(3)] if pts else [0, 0, 0]
bpy.ops.export_scene.gltf(filepath=%r, export_format="GLB", use_selection=True, export_apply=True, export_cameras=False, export_lights=False, export_animations=False, export_image_format="JPEG", export_image_quality=88)
for o in list(all_):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
print(json.dumps({"dims_m": dims, "tris": tris}))
'''

report = []
for it in ITEMS:
    name, uid = it["name"], it["uid"]
    dest = OUT / f"{name}.glb"
    rec = {"name": name, "uid": uid}
    try:
        r = call("download_sketchfab_model", {"uid": uid})
        res = r.get("result", {}) if isinstance(r.get("result"), dict) else {}
        if r.get("status") != "success" or res.get("error") or not res.get("imported_objects"):
            rec["error"] = str(res.get("error") or r.get("message") or r)[:300]
        else:
            code = EXPORT % (json.dumps(res["imported_objects"]), str(dest))
            e = call("execute_code", {"code": code})
            out_txt = (e.get("result") or {}).get("result", "") if isinstance(e.get("result"), dict) else ""
            try:
                rec.update(json.loads(out_txt.strip().splitlines()[-1]))
                rec["kb"] = dest.stat().st_size // 1024
            except Exception:
                rec["error"] = "export: " + str(e)[:300]
    except Exception as ex:
        rec["error"] = repr(ex)[:300]
    print("[sketchfab]", json.dumps(rec), flush=True)
    report.append(rec)
(OUT / "fetch_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
