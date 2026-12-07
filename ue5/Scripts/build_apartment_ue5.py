"""Headless UE 5.8.4 Level & Material Builder for ArchVizUE5.

Run via:
  UnrealEditor-Cmd.exe C:\\work\\ue5\\ArchVizUE5\\ArchVizUE5.uproject ^
    -ExecutePythonScript=C:\\work\\ue5\\Scripts\\build_apartment_ue5.py -nullrhi -unattended -nop4

Reads C:\\work\\ue5\\apartments\\<UE_APT_ID>\\scene_manifest.json,
imports staged 2K PBR textures and modular GLB geometry via UE 5.8 Interchange,
builds Master PBR Materials + 5 Floor MIs + 6 Wall MIs + Physical Glass,
assembles /Game/Maps/Apartment_<apt_id> with Lumen HWRT, SkyAtmosphere,
procedural exterior Warsaw city skyline, hinged doors, grouped practical lights,
PlayerStart, and CineCameraActor, and outputs ue5_actors.json for RemoteControl.
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import unreal

APT_ID = os.environ.get("UE_APT_ID", "a27")
APT_DIR = Path(os.environ.get("UE_APT_DIR", rf"C:\work\ue5\apartments\{APT_ID}"))
TEX_DIR = Path(os.environ.get("UE_TEX_DIR", r"C:\work\ue5\textures"))
MANIFEST_PATH = APT_DIR / "scene_manifest.json"

MAP_PKG = f"/Game/Maps/Apartment_{APT_ID}"
APT_PKG = f"/Game/Apartments/{APT_ID}"
MAT_PKG = "/Game/Materials"
MI_PKG = "/Game/Materials/Instances"
TEX_PKG = "/Game/Materials/Textures"

EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
ACTOR_SUB = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LEVEL_SUB = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)


def log(msg: str) -> None:
    unreal.log(f"[ArchVizUE5] {msg}")
    print(f"[ArchVizUE5] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 1. Preset Catalog (synced with pipeline/mood_presets.py)
# ---------------------------------------------------------------------------

FLOOR_PRESETS = [
    {
        "id": "oak_natural",
        "label": "Natural Oak",
        "tex_key": "laminate_floor_02",
        "tint": (0.72, 0.65, 0.56, 1.0),
        "rough_mult": 0.80,
        "uv_scale": 1.0,
        "specular": 0.48,
        "swatch": "#C8A982",
    },
    {
        "id": "oak_warm_parquet",
        "label": "Warm Honey Oak",
        "tex_key": "wood_floor",
        "tint": (0.66, 0.49, 0.34, 1.0),
        "rough_mult": 0.74,
        "uv_scale": 1.0,
        "specular": 0.52,
        "swatch": "#B58454",
    },
    {
        "id": "walnut_dark",
        "label": "Smoked Walnut",
        "tex_key": "wood_floor",
        "tint": (0.15, 0.095, 0.06, 1.0),
        "rough_mult": 0.68,
        "uv_scale": 1.1,
        "specular": 0.56,
        "swatch": "#4E3426",
    },
    {
        "id": "ash_scandi",
        "label": "Bleached Scandi Ash",
        "tex_key": "white_oak_veneer",
        "tint": (0.82, 0.78, 0.72, 1.0),
        "rough_mult": 0.86,
        "uv_scale": 1.0,
        "specular": 0.42,
        "swatch": "#DDD2C2",
    },
    {
        "id": "travertine_sand",
        "label": "Warm Travertine",
        "tex_key": "marble_01",
        "tint": (0.82, 0.77, 0.70, 1.0),
        "rough_mult": 0.42,
        "uv_scale": 0.65,
        "specular": 0.46,
        "swatch": "#D5C8B7",
    },
    {
        "id": "microcement",
        "label": "Architectural Microcement",
        "tex_key": "smooth_concrete_floor",
        "tint": (0.46, 0.45, 0.43, 1.0),
        "rough_mult": 0.60,
        "uv_scale": 0.85,
        "specular": 0.56,
        "swatch": "#98958E",
    },
]

WALL_PRESETS = [
    {
        "id": "archviz_white",
        "label": "Warm ArchViz White",
        "rgb_linear": (0.66, 0.64, 0.60, 1.0),
        "roughness": 0.86,
        "swatch": "#EFECE6",
    },
    {
        "id": "soft_greige",
        "label": "Soft Greige",
        "rgb_linear": (0.42, 0.39, 0.35, 1.0),
        "roughness": 0.85,
        "swatch": "#C6BEB2",
    },
    {
        "id": "taupe_cashmere",
        "label": "Milanese Taupe",
        "rgb_linear": (0.31, 0.25, 0.20, 1.0),
        "roughness": 0.86,
        "swatch": "#9E8D7F",
    },
    {
        "id": "linen_taupe",
        "label": "Taupe Linen Wallcovering",
        "rgb_linear": (0.40, 0.355, 0.31, 1.0),
        "roughness": 0.92,
        "swatch": "#A89C90",
        "tex_key": "rough_linen",
        "tex_blend": 1.0,
        "tex_gain": 2.3,
        "normal_strength": 1.0,
        "uv_scale": 1.5,
    },
    {
        "id": "linen_sand",
        "label": "Sand Linen Wallcovering",
        "rgb_linear": (0.58, 0.52, 0.45, 1.0),
        "roughness": 0.92,
        "swatch": "#CBBFAE",
        "tex_key": "rough_linen",
        "tex_blend": 0.9,
        "tex_gain": 2.1,
        "normal_strength": 1.0,
        "uv_scale": 3.2,
    },
    {
        "id": "warm_cashmere",
        "label": "Warm Cashmere",
        "rgb_linear": (0.50, 0.43, 0.36, 1.0),
        "roughness": 0.85,
        "swatch": "#D3C2AE",
    },
    {
        "id": "sage_mist",
        "label": "Sage Mist",
        "rgb_linear": (0.24, 0.32, 0.25, 1.0),
        "roughness": 0.86,
        "swatch": "#94A895",
    },
    {
        "id": "nordic_blue",
        "label": "Nordic Slate Blue",
        "rgb_linear": (0.18, 0.25, 0.34, 1.0),
        "roughness": 0.84,
        "swatch": "#7F97AE",
    },
    {
        "id": "charcoal_accent",
        "label": "Deep Charcoal",
        "rgb_linear": (0.055, 0.058, 0.064, 1.0),
        "roughness": 0.80,
        "swatch": "#34373C",
    },
]

# Per-apartment lighting and image settings. The defaults are the original settings (a27, a210 unchanged).
# loft: sun and sky about 8x stronger so daylight fills the interior and the 3000 K lamps are only accents
# (previously the only light came from 12 cd lamps at a 6500 K white balance, hence the orange image).
LOOK_DEFAULT = {
    "sun": 7.5, "sun_kelvin": 5600.0, "sky": 1.25, "spot": 12.0, "spot_bath": 32.0, "bath_kelvin": 3400.0,
    "rect": 5.5, "point": 7.5, "white_temp": None, "exposure_bias": 0.15, "bloom": 0.06, "contrast": 1.04,
    "saturation": 0.95, "window_gain": 1.0, "kelvin_min": 0.0, "sun_azimuth_offset": 0.0,
}
LOOKS = {
    "loft": {
        "sun": 70.0, "sun_kelvin": 5500.0, "sky": 16.0, "spot": 3.2, "spot_bath": 36.0, "bath_kelvin": 4300.0,
        "rect": 9.0, "point": 5.0, "white_temp": 5000.0, "exposure_bias": 0.2, "bloom": 0.05, "contrast": 1.09,
        "saturation": 1.0, "window_gain": 2.6, "kelvin_min": 3500.0, "sun_azimuth_offset": 100.0,
    },
}
LOOK = {**LOOK_DEFAULT, **LOOKS.get(os.environ.get("UE_APT_ID", ""), {})}

MOOD_DEFAULTS = {
    "kora_soft_loft": ("oak_natural", "archviz_white"),
    "warm_walnut_boucle": ("oak_natural", "archviz_white"),
    "scandi_minimal": ("ash_scandi", "archviz_white"),
    "japandi_calm": ("ash_scandi", "archviz_white"),
    "dark_editorial": ("walnut_dark", "soft_greige"),
    "milanese": ("travertine_sand", "linen_taupe"),
}


# ---------------------------------------------------------------------------
# 2. Import 2K PBR Textures
# ---------------------------------------------------------------------------

def import_texture_file(filepath: Path, dest_pkg: str, asset_name: str, kind: str) -> unreal.Texture2D | None:
    asset_path = f"{dest_pkg}/{asset_name}"
    if EAL.does_asset_exist(asset_path):
        tex = EAL.load_asset(asset_path)
    else:
        task = unreal.AssetImportTask()
        task.filename = str(filepath)
        task.destination_path = dest_pkg
        task.destination_name = asset_name
        task.automated = True
        task.replace_existing = True
        task.save = True
        AT.import_asset_tasks([task])
        tex = EAL.load_asset(asset_path)
    if not tex or not isinstance(tex, unreal.Texture2D):
        return None
    tex.set_editor_property("max_texture_size", 2048)
    if kind == "normal":
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
        tex.set_editor_property("srgb", False)
        tex.set_editor_property("flip_green_channel", True)
    elif kind in ("rough", "ao"):
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_GRAYSCALE)
        tex.set_editor_property("srgb", False)
    else:
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_DEFAULT)
        tex.set_editor_property("srgb", True)
    EAL.save_loaded_asset(tex)
    return tex


def import_staged_textures(staged: dict) -> dict[str, dict[str, unreal.Texture2D]]:
    out: dict[str, dict[str, unreal.Texture2D]] = {}
    for key, channels in staged.items():
        out[key] = {}
        for kind, fpath in channels.items():
            p = Path(fpath)
            if p.exists():
                tex = import_texture_file(p, TEX_PKG, f"T_{key}_{kind}", kind)
                if tex:
                    out[key][kind] = tex
    log(f"Imported texture sets: { {k: list(v.keys()) for k, v in out.items()} }")
    return out


# ---------------------------------------------------------------------------
# 3. Build Master PBR Materials & Material Instances
# ---------------------------------------------------------------------------

def create_or_recreate_asset(name: str, pkg_dir: str, asset_class, factory):
    full = f"{pkg_dir}/{name}"
    if EAL.does_asset_exist(full):
        EAL.delete_asset(full)
    return AT.create_asset(name, pkg_dir, asset_class, factory)


def build_floor_master(default_maps: dict) -> unreal.Material:
    mat = create_or_recreate_asset("M_ArchFloorMaster", MAT_PKG, unreal.Material, unreal.MaterialFactoryNew())
    MEL.delete_all_material_expressions(mat)

    tc = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, 0)
    uv_s = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -900, 140)
    uv_s.set_editor_property("parameter_name", "UVScale")
    uv_s.set_editor_property("default_value", 1.0)
    uv_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -680, 40)
    MEL.connect_material_expressions(tc, "", uv_mul, "A")
    MEL.connect_material_expressions(uv_s, "", uv_mul, "B")

    # BaseColor
    t_col = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -420, -260)
    t_col.set_editor_property("parameter_name", "BaseColorTex")
    if "color" in default_maps:
        t_col.set_editor_property("texture", default_maps["color"])
    MEL.connect_material_expressions(uv_mul, "", t_col, "UVs")

    tint = MEL.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -420, -40)
    tint.set_editor_property("parameter_name", "Tint")
    tint.set_editor_property("default_value", unreal.LinearColor(1.0, 1.0, 1.0, 1.0))

    col_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -140, -180)
    MEL.connect_material_expressions(t_col, "RGB", col_mul, "A")
    MEL.connect_material_expressions(tint, "RGB", col_mul, "B")
    MEL.connect_material_property(col_mul, "", unreal.MaterialProperty.MP_BASE_COLOR)

    # Specular
    spec = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -140, 20)
    spec.set_editor_property("parameter_name", "Specular")
    spec.set_editor_property("default_value", 0.48)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    # Roughness
    t_rgh = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -420, 180)
    t_rgh.set_editor_property("parameter_name", "RoughnessTex")
    t_rgh.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_GRAYSCALE)
    if "rough" in default_maps:
        t_rgh.set_editor_property("texture", default_maps["rough"])
    MEL.connect_material_expressions(uv_mul, "", t_rgh, "UVs")

    r_mult = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -420, 380)
    r_mult.set_editor_property("parameter_name", "RoughnessMult")
    r_mult.set_editor_property("default_value", 0.88)

    r_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -180, 240)
    MEL.connect_material_expressions(t_rgh, "R", r_mul, "A")
    MEL.connect_material_expressions(r_mult, "", r_mul, "B")

    r_clamp = MEL.create_material_expression(mat, unreal.MaterialExpressionClamp, -20, 240)
    r_clamp.set_editor_property("min_default", 0.08)
    r_clamp.set_editor_property("max_default", 0.96)
    MEL.connect_material_expressions(r_mul, "", r_clamp, "")
    MEL.connect_material_property(r_clamp, "", unreal.MaterialProperty.MP_ROUGHNESS)

    # Normal
    t_nrm = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -420, 520)
    t_nrm.set_editor_property("parameter_name", "NormalTex")
    t_nrm.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
    if "normal" in default_maps:
        t_nrm.set_editor_property("texture", default_maps["normal"])
    MEL.connect_material_expressions(uv_mul, "", t_nrm, "UVs")
    MEL.connect_material_property(t_nrm, "RGB", unreal.MaterialProperty.MP_NORMAL)

    MEL.recompile_material(mat)
    EAL.save_loaded_asset(mat)
    log("Built M_ArchFloorMaster")
    return mat


def build_wall_master(plaster_maps: dict) -> unreal.Material:
    mat = create_or_recreate_asset("M_ArchWallMaster", MAT_PKG, unreal.Material, unreal.MaterialFactoryNew())
    MEL.delete_all_material_expressions(mat)

    tc = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, 0)
    uv_s = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -900, 140)
    uv_s.set_editor_property("parameter_name", "UVScale")
    uv_s.set_editor_property("default_value", 2.0)
    uv_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -680, 40)
    MEL.connect_material_expressions(tc, "", uv_mul, "A")
    MEL.connect_material_expressions(uv_s, "", uv_mul, "B")

    paint = MEL.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -420, -240)
    paint.set_editor_property("parameter_name", "PaintColor")
    paint.set_editor_property("default_value", unreal.LinearColor(0.86, 0.84, 0.80, 1.0))

    if "color" in plaster_maps:
        t_col = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -420, -40)
        t_col.set_editor_property("parameter_name", "PlasterTex")
        t_col.set_editor_property("texture", plaster_maps["color"])
        MEL.connect_material_expressions(uv_mul, "", t_col, "UVs")

        # Subtle plaster variation multiplied cleanly onto paint color (lerp 0.88 white, 0.12 plaster)
        white_c = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -420, 140)
        white_c.set_editor_property("constant", unreal.LinearColor(1.0, 1.0, 1.0, 1.0))
        # Colourless texture (surface pattern only) with adjustable brightness and blend: paint gives the colour, fabric the texture
        desat = MEL.create_material_expression(mat, unreal.MaterialExpressionDesaturation, -320, -40)
        MEL.connect_material_expressions(t_col, "RGB", desat, "")
        gain_p = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -420, 60)
        gain_p.set_editor_property("parameter_name", "TexGain")
        gain_p.set_editor_property("default_value", 1.0)
        gain_m = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -260, 40)
        MEL.connect_material_expressions(desat, "", gain_m, "A")
        MEL.connect_material_expressions(gain_p, "", gain_m, "B")
        blend_p = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -420, 220)
        blend_p.set_editor_property("parameter_name", "TexBlend")
        blend_p.set_editor_property("default_value", 0.14)
        lerp_v = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -220, 20)
        MEL.connect_material_expressions(white_c, "", lerp_v, "A")
        MEL.connect_material_expressions(gain_m, "", lerp_v, "B")
        MEL.connect_material_expressions(blend_p, "", lerp_v, "Alpha")

        col_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -40, -140)
        MEL.connect_material_expressions(paint, "RGB", col_mul, "A")
        MEL.connect_material_expressions(lerp_v, "", col_mul, "B")
        MEL.connect_material_property(col_mul, "", unreal.MaterialProperty.MP_BASE_COLOR)
    else:
        MEL.connect_material_property(paint, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)

    spec = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -140, 100)
    spec.set_editor_property("parameter_name", "Specular")
    spec.set_editor_property("default_value", 0.25)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    rough = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -140, 220)
    rough.set_editor_property("parameter_name", "Roughness")
    rough.set_editor_property("default_value", 0.85)
    MEL.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)

    if "normal" in plaster_maps:
        t_nrm = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -420, 340)
        t_nrm.set_editor_property("parameter_name", "NormalTex")
        t_nrm.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
        t_nrm.set_editor_property("texture", plaster_maps["normal"])
        MEL.connect_material_expressions(uv_mul, "", t_nrm, "UVs")
        # Gentle plaster normal: lerp 75% flat (0,0,1) + 25% normal map so walls stay velvety smooth
        flat_n = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -420, 520)
        flat_n.set_editor_property("constant", unreal.LinearColor(0.0, 0.0, 1.0, 1.0))
        lerp_n = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -140, 420)
        nstr_p = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -420, 620)
        nstr_p.set_editor_property("parameter_name", "NormalStrength")
        nstr_p.set_editor_property("default_value", 0.28)
        MEL.connect_material_expressions(nstr_p, "", lerp_n, "Alpha")
        MEL.connect_material_expressions(flat_n, "", lerp_n, "A")
        MEL.connect_material_expressions(t_nrm, "RGB", lerp_n, "B")
        MEL.connect_material_property(lerp_n, "", unreal.MaterialProperty.MP_NORMAL)

    MEL.recompile_material(mat)
    EAL.save_loaded_asset(mat)
    log("Built M_ArchWallMaster")
    return mat


def build_glass_material() -> unreal.Material:
    mat = create_or_recreate_asset("M_ArchGlass", MAT_PKG, unreal.Material, unreal.MaterialFactoryNew())
    MEL.delete_all_material_expressions(mat)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    mat.set_editor_property("two_sided", True)
    try:
        mat.set_editor_property("translucency_lighting_mode", unreal.TranslucencyLightingMode.TLM_SURFACE)
    except Exception:
        pass
    # Unlit glass: lit translucency picked up blue sky light even in a windowless bathroom
    try:
        mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    except Exception:
        pass
    emi = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -300, -260)
    emi.set_editor_property("constant", unreal.LinearColor(0.03, 0.035, 0.035, 1.0))
    MEL.connect_material_property(emi, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)

    col = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -300, -120)
    col.set_editor_property("constant", unreal.LinearColor(0.008, 0.01, 0.01, 1.0))
    MEL.connect_material_property(col, "", unreal.MaterialProperty.MP_BASE_COLOR)

    spec = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, 0)
    spec.set_editor_property("r", 0.4)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    rgh = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, 100)
    rgh.set_editor_property("r", 0.03)
    MEL.connect_material_property(rgh, "", unreal.MaterialProperty.MP_ROUGHNESS)

    op = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, 200)
    op.set_editor_property("r", 0.06)
    MEL.connect_material_property(op, "", unreal.MaterialProperty.MP_OPACITY)

    MEL.recompile_material(mat)
    EAL.save_loaded_asset(mat)
    log("Built M_ArchGlass")
    return mat


def build_simple_matte_material(name: str, rgba: tuple, roughness: float = 0.85, metallic: float = 0.0) -> unreal.Material:
    mat = create_or_recreate_asset(name, MAT_PKG, unreal.Material, unreal.MaterialFactoryNew())
    MEL.delete_all_material_expressions(mat)
    col = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -280, -100)
    col.set_editor_property("constant", unreal.LinearColor(*rgba))
    MEL.connect_material_property(col, "", unreal.MaterialProperty.MP_BASE_COLOR)
    rgh = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -280, 40)
    rgh.set_editor_property("r", roughness)
    MEL.connect_material_property(rgh, "", unreal.MaterialProperty.MP_ROUGHNESS)
    if metallic > 0.0:
        met = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -280, 140)
        met.set_editor_property("r", metallic)
        MEL.connect_material_property(met, "", unreal.MaterialProperty.MP_METALLIC)
    MEL.recompile_material(mat)
    EAL.save_loaded_asset(mat)
    return mat


def build_window_backdrop_master(default_day: unreal.Texture2D | None, default_night: unreal.Texture2D | None) -> unreal.Material:
    """Unlit 360° photographic Warsaw skyline window backdrop with live Day/Golden/Night crossfade."""
    mat = create_or_recreate_asset("M_ArchWindowBackdrop", MAT_PKG, unreal.Material, unreal.MaterialFactoryNew())
    MEL.delete_all_material_expressions(mat)
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property("two_sided", True)

    t_day = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -520, -160)
    t_day.set_editor_property("parameter_name", "DayTex")
    if default_day:
        t_day.set_editor_property("texture", default_day)

    t_night = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -520, 120)
    t_night.set_editor_property("parameter_name", "NightTex")
    if default_night or default_day:
        t_night.set_editor_property("texture", default_night or default_day)

    blend = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -520, 340)
    blend.set_editor_property("parameter_name", "NightBlend")
    blend.set_editor_property("default_value", 0.0)

    lerp_dn = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -260, -20)
    MEL.connect_material_expressions(t_day, "RGB", lerp_dn, "A")
    MEL.connect_material_expressions(t_night, "RGB", lerp_dn, "B")
    MEL.connect_material_expressions(blend, "", lerp_dn, "Alpha")

    tint = MEL.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -260, 180)
    tint.set_editor_property("parameter_name", "SkyTint")
    tint.set_editor_property("default_value", unreal.LinearColor(1.0, 1.0, 1.0, 1.0))

    mul_t = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -60, 20)
    MEL.connect_material_expressions(lerp_dn, "", mul_t, "A")
    MEL.connect_material_expressions(tint, "RGB", mul_t, "B")

    gain = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -60, 200)
    gain.set_editor_property("parameter_name", "ExposureGain")
    gain.set_editor_property("default_value", 1.35)

    mul_g = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, 120, 60)
    MEL.connect_material_expressions(mul_t, "", mul_g, "A")
    MEL.connect_material_expressions(gain, "", mul_g, "B")

    MEL.connect_material_property(mul_g, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    MEL.recompile_material(mat)
    EAL.save_loaded_asset(mat)
    log("Built M_ArchWindowBackdrop (Unlit Day/Golden/Night panoramic shader)")
    return mat


def import_window_view_textures(win_views: dict) -> dict[str, unreal.Texture2D]:
    out: dict[str, unreal.Texture2D] = {}
    win_pkg = "/Game/Materials/WindowViews"
    # Scan both manifest paths and C:\work\ue5\textures\window_views
    # This apartment's views first (from the export, folder window_views/<apt>), then the shared fallbacks
    sources = {k: v for k, v in win_views.items() if not k.endswith("_old")}
    win_dir = TEX_DIR / "window_views"
    if win_dir.exists():
        for jpg in sorted(win_dir.glob("*.jpg")):
            sources.setdefault(jpg.stem, str(jpg))
    own_dir = win_dir / APT_ID
    for stem, fpath in sources.items():
        p = Path(fpath)
        if not p.exists():
            continue
        # A texture from the apartment's folder gets the apartment name so it never replaces another apartment's view
        asset_name = f"T_win_{stem}_{APT_ID}" if p.parent == own_dir else f"T_win_{stem}"
        asset_path = f"{win_pkg}/{asset_name}"
        if EAL.does_asset_exist(asset_path) and p.parent != own_dir:
            tex = EAL.load_asset(asset_path)
        else:
            task = unreal.AssetImportTask()
            task.filename = str(p)
            task.destination_path = win_pkg
            task.destination_name = asset_name
            task.automated = True
            task.replace_existing = True
            task.save = True
            AT.import_asset_tasks([task])
            tex = EAL.load_asset(asset_path)
        if tex and isinstance(tex, unreal.Texture2D):
            tex.set_editor_property("max_texture_size", 4096)
            tex.set_editor_property("srgb", True)
            tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_DEFAULT)
            EAL.save_loaded_asset(tex)
            out[stem] = tex
    log(f"Imported window view textures: {list(out.keys())}")
    return out


def build_window_view_instances(win_master: unreal.Material, wtex: dict[str, unreal.Texture2D]) -> dict[str, str]:
    specs = [
        ("warsaw_center_day", "warsaw_day", "warsaw_night", 0.0, (1.0, 1.0, 1.0, 1.0), 1.45),
        ("warsaw_center_golden", "warsaw_day", "warsaw_night", 0.28, (1.18, 0.86, 0.62, 1.0), 1.25),
        ("warsaw_center_night", "warsaw_day", "warsaw_night", 1.0, (0.95, 0.98, 1.08, 1.0), 1.15),
        ("warsaw_park_day", "warsaw_park_day", "warsaw_park_night", 0.0, (1.0, 1.0, 1.0, 1.0), 1.45),
        ("warsaw_park_golden", "warsaw_park_day", "warsaw_park_night", 0.28, (1.18, 0.86, 0.62, 1.0), 1.25),
        ("warsaw_park_night", "warsaw_park_day", "warsaw_park_night", 1.0, (0.95, 0.98, 1.08, 1.0), 1.15),
    ]
    out = {}
    for mi_id, dk, nk, nb, tint, gain in specs:
        dtex = wtex.get(dk) or wtex.get("warsaw_day")
        ntex = wtex.get(nk) or wtex.get("warsaw_night") or dtex
        if not dtex:
            continue
        wg = float(LOOK["window_gain"])
        mi_asset = f"MI_Window_{mi_id}" if wg == 1.0 else f"MI_Window_{mi_id}_{APT_ID}"
        gain = gain * wg
        mi = create_or_recreate_asset(mi_asset, MI_PKG, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(mi, win_master)
        MEL.set_material_instance_texture_parameter_value(mi, "DayTex", dtex)
        if ntex:
            MEL.set_material_instance_texture_parameter_value(mi, "NightTex", ntex)
        MEL.set_material_instance_scalar_parameter_value(mi, "NightBlend", nb)
        MEL.set_material_instance_vector_parameter_value(mi, "SkyTint", unreal.LinearColor(*tint))
        MEL.set_material_instance_scalar_parameter_value(mi, "ExposureGain", gain)
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
        out[mi_id] = mi.get_path_name()
    log(f"Created {len(out)} Window View Material Instances: {list(out.keys())}")
    return out


def build_material_instances(floor_master, wall_master, tex_sets: dict) -> tuple[dict, dict]:
    floor_mis = {}
    for fp in FLOOR_PRESETS:
        mi_name = f"MI_Floor_{fp['id']}"
        mi = create_or_recreate_asset(mi_name, MI_PKG, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(mi, floor_master)
        tset = tex_sets.get(fp["tex_key"], {})
        if "color" in tset:
            MEL.set_material_instance_texture_parameter_value(mi, "BaseColorTex", tset["color"])
        if "rough" in tset:
            MEL.set_material_instance_texture_parameter_value(mi, "RoughnessTex", tset["rough"])
        if "normal" in tset:
            MEL.set_material_instance_texture_parameter_value(mi, "NormalTex", tset["normal"])
        MEL.set_material_instance_vector_parameter_value(mi, "Tint", unreal.LinearColor(*fp["tint"]))
        MEL.set_material_instance_scalar_parameter_value(mi, "RoughnessMult", fp["rough_mult"])
        MEL.set_material_instance_scalar_parameter_value(mi, "UVScale", fp["uv_scale"])
        MEL.set_material_instance_scalar_parameter_value(mi, "Specular", fp["specular"])
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
        floor_mis[fp["id"]] = mi.get_path_name()

    wall_mis = {}
    for wp in WALL_PRESETS:
        mi_name = f"MI_Wall_{wp['id']}"
        mi = create_or_recreate_asset(mi_name, MI_PKG, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(mi, wall_master)
        MEL.set_material_instance_vector_parameter_value(mi, "PaintColor", unreal.LinearColor(*wp["rgb_linear"]))
        MEL.set_material_instance_scalar_parameter_value(mi, "Roughness", wp["roughness"])
        if wp.get("tex_key"):
            wset = tex_sets.get(wp["tex_key"], {})
            if "color" in wset:
                MEL.set_material_instance_texture_parameter_value(mi, "PlasterTex", wset["color"])
            if "normal" in wset:
                MEL.set_material_instance_texture_parameter_value(mi, "NormalTex", wset["normal"])
            MEL.set_material_instance_scalar_parameter_value(mi, "TexBlend", wp.get("tex_blend", 0.14))
            MEL.set_material_instance_scalar_parameter_value(mi, "TexGain", wp.get("tex_gain", 1.0))
            MEL.set_material_instance_scalar_parameter_value(mi, "NormalStrength", wp.get("normal_strength", 0.28))
            MEL.set_material_instance_scalar_parameter_value(mi, "UVScale", wp.get("uv_scale", 2.0))
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
        wall_mis[wp["id"]] = mi.get_path_name()

    log(f"Created {len(floor_mis)} floor MIs and {len(wall_mis)} wall MIs")
    return floor_mis, wall_mis


# ---------------------------------------------------------------------------
# 4. Import Modular GLBs via UE 5.8 Interchange (Combined StaticMesh per GLB)
# ---------------------------------------------------------------------------

def ensure_combined_gltf_pipeline() -> unreal.SoftObjectPath | None:
    """Create a saved InterchangeGenericAssetsPipeline asset with CombineStaticMeshesBehavior=ALL."""
    pipe_pkg = "/Game/Pipelines/P_ArchCombined"
    pipe = None
    if EAL.does_asset_exist(pipe_pkg):
        EAL.delete_asset(pipe_pkg)

    # Duplicate Engine's built-in DefaultAssetsPipeline (already properly configured for PBR/glTF)
    candidates = [
        "/Interchange/Pipelines/DefaultAssetsPipeline",
        "/InterchangeAssets/Pipelines/DefaultAssetsPipeline",
    ]
    for cand in candidates:
        if EAL.does_asset_exist(cand):
            if EAL.duplicate_asset(cand, pipe_pkg):
                pipe = EAL.load_asset(pipe_pkg)
                log(f"Duplicated {cand} -> {pipe_pkg}")
                break

    if pipe is None:
        # Discover any InterchangeGenericAssetsPipeline under /Interchange
        for ap in EAL.list_assets("/Interchange", recursive=True, include_folder=False):
            if "DefaultAssetsPipeline" in ap or "AssetsPipeline" in ap:
                if EAL.duplicate_asset(ap, pipe_pkg):
                    pipe = EAL.load_asset(pipe_pkg)
                    log(f"Discovered & duplicated {ap} -> {pipe_pkg}")
                    break

    if pipe is None:
        log("ERROR: Could not locate DefaultAssetsPipeline under /Interchange!")
        return None

    try:
        pipe.set_editor_property("reimport_strategy", unreal.ReimportStrategyFlags.APPLY_NO_PROPERTIES)
        mp = pipe.get_editor_property("mesh_pipeline")
        if mp:
            mp.set_editor_property("import_static_meshes", True)
            mp.set_editor_property("build_nanite", False)
            mp.set_editor_property(
                "combine_static_meshes_behavior",
                unreal.InterchangeCombineStaticMeshesBehavior.ALL,
            )
            try:
                mp.set_editor_property("generate_lightmap_u_vs", False)
            except Exception:
                pass
        EAL.save_loaded_asset(pipe)
        sop = unreal.SoftObjectPath(pipe.get_path_name())
        log(f"Saved combined Interchange pipeline asset: {pipe.get_path_name()}")
        return sop
    except Exception as e:
        log(f"Interchange pipeline config error: {e}")
        return None


COMBINED_PIPE_SOP: unreal.SoftObjectPath | None = None


def import_glb_as_static_mesh(glb_path: Path, dest_pkg: str, asset_name: str) -> list[unreal.StaticMesh]:
    global COMBINED_PIPE_SOP
    if not glb_path.exists():
        return []
    sub_pkg = f"{dest_pkg}/{asset_name}"
    force_reimport = os.environ.get("UE_FORCE_REIMPORT", "0") == "1"
    reimport_set = {s.strip() for s in os.environ.get("UE_REIMPORT_MODULES", "").split(",") if s.strip()}
    if asset_name in reimport_set:
        force_reimport = True

    # Reuse already-imported single combined StaticMesh for rapid 20-second level rebuilds!
    if not force_reimport and EAL.does_directory_exist(sub_pkg):
        existing = [
            EAL.load_asset(ap)
            for ap in EAL.list_assets(sub_pkg, recursive=True, include_folder=False)
        ]
        existing_sms = [o for o in existing if isinstance(o, unreal.StaticMesh)]
        if len(existing_sms) == 1:
            log(f"Reusing cached combined StaticMesh for {glb_path.name} in {sub_pkg}")
            return existing_sms

    if EAL.does_directory_exist(sub_pkg):
        EAL.delete_directory(sub_pkg)

    if COMBINED_PIPE_SOP is None:
        COMBINED_PIPE_SOP = ensure_combined_gltf_pipeline()

    mgr = unreal.InterchangeManager.get_interchange_manager_scripted()
    src = unreal.InterchangeManager.create_source_data(str(glb_path))
    params = unreal.ImportAssetParameters()
    params.is_automated = True
    if COMBINED_PIPE_SOP is not None:
        params.override_pipelines = [COMBINED_PIPE_SOP]

    ok = mgr.import_asset(sub_pkg, src, params)
    if not ok:
        log(f"Interchange import_asset returned False for {glb_path.name}, trying AssetImportTask...")
        task = unreal.AssetImportTask()
        task.filename = str(glb_path)
        task.destination_path = sub_pkg
        task.destination_name = asset_name
        task.automated = True
        task.replace_existing = True
        task.save = True
        AT.import_asset_tasks([task])

    meshes = []
    for ap in EAL.list_assets(sub_pkg, recursive=True, include_folder=False):
        obj = EAL.load_asset(ap)
        if isinstance(obj, unreal.StaticMesh):
            meshes.append(obj)
        elif isinstance(obj, unreal.Texture2D):
            try:
                obj.set_editor_property("max_texture_size", 2048)
                EAL.save_loaded_asset(obj)
            except Exception:
                pass
    log(f"Imported {glb_path.name} -> {len(meshes)} StaticMesh(es) in {sub_pkg}")
    return meshes


def set_complex_collision(sm: unreal.StaticMesh) -> None:
    try:
        bs = sm.get_editor_property("body_setup")
        if bs:
            bs.set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
            EAL.save_loaded_asset(sm)
    except Exception as e:
        log(f"Collision setup warning on {sm.get_name()}: {e}")


# ---------------------------------------------------------------------------
# 5. Scene Assembly
# ---------------------------------------------------------------------------

def spawn_static_mesh(
    sm: unreal.StaticMesh,
    label: str,
    location: unreal.Vector = unreal.Vector(0, 0, 0),
    rotation: unreal.Rotator = unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0),
    movable: bool = False,
    collision_profile: str = "BlockAll",
    cast_shadow: bool = True,
    override_mat: unreal.MaterialInterface | None = None,
) -> unreal.StaticMeshActor:
    actor = ACTOR_SUB.spawn_actor_from_class(unreal.StaticMeshActor, location, rotation)
    actor.set_actor_label(label)
    smc = actor.static_mesh_component
    smc.set_static_mesh(sm)
    smc.set_mobility(unreal.ComponentMobility.MOVABLE if movable else unreal.ComponentMobility.STATIC)
    smc.set_collision_profile_name(collision_profile)
    smc.set_cast_shadow(cast_shadow)
    if override_mat is not None:
        num_mats = max(1, smc.get_num_materials())
        for idx in range(num_mats):
            smc.set_material(idx, override_mat)
    return actor


def look_at_rotator(pos: unreal.Vector, tgt: unreal.Vector) -> unreal.Rotator:
    dx, dy, dz = tgt.x - pos.x, tgt.y - pos.y, tgt.z - pos.z
    horiz = max(1e-4, math.hypot(dx, dy))
    yaw = math.degrees(math.atan2(dy, dx))
    pitch = math.degrees(math.atan2(dz, horiz))
    return unreal.Rotator(pitch=pitch, yaw=yaw, roll=0.0)


def build_exterior_skyline(center_ue: unreal.Vector, radius_cm: float = 11500.0):
    """Build procedural 3D Warsaw-style sunlit architectural towers outside windows (upright skyline horizon!)."""
    cube = EAL.load_asset("/Engine/BasicShapes/Cube.Cube")
    plane = EAL.load_asset("/Engine/BasicShapes/Plane.Plane")
    if not cube:
        return
    m_facade_light = build_simple_matte_material("M_CityFacadeLight", (0.74, 0.72, 0.68, 1.0), 0.78)
    m_facade_warm = build_simple_matte_material("M_CityFacadeWarm", (0.60, 0.56, 0.50, 1.0), 0.80)
    m_facade_glass = build_simple_matte_material("M_CityFacadeGlass", (0.22, 0.30, 0.38, 1.0), 0.14, metallic=0.25)
    m_ground = build_simple_matte_material("M_CityGround", (0.26, 0.28, 0.25, 1.0), 0.92)
    mats = [m_facade_light, m_facade_warm, m_facade_glass]

    # Ground plane 22m below apartment (7th floor view!)
    if plane:
        g = spawn_static_mesh(plane, "ExteriorGround", unreal.Vector(center_ue.x, center_ue.y, -2200.0), collision_profile="NoCollision", cast_shadow=False, override_mat=m_ground)
        g.set_actor_scale3d(unreal.Vector(1200.0, 1200.0, 1.0))

    # Ring of 32 realistic upright Warsaw architectural skyline towers along the distant horizon
    for i in range(32):
        ang = (2.0 * math.pi * i) / 32.0 + (0.04 if i % 2 else -0.04)
        dist = radius_cm + (i % 4) * 3800.0 + ((i * 919) % 2400)
        bx = center_ue.x + math.cos(ang) * dist
        by = center_ue.y + math.sin(ang) * dist
        bw = 14.0 + ((i * 17) % 16)   # meters (Cube is 100cm = 1m)
        bd = 12.0 + ((i * 11) % 12)
        bh = 18.0 + ((i * 23) % 34)   # 18m..52m so top 60% of window reveals open blue sky & clouds!
        bz = -2200.0 + (bh * 50.0)
        b = spawn_static_mesh(
            cube,
            f"ExteriorTower_{i:02d}",
            unreal.Vector(bx, by, bz),
            unreal.Rotator(roll=0.0, pitch=0.0, yaw=float((i % 4) * 22.5)),
            collision_profile="NoCollision",
            cast_shadow=False,
            override_mat=mats[i % len(mats)],
        )
        b.set_actor_scale3d(unreal.Vector(bw, bd, bh))
    log("Spawned 32 upright Warsaw exterior skyline towers")


def main() -> None:
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Manifest not found: {MANIFEST_PATH}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    mood_id = manifest.get("mood", "warm_walnut_boucle")
    def_floor_id, def_wall_id = MOOD_DEFAULTS.get(mood_id, ("oak_natural", "archviz_white"))
    log(f"Building UE 5.8 Apartment '{APT_ID}' (mood={mood_id}, default floor={def_floor_id}, wall={def_wall_id})")

    # 1. Textures & Materials
    tex_sets = import_staged_textures(manifest.get("staged_textures", {}))
    wtex = import_window_view_textures(manifest.get("window_views", {}))
    default_floor_maps = tex_sets.get("laminate_floor_02") or next(iter(tex_sets.values()), {})
    plaster_maps = tex_sets.get("painted_plaster_wall", {})
    floor_master = build_floor_master(default_floor_maps)
    wall_master = build_wall_master(plaster_maps)
    glass_mat = build_glass_material()
    floor_mis, wall_mis = build_material_instances(floor_master, wall_master, tex_sets)
    win_mis = {}
    if wtex:
        win_master = build_window_backdrop_master(wtex.get("warsaw_day"), wtex.get("warsaw_night"))
        win_mis = build_window_view_instances(win_master, wtex)

    mi_floor_default = EAL.load_asset(floor_mis[def_floor_id])
    mi_wall_default = EAL.load_asset(wall_mis[def_wall_id])
    def_win_key = "warsaw_park_day" if APT_ID == "a210" and "warsaw_park_day" in win_mis else "warsaw_center_day"
    mi_win_default = EAL.load_asset(win_mis[def_win_key]) if def_win_key in win_mis else None

    # 2. Import modular GLBs
    mod_meshes: dict[str, list[unreal.StaticMesh]] = {}
    for mod_name, glb_str in manifest.get("modules", {}).items():
        mod_meshes[mod_name] = import_glb_as_static_mesh(Path(glb_str), f"{APT_PKG}/Modules", mod_name)

    door_meshes: dict[str, list[unreal.StaticMesh]] = {}
    for dinfo in manifest.get("doors", []):
        did = dinfo["id"]
        door_meshes[did] = import_glb_as_static_mesh(Path(dinfo["glb_abs"]), f"{APT_PKG}/Doors", did)

    # 3. Create or cleanly wipe existing level (prevents duplicate actors from prior runs!)
    if EAL.does_asset_exist(MAP_PKG):
        LEVEL_SUB.load_level(MAP_PKG)
        removed = 0
        for act in list(ACTOR_SUB.get_all_level_actors()):
            cname = act.get_class().get_name()
            if cname in ("WorldSettings", "Brush", "WorldDataLayers", "WorldPartitionMiniMap", "AbstractNavData"):
                continue
            try:
                if ACTOR_SUB.destroy_actor(act):
                    removed += 1
            except Exception:
                pass
        log(f"Cleaned existing level {MAP_PKG} (removed {removed} old actors)")
    else:
        LEVEL_SUB.new_level(MAP_PKG)
        log(f"Created new level {MAP_PKG}")

    # 4. Spawn architectural shell & furniture
    actor_registry: dict = {
        "apt_id": APT_ID,
        "map_path": MAP_PKG,
        "mood": mood_id,
        "default_floor": def_floor_id,
        "default_wall": def_wall_id,
        "floor_presets": [{**p, "mi_path": floor_mis[p["id"]]} for p in FLOOR_PRESETS],
        "wall_presets": [{**p, "mi_path": wall_mis[p["id"]]} for p in WALL_PRESETS],
        "actors": {},
        "doors": [],
        "lights": {"ceiling": [], "kitchen": [], "accent": []},
        "cameras": [],
        "rooms": manifest.get("rooms", []),
        "sun_scale": round(float(LOOK["sun"]) / 7.5, 3),
        "sun_azimuth_offset": float(LOOK["sun_azimuth_offset"]),
    }

    def spawn_module(mod_name: str, label: str, movable: bool, collision: str, complex_col: bool, cast_shadow: bool, override_mat=None):
        sms = mod_meshes.get(mod_name, [])
        spawned = []
        for idx, sm in enumerate(sms):
            if complex_col:
                set_complex_collision(sm)
            lbl = label if len(sms) == 1 else f"{label}_{idx}"
            a = spawn_static_mesh(
                sm,
                lbl,
                movable=movable,
                collision_profile=collision,
                cast_shadow=cast_shadow,
                override_mat=override_mat,
            )
            spawned.append(a)
        return spawned

    floor_actors = spawn_module("shell_floor_wood", "ArchFloorWood", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True, override_mat=mi_floor_default)
    bath_actors = spawn_module("shell_floor_bath", "ArchFloorBath", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True)
    spawn_module("shell_floor_terrace", "ArchFloorTerrace", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True)
    wall_actors = spawn_module("shell_walls", "ArchWalls", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True, override_mat=mi_wall_default)
    ceiling_actors = spawn_module("shell_ceiling", "ArchCeiling", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True)
    spawn_module("shell_trim", "ArchTrim", movable=False, collision="NoCollision", complex_col=False, cast_shadow=True)
    spawn_module("shell_windows_frame", "ArchWinFrame", movable=False, collision="BlockAll", complex_col=True, cast_shadow=True)
    spawn_module("shell_windows_glass", "ArchWinGlass", movable=False, collision="NoCollision", complex_col=False, cast_shadow=False, override_mat=glass_mat)
    backdrop_actors = spawn_module("shell_window_backdrop", "ArchWindowBackdrop", movable=False, collision="NoCollision", complex_col=False, cast_shadow=False, override_mat=mi_win_default)
    spawn_module("furniture", "ArchFurniture", movable=False, collision="NoCollision", complex_col=False, cast_shadow=True)

    actor_registry["actors"]["floor_wood_components"] = [a.static_mesh_component.get_path_name() for a in floor_actors]
    actor_registry["actors"]["walls_components"] = [a.static_mesh_component.get_path_name() for a in wall_actors]
    actor_registry["actors"]["window_backdrop_components"] = [a.static_mesh_component.get_path_name() for a in backdrop_actors]
    actor_registry["actors"]["ceiling_actors"] = [a.get_path_name() for a in ceiling_actors]  # the 3D plan view hides the ceiling
    actor_registry["window_view_mis"] = win_mis
    actor_registry["default_window_view"] = "warsaw_park" if APT_ID == "a210" else "warsaw_center"

    # 5. Exact deterministic Blender -> UE5 Interchange glTF coordinate transform!
    # UE5 glTF Interchange ALWAYS maps Blender (x, y, z) -> UE5 (100*x, -100*y, 100*z).
    # (Do NOT auto-flip axes from multi-room bath averages, which can cancel Y on apartments with both WC + Bath!)
    bl_min = manifest["floor_bbox_bl"]["min"]
    bl_max = manifest["floor_bbox_bl"]["max"]
    bl_center = [(bl_min[k] + bl_max[k]) * 0.5 for k in range(3)]

    swap_xy = False
    sx, sy, sz = 100.0, -100.0, 100.0
    ox, oy, oz = 0.0, 0.0, 0.0
    log(f"Coord transform locked (glTF->UE5 standard): swap_xy={swap_xy} sx={sx} sy={sy} sz={sz}")

    if bath_actors:
        b_orig, b_ext = bath_actors[0].get_actor_bounds(False)
        log(f"Bath UE bounds center=({b_orig.x:.1f}, {b_orig.y:.1f}, {b_orig.z:.1f}) ext=({b_ext.x:.1f}, {b_ext.y:.1f})")

    if floor_actors:
        origin, extent = floor_actors[0].get_actor_bounds(False)
        log(f"Floor UE bounds center=({origin.x:.1f},{origin.y:.1f},{origin.z:.1f}) ext=({extent.x:.1f},{extent.y:.1f},{extent.z:.1f})")

    def bl_to_ue(p3) -> unreal.Vector:
        x_in = p3[1] if swap_xy else p3[0]
        y_in = p3[0] if swap_xy else p3[1]
        return unreal.Vector(sx * x_in + ox, sy * y_in + oy, sz * p3[2] + oz)

    def bl_yaw_to_ue(yaw_deg: float) -> float:
        rad = math.radians(yaw_deg)
        dx, dy = math.cos(rad), math.sin(rad)
        ux = sx * (dy if swap_xy else dx)
        uy = sy * (dx if swap_xy else dy)
        return math.degrees(math.atan2(uy, ux))

    # 6. Spawn Hinged Doors at calibrated hinge coordinates (Movable so RemoteControl swings them!)
    for dinfo in manifest.get("doors", []):
        did = dinfo["id"]
        sms = door_meshes.get(did, [])
        if not sms:
            continue
        hinge_ue = bl_to_ue(dinfo["hinge_bl"])
        base_yaw_ue = bl_yaw_to_ue(0.0)
        closed_yaw_ue = bl_yaw_to_ue(dinfo["closed_yaw_bl_deg"]) - base_yaw_ue
        open_yaw_ue = bl_yaw_to_ue(dinfo["open_yaw_bl_deg"]) - base_yaw_ue
        init_yaw = open_yaw_ue if dinfo.get("default_open", True) else closed_yaw_ue
        d_actor = spawn_static_mesh(
            sms[0],
            f"Door_{did}",
            location=hinge_ue,
            rotation=unreal.Rotator(roll=0.0, pitch=0.0, yaw=init_yaw),
            movable=True,
            collision_profile="NoCollision",
            cast_shadow=True,
        )
        actor_registry["doors"].append({
            "id": did,
            "label": f"Door {did.split('_')[-1]}",
            "actor_path": d_actor.get_path_name(),
            "hinge_ue": [round(hinge_ue.x, 2), round(hinge_ue.y, 2), round(hinge_ue.z, 2)],
            "closed_yaw": round(closed_yaw_ue, 2),
            "open_yaw": round(open_yaw_ue, 2),
            "is_open": bool(dinfo.get("default_open", True)),
        })

    # 7. UE 5.8 Lumen Physical Sky, Sun, Clouds, Fog, Exterior City & PostProcessVolume
    # Direct sun azimuth through each apartment's primary panoramic glazing!
    sun_pitch = -26.0 if APT_ID == "loft" else -28.0
    sun_yaw = 198.0 if APT_ID == "loft" else 54.0
    sun_int = float(LOOK["sun"])
    sun = ACTOR_SUB.spawn_actor_from_class(unreal.DirectionalLight, unreal.Vector(0, 0, 500), unreal.Rotator(roll=0.0, pitch=sun_pitch, yaw=sun_yaw))
    sun.set_actor_label("ArchvizSun")
    sc = sun.light_component
    sc.set_mobility(unreal.ComponentMobility.MOVABLE)
    sc.set_intensity(sun_int)
    sc.set_use_temperature(True)
    sc.set_temperature(float(LOOK["sun_kelvin"]))
    try:
        sc.set_editor_property("atmosphere_sun_light", True)
        sc.set_editor_property("light_source_angle", 1.8)
        sc.set_editor_property("cast_shadows", True)
    except Exception as e:
        log(f"Sun prop note: {e}")
    actor_registry["actors"]["sun"] = sun.get_path_name()
    actor_registry["actors"]["sun_component"] = sc.get_path_name()

    sky_atmo = ACTOR_SUB.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(0, 0, 0), unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
    sky_atmo.set_actor_label("ArchvizSkyAtmo")

    sky_light = ACTOR_SUB.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(0, 0, 400), unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
    sky_light.set_actor_label("ArchvizSkyLight")
    slc = sky_light.light_component
    slc.set_mobility(unreal.ComponentMobility.MOVABLE)
    slc.set_intensity(float(LOOK["sky"]))
    try:
        slc.set_editor_property("real_time_capture", True)
        slc.set_editor_property("lower_hemisphere_is_black", False)
    except Exception as e:
        log(f"SkyLight prop note: {e}")

    try:
        clouds = ACTOR_SUB.spawn_actor_from_class(unreal.VolumetricCloud, unreal.Vector(0, 0, 0), unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
        clouds.set_actor_label("ArchvizClouds")
    except Exception:
        pass

    fog = ACTOR_SUB.spawn_actor_from_class(unreal.ExponentialHeightFog, unreal.Vector(0, 0, 0), unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
    fog.set_actor_label("ArchvizFog")
    try:
        fc = fog.component
        fc.set_fog_density(0.0025)
        fc.set_start_distance(4500.0)
    except Exception:
        pass

    # Export calibrated indoor walkable floor rects in UE cm for the walk's horizontal wall-sliding physics.
    walk_rects_ue = []
    for r4 in manifest.get("walk_rects_bl", []):
        u0 = bl_to_ue([r4[0], r4[1], 0.0])
        u1 = bl_to_ue([r4[2], r4[3], 0.0])
        walk_rects_ue.append([
            round(min(u0.x, u1.x), 1),
            round(min(u0.y, u1.y), 1),
            round(max(u0.x, u1.x), 1),
            round(max(u0.y, u1.y), 1),
        ])
    actor_registry["walk_rects_ue"] = walk_rects_ue
    # Walkthrough collision map computed from geometry in the Blender export (already in UE cm)
    if manifest.get("walk_grid"):
        actor_registry["walk_grid"] = manifest["walk_grid"]
    actor_registry["height_cm"] = round(float(manifest.get("height_m", 2.9)) * 100.0, 1)

    # Real photographic Warsaw skyline backdrop replaces blocky grey exterior cubes!
    center_ue = bl_to_ue(bl_center)
    if not backdrop_actors:
        build_exterior_skyline(center_ue)

    # PostProcessVolume (Unbound, GTA-6 / Kora crisp Lumen HWRT quality)
    ppv = ACTOR_SUB.spawn_actor_from_class(unreal.PostProcessVolume, center_ue, unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
    ppv.set_actor_label("ArchvizPostProcess")
    ppv.set_editor_property("unbound", True)
    s = ppv.get_editor_property("settings")
    for k, v in [
        ("override_dynamic_global_illumination_method", True),
        ("dynamic_global_illumination_method", unreal.DynamicGlobalIlluminationMethod.LUMEN),
        ("override_reflection_method", True),
        ("reflection_method", unreal.ReflectionMethod.LUMEN),
        ("override_lumen_scene_lighting_quality", True),
        ("lumen_scene_lighting_quality", 2.0),
        ("override_lumen_final_gather_quality", True),
        ("lumen_final_gather_quality", 2.0),
        ("override_lumen_reflection_quality", True),
        ("lumen_reflection_quality", 2.0),
        ("override_auto_exposure_method", True),
        ("auto_exposure_method", unreal.AutoExposureMethod.AEM_HISTOGRAM),
        ("override_auto_exposure_bias", True),
        ("auto_exposure_bias", (0.28 if APT_ID == "loft" else 0.15) if APT_ID not in LOOKS else float(LOOK["exposure_bias"])),
        ("override_auto_exposure_min_brightness", True),
        ("auto_exposure_min_brightness", 0.35),
        ("override_auto_exposure_max_brightness", True),
        ("auto_exposure_max_brightness", 2.8),
        ("override_bloom_intensity", True),
        ("bloom_intensity", (0.04 if APT_ID == "loft" else 0.06) if APT_ID not in LOOKS else float(LOOK["bloom"])),
        ("override_bloom_threshold", True),
        ("bloom_threshold", 2.0),
        ("override_vignette_intensity", True),
        ("vignette_intensity", 0.10),
        ("override_motion_blur_amount", True),
        ("motion_blur_amount", 0.0),
        ("override_color_contrast", True),
        ("color_contrast", unreal.Vector4(LOOK["contrast"], LOOK["contrast"], LOOK["contrast"], 1.0)),
        ("override_color_saturation", True),
        ("color_saturation", unreal.Vector4(LOOK["saturation"], LOOK["saturation"], LOOK["saturation"], 1.0)),
    ] + ([("override_white_temp", True), ("white_temp", float(LOOK["white_temp"]))] if LOOK["white_temp"] else []):
        try:
            s.set_editor_property(k, v)
        except Exception:
            pass
    ppv.set_editor_property("settings", s)
    actor_registry["actors"]["post_process"] = ppv.get_path_name()

    # 8. Practical Interior Lights (pointed straight DOWN with pitch=-90!)
    for idx, li in enumerate(manifest.get("lights", [])):
        pos_ue = bl_to_ue(li["pos_bl"])
        raw_grp = li.get("group", "ceiling")
        grp = "kitchen" if "kitchen" in raw_grp else ("accent" if raw_grp in ("accent", "pendant") else "ceiling")
        kind = li.get("type", li.get("kind", "spot"))
        temp = max(float(LOOK["kelvin_min"]), float(li.get("kelvin", li.get("color_temp", 3000))))
        if kind == "spot":
            la = ACTOR_SUB.spawn_actor_from_class(unreal.SpotLight, pos_ue, unreal.Rotator(roll=0.0, pitch=-90.0, yaw=0.0))
            la.set_actor_label(f"Light_{grp}_{idx:02d}")
            lc = la.light_component
            lc.set_mobility(unreal.ComponentMobility.MOVABLE)
            # Bathroom needs slightly brighter fill since it has no window
            is_bath = any(k in li.get("room", "").lower() for k in ("łazien", "wc", "bath", "toilet"))
            lc.set_intensity(float(LOOK["spot_bath"]) if is_bath else float(LOOK["spot"]))
            lc.set_use_temperature(True)
            lc.set_temperature(float(LOOK["bath_kelvin"]) if is_bath else temp)
            lc.set_attenuation_radius(380.0)
            lc.set_inner_cone_angle(34.0)
            lc.set_outer_cone_angle(68.0)
            lc.set_source_radius(6.0)
            lc.set_cast_shadows(False)
        elif kind == "rect":
            la = ACTOR_SUB.spawn_actor_from_class(unreal.RectLight, pos_ue, unreal.Rotator(roll=0.0, pitch=-90.0, yaw=0.0))
            la.set_actor_label(f"Light_{grp}_{idx:02d}")
            lc = la.light_component
            lc.set_mobility(unreal.ComponentMobility.MOVABLE)
            lc.set_intensity(float(LOOK["rect"]))
            lc.set_use_temperature(True)
            lc.set_temperature(temp)
            lc.set_attenuation_radius(240.0)
            lc.set_source_width(float(li.get("width_m", 1.1)) * 100.0)
            lc.set_source_height(8.0)
            lc.set_cast_shadows(False)
        else:
            la = ACTOR_SUB.spawn_actor_from_class(unreal.PointLight, pos_ue, unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
            la.set_actor_label(f"Light_{grp}_{idx:02d}")
            lc = la.light_component
            lc.set_mobility(unreal.ComponentMobility.MOVABLE)
            lc.set_intensity(float(LOOK["point"]) * float(li.get("gain", 1.0)))
            lc.set_use_temperature(True)
            lc.set_temperature(temp)
            lc.set_attenuation_radius(320.0)
            # Zero source radius + zero specular prevents floating white orb artifacts inside HWRT mirrors!
            lc.set_source_radius(0.0)
            try:
                lc.set_editor_property("specular_scale", 0.0)
            except Exception:
                pass
            lc.set_cast_shadows(False)
        actor_registry["lights"].setdefault(grp, []).append(lc.get_path_name())

    log(f"Spawned lights: ceiling={len(actor_registry['lights']['ceiling'])}, kitchen={len(actor_registry['lights']['kitchen'])}, accent={len(actor_registry['lights']['accent'])}")

    # 9. PlayerStart + CineCameraActor (ArchvizCineCam) + Curated Camera Manifest
    sp = manifest["spawn"]
    sp_pos = bl_to_ue(sp["pos_bl"])
    sp_tgt = bl_to_ue(sp["target_bl"])
    sp_rot = look_at_rotator(sp_pos, sp_tgt)
    ps = ACTOR_SUB.spawn_actor_from_class(unreal.PlayerStart, sp_pos, unreal.Rotator(roll=0.0, pitch=0.0, yaw=sp_rot.yaw))
    ps.set_actor_label("ArchvizPlayerStart")
    actor_registry["spawn_ue"] = {
        "location": [round(sp_pos.x, 2), round(sp_pos.y, 2), round(sp_pos.z, 2)],
        "rotation": [0.0, round(sp_rot.yaw, 2), 0.0],
    }

    for cm in manifest.get("cameras", []):
        cp = bl_to_ue(cm["pos_bl"])
        ct = bl_to_ue(cm["target_bl"])
        cr = look_at_rotator(cp, ct)
        dist = math.sqrt((ct.x - cp.x) ** 2 + (ct.y - cp.y) ** 2 + (ct.z - cp.z) ** 2)
        actor_registry["cameras"].append({
            "name": cm["name"],
            "label": cm["name"].replace("_", " ").title(),
            "location": [round(cp.x, 2), round(cp.y, 2), round(cp.z, 2)],
            "rotation": [round(cr.pitch, 2), round(cr.yaw, 2), 0.0],
            "lens_mm": float(cm.get("lens_mm", 24)),
            "dof_macro": bool(cm.get("dof_macro", False)),
            "focus_distance_cm": round(dist, 1),
            "aperture": 1.8 if cm.get("dof_macro") else 5.6,
        })

    c0 = actor_registry["cameras"][0] if actor_registry["cameras"] else {
        "location": [sp_pos.x, sp_pos.y, sp_pos.z],
        "rotation": [sp_rot.pitch, sp_rot.yaw, 0.0],
        "lens_mm": 24.0,
        "focus_distance_cm": 350.0,
        "aperture": 5.6,
    }
    cine = ACTOR_SUB.spawn_actor_from_class(
        unreal.CineCameraActor,
        unreal.Vector(*c0["location"]),
        unreal.Rotator(roll=0.0, pitch=c0["rotation"][0], yaw=c0["rotation"][1]),
    )
    cine.set_actor_label("ArchvizCineCam")
    cc = cine.get_cine_camera_component()
    try:
        fb = cc.get_editor_property("filmback")
        fb.set_editor_property("sensor_width", 36.0)
        fb.set_editor_property("sensor_height", 20.25)
        cc.set_editor_property("filmback", fb)
    except Exception:
        pass
    cc.set_editor_property("current_focal_length", max(18.0, float(c0["lens_mm"])))
    cc.set_editor_property("current_aperture", float(c0["aperture"]))
    try:
        fs = cc.get_editor_property("focus_settings")
        fs.set_editor_property("focus_method", unreal.CameraFocusMethod.MANUAL)
        fs.set_editor_property("manual_focus_distance", float(c0["focus_distance_cm"]))
        cc.set_editor_property("focus_settings", fs)
    except Exception:
        pass
    actor_registry["actors"]["cine_cam"] = cine.get_path_name()
    actor_registry["actors"]["cine_cam_component"] = cc.get_path_name()

    # 10. Save level & write ue5_actors.json
    LEVEL_SUB.save_current_level()
    EAL.save_directory("/Game", only_if_is_dirty=True, recursive=True)

    out_actors = APT_DIR / "ue5_actors.json"
    out_actors.write_text(json.dumps(actor_registry, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"SUCCESS! Saved {MAP_PKG} and wrote {out_actors}")


if __name__ == "__main__":
    main()
