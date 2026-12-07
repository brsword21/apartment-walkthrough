"""Frugal GenAI Mood Staging & 3D Asset Adapter (Higgsfield / Nano Banana / Rodin / Tripo).

Built around a strict credit budget guard (default max 15 credits per apartment out of 200)
so we never burn credits on architecture or duplicated furniture instances.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path

from mood_presets import MOODS

# Conservative credit cost table (Higgsfield 2026)
CREDIT_COSTS = {
    "image_mood_hero": 2,       # 1 hero furnished mood concept render (2K)
    "image_cross_view": 2,      # 1 secondary angle conditioned on Hero
    "image_product_crop": 1,    # clean product cutout from staged image
    "mesh_3d_hero": 8,          # single hero 3D mesh generation
}


def plan_credit_budget(unique_hero_items: list[str], existing_cache: set[str], max_credits: int = 20) -> dict:
    """Compute minimal credit plan: reuse cached PBR models first, only generate missing hero pieces."""
    needed = [item for item in unique_hero_items if item not in existing_cache]
    steps = [
        {"step": "hero_mood_render", "cost": CREDIT_COSTS["image_mood_hero"]},
        {"step": "secondary_view_render", "cost": CREDIT_COSTS["image_cross_view"]},
    ]
    used = sum(s["cost"] for s in steps)
    generated_3d = []
    reused = [item for item in unique_hero_items if item in existing_cache]
    skipped_over_budget = []

    for item in needed:
        c = CREDIT_COSTS["mesh_3d_hero"]
        if used + c <= max_credits:
            steps.append({"step": f"3d_hero:{item}", "cost": c})
            generated_3d.append(item)
            used += c
        else:
            skipped_over_budget.append(item)

    return {
        "max_credits": max_credits,
        "estimated_credits": used,
        "reused_from_cache": reused,
        "to_generate_3d": generated_3d,
        "fallback_to_procedural_or_library": skipped_over_budget,
        "steps": steps,
    }


def call_higgsfield_image(prompt: str, ref_image_path: Path | None, api_key: str, secret: str) -> dict:
    """Invoke Higgsfield image generation endpoint (only called when --execute and key present)."""
    payload = {
        "prompt": prompt,
        "aspect_ratio": "16:9",
        "resolution": "2k",
    }
    if ref_image_path and ref_image_path.exists():
        payload["reference_image_note"] = str(ref_image_path)
    req = urllib.request.Request(
        "https://platform.higgsfield.ai/v1/text2image/soul",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "hf-api-key": api_key,
            "hf-secret": secret,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description="Frugal Higgsfield Mood Staging & 3D Budget Planner")
    ap.add_argument("--mood", default="kora_soft_loft", choices=list(MOODS.keys()))
    ap.add_argument("--max-credits", type=int, default=20)
    ap.add_argument("--execute", action="store_true", help="Actually spend Higgsfield credits (default: dry-run plan)")
    ap.add_argument("--items", default="sofa,dining_table,dining_chair,coffee_table,bed,pendant_pleated")
    ap.add_argument("--cached", default="sofa,dining_table,dining_chair,coffee_table,bed,pendant_pleated,bath_vanity,bath_wc,bath_tub")
    args = ap.parse_args()

    items = [x.strip() for x in args.items.split(",") if x.strip()]
    cached = {x.strip() for x in args.cached.split(",") if x.strip()}
    plan = plan_credit_budget(items, cached, max_credits=args.max_credits)
    plan["mood"] = args.mood
    plan["prompt"] = MOODS[args.mood]["prompt_style"]
    plan["mode"] = "execute" if args.execute else "dry_run"

    if args.execute:
        key = os.environ.get("HIGGSFIELD_API_KEY", "")
        sec = os.environ.get("HIGGSFIELD_API_SECRET", "")
        if not key or not sec:
            raise SystemExit("Set HIGGSFIELD_API_KEY and HIGGSFIELD_API_SECRET to execute live Higgsfield calls.")
        plan["api_response"] = call_higgsfield_image(plan["prompt"], None, key, sec)

    print(json.dumps(plan, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
