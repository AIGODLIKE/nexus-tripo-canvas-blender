# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Tripo OpenAPI v3 constants, active/retired model tables, and pure rule helpers."""

from __future__ import annotations

from typing import Any

BASE_URLS = {
    "global": "https://openapi.tripo3d.ai/v3",
    "cn": "https://openapi.tripo3d.com/v3",
}

VIEWS = ("front", "left", "back", "right")
SMART_UV_MAX_TRIANGLES = 80_000

# Active models
HD_H31 = "v3.1-20260211"
HD_H30 = "v3.0-20250812"
HD_MODELS = (HD_H31, HD_H30)

SMART_P2 = "P2-20260801"
SMART_P1 = "P1-20260311"
SMART_MESH_MODELS = (SMART_P2, SMART_P1)

TEXTURE_V35 = "v3.5-20260815"
TEXTURE_V30 = "v3.0-20250812"

SEGMENT_V2 = "v2.0-20260430"
COMPLETE_V1 = "v1.0-20250506"

RIG_V30 = "v3.0-20260909"
RIG_V25 = "v2.5-20260210"

IMAGE_MODELS_T2I = (
    "seedream_v5",
    "seedream_v4",
    "banana",
    "banana2",
    "banana_pro",
    "chat_image_2",
    "chat_image_2.5_flare",
    "chat_image_2.5_sunburst",
)
IMAGE_MODELS_I2I = tuple(m for m in IMAGE_MODELS_T2I if m != "seedream_v4")

IMAGE_TEMPLATES_T2I = (
    "",
    "asset_extraction",
    "t_pose",
    "character_completion",
    "figure",
    "variants",
)
IMAGE_TEMPLATES_I2I = (
    "",
    "t_pose",
    "character_completion",
    "figure",
    "variants",
    "3d_enhance",
)

# Retired models that must always be rejected
RETIRED_3D_MODELS = frozenset({"v2.5-20250123"})
RETIRED_SEGMENT_MODELS = frozenset({"v1.0-20250506"})
RETIRED_IMAGE_MODELS = frozenset({"chat_image_1", "chat_image_1.5"})
RETIRED_TEXTURE_MODELS = frozenset({"v2.5-20250123"})

RIG_TYPES = (
    "biped",
    "quadruped",
    "avian",
    "hexapod",
    "octopod",
    "serpentine",
    "aquatic",
    "others",
)
RIG_SPECS = ("tripo", "mixamo", "actorcore", "unity", "unreal", "vrm")

ANIMATION_PRESETS = {
    "preset:walk": "行走",
    "preset:idle": "待机",
    "preset:run": "奔跑",
    "preset:jump": "跳跃",
    "preset:dive": "潜水",
    "preset:climb": "攀爬",
    "preset:slash": "挥砍",
    "preset:shoot": "射击",
    "preset:hurt": "受击",
    "preset:fall": "倒下",
    "preset:turn": "转身",
    "preset:quadruped:walk": "四足行走",
    "preset:hexapod:walk": "六足行走",
    "preset:octopod:walk": "八足行走",
    "preset:serpentine:march": "蛇形前进",
    "preset:aquatic:march": "水生前进",
}

CONVERT_FORMATS = ("GLTF", "FBX", "OBJ", "USDZ", "STL", "3MF")
FBX_PRESETS = ("blender", "3dsmax", "mixamo", "bake_scale")
EXPORT_ORIENTATIONS = ("+x", "-x", "+y", "-y")
TEXTURE_QUALITIES = ("standard", "fast", "detailed", "extreme")
TEXTURE_ALIGNMENTS = ("original_image", "geometry")
RETOPO_MODELS = ("v3.0", "v2.0", "v1.0")
IMAGE_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4")
IMAGE_OUTPUT_FORMATS = ("png", "jpeg")
VARIANTS_ALLOWED = (1, 2, 4)


def animation_presets_for_rig(rig_type: str | None) -> list[str]:
    """Return animation preset IDs compatible with a given rig_type."""
    if not rig_type:
        return list(ANIMATION_PRESETS)
    result: list[str] = []
    for preset in ANIMATION_PRESETS:
        target_rig = preset.split(":")[1] if preset.count(":") == 2 else "biped"
        if target_rig == rig_type:
            result.append(preset)
    return result


def rig_model_for_type(rig_type: str) -> str:
    """Select v3.0-20260909 for biped/others and v2.5-20260210 for animals."""
    if rig_type not in RIG_TYPES:
        raise ValueError(f"不支持的骨骼类型：{rig_type}。")
    return RIG_V30 if rig_type in {"biped", "others"} else RIG_V25


def max_image_inputs_for_model(model: str) -> int:
    """Return the maximum number of reference images allowed by a Tripo image model."""
    if model.startswith("seedream"):
        return 4
    if model.startswith("banana"):
        return 10
    if model.startswith("chat_image"):
        return 16
    return 1


def parse_part_names(value: Any) -> list[str]:
    """Normalize a comma-separated string or list into deduplicated non-empty part names."""
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = value.replace("，", ",").split(",")
    elif isinstance(value, (list, tuple)):
        raw_items = [str(item) for item in value]
    else:
        raise ValueError("部件名称格式无效，请使用逗号分隔的文本。")
    parts: list[str] = []
    for item in raw_items:
        cleaned = item.strip()
        if cleaned and cleaned not in parts:
            parts.append(cleaned)
    return parts
