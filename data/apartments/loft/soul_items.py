"""Lived-in props for the sample apartment: appends items from props/props_manifest.json to furniture.json.
Run after editing the list:  python3 data/apartments/loft/soul_items.py
Every item gets "group": "soul"; the script first removes old items of that group, so it is safe to run repeatedly.
Coordinates as in furniture.json (metres on the plan); "on" = height of the surface the prop should drop onto.
"""
import json
from pathlib import Path

D = Path(__file__).resolve().parent
man = {m["name"]: m for m in json.loads((D / "props/props_manifest.json").read_text())["models"]}
fj = D / "furniture.json"
data = json.loads(fj.read_text())
data["items"] = [it for it in data["items"] if it.get("group") != "soul" and it.get("name") not in ("living_rug",)]


def prop(model, x, y, rot=0, on=None, size=None, axis=None, name=None, **kw):
    m = man[model]
    rs = m.get("real_size_m") or {}
    ax = axis or rs.get("axis", "width")
    val = size or rs.get("value")
    dx, dy, _ = m["dims_m"]
    yaw = kw.get("yaw", 0)
    if ax == "width":  # longest horizontal side
        fit = "width" if (dx >= dy) == (abs(yaw) % 180 != 90) else "depth"
    else:
        fit = ax
    it = {"local_glb": m["file"], "name": name or f"soul_{model}", "group": "soul", "x": x, "y": y, "rot": rot,
          "fit": fit, "fit_size": val, "decimate": kw.pop("decimate", 12000), "tex_max": kw.pop("tex_max", 1024)}
    if on is not None:
        it.update({"z": on, "snap": True, "snap_from": on + 0.55})
    it.update(kw)
    data["items"].append(it)


def ph(asset, x, y, h, rot=0, on=None, name=None, **kw):
    it = {"ph": asset, "name": name or f"soul_ph_{asset}", "group": "soul", "x": x, "y": y, "rot": rot, "fit": "height", "fit_size": h, "decimate": kw.pop("decimate", 12000)}
    if on is not None:
        it.update({"z": on, "snap": True, "snap_from": on + 0.55})
    it.update(kw)
    data["items"].append(it)


def art(name, img, x, y, z, w, h, rot):
    data["items"].append({"primitive": "art", "name": name, "group": "soul", "x": x, "y": y, "z": z, "rot": rot, "size": [w, h], "mat_border": False, "image": f"props/art/{img}_crop.jpg"})


