# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Tripo OpenAPI v3 primitive validators and input/generation node contracts."""

from __future__ import annotations

import math
from typing import Any

from .constants import (
    HD_H30,
    HD_H31,
    HD_MODELS,
    IMAGE_MODELS_I2I,
    IMAGE_MODELS_T2I,
    IMAGE_OUTPUT_FORMATS,
    IMAGE_RATIOS,
    IMAGE_TEMPLATES_I2I,
    IMAGE_TEMPLATES_T2I,
    RETIRED_3D_MODELS,
    RETIRED_IMAGE_MODELS,
    SMART_MESH_MODELS,
    SMART_P1,
    SMART_P2,
    TEXTURE_ALIGNMENTS,
    TEXTURE_QUALITIES,
    TEXTURE_V35,
    VARIANTS_ALLOWED,
    VIEWS,
    max_image_inputs_for_model,
)


def require_bool(params: dict[str, Any], key: str, default: bool) -> bool:
    val = params.get(key, default)
    if type(val) is not bool:
        raise ValueError(f"参数「{key}」必须为开关布尔值。")
    return val


def optional_int(
    params: dict[str, Any],
    key: str,
    label: str,
    *,
    lo: int,
    hi: int,
    default: int | None = None,
) -> int | None:
    val = params.get(key, default)
    if val in (None, ""):
        return None
    if type(val) is not int or not (lo <= val <= hi):
        raise ValueError(f"{label}必须在 {lo} 至 {hi} 之间。")
    return val


def require_float(
    params: dict[str, Any],
    key: str,
    label: str,
    *,
    default: float,
    lo: float,
    hi: float,
    strict_lo: bool = False,
) -> float:
    raw = params.get(key, default)
    if raw in (None, ""):
        raw = default
    if type(raw) is bool:
        raise ValueError(f"{label}必须为有效数值。")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须为有效数值。") from exc
    if not math.isfinite(val):
        raise ValueError(f"{label}必须为有限数值。")
    if (strict_lo and val <= lo) or (not strict_lo and val < lo) or val > hi:
        bound_text = f"大于 {lo} 且不超过 {hi}" if strict_lo else f"在 {lo} 至 {hi} 之间"
        raise ValueError(f"{label}必须{bound_text}。")
    return val


def _validate_image_size_fields(model: str, ratio: str, four_k: bool) -> dict[str, str]:
    if ratio not in IMAGE_RATIOS:
        raise ValueError("请选择有效的图片比例。")
    if four_k and model not in {"banana2", "banana_pro"}:
        raise ValueError("4K 分辨率仅适用于 Nano Banana 2 和 Nano Banana Pro。")
    result: dict[str, str] = {}
    if model == "banana":
        result["size"] = {
            "1:1": "1024x1024",
            "16:9": "1344x768",
            "9:16": "768x1344",
            "4:3": "1184x864",
            "3:4": "864x1184",
        }[ratio]
    elif model in {"banana2", "banana_pro"}:
        result["size"] = "4K" if four_k else "2K"
        result["aspect_ratio"] = ratio
    elif ratio != "1:1":
        wide, tall = (2816, 1584) if model.startswith("seedream") else (2048, 1152)
        landscape = (2432, 1824) if model.startswith("seedream") else (2048, 1536)
        width, height = {
            "16:9": (wide, tall),
            "9:16": (tall, wide),
            "4:3": landscape,
            "3:4": landscape[::-1],
        }[ratio]
        result["size"] = f"{width}x{height}"
    return result


def validate_edit_multiview_prompts(prompts: Any) -> list[dict[str, str]]:
    """Validate 1..4 distinct view edit prompts for POST /generation/edit-multiview."""
    if not isinstance(prompts, list) or not (1 <= len(prompts) <= 4):
        raise ValueError("多视图微调需要提供 1 至 4 条视角修改指令。")
    seen_views: set[str] = set()
    normalized: list[dict[str, str]] = []
    for item in prompts:
        if not isinstance(item, dict):
            raise ValueError("多视图微调指令格式无效。")
        view = str(item.get("view") or "").strip().lower()
        prompt = str(item.get("prompt") or "").strip()
        if view not in VIEWS:
            raise ValueError(f"无效的视角名称：{view}（仅支持 front/left/back/right）。")
        if view in seen_views:
            raise ValueError(f"视角「{view}」存在重复指令，每个视角最多一条。")
        if not prompt or len(prompt) > 1024:
            raise ValueError(f"视角「{view}」的修改指令不能为空且不超过 1024 字符。")
        seen_views.add(view)
        normalized.append({"view": view, "prompt": prompt})
    return normalized


