"""Real Window View & Warsaw Solar Position Engine.

Based on a contributed generator; see THIRD_PARTY.md. It keeps that generator's landmark list, viewFrom() selection,
prompt() text (day and night) and generate() via mflux
(Z-Image Turbo 4-bit, locally on Apple Silicon, free). fal stays as the cloud backend for production.
Also computes the Warsaw sun position and resolves Day / Night panoramas for UE 5.8 ArchWindowBackdrop.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VIEWS_DIR = REPO_ROOT / "data" / "window_views"

# export_for_ue5.py wraps one 16:9 image as 4 mirrored 90° tiles around the backdrop cylinder,
# so the generated image must cover 90° horizontally with the horizon on the vertical centre.
TILE_HFOV = 90.0
# The original WINDOW_VIEW_FOV is [110°, 110°·640/1536] for its own walk (image aspect = hfov/vfov). Same math, our tile:
# 90° x 50.6° -> 16:9. Landmark filter and "X% of the panorama width" use this HFOV, so positions in the prompt
# land at the true bearing once the backdrop shows the image as a 90° tile.
WINDOW_VIEW_FOV = (TILE_HFOV, TILE_HFOV * 9 / 16)
VIEW_HFOV = WINDOW_VIEW_FOV[0]
# 1536 x 864: exact 16:9, both multiples of 16 (mflux / Z-Image latent grid). The original code rounds the height to 64,
# which would give 896 (1.71:1) and stretch vertically in the tile.
GEN_WIDTH = 1536
GEN_HEIGHT = round(GEN_WIDTH * WINDOW_VIEW_FOV[1] / WINDOW_VIEW_FOV[0] / 16) * 16
MFLUX_BIN = os.environ.get("MFLUX_BIN", "").strip() or "mflux-generate-z-image-turbo"
MFLUX_MODEL = os.environ.get("MFLUX_MODEL", "").strip() or "filipstrand/Z-Image-Turbo-mflux-4bit"
MFLUX_STEPS = 9
GENERATE_TIMEOUT_S = 5 * 60
DEFAULT_BACKEND = os.environ.get("WINDOW_VIEW_BACKEND", "").strip() or "mflux"
VIEW_MANIFEST = "manifest.json"  # in <apt>/window_views/: marks apartment-specific views (sync must not overwrite)

BUILDINGS = {
    "sample-tower": {
        "name": "Sample tower (Mokotów)",
        "lonlat": [21.0005, 52.2145],
        "floors": 14,
        "height_m": 48.0,
        "default_floor": 7,
        "default_azimuth": 350.0,
        "default_view_id": "warsaw_center",
    },
    "zlota-44": {
        "name": "Złota 44 (Śródmieście)",
        "lonlat": [21.0024, 52.2314],
        "floors": 52,
        "height_m": 192.0,
        "default_floor": 24,
        "default_azimuth": 270.0,
        "default_view_id": "warsaw_center",
    },
    "mokotow-park": {
        "name": "Mokotów Residence (Łazienki View)",
        "lonlat": [21.0220, 52.2080],
        "floors": 8,
        "height_m": 28.0,
        "default_floor": 4,
        "default_azimuth": 340.0,
        "default_view_id": "warsaw_park",
    },
    "sample-building": {
        "name": "Sample building (Wola)",
        "lonlat": [20.9879, 52.2347],  # OSM Nominatim geocode of the sample address (06.12.2026)
        "floors": 9,
        "height_m": 32.0,
        "default_floor": 3,
        "default_azimuth": 95.0,
        "default_view_id": "warsaw_center",
    },
}

# The original LANDMARKS list, same names, positions, heights and descriptions.
LANDMARKS = [
    {"name": "Palace of Culture and Science", "lonlat": [21.0062, 52.2318], "height_m": 237, "look": "the Palace of Culture and Science, a 1950s socialist-realist skyscraper with a tall spire and clock"},
    {"name": "Varso Tower", "lonlat": [20.9988, 52.2286], "height_m": 310, "look": "Varso Tower, a slim glass skyscraper with a tall needle spire"},
    {"name": "Warsaw Spire", "lonlat": [20.9839, 52.2325], "height_m": 220, "look": "Warsaw Spire, a curved blue glass office tower"},
    {"name": "Złote Tarasy", "lonlat": [21.0026, 52.2299], "height_m": 40, "look": "Złote Tarasy shopping mall with its large wavy undulating glass roof"},
    {"name": "Warsaw Marriott", "lonlat": [21.0011, 52.2275], "height_m": 170, "look": "the Marriott hotel, a dark 1980s tower with a rooftop antenna"},
    {"name": "Rondo 1", "lonlat": [20.9997, 52.2335], "height_m": 192, "look": "Rondo 1, a dark glass office tower"},
    {"name": "Q22", "lonlat": [20.9979, 52.2343], "height_m": 155, "look": "Q22, a modern glass tower with angular facets"},
    {"name": "Warsaw Unit", "lonlat": [20.9836, 52.2318], "height_m": 202, "look": "Warsaw Unit, a sleek glass office tower"},
    {"name": "Skyliner", "lonlat": [20.9845, 52.2306], "height_m": 195, "look": "Skyliner, a glass office tower"},
    {"name": "Old Town and Royal Castle", "lonlat": [21.0153, 52.2480], "height_m": 60, "look": "the Old Town with the Royal Castle and church towers"},
    {"name": "Vistula river", "lonlat": [21.0350, 52.2380], "height_m": 0, "look": "the Vistula river with bridges"},
    {"name": "National Stadium", "lonlat": [21.0458, 52.2395], "height_m": 70, "look": "the National Stadium, a round red-and-white woven stadium beyond the river"},
    {"name": "Łazienki Park", "lonlat": [21.0330, 52.2150], "height_m": 0, "look": "the large green Łazienki park"},
    {"name": "Pole Mokotowskie park", "lonlat": [20.9990, 52.2120], "height_m": 0, "look": "the green Pole Mokotowskie park"},
    {"name": "Warszawa Centralna station", "lonlat": [21.0034, 52.2287], "height_m": 20, "look": "the Warszawa Centralna railway station, a flat modernist hall"},
]

# The original viewFrom() also adds every residential tower >= 60 m from its building catalogue
# (footprint centres), described as "<name>, a <h> m residential tower".
RESIDENTIAL_TOWERS = [
    {"slug": "roma-tower", "name": "Roma Tower", "lonlat": [21.006664, 52.227165], "height_m": 170},
    {"slug": "gutenberga", "name": "Apartamenty Gutenberga", "lonlat": [20.98869, 52.228305], "height_m": 65},
    {"slug": "liberty-tower", "name": "Liberty Tower", "lonlat": [20.989317, 52.234798], "height_m": 150},
    {"slug": "skyreach", "name": "Skyreach", "lonlat": [20.987742, 52.233852], "height_m": 174},
    {"slug": "zlota-44", "name": "Złota 44", "lonlat": [21.002499, 52.231183], "height_m": 192},
    {"slug": "cosmopolitan", "name": "Cosmopolitan", "lonlat": [21.001632, 52.235485], "height_m": 160},
    {"slug": "unique-tower", "name": "Unique Tower", "lonlat": [20.989721, 52.233748], "height_m": 96},
]

WINDOW_VIEW_CATALOG = {
    "warsaw_center": {
        "id": "warsaw_center",
        "label": "Warsaw Skyline · 7F",
        "subtitle": "Varso Tower, PKiN & Śródmieście",
        "day": str(VIEWS_DIR / "warsaw_day.jpg"),
        "night": str(VIEWS_DIR / "warsaw_night.jpg"),
        "floor": 7,
        "azimuth": 350.0,
    },
    "warsaw_park": {
        "id": "warsaw_park",
        "label": "Mokotów Park & Skyline · 4F",
        "subtitle": "Treetops, Modernist Blocks & Horizon",
        "day": str(VIEWS_DIR / "warsaw_park_day.jpg"),
        "night": str(VIEWS_DIR / "warsaw_park_night.jpg"),
        "floor": 4,
        "azimuth": 340.0,
    },
}

COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def compass_dir(deg: float) -> str:
    return COMPASS[round(((deg % 360) + 360) % 360 / 45) % 8]


def to_xy_m(p: list[float], origin: list[float]) -> tuple[float, float]:
    dx = (p[0] - origin[0]) * 111_320.0 * math.cos(math.radians(origin[1]))
    dy = (p[1] - origin[1]) * 110_540.0
    return dx, dy


def geocode_address(address: str, cache: Path | None = None) -> dict:
    """Address -> {lat, lon, display_name} from OpenStreetMap (Nominatim), cached in a file next to the apartment.
    Nominatim requires an identifying User-Agent and at most 1 request per second; one apartment needs just one."""
    import urllib.parse
    import urllib.request

    if cache and cache.exists():
        c = json.loads(cache.read_text(encoding="utf-8"))
        if c.get("address") == address:
            return c
    q = urllib.parse.urlencode({"q": address, "format": "json", "limit": 1, "countrycodes": "pl", "addressdetails": 1})
    req = urllib.request.Request(f"https://nominatim.openstreetmap.org/search?{q}", headers={"User-Agent": os.environ.get("NOMINATIM_USER_AGENT", "").strip() or "apartment-walkthrough/1.0 (+https://github.com/brsword21/apartment-walkthrough)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        hits = json.loads(r.read().decode("utf-8"))
    if not hits:
        raise SystemExit(f"Address not found: {address}")
    h = hits[0]
    out = {"address": address, "lat": float(h["lat"]), "lon": float(h["lon"]), "display_name": h.get("display_name", ""), "source": "OpenStreetMap Nominatim"}
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


def register_address(slug: str, address: str, floors: int = 12, lat: float | None = None, lon: float | None = None, cache: Path | None = None) -> dict:
    """Building outside the catalogue: position from the geocoded address (or the given lat/lon), height from the floor count."""
    geo = {"lat": lat, "lon": lon, "address": address, "source": "manual"} if lat is not None and lon is not None else geocode_address(address, cache)
    BUILDINGS[slug] = {
        "name": address,
        "lonlat": [geo["lon"], geo["lat"]],
        "floors": max(1, floors),
        "height_m": 3.1 * max(1, floors),
        "default_floor": 1,
        "default_azimuth": 90.0,
        "default_view_id": "warsaw_center",
    }
    return geo


def js_round(x: float) -> int:
    """Math.round from the original TypeScript (half up), so prompts match it byte for byte."""
    return int(math.floor(x + 0.5))


def view_from(building_slug: str, floor: int, azimuth: float, hfov: float = VIEW_HFOV) -> dict:
    """viewFrom(): landmarks 80 m - 6 km away inside the view angle, the 6 most visible (height / distance)."""
    b = BUILDINGS.get(building_slug, BUILDINGS["sample-tower"])
    eye_m = js_round((b["height_m"] / max(1, b["floors"])) * (floor + 0.5))
    others = [
        {"name": t["name"], "lonlat": t["lonlat"], "height_m": t["height_m"], "look": f"{t['name']}, a {t['height_m']} m residential tower"}
        for t in RESIDENTIAL_TOWERS
        if t["slug"] != building_slug and t["height_m"] >= 60
    ]
    seen = []
    for lm in LANDMARKS + others:
        x, y = to_xy_m(lm["lonlat"], b["lonlat"])
        dist = math.hypot(x, y)
        bearing = math.degrees(math.atan2(x, y))
        off = ((bearing - azimuth + 540.0) % 360.0) - 180.0
        if 80.0 < dist < 6000.0 and abs(off) <= hfov / 2.0:
            seen.append({
                "name": lm["name"],
                "distance_m": round(dist),
                "dist_exact_m": dist,
                "bearing_deg": round((bearing + 360) % 360, 1),
                "offset_deg": round(off, 1),
                "off_exact_deg": off,
                "side": "center" if abs(off) < 12 else ("left" if off < 0 else "right"),
                "height_m": lm["height_m"],
                "look": lm["look"],
                # horizontal position in the 90° backdrop tile (0 = left edge, 1 = right edge)
                "tile_x": round(min(1.0, max(0.0, 0.5 + off / hfov)), 2),
                # angle above the horizon from this eye height (how tall it reads in the frame)
                "elev_deg": round(math.degrees(math.atan2(max(0.0, lm["height_m"] - eye_m), dist)), 1),
            })
    seen.sort(key=lambda l: -l["height_m"] / l["dist_exact_m"])
    seen = seen[:6]

    view_id = b.get("default_view_id") or ("warsaw_park" if eye_m < 20 or building_slug == "mokotow-park" else "warsaw_center")
    cat = WINDOW_VIEW_CATALOG[view_id]
    out = {
        "building_slug": building_slug,
        "building_name": b["name"],
        "floor": floor,
        "eye_height_m": eye_m,
        "azimuth_deg": azimuth,
        "direction": compass_dir(azimuth),
        "hfov_deg": hfov,
        "visible_landmarks": seen,
        "resolved_view": cat,
    }
    out["prompt_day"] = window_view_prompt(out, night=False)
    return out


def window_view_prompt(view: dict, night: bool) -> str:
    """prompt(): one text for day and night, landmarks placed by real bearing as % of the panorama width."""
    hfov = view.get("hfov_deg", VIEW_HFOV)

    def place(l: dict) -> str:
        off, dist = l["off_exact_deg"], l["dist_exact_m"]
        side = "in the center" if abs(off) < 12 else ("on the left" if off < 0 else "on the right")
        far = "close by" if dist < 700 else ("in the middle distance" if dist < 2000 else "in the distance")
        position = js_round(100 * (0.5 + off / hfov))
        return f"{l['look']}, {side} at {position}% of the panorama width from the left edge, {far} (about {js_round(dist / 100) * 100} m away)"

    eye = view["eye_height_m"]
    # Low floor sees the street and trees, a high one the city over the rooftops: a different frame, not only other towers.
    height = (
        "Low floor: eye level just above the tree tops, the street, facing tenement buildings and trees fill the lower half, towers only peek above roofs."
        if eye < 20
        else "Mid-height: nearby residential blocks and tree crowns fill the foreground. Roofs around camera height cross the horizon; distant towers appear behind those roofs at their natural scale."
        if eye < 60
        else "High floor: looking down over the rooftops of the whole city, streets far below, the horizon far away with distant districts."
    )
    seen = view["visible_landmarks"]
    return " ".join([
        f"Photorealistic wide panoramic photograph of the Warsaw city skyline, Poland, taken from a window {eye} meters above the street, looking {view['direction']}.",
        height,
        f"Visible: {'; '.join(place(l) for l in seen)}." if seen else "Dense central Warsaw: mix of modern glass towers, pre-war tenement blocks and green trees.",
        "Surrounding city: dense central Warsaw streets, rooftops, trees, modern office towers and older apartment blocks.",
        "Fixed wide-angle camera aimed straight ahead. Keep each landmark at its specified position, with nearer rooftops overlapping its base. Level horizon halfway up the frame, straight verticals, no window frame, no glass reflections, no people, no text, no watermark.",
        "Night, deep blue sky after dusk, lit office windows, illuminated building tops and street lights, long exposure, sharp detail."
        if night
        else "Daytime, soft natural light, light clouds, high dynamic range, sharp detail, professional real-estate photography.",
    ])


# ---------------------------------------------------------------------------
# Address-specific panorama generation. Default backend: mflux on this Mac (generate(): Z-Image Turbo
# 4-bit, free, no key). Production: --backend fal (cloud). Output names stay warsaw_day.jpg /
# warsaw_night.jpg so build_apartment_ue5.py picks them up without code changes.
# ---------------------------------------------------------------------------

FAL_T2I = "fal-ai/nano-banana-pro"
FAL_EDIT = "fal-ai/nano-banana-pro/edit"
FAL_PRICE_PER_IMAGE_USD = 0.15  # 2K, fal pricing Dec 2026
# fal only: the night image is an edit of the day image, so geometry stays identical.
FAL_NIGHT_EDIT = (
    "Turn this exact photograph into the same view at night, about one hour after sunset (late blue hour). "
    "Keep the camera, framing, horizon, every building, tower, tree, street and car in exactly the same position, "
    "shape and size; change only the lighting. Deep navy-blue sky with a faint glow near the horizon, no stars, "
    "no moon. Office towers with many lit windows in warm white and cool white, the Palace of Culture and Science "
    "floodlit in warm golden light, red aviation lights on the tallest towers and spires, foreground buildings "
    "with some warm lit apartment windows, warm street lamps, car lights, trees lit softly from below. "
    "Photorealistic long-exposure night photograph, clean, low noise, straight verticals, no window frame, "
    "no reflections, no text or watermark."
)


def build_generation_prompts(view: dict, address: str | None = None) -> dict:
    """Day and night prompts (the address is not part of the text; position comes from the building's GPS)."""
    return {"day": window_view_prompt(view, night=False), "night": window_view_prompt(view, night=True)}


def _fal_key() -> str:
    key = os.environ.get("FAL_KEY", "").strip()
    if not key and os.environ.get("FAL_KEY_FILE"):
        key = Path(os.environ["FAL_KEY_FILE"]).expanduser().read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError("FAL_KEY (or FAL_KEY_FILE pointing to a chmod-600 file) is not set")
    return key


def _http_json(url: str, key: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Authorization": f"Key {key}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def fal_run(endpoint: str, payload: dict, timeout_s: int = 300) -> dict:
    """fal queue REST: submit, poll status, return the result JSON. Key comes from env, never argv."""
    key = _fal_key()
    sub = _http_json(f"https://queue.fal.run/{endpoint}", key, payload)
    t0 = time.time()
    while True:
        st = _http_json(sub["status_url"], key)
        if st.get("status") == "COMPLETED":
            return _http_json(sub["response_url"], key)
        if st.get("status") not in ("IN_QUEUE", "IN_PROGRESS"):
            raise RuntimeError(f"fal job {endpoint} failed: {str(st)[:300]}")
        if time.time() - t0 > timeout_s:
            raise TimeoutError(f"fal job {endpoint} timed out after {timeout_s}s")
        time.sleep(3)


def _keep_old(path: Path) -> None:
    if path.exists():
        old = path.with_name(f"{path.stem}_old{path.suffix}")
        if not old.exists():
            path.rename(old)


def _mflux_cmd() -> str:
    """The mflux CLI: MFLUX_BIN, else on PATH, else in ~/.local/bin (where `uv tool install` puts it)."""
    found = shutil.which(MFLUX_BIN) or shutil.which(MFLUX_BIN, path=str(Path.home() / ".local" / "bin"))
    if not found:
        raise RuntimeError(f"{MFLUX_BIN} not found: brew install uv && uv tool install --upgrade mflux (or set MFLUX_BIN)")
    return found


def mflux_generate(prompt: str, dst: Path, seed: int) -> dict:
    """generate(): mflux Z-Image Turbo locally, 9 steps, then a JPEG for the walk (q84). Returns size info."""
    env = {**os.environ, "PATH": os.pathsep.join(filter(None, [os.environ.get("PATH"), str(Path.home() / ".local" / "bin")]))}
    # The original always sets HF_HUB_OFFLINE=1; that breaks the very first run (weights not downloaded yet), so only once cached.
    cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / f"models--{MFLUX_MODEL.replace('/', '--')}"
    if cache.exists() or Path(MFLUX_MODEL).expanduser().exists():
        env["HF_HUB_OFFLINE"] = "1"
    with tempfile.TemporaryDirectory(prefix="widok-") as tmp:
        png = Path(tmp) / "panorama.png"
        cmd = [
            _mflux_cmd(), "--model", MFLUX_MODEL, "--base-model", "z-image-turbo",
            "--width", str(GEN_WIDTH), "--height", str(GEN_HEIGHT), "--steps", str(MFLUX_STEPS),
            "--seed", str(seed), "--prompt", prompt, "--output", str(png),
        ]
        r = subprocess.run(cmd, env=env, timeout=GENERATE_TIMEOUT_S, capture_output=True, text=True)
        if r.returncode != 0 or not png.exists():
            raise RuntimeError(f"mflux failed ({r.returncode}): {(r.stderr or r.stdout)[-500:]}")
        try:
            from PIL import Image

            with Image.open(png) as im:
                im.convert("RGB").save(dst, "JPEG", quality=84, optimize=True, progressive=True)
                w, h = im.size
        except ImportError:  # macOS fallback without Pillow
            subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "84", str(png), "--out", str(dst)], check=True, capture_output=True)
            w, h = GEN_WIDTH, GEN_HEIGHT
    return {"width": w, "height": h}


