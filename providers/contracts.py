# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Tripo OpenAPI v3 processing/output node contracts and unified validator dispatcher."""

from __future__ import annotations

from typing import Any, Callable

from .constants import (
    COMPLETE_V1,
    CONVERT_FORMATS,
    EXPORT_ORIENTATIONS,
    FBX_PRESETS,
    RETIRED_SEGMENT_MODELS,
    RETIRED_TEXTURE_MODELS,
    RETOPO_MODELS,
    RIG_SPECS,
    SEGMENT_V2,
    SMART_UV_MAX_TRIANGLES,
    TEXTURE_ALIGNMENTS,
    TEXTURE_QUALITIES,
    TEXTURE_V30,
    TEXTURE_V35,
    animation_presets_for_rig,
    parse_part_names,
    rig_model_for_type,
)
from .contracts_gen import (
    build_blender_scene,
    build_generate_image,
    build_hd_model,
    build_multiview,
    build_multiview_inputs_payload,
    build_smart_mesh,
    build_upload,
    optional_int,
    require_bool,
    require_float,
    validate_edit_multiview_prompts,
)

__all__ = [
    "build_multiview_inputs_payload",
    "validate_and_build_node",
    "validate_edit_multiview_prompts",
]


def _build_segment(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    seg_model = str(p.get("model") or SEGMENT_V2)
    if seg_model in RETIRED_SEGMENT_MODELS:
        raise ValueError("旧版几何拆分（v1.0-20250506）已停止服务，请使用语义拆分（v2.0-20260430）或智能拆分。")

    has_image = len(inputs.get("image", [])) > 0
    has_model = len(inputs.get("model", [])) > 0
    seg_mode = str(p.get("mode") or "auto")
    if seg_mode == "auto":
        seg_mode = "smart_image" if (has_image and not has_model) else "semantic"
    if seg_mode not in {"semantic", "smart_model", "smart_image"}:
        raise ValueError("部件拆分模式仅支持 semantic、smart_model 或 smart_image。")

    if seg_mode == "semantic":
        if seg_model != SEGMENT_V2:
            raise ValueError(f"语义拆分仅支持模型版本 {SEGMENT_V2}。")
        granularity = str(p.get("segmentation_granularity") or "balanced")
        if granularity not in {"simple", "balanced", "detailed"}:
            raise ValueError("语义拆分粒度仅支持 simple、balanced 或 detailed。")
        split_by_conn = require_bool(p, "split_by_connectivity", True)
        return {
            "endpoint": "/mesh/segment",
            "body": {
                "model": SEGMENT_V2,
                "segmentation_granularity": granularity,
                "split_by_connectivity": split_by_conn,
            },
            "estimated_credits": 40,
            "variants": 1,
            "warnings": [],
            "meta": {"segment_mode": "semantic"},
        }

    granularity = str(p.get("granularity") or "medium")
    if granularity not in {"coarse", "medium", "fine"}:
        raise ValueError("智能拆分精细度仅支持 coarse、medium 或 fine。")
    hint = str(p.get("hint") or "").strip()
    if len(hint) > 1024:
        raise ValueError("部件提示词不得超过 1024 字符。")
    seg_type = "image" if seg_mode == "smart_image" else "model"
    body: dict[str, Any] = {"seg_type": seg_type, "granularity": granularity}
    if hint:
        body["hint"] = hint
    if seg_type == "model":
        body["transform"] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    return {
        "endpoint": "/mesh/smartsegment",
        "body": body,
        "estimated_credits": 85 if seg_type == "image" else 55,
        "variants": 1,
        "warnings": [],
        "meta": {"segment_mode": seg_mode},
    }


def _build_complete(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    completion_mode = str(p.get("completion_mode") or "ai_completion")
    if completion_mode not in {"ai_completion", "quick_cap"}:
        raise ValueError("补全方式仅支持 AI 补全（ai_completion）或快速封口（quick_cap）。")
    part_names = parse_part_names(p.get("part_names"))
    body: dict[str, Any] = {
        "model": COMPLETE_V1,
        "completion_mode": completion_mode,
    }
    if part_names:
        body["part_names"] = part_names
    return {
        "endpoint": "/mesh/complete",
        "body": body,
        "estimated_credits": 50 if completion_mode == "ai_completion" else 30,
        "variants": 1,
        "warnings": [],
        "meta": {"completion_mode": completion_mode},
    }


def _build_retopo(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    model = str(p.get("model") or "v3.0")
    if model not in RETOPO_MODELS:
        raise ValueError("重拓扑算法仅支持 v3.0、v2.0 或 v1.0。")
    quad = require_bool(p, "quad", False)
    smart_uv = require_bool(p, "smart_uv", False)
    bake = require_bool(p, "bake", True)
    if smart_uv and model != "v3.0":
        raise ValueError("同步展开智能 UV（smart_uv）仅在重拓扑算法 v3.0 下可用。")
    lo = 1 if model == "v1.0" else 500
    hi = (150_000 if quad else 2_000_000) if model == "v1.0" else (10_000 if quad else 20_000)
    face_limit = optional_int(p, "face_limit", "目标面数", lo=lo, hi=hi, default=5000)
    if face_limit is None:
        raise ValueError(f"请填写目标面数（范围 {lo} 至 {hi}）。")
    part_names = parse_part_names(p.get("part_names"))
    if part_names and model == "v1.0":
        raise ValueError("重拓扑算法 v1.0 不支持指定部件名称（part_names），请切换为 v2.0 或 v3.0。")

    body: dict[str, Any] = {
        "model": model,
        "face_limit": face_limit,
        "quad": quad,
    }
    if model == "v3.0":
        body["smart_uv"] = smart_uv
    if model != "v1.0":
        body["bake"] = bake
        if part_names:
            body["part_names"] = part_names
    cost = (40 if quad else 35) if model == "v3.0" else (30 if model == "v2.0" else 10)
    return {
        "endpoint": "/mesh/decimate",
        "body": body,
        "estimated_credits": cost,
        "variants": 1,
        "warnings": [],
        "meta": {"quad": quad, "model": model, "face_limit": face_limit},
    }


def _build_smart_uv(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    bake = require_bool(p, "bake", True)
    for conn in inputs.get("model", []):
        eq_tris = conn.get("equivalent_triangles")
        if type(eq_tris) is int and eq_tris > SMART_UV_MAX_TRIANGLES:
            raise ValueError(
                f"输入模型等效三角面数为 {eq_tris:,}，超过智能 UV 上限 {SMART_UV_MAX_TRIANGLES:,}（四边面按 2 计），"
                "请先接入「重拓扑」节点降低面数。"
            )
    # Never emit compress="geometry" for Blender compatibility
    return {
        "endpoint": "/mesh/uv",
        "body": {"model": "default", "bake": bake},
        "estimated_credits": 20,
        "variants": 1,
        "warnings": [],
        "meta": {},
    }


def _build_texture(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    warnings: list[str] = []
    explicit_model = p.get("model")
    if explicit_model in RETIRED_TEXTURE_MODELS:
        raise ValueError(f"贴图模型「{explicit_model}」已停止服务，请改用 v3.0 或 v3.5。")

    pbr_preset = require_bool(p, "pbr_preset", False)
    pbr = True if pbr_preset else require_bool(p, "pbr", True)
    delight = True if pbr_preset else require_bool(p, "delight", False)
    texture_quality = "detailed" if pbr_preset else str(p.get("texture_quality") or "standard")
    if texture_quality not in TEXTURE_QUALITIES:
        raise ValueError("请选择有效的贴图精度。")
    alignment = str(p.get("texture_alignment") or "original_image")
    if alignment not in TEXTURE_ALIGNMENTS:
        raise ValueError("纹理对齐仅支持 original_image 或 geometry。")
    bake = require_bool(p, "bake", True)
    texture_seed = optional_int(p, "texture_seed", "纹理随机种子", lo=0, hi=2_147_483_647)
    part_names = parse_part_names(p.get("part_names"))

    prompt = str(p.get("prompt") or "").strip()
    if len(prompt) > 1024:
        raise ValueError("贴图描述不得超过 1024 字符。")

    guide_images = inputs.get("image", [])
    guide_multiview = inputs.get("multiview", [])

    # Strict texture_prompt mutual exclusivity: (text [+ style_image]) XOR (image) XOR (images)
    if guide_images and guide_multiview:
        raise ValueError("纹理引导中单张参考图与多视图互斥，不能同时连接。")
    if prompt and guide_multiview:
        raise ValueError("纹理引导中文字描述（text）与多视图参考（images）互斥，请只保留其中一种。")
    if len(guide_images) > 1:
        raise ValueError("纹理节点最多连入 1 张单图参考或风格图；如需多角度引导请连入多视图端口。")

    tex_model = TEXTURE_V35 if (texture_quality == "fast" or delight) else TEXTURE_V30
    body: dict[str, Any] = {
        "model": tex_model,
        "pbr": pbr,
        "texture_quality": texture_quality,
        "texture_alignment": alignment,
        "bake": bake,
    }
    if tex_model == TEXTURE_V35:
        body["delight"] = delight
    if texture_seed is not None:
        body["texture_seed"] = texture_seed
    if part_names:
        body["part_names"] = part_names

    prompt_mode = "none"
    if prompt:
        body["texture_prompt"] = {"text": prompt}
        prompt_mode = "text_with_style" if guide_images else "text"
    elif guide_images:
        prompt_mode = "image"
    elif guide_multiview:
        prompt_mode = "images"
    else:
        warnings.append("基于已有任务重新贴图时，建议连入参考图或填写贴图描述以获得更稳定结果。")

    # Never emit compress="geometry" for Blender compatibility
    cost = {"standard": 10, "fast": 10, "detailed": 20, "extreme": 30}[texture_quality]
    return {
        "endpoint": "/models/texture",
        "body": body,
        "estimated_credits": cost,
        "variants": 1,
        "warnings": warnings,
        "meta": {"prompt_mode": prompt_mode, "pbr_preset": pbr_preset, "model": tex_model},
    }


def _build_rig(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    rig_type = str(p.get("rig_type") or "biped")
    rig_model = rig_model_for_type(rig_type)
    spec = str(p.get("spec") or "tripo")
    if rig_type == "biped" and spec not in RIG_SPECS:
        raise ValueError("请选择有效的人形骨骼规范。")

    animation = str(p.get("animation") or "").strip()
    animate_in_place = require_bool(p, "animate_in_place", False)
    if animation:
        allowed_presets = animation_presets_for_rig(rig_type)
        if animation not in allowed_presets:
            raise ValueError(f"动作预设「{animation}」不适用于「{rig_type}」骨架，请更换匹配的动作或清空动作选项。")

    rig_body: dict[str, Any] = {
        "model": rig_model,
        "rig_type": rig_type,
        "out_format": "glb",
    }
    if rig_type == "biped":
        rig_body["spec"] = spec

    retarget_body: dict[str, Any] | None = None
    if animation:
        retarget_body = {
            "animation": animation,
            "out_format": "glb",
            "animate_in_place": animate_in_place,
        }

    return {
        "endpoint": "/animations/rig",
        "body": rig_body,
        "estimated_credits": 25 + (10 if animation else 0),
        "variants": 1,
        "warnings": [],
        "meta": {
            "rig_type": rig_type,
            "rig_model": rig_model,
            "retarget_body": retarget_body,
        },
    }


def _build_output(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    warnings: list[str] = []
    output_mode = str(p.get("output_mode") or "blender_import")
    if output_mode not in {"blender_import", "viewport_place", "convert_export"}:
        raise ValueError("输出模式仅支持进 Blender、点选放入视口或格式转换导出。")
    restore_transform = require_bool(p, "restore_transform", False)
    auto_restore = require_bool(p, "auto_restore", False)

    if output_mode != "convert_export":
        return {
            "endpoint": None,
            "body": {},
            "estimated_credits": 0,
            "variants": 1,
            "warnings": warnings,
            "meta": {
                "output_mode": output_mode,
                "restore_transform": restore_transform,
                "auto_restore": auto_restore,
            },
        }

    for conn in inputs.get("in", []):
        if conn.get("srcType") == "image":
            raise ValueError("云端格式转换导出仅支持三维模型，图片请直接导入 Blender 或保存到本机。")

    fmt = str(p.get("format") or "GLTF").upper()
    if fmt not in CONVERT_FORMATS:
        raise ValueError(f"不支持的导出格式：{fmt}。")
    quad = require_bool(p, "quad", False)
    effective_format = fmt
    if quad and fmt != "FBX":
        effective_format = "FBX"
        warnings.append(f"启用四边面（quad）时 Tripo 强制输出 FBX，已将目标格式从 {fmt} 自动调整为 FBX。")

    flatten_bottom = require_bool(p, "flatten_bottom", False)
    flatten_threshold = require_float(
        p, "flatten_bottom_threshold", "展平底部阈值", default=0.01, lo=0.0, hi=1.0
    )
    pivot_bottom = require_bool(p, "pivot_to_center_bottom", False)
    scale_factor = require_float(
        p, "scale_factor", "缩放系数", default=1.0, lo=0.0, hi=1000.0, strict_lo=True
    )
    bake = require_bool(p, "bake", True)
    texture_size = optional_int(p, "texture_size", "贴图尺寸", lo=256, hi=8192, default=4096) or 4096
    texture_format = str(p.get("texture_format") or "JPEG").upper()
    if texture_format not in {"JPEG", "PNG", "WEBP"}:
        raise ValueError("贴图格式仅支持 JPEG、PNG 或 WEBP。")
    orientation = str(p.get("export_orientation") or "+x")
    if orientation not in EXPORT_ORIENTATIONS:
        raise ValueError("导出朝向仅支持 +x、-x、+y 或 -y。")
    face_limit = optional_int(p, "face_limit", "导出面数上限", lo=1, hi=2_000_000)
    part_names = parse_part_names(p.get("part_names"))

    body: dict[str, Any] = {
        "format": effective_format,
        "quad": quad,
        "flatten_bottom": flatten_bottom,
        "pivot_to_center_bottom": pivot_bottom,
        "scale_factor": scale_factor,
        "bake": bake,
        "texture_size": texture_size,
        "texture_format": texture_format,
        "export_orientation": orientation,
    }
    if flatten_bottom:
        body["flatten_bottom_threshold"] = flatten_threshold
    if face_limit is not None:
        body["face_limit"] = face_limit
    if part_names:
        body["part_names"] = part_names
    if effective_format == "FBX":
        fbx_preset = str(p.get("fbx_preset") or "blender")
        if fbx_preset not in FBX_PRESETS:
            raise ValueError("FBX 预设仅支持 blender、3dsmax、mixamo 或 bake_scale。")
        body["fbx_preset"] = fbx_preset
        body["texture_packaging"] = "embedded"

    return {
        "endpoint": "/models/convert",
        "body": body,
        "estimated_credits": 10,
        "variants": 1,
        "warnings": warnings,
        "meta": {
            "output_mode": output_mode,
            "effective_format": effective_format,
            "restore_transform": restore_transform,
        },
    }


_NODE_BUILDERS: dict[str, Callable[[dict[str, Any], dict[str, list[dict[str, Any]]], bool], dict[str, Any]]] = {
    "upload": build_upload,
    "blender_scene": build_blender_scene,
    "generate_image": build_generate_image,
    "multiview": build_multiview,
    "hd_model": build_hd_model,
    "smart_mesh": build_smart_mesh,
    "segment": _build_segment,
    "complete": _build_complete,
    "retopo": _build_retopo,
    "smart_uv": _build_smart_uv,
    "texture": _build_texture,
    "rig": _build_rig,
    "output": _build_output,
}


def validate_and_build_node(
    node_type: str,
    params: dict[str, Any] | None,
    *,
    connected_inputs: dict[str, list[dict[str, Any]]] | None = None,
    for_quote: bool = False,
) -> dict[str, Any]:
    """Validate node parameters against Tripo OpenAPI v3 contracts and return normalized spec."""
    builder = _NODE_BUILDERS.get(node_type)
    if builder is None:
        raise ValueError(f"未知的节点类型：{node_type}。")
    return builder(dict(params or {}), connected_inputs or {}, for_quote)