def build_multiview_inputs_payload(
    *,
    multiview_task_id: str | None = None,
    view_tokens: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Build Tripo multiview-to-model `inputs` payload strictly per OpenAPI v3 rules."""
    if multiview_task_id:
        return [{"task_id": multiview_task_id}]
    if not view_tokens or "front" not in view_tokens or len(view_tokens) < 2:
        raise ValueError("多视图建模必须包含正面视图（front），且至少提供 2 个视角。")
    payload: list[dict[str, str]] = []
    for view in VIEWS:
        token = view_tokens.get(view)
        if token:
            payload.append({view: token})
    return payload


def _resolve_3d_mode(inputs: dict[str, list[dict[str, Any]]]) -> tuple[str, str]:
    if len(inputs.get("multiview", [])) > 0:
        return "multiview", "/generation/multiview-to-model"
    if len(inputs.get("image", [])) > 0:
        return "image", "/generation/image-to-model"
    return "text", "/generation/text-to-model"


def _attach_3d_texture_fields(
    body: dict[str, Any],
    p: dict[str, Any],
    *,
    mode: str,
    texture: bool,
    delight: bool,
    texture_quality: str,
    texture_seed: int | None,
) -> None:
    if not texture:
        return
    body["texture_quality"] = texture_quality
    if texture_seed is not None:
        body["texture_seed"] = texture_seed
    if texture_quality == "fast" or delight:
        body["texture_version"] = TEXTURE_V35
        body["delight"] = delight
    alignment = str(p.get("texture_alignment") or "original_image")
    if alignment in TEXTURE_ALIGNMENTS and mode in {"image", "multiview"}:
        body["texture_alignment"] = alignment


def build_upload(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    media_kind = str(p.get("media_kind") or "image")
    if media_kind not in {"image", "model"}:
        raise ValueError("上传素材类型仅支持图片（image）或模型（model）。")
    auto_import = require_bool(p, "auto_import", False)
    return {
        "endpoint": "/models/import" if (media_kind == "model" and auto_import) else None,
        "body": {},
        "estimated_credits": 0,
        "variants": 1,
        "warnings": [],
        "meta": {"media_kind": media_kind, "auto_import": auto_import},
    }


def build_blender_scene(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    capture_mode = str(p.get("capture_mode") or "mesh")
    if capture_mode not in {"mesh", "viewport"}:
        raise ValueError("Blender 场景节点模式仅支持选中网格（mesh）或 3D 视口（viewport）。")
    normalize_import = require_bool(p, "normalize_import", capture_mode == "mesh")
    return {
        "endpoint": "/models/import" if (capture_mode == "mesh" and normalize_import) else None,
        "body": {},
        "estimated_credits": 0,
        "variants": 1,
        "warnings": [],
        "meta": {"capture_mode": capture_mode, "normalize_import": normalize_import},
    }


def build_generate_image(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], for_quote: bool) -> dict[str, Any]:
    image_conns = inputs.get("image", [])
    has_images = len(image_conns) > 0
    model = str(p.get("model") or "seedream_v5")
    if model in RETIRED_IMAGE_MODELS:
        raise ValueError(f"图像模型「{model}」已停止服务，请改用 Seedream 5、Nano Banana 或 GPT Image 2 / 2.5。")
    if has_images:
        if model == "seedream_v4":
            raise ValueError("Seedream 4 仅支持文生图，连接参考图时请改用 Seedream 5 或其他支持图生图的模型。")
        if model not in IMAGE_MODELS_I2I:
            raise ValueError(f"不支持的图生图模型：{model}。")
        max_imgs = max_image_inputs_for_model(model)
        if len(image_conns) > max_imgs:
            raise ValueError(f"模型「{model}」最多支持连入 {max_imgs} 张参考图，当前已连入 {len(image_conns)} 张。")
    elif model not in IMAGE_MODELS_T2I:
        raise ValueError(f"不支持的文生图模型：{model}。")

    template = str(p.get("template") or "")
    if has_images:
        if template == "asset_extraction":
            raise ValueError("「提取主体（asset_extraction）」模板仅支持文生图，图生图不支持该模板。")
        if template not in IMAGE_TEMPLATES_I2I:
            raise ValueError(f"图生图不支持模板：{template}。")
    elif template not in IMAGE_TEMPLATES_T2I:
        raise ValueError(f"文生图不支持模板：{template}。")

    prompt = str(p.get("prompt") or "").strip()
    if len(prompt) > 10000:
        raise ValueError("提示词长度不得超过 10000 个字符。")
    if not prompt and not for_quote and not (has_images and template):
        raise ValueError("请填写图像生成描述（提示词）。")

    ratio = str(p.get("ratio") or "1:1")
    four_k = require_bool(p, "four_k", False)
    size_fields = _validate_image_size_fields(model, ratio, four_k)

    output_format = str(p.get("output_format") or "png").lower()
    if output_format not in IMAGE_OUTPUT_FORMATS:
        raise ValueError("输出图片格式仅支持 png 或 jpeg。")

    variants = p.get("variants", 1)
    if type(variants) is not int or variants not in VARIANTS_ALLOWED:
        raise ValueError("候选数量仅支持 1、2 或 4。")

    body: dict[str, Any] = {
        "model": model,
        "output_format": output_format,
        **size_fields,
    }
    if prompt:
        body["prompt"] = prompt
    if template:
        body["template"] = template

    quality = str(p.get("quality") or "low")
    if model.startswith("chat_image"):
        allowed_q = (
            ("low", "medium", "high", "xhigh", "max")
            if model in {"chat_image_2.5_flare", "chat_image_2.5_sunburst"}
            else ("low", "medium", "high")
        )
        if quality not in allowed_q:
            raise ValueError(f"模型「{model}」不支持质量档位「{quality}」。")
        body["quality"] = quality

    if model == "banana" or model.startswith("seedream"):
        unit_cost = 5
    elif model.startswith("chat_image"):
        unit_cost = {"low": 10, "medium": 10, "high": 25, "xhigh": 35, "max": 45}[quality]
    else:
        base = 15 if model == "banana_pro" else 10
        unit_cost = base + (5 if body.get("size") == "4K" else 0)

    endpoint = "/generation/image-to-image" if has_images else "/generation/text-to-image"
    return {
        "endpoint": endpoint,
        "body": body,
        "estimated_credits": unit_cost * variants,
        "variants": variants,
        "warnings": [],
        "meta": {"mode": "image_to_image" if has_images else "text_to_image"},
    }


def build_multiview(p: dict[str, Any], _inputs: dict[str, list[dict[str, Any]]], _for_quote: bool) -> dict[str, Any]:
    edit_prompts = p.get("edit_prompts")
    if edit_prompts:
        normalized_prompts = validate_edit_multiview_prompts(edit_prompts)
        return {
            "endpoint": "/generation/edit-multiview",
            "body": {"prompts": normalized_prompts},
            "estimated_credits": 5,
            "variants": 1,
            "warnings": [],
            "meta": {"mode": "edit_multiview"},
        }
    return {
        "endpoint": "/generation/image-to-multiview",
        "body": {},
        "estimated_credits": 10,
        "variants": 1,
        "warnings": [],
        "meta": {"mode": "image_to_multiview"},
    }


def build_hd_model(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], for_quote: bool) -> dict[str, Any]:
    model = str(p.get("model") or HD_H31)
    if model in RETIRED_3D_MODELS:
        raise ValueError(f"3D 模型「{model}」已停止服务，请改用 H3.1（{HD_H31}）或 H3.0（{HD_H30}）。")
    if model not in HD_MODELS:
        raise ValueError(f"高清模型节点仅支持 H3.1（{HD_H31}）或 H3.0（{HD_H30}）。")

    mode, endpoint = _resolve_3d_mode(inputs)
    prompt = str(p.get("prompt") or "").strip()
    negative_prompt = str(p.get("negative_prompt") or "").strip()
    if mode == "text" and not prompt and not for_quote:
        raise ValueError("文生高清模型需要填写模型描述（提示词），或连入参考图/多视图。")
    if len(prompt) > 1024:
        raise ValueError("3D 模型提示词不得超过 1024 个字符。")
    if len(negative_prompt) > 255:
        raise ValueError("排除内容（negative_prompt）不得超过 255 个字符。")

    texture = require_bool(p, "texture", True)
    pbr = require_bool(p, "pbr", True)
    delight = require_bool(p, "delight", False)
    texture_quality = str(p.get("texture_quality") or "standard")
    if texture_quality not in TEXTURE_QUALITIES:
        raise ValueError("请选择有效的贴图精度。")
    geometry_quality = str(p.get("geometry_quality") or "standard")
    if geometry_quality not in {"standard", "detailed"}:
        raise ValueError("几何精度仅支持 standard 或 detailed。")
    quad = require_bool(p, "quad", False)
    generate_parts = require_bool(p, "generate_parts", False)
    smart_low_poly = require_bool(p, "smart_low_poly", False)
    auto_size = require_bool(p, "auto_size", False)
    export_uv = require_bool(p, "export_uv", True)
    enable_image_autofix = require_bool(p, "enable_image_autofix", False)

    if generate_parts and (texture or quad or smart_low_poly):
        raise ValueError("分部件生成（generate_parts）要求同时关闭贴图、四边面与智能低模。")

    face_limit = optional_int(p, "face_limit", "目标面数", lo=1, hi=2_000_000)
    if face_limit is not None:
        if smart_low_poly:
            lo, hi = 500, (10_000 if quad else 20_000)
        elif quad:
            lo, hi = 1, 150_000
        elif geometry_quality == "detailed":
            lo, hi = 1, 2_000_000
        else:
            lo, hi = 1, (1_500_000 if model == HD_H31 else 1_000_000)
        if not (lo <= face_limit <= hi):
            raise ValueError(f"当前高清模型设置的目标面数范围为 {lo} 至 {hi}。")

    model_seed = optional_int(p, "model_seed", "模型随机种子", lo=0, hi=2_147_483_647)
    texture_seed = optional_int(p, "texture_seed", "纹理随机种子", lo=0, hi=2_147_483_647)

    body: dict[str, Any] = {
        "model": model,
        "texture": texture,
        "pbr": pbr if texture else False,
        "geometry_quality": geometry_quality,
        "quad": quad,
        "auto_size": auto_size,
        "export_uv": export_uv,
    }
    if mode == "text":
        if prompt:
            body["prompt"] = prompt
        if negative_prompt:
            body["negative_prompt"] = negative_prompt
    if mode == "image" and enable_image_autofix:
        body["enable_image_autofix"] = True
    if generate_parts:
        body["generate_parts"] = True
    if smart_low_poly:
        body["smart_low_poly"] = True
    if face_limit is not None:
        body["face_limit"] = face_limit
    if model_seed is not None:
        body["model_seed"] = model_seed
    _attach_3d_texture_fields(
        body,
        p,
        mode=mode,
        texture=texture,
        delight=delight,
        texture_quality=texture_quality,
        texture_seed=texture_seed,
    )

    # Never emit compress="geometry" for Blender compatibility
    base_cost = 10 if mode == "text" else 20
    cost = (
        base_cost
        + (10 if texture else 0)
        + (5 if quad else 0)
        + (20 if generate_parts else 0)
        + (20 if geometry_quality == "detailed" else 0)
        + (10 if smart_low_poly else 0)
        + ({"detailed": 10, "extreme": 20}.get(texture_quality, 0) if texture else 0)
    )
    return {
        "endpoint": endpoint,
        "body": body,
        "estimated_credits": cost,
        "variants": 1,
        "warnings": [],
        "meta": {"mode": mode, "quad": quad, "face_limit": face_limit},
    }


def build_smart_mesh(p: dict[str, Any], inputs: dict[str, list[dict[str, Any]]], for_quote: bool) -> dict[str, Any]:
    model = str(p.get("model") or SMART_P2)
    if model in RETIRED_3D_MODELS:
        raise ValueError(f"3D 模型「{model}」已停止服务，请改用 P2（{SMART_P2}）或 P1（{SMART_P1}）。")
    if model not in SMART_MESH_MODELS:
        raise ValueError(f"智能网格节点仅支持 P2（{SMART_P2}）或 P1（{SMART_P1}）。")

    mode, endpoint = _resolve_3d_mode(inputs)
    prompt = str(p.get("prompt") or "").strip()
    negative_prompt = str(p.get("negative_prompt") or "").strip()
    if mode == "text" and not prompt and not for_quote:
        raise ValueError("文生智能网格需要填写描述（提示词），或连入参考图/多视图。")
    if len(prompt) > 1024:
        raise ValueError("3D 模型提示词不得超过 1024 个字符。")
    if len(negative_prompt) > 255:
        raise ValueError("排除内容（negative_prompt）不得超过 255 个字符。")

    quad = require_bool(p, "quad", False)
    if quad and model != SMART_P2:
        raise ValueError("原生四边面仅 P2（P2-20260801）支持，P1 仅支持三角面网格。")

    face_limit = optional_int(p, "face_limit", "目标面数", lo=48, hi=50_000)
    if face_limit is not None:
        lo, hi = (50, 20_000) if model == SMART_P1 else (48, 25_000 if quad else 50_000)
        if not (lo <= face_limit <= hi):
            raise ValueError(f"模型「{model}」当前拓扑的面数范围为 {lo} 至 {hi}。")

    texture = require_bool(p, "texture", True)
    pbr = require_bool(p, "pbr", True)
    delight = require_bool(p, "delight", False)
    texture_quality = str(p.get("texture_quality") or "standard")
    if texture_quality not in TEXTURE_QUALITIES:
        raise ValueError("请选择有效的贴图精度。")
    auto_size = require_bool(p, "auto_size", False)
    export_uv = require_bool(p, "export_uv", True)
    enable_image_autofix = require_bool(p, "enable_image_autofix", False)
    variants = p.get("variants", 1)
    if type(variants) is not int or variants not in VARIANTS_ALLOWED:
        raise ValueError("候选变体数量仅支持 1、2 或 4。")

    model_seed = optional_int(p, "model_seed", "模型随机种子", lo=0, hi=2_147_483_647)
    texture_seed = optional_int(p, "texture_seed", "纹理随机种子", lo=0, hi=2_147_483_647)

    body: dict[str, Any] = {
        "model": model,
        "texture": texture,
        "pbr": pbr if texture else False,
        "auto_size": auto_size,
        "export_uv": export_uv,
    }
    if model == SMART_P2:
        body["quad"] = quad
    if mode == "text":
        if prompt:
            body["prompt"] = prompt
        if negative_prompt:
            body["negative_prompt"] = negative_prompt
    if mode == "image" and enable_image_autofix:
        body["enable_image_autofix"] = True
    if face_limit is not None:
        body["face_limit"] = face_limit
    if model_seed is not None:
        body["model_seed"] = model_seed
    _attach_3d_texture_fields(
        body,
        p,
        mode=mode,
        texture=texture,
        delight=delight,
        texture_quality=texture_quality,
        texture_seed=texture_seed,
    )

    unit_cost = (
        100
        + (10 if texture else 0)
        + ({"detailed": 10, "extreme": 20}.get(texture_quality, 0) if texture else 0)
    )
    return {
        "endpoint": endpoint,
        "body": body,
        "estimated_credits": unit_cost * variants,
        "variants": variants,
        "warnings": [],
        "meta": {"mode": mode, "quad": quad, "model": model, "face_limit": face_limit},
    }
