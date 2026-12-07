"""Captures authentic 1920x1080 UE 5.8 Lumen HWRT gallery stills from the LIVE running UE 5.8 -game instance.

Runs on the RTX 4060 PC via pc-blender while UnrealEditor.exe -game -RenderOffscreen is active.
Talks to local UE 5.8 RemoteControl (http://127.0.0.1:30010), moves ArchvizCineCam to each curated
angle, lets Lumen HWRT + TSR accumulate for 2.5s, triggers HighResShot, collects the PNGs from
Saved/Screenshots/, and copies them to PC_OUT_DIR (downloaded to Mac web/public/gallery/<apt>/).
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path

OUT = Path(os.environ.get("PC_OUT_DIR", "out"))
OUT.mkdir(parents=True, exist_ok=True)

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
APT_ID = argv[argv.index("--apt") + 1] if "--apt" in argv else "a27"

APT_DIR = Path(rf"C:\work\ue5\apartments\{APT_ID}")
ACTORS = json.loads((APT_DIR / "ue5_actors.json").read_text(encoding="utf-8"))
SHOT_DIRS = [
    Path(r"C:\work\ue5\ArchVizUE5\Saved\Screenshots\WindowsEditor"),
    Path(r"C:\work\ue5\ArchVizUE5\Saved\Screenshots\Windows"),
]
GAL_DIR = APT_DIR / "gallery"
GAL_DIR.mkdir(parents=True, exist_ok=True)

RC_BASE = "http://127.0.0.1:30010"


def rc(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        RC_BASE + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def rc_call(obj: str, fn: str, params: dict | None = None) -> dict:
    return rc("PUT", "/remote/object/call", {
        "objectPath": obj,
        "functionName": fn,
        "parameters": params or {},
        "generateTransaction": False,
    })


def rc_set(obj: str, prop: str, val) -> dict:
    return rc("PUT", "/remote/object/property", {
        "objectPath": obj,
        "propertyName": prop,
        "propertyValue": {prop: val},
        "access": "WRITE_ACCESS",
    })


def all_shots() -> set[Path]:
    s = set()
    root = Path(r"C:\work\ue5\ArchVizUE5\Saved\Screenshots")
    if root.exists():
        for p in root.rglob("*.png"):
            s.add(p)
    return s


def take_shot(cine_path: str, out_name: str, wait_settle: float = 2.6) -> Path | None:
    before = all_shots()
    time.sleep(wait_settle)
    stem = Path(out_name).stem
    rc_call(
        "/Script/FunctionalTesting.Default__AutomationBlueprintFunctionLibrary",
        "TakeHighResScreenshot",
        {
            "ResX": 1920,
            "ResY": 1080,
            "Filename": stem,
            "Camera": cine_path,
            "bMaskEnabled": False,
            "bCaptureHDR": False,
        },
    )
    deadline = time.time() + 14.0
    found = None
    while time.time() < deadline:
        after = all_shots() - before
        # Also match existing overwritten file with same stem modified recently
        if not after:
            root = Path(r"C:\work\ue5\ArchVizUE5\Saved\Screenshots")
            if root.exists():
                for p in root.rglob(f"*{stem}*.png"):
                    if time.time() - p.stat().st_mtime < 15.0:
                        after.add(p)
        if after:
            cand = sorted(after, key=lambda p: p.stat().st_mtime)[-1]
            sz1 = cand.stat().st_size
            time.sleep(0.4)
            sz2 = cand.stat().st_size
            if sz2 > 15000 and sz1 == sz2:
                found = cand
                break
        time.sleep(0.25)
    if not found:
        print(f"[gallery] WARNING: TakeHighResScreenshot timed out for {out_name}", flush=True)
        return None
    dst_pc = GAL_DIR / out_name
    dst_out = OUT / out_name
    shutil.copy2(found, dst_pc)
    shutil.copy2(found, dst_out)
    print(f"[gallery] Captured {out_name} ({dst_out.stat().st_size // 1024} KB) from {found}", flush=True)
    return dst_out


def main() -> None:
    info = rc("GET", "/remote/info")
    print(f"[gallery] RemoteControl alive, {len(info.get('Routes', []))} routes", flush=True)

    map_path = ACTORS["map_path"]
    map_name = map_path.split("/")[-1]
    prefix = f"{map_path}.{map_name}:PersistentLevel"
    pc_path = f"{prefix}.PlayerController_0"
    pawn_path = f"{prefix}.DefaultPawn_0"
    cine_path = ACTORS["actors"]["cine_cam"]
    cine_comp = ACTORS["actors"]["cine_cam_component"]

    # Switch view target to ArchvizCineCam
    rc_call(pc_path, "SetViewTargetWithBlend", {"NewViewTarget": cine_path, "BlendTime": 0.0})

    wanted = [
        "hero_living",
        "hero_kitchen",
        "match_dining",
        "match_sofa",
        "hero_bed",
        "hero_bath_a",
        "macro_table_detail",
    ]
    cams_by_name = {c["name"]: c for c in ACTORS.get("cameras", [])}
    cams = [cams_by_name[n] for n in wanted if n in cams_by_name]

    def set_cam(c: dict):
        rc_call(cine_path, "K2_SetActorLocationAndRotation", {
            "NewLocation": {"X": c["location"][0], "Y": c["location"][1], "Z": c["location"][2]},
            "NewRotation": {"Pitch": c["rotation"][0], "Yaw": c["rotation"][1], "Roll": 0.0},
            "bSweep": False,
            "bTeleport": True,
        })
        rc_set(cine_comp, "CurrentFocalLength", max(18.0, float(c["lens_mm"])))
        rc_set(cine_comp, "CurrentAperture", float(c.get("aperture", 5.6)))
        if c.get("dof_macro"):
            try:
                rc_set(cine_comp, "FocusSettings", {
                    "FocusMethod": "Manual",
                    "ManualFocusDistance": float(c.get("focus_distance_cm", 110.0)),
                })
            except Exception:
                pass

    # Capture standard daylight shots
    for idx, c in enumerate(cams, 1):
        set_cam(c)
        take_shot(cine_path, f"{idx:02d}_{c['name']}.png", wait_settle=3.0 if idx == 1 else 2.2)

    # Bonus shot 8: Golden Sunset on hero_living
    if "hero_living" in cams_by_name:
        set_cam(cams_by_name["hero_living"])
        rc_call(ACTORS["actors"]["sun"], "K2_SetActorRotation", {
            "NewRotation": {"Pitch": -7.5, "Yaw": 232.0, "Roll": 0.0},
            "bTeleportPhysics": True,
        })
        rc_call(ACTORS["actors"]["sun_component"], "SetTemperature", {"NewTemperature": 2700.0})
        take_shot(cine_path, "08_golden_sunset_lumen.png", wait_settle=2.8)

        # Restore daylight + Bonus shot 9: Smoked Walnut + Sage Mist live material swap!
        rc_call(ACTORS["actors"]["sun"], "K2_SetActorRotation", {
            "NewRotation": {"Pitch": -32.0, "Yaw": 148.0, "Roll": 0.0},
            "bTeleportPhysics": True,
        })
        rc_call(ACTORS["actors"]["sun_component"], "SetTemperature", {"NewTemperature": 5700.0})
        walnut_mi = next(p["mi_path"] for p in ACTORS["floor_presets"] if p["id"] == "walnut_dark")
        sage_mi = next(p["mi_path"] for p in ACTORS["wall_presets"] if p["id"] == "sage_mist")
        for fc in ACTORS["actors"]["floor_wood_components"]:
            rc_call(fc, "SetMaterial", {"ElementIndex": 0, "Material": walnut_mi})
        for wc in ACTORS["actors"]["walls_components"]:
            rc_call(wc, "SetMaterial", {"ElementIndex": 0, "Material": sage_mi})
        take_shot(cine_path, "09_walnut_sage_swap.png", wait_settle=2.6)

        # Restore default mood finishes
        def_f = next(p["mi_path"] for p in ACTORS["floor_presets"] if p["id"] == ACTORS["default_floor"])
        def_w = next(p["mi_path"] for p in ACTORS["wall_presets"] if p["id"] == ACTORS["default_wall"])
        for fc in ACTORS["actors"]["floor_wood_components"]:
            rc_call(fc, "SetMaterial", {"ElementIndex": 0, "Material": def_f})
        for wc in ACTORS["actors"]["walls_components"]:
            rc_call(wc, "SetMaterial", {"ElementIndex": 0, "Material": def_w})

    # Return camera to DefaultPawn so user starts in interactive walkthrough!
    rc_call(pc_path, "SetViewTargetWithBlend", {"NewViewTarget": pawn_path, "BlendTime": 0.0})
    print("[gallery] DONE! Restored DefaultPawn view target.", flush=True)
    log_p = Path(r"C:\work\ue5\logs\ue5_game.log")
    if log_p.exists():
        for line in log_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if any(k in line for k in ("30010", "HttpServer", "RemoteControl", "WebRemote")):
                print("[ue-rc-log]", line, flush=True)


if __name__ == "__main__":
    main()