def generate_views(view: dict, out_dir: Path, address: str | None = None, resolution: str = "2K",
                   backend: str = DEFAULT_BACKEND, seed: int | None = None) -> dict:
    """Generate warsaw_day.jpg and warsaw_night.jpg into <apt>/window_views/, keep previous files as *_old.jpg
    and write manifest.json so run_workflow.sync_shared_assets never overwrites them with the shared generic views.
    mflux (default, local, free): the two prompts, same seed for day and night so the composition stays close.
    fal (cloud, production): day text-to-image from the day prompt, night = edit of the day image (same geometry)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    prompts = build_generation_prompts(view, address)
    t0 = time.time()
    files, extra = {}, {}
    if backend == "mflux":
        seed = seed if seed is not None else int(time.time()) % 1_000_000_000
        for name, key in (("warsaw_day.jpg", "day"), ("warsaw_night.jpg", "night")):
            print(f"[window_view] mflux {MFLUX_MODEL} {GEN_WIDTH}x{GEN_HEIGHT}: {key} view (seed {seed})", file=sys.stderr, flush=True)
            dst = out_dir / name
            tmp = out_dir / f".{name}.part"
            files[name] = mflux_generate(prompts[key], tmp, seed)
            _keep_old(dst)
            tmp.replace(dst)
        source, cost = f"mflux {MFLUX_MODEL} (Z-Image Turbo, local)", 0.0
        extra = {"model": MFLUX_MODEL, "seed": seed, "steps": MFLUX_STEPS, "size": [GEN_WIDTH, GEN_HEIGHT]}
    elif backend == "fal":
        common = {"aspect_ratio": "16:9", "resolution": resolution, "num_images": 1, "output_format": "jpeg"}
        print(f"[window_view] fal {FAL_T2I}: day view", file=sys.stderr, flush=True)
        day = fal_run(FAL_T2I, {"prompt": prompts["day"], **common})["images"][0]
        print(f"[window_view] fal {FAL_EDIT}: night view from day image", file=sys.stderr, flush=True)
        night = fal_run(FAL_EDIT, {"prompt": FAL_NIGHT_EDIT, "image_urls": [day["url"]], **common})["images"][0]
        for name, img in (("warsaw_day.jpg", day), ("warsaw_night.jpg", night)):
            dst = out_dir / name
            _keep_old(dst)
            urllib.request.urlretrieve(img["url"], dst)
            files[name] = {"width": img.get("width"), "height": img.get("height"), "source_url": img["url"]}
        prompts = {**prompts, "night_edit": FAL_NIGHT_EDIT}
        source, cost = f"{FAL_T2I} + {FAL_EDIT}", round(2 * FAL_PRICE_PER_IMAGE_USD, 2)
    else:
        raise ValueError(f"unknown backend {backend!r} (mflux or fal)")
    extra.update({"backend": backend, "duration_s": round(time.time() - t0, 1)})
    return write_view_manifest(out_dir, view, files, prompts, source=source, cost_usd=cost, extra=extra)


def write_view_manifest(out_dir: Path, view: dict, files: dict, prompts: dict, source: str, cost_usd: float,
                        extra: dict | None = None) -> dict:
    manifest = {
        "apartment_specific": True,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source,
        "cost_usd": cost_usd,
        **(extra or {}),
        "building_slug": view["building_slug"],
        "floor": view["floor"],
        "eye_height_m": view["eye_height_m"],
        "azimuth_deg": view["azimuth_deg"],
        "tile_hfov_deg": TILE_HFOV,
        "files": files,
        "prompts": prompts,
        "visible_landmarks": view["visible_landmarks"],
    }
    (out_dir / VIEW_MANIFEST).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def apartment_view_names(views_dir: Path) -> set[str]:
    """File names in <apt>/window_views/ that are apartment-specific (listed in manifest.json)."""
    mf = views_dir / VIEW_MANIFEST
    if not mf.exists():
        return set()
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    return set(data.get("files", {}).keys()) if data.get("apartment_specific") else set()


def resolve_apartment_view(view: dict, views_dir: Path) -> None:
    """Point resolved_view at the apartment's own panoramas when they exist."""
    views_dir = views_dir.resolve()
    names = apartment_view_names(views_dir)
    if {"warsaw_day.jpg", "warsaw_night.jpg"} <= names:
        view["resolved_view"] = {
            **view["resolved_view"],
            "id": "warsaw_center",
            "label": f"{view['building_name']} · {view['floor']}F",
            "subtitle": ", ".join(l["name"] for l in sorted(view["visible_landmarks"], key=lambda l: -l["elev_deg"])[:3]),
            "day": str(views_dir / "warsaw_day.jpg"),
            "night": str(views_dir / "warsaw_night.jpg"),
            "floor": view["floor"],
            "azimuth": view["azimuth_deg"],
            "apartment_specific": True,
        }


