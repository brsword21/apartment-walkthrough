"""Workflow-as-a-Product Stage 2B/3: Higgsfield CLI 2-Stage PBR 3D Asset & Texture Pipeline.

Uses authenticated `higgsfield` CLI:
  - Stage A (`gpt_image_2_6`, ~0.75 cr):
      1. Generates clean, unoccluded, pure-white-background studio product photographs from
         cropped apartment reference photos (eliminating occlusion before 3D reconstruction!).
      2. Bakes seamless 2K architectural stone/marble textures & crisp flat artworks (zero AI blobs!).
  - Stage B (`tripo_h3_1_image_to_3d`, 9 cr standard / 18 cr detailed):
      Converts each clean studio product shot into a textured PBR 3D `.glb` mesh (`--pbr true --texture true`).

Supports parallel execution, local caching (never re-spends credits on already generated assets!),
and writes a complete asset + credit ledger to `<out_dir>/higgsfield_manifest.json`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

UA = {"User-Agent": "archviz-ue5-higgsfield/2.0"}


def extract_urls(obj: Any, wanted_exts: tuple[str, ...]) -> list[str]:
    """Recursively collect OUTPUT media URLs from Higgsfield CLI JSON (skipping input params!)."""
    found: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, str):
            if x.startswith("http://") or x.startswith("https://"):
                low = x.split("?")[0].lower()
                if any(low.endswith(ext) for ext in wanted_exts):
                    found.append(x)
        elif isinstance(x, dict):
            # Prefer canonical OUTPUT keys first, NEVER walk input `params`!
            priority = ("result_url", "glb_url", "model_url", "pbr_model", "glb", "model", "raw", "url")
            for k in priority:
                if k in x:
                    walk(x[k])
            for k, v in x.items():
                if k in priority or k in ("params", "min_result_url", "medias", "image_references"):
                    continue
                walk(v)
        elif isinstance(x, list):
            for it in x:
                walk(it)

    walk(obj)
    seen = set()
    uniq = []
    for u in found:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def download_file(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        dest.write_bytes(r.read())
    return dest


def run_higgsfield(cmd: list[str], retries: int = 5) -> dict | list:
    for attempt in range(retries):
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode != 0:
            combined = err + out
            if any(k in combined for k in ("rate_limit_reached", "HTTP 520", "HTTP 502", "HTTP 503", "HTTP 504", "429")) and attempt + 1 < retries:
                time.sleep(8 + attempt * 5)
                continue
            raise RuntimeError(f"higgsfield failed (rc={proc.returncode}): {(err or out)[-600:]}")
        m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", out)
        if not m:
            raise RuntimeError(f"No JSON in higgsfield stdout: {out[-400:]}")
        return json.loads(m.group(1))
    raise RuntimeError("higgsfield exhausted retries")


def gen_image_asset(item: dict, out_dir: Path) -> dict:
    """Run Stage A (gpt_image_2_6) for either a seamless texture/artwork or a studio 3D input shot."""
    aid = item["id"]
    sub = "textures" if item.get("kind") == "texture" else "studio"
    dest = out_dir / sub / f"{aid}.jpg"
    if dest.exists() and dest.stat().st_size > 10_000:
        print(f"[cache-img] {aid} -> {dest.name}", flush=True)
        return {"id": aid, "status": "cached", "path": str(dest)}

    t0 = time.time()
    cmd = ["higgsfield", "generate", "create", "gpt_image_2_6", "--prompt", item["prompt"]]
    for ref in item.get("refs", []):
        if Path(ref).exists():
            cmd += ["--image", str(ref)]
    cmd += [
        "--aspect_ratio", item.get("aspect_ratio", "1:1"),
        "--resolution", item.get("resolution", "1k"),
        "--wait", "--json",
    ]
    data = run_higgsfield(cmd)
    urls = extract_urls(data, (".jpg", ".jpeg", ".png", ".webp"))
    if not urls:
        raise RuntimeError(f"No image URL returned for {aid}: {json.dumps(data)[:400]}")
    # Prefer raw/original URL over thumbnail if multiple
    chosen = next((u for u in urls if "thumb" not in u.lower() and "_min" not in u.lower()), urls[0])
    download_file(chosen, dest)
    dt = round(time.time() - t0, 1)
    print(f"[img-ok] {aid} ({dest.stat().st_size // 1024} KB, {dt}s)", flush=True)
    return {"id": aid, "status": "generated", "path": str(dest), "url": chosen, "duration_s": dt}


def gen_3d_asset(item: dict, studio_img: Path, out_dir: Path) -> dict:
    """Run Stage B (tripo_h3_1_image_to_3d) to generate a PBR 3D GLB from a clean studio image."""
    aid = item["id"]
    dest = out_dir / "glb" / f"{aid}.glb"
    if dest.exists() and dest.stat().st_size > 50_000:
        print(f"[cache-3d] {aid} -> {dest.name} ({dest.stat().st_size // 1024} KB)", flush=True)
        return {"id": aid, "status": "cached", "glb_path": str(dest), "size_kb": dest.stat().st_size // 1024}

    t0 = time.time()
    quality = item.get("quality", "standard")
    cmd = [
        "higgsfield", "generate", "create", "tripo_h3_1_image_to_3d",
        "--image", str(studio_img),
        "--pbr", "true",
        "--texture", "true",
        "--geometry_quality", quality,
        "--texture_quality", quality,
        "--face_limit", str(item.get("face_limit", 45000)),
        "--wait", "--wait-timeout", "12m", "--json",
    ]
    data = run_higgsfield(cmd)
    urls = extract_urls(data, (".glb",))
    if not urls:
        # Fallback: look for any URL containing 'model' or 'glb'
        urls = extract_urls(data, (".glb", ".gltf", ".zip"))
    if not urls:
        raise RuntimeError(f"No GLB URL returned for {aid}: {json.dumps(data)[:600]}")
    chosen = urls[0]
    download_file(chosen, dest)
    dt = round(time.time() - t0, 1)
    sz_kb = dest.stat().st_size // 1024
    print(f"[3d-ok] {aid} ({quality}) -> {dest.name} ({sz_kb} KB, {dt}s)", flush=True)
    return {"id": aid, "status": "generated", "glb_path": str(dest), "url": chosen, "quality": quality, "size_kb": sz_kb, "duration_s": dt}


def run_spec(spec_path: Path, out_dir: Path, stage: str = "all", workers: int = 4) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"textures": {}, "studio": {}, "models_3d": {}, "errors": []}

    # Stage A: Textures + Studio Isolated Product Photos in parallel
    if stage in ("all", "images"):
        img_jobs = [
            *[{**t, "kind": "texture"} for t in spec.get("textures", [])],
            *[{**m, "kind": "studio"} for m in spec.get("models", [])],
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(gen_image_asset, j, out_dir): j for j in img_jobs}
            for fut in concurrent.futures.as_completed(futs):
                j = futs[fut]
                try:
                    res = fut.result()
                    bucket = "textures" if j["kind"] == "texture" else "studio"
                    results[bucket][j["id"]] = res
                except Exception as e:
                    print(f"[img-err] {j['id']}: {e}", flush=True)
                    results["errors"].append({"stage": "images", "id": j["id"], "error": str(e)})

    # Stage B: 3D PBR GLB Generation in parallel
    if stage in ("all", "3d"):
        model_jobs = spec.get("models", [])
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for m in model_jobs:
                studio_p = out_dir / "studio" / f"{m['id']}.jpg"
                if not studio_p.exists():
                    # Fallback to first reference image if studio not present
                    refs = m.get("refs", [])
                    if refs and Path(refs[0]).exists():
                        studio_p = Path(refs[0])
                    else:
                        results["errors"].append({"stage": "3d", "id": m["id"], "error": "Missing studio image"})
                        continue
                futs[ex.submit(gen_3d_asset, m, studio_p, out_dir)] = m
            for fut in concurrent.futures.as_completed(futs):
                m = futs[fut]
                try:
                    results["models_3d"][m["id"]] = fut.result()
                except Exception as e:
                    print(f"[3d-err] {m['id']}: {e}", flush=True)
                    results["errors"].append({"stage": "3d", "id": m["id"], "error": str(e)})

    # Record remaining credit balance
    try:
        acc = subprocess.run(["higgsfield", "account", "status"], capture_output=True, text=True, timeout=10)
        results["account_status"] = (acc.stdout or "").strip()
    except Exception:
        pass

    manifest_path = out_dir / "higgsfield_manifest.json"
    manifest_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"DONE! Saved {manifest_path} (errors={len(results['errors'])}, {results.get('account_status', '')})", flush=True)
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="Higgsfield 2-Stage Studio -> PBR 3D GLB Pipeline")
    ap.add_argument("spec", type=Path)
    ap.add_argument("-o", "--out-dir", type=Path, required=True)
    ap.add_argument("--stage", default="all", choices=["all", "images", "3d"])
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    run_spec(args.spec, args.out_dir, stage=args.stage, workers=args.workers)


if __name__ == "__main__":
    main()
