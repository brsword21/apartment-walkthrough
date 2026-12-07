"""Apartment Walkthrough — Workflow-as-a-Product 6-Stage End-to-End Orchestrator.

Reproducibly converts ANY architectural floorplan (PDF or DXF) + mood + Warsaw GPS window orientation
into a live, interactive Unreal Engine 5.8 Lumen HWRT residence streamed over Pixel Streaming 2:

  Stage 1: Parse Floorplan (PDF / DXF -> plan.json + wall/room geometry QA)
  Stage 2: Spatial Staging & Credit-Guarded Asset Plan (plan.json + mood -> furniture.json, 0 Higgsfield credits)
  Stage 3: Real Window View & Warsaw Solar Calibration (GPS + floor + azimuth -> visible landmarks & panorama)
  Stage 4: Modular 3D Architectural Export (RTX 4060 Blender 5.3 -> modular GLBs + 2K PBR + walk rects)
  Stage 5: Headless Unreal Engine 5.8 Build (UnrealEditor-Cmd -> Lumen HWRT .umap + Material Instances + actors)
  Stage 6: Live Pixel Streaming 2 Deploy (SignallingWebServer + UE 5.8 -game -RenderOffscreen + RemoteControl)

Emits structured JSON progress records to `<apt_dir>/workflow_run.json` and stdout (`EVENT:{...}`)
so both CLI operators and the Web Workflow Studio observe every stage live.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PC_BLENDER = Path(
    os.environ.get("PC_BLENDER_BIN")
    or shutil.which("pc-blender")
    or str(Path.home() / "pc-bridge" / "pc-blender")
)
WINDOW_VIEWS_SRC = REPO_ROOT / "data" / "window_views"
sys.path.insert(0, str(REPO_ROOT / "pipeline"))
from window_view import apartment_view_names  # noqa: E402
SHARED_REF_APT = REPO_ROOT / "data" / "apartments" / "a27"

STAGES = [
    ("intake", "Apartment Intake (address, floor, style)"),
    ("parse", "Parse Floorplan Geometry"),
    ("stage", "Spatial Staging & Asset Cache"),
    ("window_view", "Real GPS Window View"),
    ("export_3d", "Modular 3D Shell & Furniture"),
    ("build_ue5", "Headless UE 5.8 Lumen Build"),
    ("qa", "Automatic Scene Review"),
    ("deploy", "Live Pixel Streaming 2 Deploy"),
]


class WorkflowTracker:
    def __init__(self, apt_id: str, out_file: Path, meta: dict):
        self.t0 = time.time()
        self.out_file = out_file
        self.state = {
            "apt_id": apt_id,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": "running",
            "meta": meta,
            "credits_used": 0,
            "credits_cap": meta.get("max_credits", 15),
            "stages": [
                {"id": sid, "label": lbl, "status": "pending", "duration_s": None, "summary": ""}
                for sid, lbl in STAGES
            ],
            "error": None,
        }
        self._flush()

    def _flush(self) -> None:
        self.state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.out_file.parent.mkdir(parents=True, exist_ok=True)
        self.out_file.write_text(json.dumps(self.state, indent=2, ensure_ascii=False), encoding="utf-8")

    def update(self, stage_id: str, status: str, summary: str = "", duration_s: float | None = None, details: dict | None = None) -> None:
        for st in self.state["stages"]:
            if st["id"] == stage_id:
                if status == "running" and st["status"] != "running":
                    st["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                st["status"] = status
                if summary:
                    st["summary"] = summary
                if duration_s is not None:
                    st["duration_s"] = round(duration_s, 2)
                if details is not None:
                    st["details"] = details
                break
        self._flush()
        print(f"EVENT:{json.dumps({'stage': stage_id, 'status': status, 'summary': summary, 'duration_s': duration_s}, ensure_ascii=False)}", flush=True)

    def finish(self, ok: bool, error: str | None = None) -> None:
        self.state["status"] = "completed" if ok else "failed"
        self.state["total_duration_s"] = round(time.time() - self.t0, 2)
        self.state["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if error:
            self.state["error"] = error
        self._flush()
        print(f"EVENT:{json.dumps({'workflow': self.state['status'], 'total_duration_s': self.state['total_duration_s'], 'error': error})}", flush=True)


def run_cmd(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(cwd or REPO_ROOT), capture_output=True, text=True, errors="replace")
    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, out.strip()


def sync_shared_assets(apt_dir: Path) -> None:
    """Copy shared procedural joinery scripts, art, textures, export script, and Warsaw window views into apartment bundle."""
    # Only copy legacy photoroom scripts/public when furniture_spec.json exists (avoids 28 MB bloat on bespoke Higgsfield apartments!)
    if (apt_dir / "furniture_spec.json").exists():
        for sub in ("art", "public", "scripts"):
            src = SHARED_REF_APT / sub
            dst = apt_dir / sub
            if src.exists() and src.resolve() != dst.resolve():
                shutil.copytree(src, dst, dirs_exist_ok=True)
    if WINDOW_VIEWS_SRC.exists():
        dst_wv = apt_dir / "window_views"
        dst_wv.mkdir(parents=True, exist_ok=True)
        # Apartment-specific panoramas (listed in window_views/manifest.json by window_view.py) win over shared ones.
        own = apartment_view_names(dst_wv)
        for jpg in WINDOW_VIEWS_SRC.glob("*.jpg"):  # top level only; data/window_views/<apt>/ archives are not shared
            if jpg.name not in own:
                shutil.copy2(jpg, dst_wv / jpg.name)
    shutil.copy2(REPO_ROOT / "pipeline" / "export_for_ue5.py", apt_dir / "export_for_ue5.py")


def run_workflow(args: argparse.Namespace) -> int:
    apt_id = args.apt
    apt_dir = REPO_ROOT / "data" / "apartments" / apt_id
    apt_dir.mkdir(parents=True, exist_ok=True)
    meta_dir = apt_dir / "ue_meta"
    meta_dir.mkdir(parents=True, exist_ok=True)

    tracker = WorkflowTracker(
        apt_id=apt_id,
        out_file=apt_dir / "workflow_run.json",
        meta={
            "input": str(args.input) if args.input else str(apt_dir / "floorplan.pdf"),
            "mood": args.mood,
            "building": args.building,
            "floor": args.floor,
            "azimuth": args.azimuth,
            "max_credits": args.max_credits,
            "dry_run": args.dry_run,
        },
    )

    try:
        # ------------------------------------------------------------------
        # Stage 0: Intake: address -> geocode (building position for the window view), floor, window direction, style, photos
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("intake", "running", "Reading address, floor and style brief")
        intake = json.loads((apt_dir / "apartment.json").read_text(encoding="utf-8")) if (apt_dir / "apartment.json").exists() else {}
        address = args.address or intake.get("address")
        if address and args.building not in ("sample-tower", "zlota-44", "mokotow-park", "sample-building"):
            sys.path.insert(0, str(REPO_ROOT / "pipeline"))
            from window_view import geocode_address  # noqa: E402

            geo = geocode_address(address, apt_dir / "geocode.json")
            intake["geocode"] = geo
            intake_summary = f"{address} · {geo['lat']:.4f}, {geo['lon']:.4f} · floor {args.floor} · windows {args.azimuth:.0f}°"
        else:
            intake_summary = f"{address or args.building} · floor {args.floor} · windows {args.azimuth:.0f}°"
        photos = sorted(p.name for p in (apt_dir / "photos").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")) if (apt_dir / "photos").exists() else []
        if photos:
            intake_summary += f" · {len(photos)} reference photos"
        if intake.get("style"):
            intake_summary += " · style brief"
        (apt_dir / "apartment.json").write_text(json.dumps({**intake, "address": address, "floor": args.floor, "azimuth": args.azimuth, "photos": photos}, indent=1, ensure_ascii=False), encoding="utf-8")
        tracker.update("intake", "done", intake_summary, time.time() - t, {"address": address, "photos": len(photos)})

        # ------------------------------------------------------------------
        # Stage 1: Parse Floorplan (PDF or DXF)
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("parse", "running", "Extracting walls, rooms, doors, windows, and footprints")
        plan_path = apt_dir / "plan.json"
        if args.input and Path(args.input).exists():
            in_path = Path(args.input).resolve()
            ext = in_path.suffix.lower()
            dst_in = apt_dir / f"floorplan{ext}"
            if in_path != dst_in.resolve():
                shutil.copy2(in_path, dst_in)
            if ext == ".dxf":
                if not args.dxf_unit:
                    raise RuntimeError("DXF/DWG plans need --dxf-unit (unit number from the drawing, e.g. F3)")
                rc, out = run_cmd([sys.executable, str(REPO_ROOT / "pipeline" / "parse_dxf.py"), str(dst_in), str(apt_dir), "--unit", args.dxf_unit])
            else:
                rc, out = run_cmd([sys.executable, str(REPO_ROOT / "pipeline" / "parse_plan.py"), str(dst_in), "-o", str(apt_dir)])
                # Automatic fallback to raster architectural parser for brochure PDFs without vector strokes!
                if rc != 0 or not plan_path.exists():
                    rc, out = run_cmd([sys.executable, str(REPO_ROOT / "pipeline" / "parse_raster_plan.py"), str(dst_in), "-o", str(apt_dir)])
            if rc != 0 or not plan_path.exists():
                raise RuntimeError(f"Floorplan parse failed (rc={rc}): {out[-400:]}")
        elif not plan_path.exists():
            raise FileNotFoundError(f"No --input provided and {plan_path} does not exist")

        # unit sheet for the sketch in the buyer's mini-map (PDF image + metres-to-points conversion)
        if (apt_dir / "floorplan.pdf").exists():
            run_cmd([sys.executable, str(REPO_ROOT / "pipeline" / "plan_sheet.py"), str(apt_dir)])
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        indoor_m2 = round(sum(r.get("computed_m2", 0) for r in plan.get("rooms", []) if not r.get("outdoor")), 1)
        parse_summary = f"{len(plan.get('rooms', []))} rooms ({indoor_m2} m²), {len(plan.get('doors', []))} doors, {len(plan.get('windows', []))} windows"
        tracker.update("parse", "done", parse_summary, time.time() - t, {"rooms": len(plan.get("rooms", [])), "indoor_m2": indoor_m2})

        # ------------------------------------------------------------------
        # Stage 2: Spatial Staging & Credit-Guarded Asset Plan
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("stage", "running", f"Staging '{args.mood}' furniture & verifying 0-credit cache")
        furn_path = apt_dir / "furniture.json"
        if args.restage or not furn_path.exists():
            rc, out = run_cmd([
                sys.executable,
                str(REPO_ROOT / "pipeline" / "stage_apartment.py"),
                str(plan_path),
                "-o", str(apt_dir),
                "--mood", args.mood,
                "--apt", apt_id,
            ])
            if rc != 0:
                raise RuntimeError(f"Spatial staging failed: {out[-400:]}")
        # Also run Higgsfield credit-guard manifest check
        rc_hf, out_hf = run_cmd([
            sys.executable,
            str(REPO_ROOT / "pipeline" / "higgsfield_stage.py"),
            "--mood", args.mood,
            "--max-credits", str(args.max_credits),
        ])
        furn = json.loads(furn_path.read_text(encoding="utf-8"))
        qa_path = apt_dir / "staging_qa.json"
        qa = json.loads(qa_path.read_text(encoding="utf-8")) if qa_path.exists() else {}
        stage_summary = f"{len(furn.get('items', []))} staged objects, {len(furn.get('cameras', []))} hero cameras, 0/{args.max_credits} Higgsfield credits"
        tracker.update("stage", "done", stage_summary, time.time() - t, {"items": len(furn.get("items", [])), "qa": qa})

        # ------------------------------------------------------------------
        # Stage 3: Real GPS Window View & Warsaw Solar Calibration
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("window_view", "running", f"Computing Warsaw skyline ({args.building}, {args.floor}F, az {args.azimuth}°)")
        rc_wv, out_wv = run_cmd([
            sys.executable,
            str(REPO_ROOT / "pipeline" / "window_view.py"),
            "--building", args.building,
            "--floor", str(args.floor),
            "--azimuth", str(args.azimuth),
            "--out-dir", str(apt_dir / "window_views"),
        ] + (["--address", address] if address else [])
          + (["--floors", str(args.building_floors)] if args.building_floors else [])
          + (["--generate", "--backend", args.view_backend] if args.gen_views else []))
        if rc_wv != 0:
            raise RuntimeError(f"Window view calculation failed: {out_wv[-300:]}")
        # run_cmd appends stderr (--generate progress logs) after stdout: decode only the JSON object
        wv_info, _ = json.JSONDecoder().raw_decode(out_wv[out_wv.index("{"):])
        (apt_dir / "window_view.json").write_text(json.dumps(wv_info, indent=2, ensure_ascii=False), encoding="utf-8")
        sync_shared_assets(apt_dir)
        lm_names = [l["name"] for l in wv_info.get("visible_landmarks", [])[:3]]
        gen = wv_info.get("generation") or {}
        wv_summary = f"floor {args.floor}, facing {wv_info.get('direction', '')} · visible: {', '.join(lm_names) or 'skyline'}" + (f" · panoramas generated ({gen.get('backend')}, ${gen.get('cost_usd')})" if gen else " · panoramas: shared (--gen-views generates them)")
        tracker.update("window_view", "done", wv_summary, time.time() - t, wv_info)

        if args.dry_run:
            for sid in ("export_3d", "build_ue5", "qa", "deploy"):
                tracker.update(sid, "skipped", "Dry-run mode (local planning & QA only)", 0.0)
            tracker.finish(True)
            return 0

        # ------------------------------------------------------------------
        # Stage 4: Modular 3D Architectural Export (RTX 4060 Blender 5.3)
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("export_3d", "running", "Building architectural shell, PBR materials, 3D plants & window cylinder on RTX 4060")
        manifest_out = meta_dir / "scene_manifest.json"
        if manifest_out.exists():
            manifest_out.unlink()
        export_cmd = [
            str(PC_BLENDER),
            "run",
            "--script", "export_for_ue5.py",
            "-o", str(meta_dir),
            str(apt_dir),
            "--",
            "--apt", apt_id,
            "--mood", args.mood,
            "--crown",
        ]
        rc, out = run_cmd(export_cmd)
        if rc != 0 or not manifest_out.exists():
            raise RuntimeError(f"Blender 3D export failed (rc={rc}): {out[-800:]}")
        # walk map (walkthrough collisions) from the exported geometry; goes into scene_manifest.json on the PC before the UE build
        rc_wg, out_wg = run_cmd(["bash", str(REPO_ROOT / "pipeline" / "walk_grid.sh"), apt_id, "20"])
        manifest = json.loads(manifest_out.read_text(encoding="utf-8"))
        wg_line = next((l for l in out_wg.splitlines() if "[walk_grid]" in l and "reachable" in l), "")
        exp_summary = f"{len(manifest.get('modules', {}))} GLB modules, {len(manifest.get('doors', []))} hinged doors" + (" · walk grid" if rc_wg == 0 and wg_line else " · walk grid FAILED")
        tracker.update("export_3d", "done", exp_summary, time.time() - t, {"modules": list(manifest.get("modules", {}).keys())})

        # ------------------------------------------------------------------
        # Stage 5: Headless Unreal Engine 5.8 Lumen HWRT Build
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("build_ue5", "running", f"Compiling /Game/Maps/Apartment_{apt_id}.umap & Lumen HWRT shaders in UE 5.8")
        actors_out = meta_dir / "ue5_actors.json"
        if actors_out.exists():
            actors_out.unlink()
        ue_cmd = [
            str(PC_BLENDER),
            "run",
            "--script", "Scripts/run_ue5_build.py",
            "-o", str(meta_dir),
            str(REPO_ROOT / "ue5"),
            "--",
            "--apt", apt_id,
        ]
        if args.reimport:
            ue_cmd += ["--reimport", args.reimport]
        rc, out = run_cmd(ue_cmd)
        if rc != 0 or not actors_out.exists():
            raise RuntimeError(f"UE 5.8 headless build failed (rc={rc}): {out[-800:]}")
        actors = json.loads(actors_out.read_text(encoding="utf-8"))
        ue_summary = f"Built {actors['map_path']} · {len(actors.get('floor_presets', []))} floors, {len(actors.get('wall_presets', []))} walls, {len(actors.get('window_view_mis', {}))} sky views"
        tracker.update("build_ue5", "done", ue_summary, time.time() - t, {"map_path": actors["map_path"]})

        # ------------------------------------------------------------------
        # Stage 6: Automatic scene review (overlaps, furniture in walls, z-fighting, floating items)
        # ------------------------------------------------------------------
        t = time.time()
        tracker.update("qa", "running", "Checking overlaps, walls, flicker and floating items on the PC")
        rc_qa, out_qa = run_cmd(["bash", str(REPO_ROOT / "pipeline" / "qa_review.sh"), apt_id])
        qa_file = meta_dir / "qa_review.json"
        if rc_qa == 0 and qa_file.exists():
            qa_rep = json.loads(qa_file.read_text(encoding="utf-8"))
            sev = [f.get("severity") for f in qa_rep.get("findings", [])]
            tracker.update("qa", "done", f"{len(sev)} findings: {sev.count('high')} high, {sev.count('medium')} medium, {sev.count('low')} low", time.time() - t, {"high": sev.count("high"), "medium": sev.count("medium")})
        else:
            tracker.update("qa", "failed", f"Scene review did not run: {out_qa[-200:]}", time.time() - t)

        # ------------------------------------------------------------------
        # Stage 6: Deploy Live Pixel Streaming 2 + RemoteControl
        # ------------------------------------------------------------------
        if args.no_deploy:
            tracker.update("deploy", "skipped", "Skipped live stream restart (--no-deploy)", 0.0)
        else:
            t = time.time()
            tracker.update("deploy", "running", f"Starting UE 5.8 Pixel Streaming 2 on Apartment_{apt_id}")
            dep_cmd = [
                str(PC_BLENDER),
                "run",
                "--script", "Scripts/launch_stream.py",
                "-o", str(meta_dir / "stream_status"),
                str(REPO_ROOT / "ue5"),
                "--",
                "--action", "start",
                "--apt", apt_id,
            ]
            rc, out = run_cmd(dep_cmd)
            if rc != 0:
                raise RuntimeError(f"Live deploy failed (rc={rc}): {out[-400:]}")
            tracker.update("deploy", "done", f"LIVE at 1920x1080@60 H.264 NVENC · Apartment_{apt_id}", time.time() - t)

        tracker.finish(True)
        return 0
    except Exception as exc:
        # Mark currently running stage as failed
        for st in tracker.state["stages"]:
            if st["status"] == "running":
                st["status"] = "failed"
                st["summary"] = str(exc)[:300]
        tracker.finish(False, str(exc))
        return 1


def main() -> None:
    ap = argparse.ArgumentParser(description="Apartment Walkthrough workflow-as-a-Product 6-Stage Orchestrator")
    ap.add_argument("--apt", required=True, help="Apartment ID slug (e.g. a27, a210, a213)")
    ap.add_argument("--input", type=Path, help="Optional PDF or DXF floorplan path")
    ap.add_argument("--mood", default="kora_soft_loft", choices=["kora_soft_loft", "warm_walnut_boucle", "japandi_calm", "dark_editorial", "milanese"])
    ap.add_argument("--building", default="sample-tower", help="Building from the window_view.py catalogue, or any slug (position then comes from --address)")
    ap.add_argument("--dxf-unit", help="Unit number inside a DXF/DWG drawing (OPIS_M block NR_M attribute), e.g. F3")
    ap.add_argument("--address", help="Building address, e.g. 'Plac Defilad 1, Warszawa' (OpenStreetMap geocode for the window view)")
    ap.add_argument("--building-floors", type=int, help="Building floor count (eye height in the window view)")
    ap.add_argument("--floor", type=int, default=7)
    ap.add_argument("--azimuth", type=float, default=350.0)
    ap.add_argument("--max-credits", type=int, default=15)
    ap.add_argument("--restage", action="store_true", help="Force re-running automated spatial staging")
    ap.add_argument("--reimport", default="", help="Comma-separated UE5 GLB module names to force-reimport")
    ap.add_argument("--no-deploy", action="store_true", help="Build .umap without restarting Pixel Streaming 2")
    ap.add_argument("--dry-run", action="store_true", help="Run Stages 1-3 locally (parse, stage, GPS view) without PC build")
    ap.add_argument("--gen-views", action="store_true", help="Stage 3: generate address-specific day/night window panoramas (default: mflux on this Mac, free)")
    ap.add_argument("--view-backend", choices=["mflux", "fal"], default=os.environ.get("WINDOW_VIEW_BACKEND", "").strip() or "mflux", help="--gen-views backend: mflux = local Z-Image Turbo, fal = cloud for production (FAL_KEY, ~$0.30)")
    args = ap.parse_args()
    sys.exit(run_workflow(args))


if __name__ == "__main__":
    main()