def warsaw_sun_position(hour_local: float, day_of_year: int = 165) -> dict:
    """Astronomical Warsaw (52.23N, 21.01E) sun position for hour_local (0..24 CEST, UTC+2)."""
    rad = math.pi / 180.0
    lat = 52.23 * rad
    # Approximate solar declination for summer/spring (default June 14 = day 165)
    decl = math.radians(23.44) * math.sin(2.0 * math.pi * (284 + day_of_year) / 365.0)
    # Solar noon in Warsaw CEST ~12:36
    hour_angle = math.radians((hour_local - 12.6) * 15.0)
    sin_el = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(hour_angle)
    el = math.asin(max(-1.0, min(1.0, sin_el)))
    cos_az = (math.sin(decl) - math.sin(lat) * math.sin(el)) / max(1e-5, math.cos(lat) * math.cos(el))
    az = math.acos(max(-1.0, min(1.0, cos_az)))
    if hour_angle > 0:
        az = 2.0 * math.pi - az
    return {
        "hour_local": round(hour_local, 2),
        "azimuth": round(math.degrees(az), 1),
        "elevation": round(math.degrees(el), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Real Window View & Warsaw Solar Planner")
    ap.add_argument("--building", default="sample-tower", help=f"Catalogue building ({', '.join(BUILDINGS)}) or any slug together with --address")
    ap.add_argument("--lat", type=float, help="Building latitude (instead of geocoding the address)")
    ap.add_argument("--lon", type=float, help="Building longitude")
    ap.add_argument("--floors", type=int, default=12, help="Floor count of a building outside the catalogue (sets eye height)")
    ap.add_argument("--floor", type=int, default=7)
    ap.add_argument("--azimuth", type=float, default=350.0)
    ap.add_argument("--hour", type=float, default=15.0)
    ap.add_argument("--out-dir", type=Path, help="Apartment window_views/ dir; its own panoramas win over the shared ones")
    ap.add_argument("--generate", action="store_true", help="Generate address-specific day/night panoramas (default backend: mflux on this Mac, free)")
    ap.add_argument("--backend", choices=["mflux", "fal"], default=DEFAULT_BACKEND, help="mflux = local Z-Image Turbo (default, env WINDOW_VIEW_BACKEND); fal = cloud for production (FAL_KEY)")
    ap.add_argument("--seed", type=int, help="mflux seed shared by the day and night image (default: time-based)")
    ap.add_argument("--address", help="Street address for the prompt (defaults to the building entry)")
    ap.add_argument("--print-prompts", action="store_true", help="Include the generation prompts in the JSON output")
    args = ap.parse_args()
    geo = None
    if args.building not in BUILDINGS:
        if not args.address and (args.lat is None or args.lon is None):
            ap.error("building not in the catalogue: pass --address or --lat and --lon")
        cache = (args.out_dir.parent / "geocode.json") if args.out_dir else None
        geo = register_address(args.building, args.address or args.building, args.floors, args.lat, args.lon, cache)
    out = view_from(args.building, args.floor, args.azimuth)
    if geo:
        out["geocode"] = geo
    if args.generate:
        if not args.out_dir:
            ap.error("--generate needs --out-dir")
        out["generation"] = {k: v for k, v in generate_views(out, args.out_dir, args.address, backend=args.backend, seed=args.seed).items() if k in ("source", "backend", "cost_usd", "duration_s", "seed", "generated_at", "files")}
    if args.print_prompts:
        out["generation_prompts"] = build_generation_prompts(out, args.address)
    if args.out_dir:
        resolve_apartment_view(out, args.out_dir)
    out["sun"] = warsaw_sun_position(args.hour)
    out["catalog"] = list(WINDOW_VIEW_CATALOG.values())
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