# --- living room ---------------------------------------------------------------------------------------------------
prop("rug_boho_arches", 7.0, 5.35, rot=90, size=3.6, z=0.004, decimate=2000, tex_max=2048)
prop("book_stack_white", 7.12, 5.57, rot=20, on=0.30)  # moved with the coffee table, +11 cm from the sofa
prop("coffee_cup_white", 7.44, 5.77, rot=40, on=0.30)
prop("tv_remote", 7.3, 5.41, rot=70, on=0.30, axis="height", size=0.14)
prop("vase_wheat_branches", 5.78, 6.84, rot=0, on=0.42, decimate=20000)
ph("decorative_book_set_01", 6.75, 6.86, 0.2, rot=0, on=0.42, fit="width", fit_size=0.6)
prop("coffee_table_books", 7.6, 6.82, rot=8, on=0.42)
prop("sculpture_gold_abstract", 7.95, 6.84, rot=30, on=0.42, decimate=20000)
prop("side_table_marble", 5.2, 4.42)
prop("coffee_cup_black", 5.2, 4.42, on=0.44)
prop("floor_lamp_slim", 5.3, 3.88, rot=160)
prop("speaker_floor", 8.315, 6.86, name="soul_speaker_r")  # past the end of the sideboard (x=8.175), not inside it
art("art_dining_gold_screen", "art_dining_large", 6.9, 0.765, 1.56, 2.7, 1.27, 0)
# --- dining and kitchen --------------------------------------------------------------------------------------
prop("fruit_bowl", 7.78, 2.36, rot=30, on=0.76)
prop("espresso_machine", 3.84, 2.88, rot=0, on=0.90, decimate=30000)
prop("coffee_cup_black", 4.05, 3.12, rot=120, on=0.90, name="soul_cup_kitchen")
prop("basil_pot", 3.74, 5.1, on=0.90, size=0.24, axis="height")
# --- hallway ----------------------------------------------------------------------------------------------
prop("key_tray_ceramic", 2.2, 6.85, rot=0, on=0.84)
prop("keys", 2.2, 6.85, rot=30, on=0.84)
prop("coat_rack_stand", 1.22, 5.72)
prop("high_heels_pair", 3.18, 5.62, rot=80)
art("art_hall_fuji_a", "art_hall_pair_a", 1.72, 7.085, 1.5, 0.74, 0.5, 180)
art("art_hall_fuji_b", "art_hall_pair_b", 2.62, 7.085, 1.5, 0.74, 0.5, 180)
# --- bedroom -----------------------------------------------------------------------------------------------
prop("alarm_clock_digital", 6.1, 10.24, rot=200, on=0.5)
prop("glasses_round", 8.3, 10.24, rot=30, on=0.5)
prop("coffee_cup_white", 8.56, 10.26, rot=10, on=0.5, name="soul_cup_bed")
prop("folded_blankets_stack", 6.82, 8.15, rot=90, on=0.42, size=0.36)
prop("vase_blossom_black", 6.25, 7.46, on=0.42, decimate=30000)
prop("sculpture_figure8", 8.08, 7.46, rot=20, on=0.42)
prop("house_slippers", 5.98, 9.25, rot=95)
# --- bathrooms ------------------------------------------------------------------------------------------------
prop("towels_folded_terracotta", 3.05, 7.52, rot=0, on=0.82, size=0.36)
prop("lavender_vase", 1.98, 7.44, on=0.82, size=0.34, decimate=20000)
prop("candle_black_jar", 2.14, 7.62, on=0.82)
prop("bath_mat", 2.55, 8.2, rot=90, size=0.85, z=0.004, decimate=1500)
prop("candle_black_jar", 3.08, 3.3, on=0.82, name="soul_candle_wc")
ph("ceramic_vase_02", 3.1, 2.52, 0.2, on=0.82)
# --- loggia --------------------------------------------------------------------------------------------------
prop("outdoor_table_monti", 10.35, 2.85)
prop("tea_set_tray_black", 10.35, 2.85, rot=30, on=0.28)
prop("lantern_black", 9.95, 1.5)

# --- Poly Haven (CC0) -----------------------------------------------------------------------------------------
ph("wooden_cutting_board", 3.93, 3.42, 0.04, rot=95, on=0.90)
ph("croissant", 3.9, 3.38, 0.06, rot=40, on=0.90, name="soul_ph_croissant_a")
ph("croissant", 3.98, 3.5, 0.06, rot=140, on=0.90, name="soul_ph_croissant_b")
ph("lemon", 4.06, 3.62, 0.075, on=0.90, name="soul_ph_lemon_a")
ph("lemon", 3.99, 3.68, 0.075, rot=70, on=0.90, name="soul_ph_lemon_b")
ph("wine_bottles_01", 3.72, 3.24, 0.32, rot=90, on=0.90, drop=["wine_bottles_01_champagne", "wine_bottles_01_burgundy"])  # 2 of the 4 bottles intersected the espresso machine
ph("standing_picture_frame_01", 5.83, 10.3, 0.2, rot=200, on=0.5)
ph("throw_pillows_01", 7.6, 8.15, 0.34, rot=10, on=0.42)
ph("potted_plant_02", 8.74, 1.8, 1.15, rot=60, name="soul_ph_plant_dining")  # leaves stay clear of the curtain
ph("potted_plant_01", 9.12, 9.94, 1.45, rot=120, name="soul_ph_plant_bed", decimate=30000)  # in the corner by the window, not inside the column
ph("ceramic_vase_01", 6.55, 7.46, 0.36, on=0.42)
ph("ceramic_vase_03", 1.915, 6.95, 0.6, name="soul_ph_vase_hall")  # in the console niche between the side panel and the body
ph("chess_set", 6.75, 2.42, 0.07, rot=0, on=0.76)

fj.write_text(json.dumps(data, indent=1, ensure_ascii=False))
print(len([i for i in data["items"] if i.get("group") == "soul"]), "soul items; total", len(data["items"]))
