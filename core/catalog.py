# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""13-node workflow catalog definitions, strongly-typed ports, and compatibility queries."""

from __future__ import annotations

from typing import Any

from ..providers.constants import (
    ANIMATION_PRESETS,
    CONVERT_FORMATS,
    EXPORT_ORIENTATIONS,
    FBX_PRESETS,
    HD_H30,
    HD_H31,
    IMAGE_RATIOS,
    RIG_SPECS,
    SEGMENT_V2,
    SMART_P1,
    SMART_P2,
)

PORT_TYPES = ("text", "image", "multiview", "model", "parts_model", "rigged_model")
CHECKPOINT_NODE_TYPES = frozenset({"generate_image", "hd_model", "smart_mesh", "segment", "retopo"})
# Node types that strictly reject rigged_model inputs
RIGGED_FORBIDDEN_TARGETS = frozenset({"retopo", "segment", "complete", "smart_uv", "texture", "rig"})


def _opt(pairs: list[tuple[Any, str]]) -> list[dict[str, Any]]:
    return [{"value": v, "label": label} for v, label in pairs]


def _field(key: str, label: str, kind: str, default: Any = None, **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "kind": kind, "default": default, **extra}


def _port(
    port_id: str,
    label: str,
    port_type: str,
    *,
    accepts: tuple[str, ...] | None = None,
    multiple: bool = False,
    required: bool = False,
) -> dict[str, Any]:
    return {
        "id": port_id,
        "label": label,
        "type": port_type,
        "accepts": list(accepts) if accepts else [port_type],
        "multiple": multiple,
        "required": required,
    }


IMAGE_MODEL_OPTIONS = _opt(
    [
        ("seedream_v5", "Seedream 5（通用与编辑推荐）"),
        ("seedream_v4", "Seedream 4（仅文生图）"),
        ("banana", "Nano Banana（快速）"),
        ("banana2", "Nano Banana 2（快速升级）"),
        ("banana_pro", "Nano Banana Pro（高清）"),
        ("chat_image_2", "GPT Image 2（高质量）"),
        ("chat_image_2.5_flare", "GPT Image 2.5 · 速度"),
        ("chat_image_2.5_sunburst", "GPT Image 2.5 · 精修"),
    ]
)

NODE_CATALOG: dict[str, dict[str, Any]] = {
    "upload": {
        "type": "upload",
        "label": "上传素材",
        "shortLabel": "上传",
        "description": "从本机拖入、粘贴截图或通过文件选择器载入图片与三维模型。",
        "category": "input",
        "color": "gray",
        "pool": "local",
        "checkpoint": False,
        "inputs": [],
        "outputs": [
            _port("out", "素材输出", "image"),
        ],
        "fields": [
            _field("media_kind", "素材类型", "select", "image", options=_opt([("image", "图片"), ("model", "三维模型")])),
            _field("auto_import", "预导入云端归一化（模型）", "bool", False),
        ],
    },
    "blender_scene": {
        "type": "blender_scene",
        "label": "Blender 场景",
        "shortLabel": "场景抓取",
        "description": "抓取当前 Blender 选中的网格模型，或无损截取当前三维视口画面。",
        "category": "input",
        "color": "gray",
        "pool": "postprocess",
        "checkpoint": False,
        "inputs": [],
        "outputs": [
            _port("out", "场景输出", "model"),
        ],
        "fields": [
            _field(
                "capture_mode",
                "抓取方式",
                "select",
                "mesh",
                options=_opt([("mesh", "选中网格模型"), ("viewport", "3D 视口截图")]),
            ),
            _field("normalize_import", "云端导入并记录原始位置与缩放", "bool", True),
        ],
    },
    "generate_image": {
        "type": "generate_image",
        "label": "生成 / 编辑图片",
        "shortLabel": "生图",
        "description": "文字生成参考图，或连入 1 至多张图片进行风格编辑与多图融合。",
        "category": "image",
        "color": "blue",
        "pool": "image",
        "checkpoint": True,
        "inputs": [
            _port("image", "参考图（可选，多张）", "image", multiple=True, required=False),
        ],
        "outputs": [
            _port("image", "生成图片", "image"),
        ],
        "fields": [
            _field("prompt", "画面描述", "textarea", "", placeholder="描述主体外观、材质与视角，例如：中世纪骑士全身正面设定图，纯色背景"),
            _field("model", "图像模型", "select", "seedream_v5", options=IMAGE_MODEL_OPTIONS),
            _field("ratio", "画幅比例", "select", "1:1", options=_opt([(r, r) for r in IMAGE_RATIOS])),
            _field("four_k", "4K 高清（Banana 2 / Pro）", "bool", False),
            _field(
                "quality",
                "质量档位（GPT Image）",
                "select",
                "low",
                options=_opt([("low", "标准"), ("medium", "中等"), ("high", "高"), ("xhigh", "超高"), ("max", "极致")]),
            ),
            _field("output_format", "输出格式", "select", "png", options=_opt([("png", "PNG"), ("jpeg", "JPEG")])),
            _field(
                "template",
                "创作模板",
                "select",
                "",
                options=_opt(
                    [
                        ("", "自由创作"),
                        ("t_pose", "T 姿势角色"),
                        ("character_completion", "角色补全"),
                        ("figure", "全身人物"),
                        ("variants", "设计变体"),
                        ("asset_extraction", "提取主体（仅文生图）"),
                        ("3d_enhance", "3D 增强（仅图生图）"),
                    ]
                ),
            ),
            _field("variants", "候选数量", "select", 1, options=_opt([(1, "1 张"), (2, "2 张"), (4, "4 张")])),
        ],
    },
    "multiview": {
        "type": "multiview",
        "label": "多视图生成",
        "shortLabel": "多视图",
        "description": "由单张参考图生成正/左/背/右四视图，并支持单视角微调。",
        "category": "image",
        "color": "blue",
        "pool": "image",
        "checkpoint": False,
        "inputs": [
            _port("image", "参考图", "image", required=True),
        ],
        "outputs": [
            _port("multiview", "四视图组", "multiview"),
        ],
        "fields": [],
    },
    "hd_model": {
        "type": "hd_model",
        "label": "高清模型（HD）",
        "shortLabel": "高清建模",
        "description": "基于 H3.1 / H3.0 从文字、单图或四视图生成高精度三维模型。",
        "category": "model3d",
        "color": "purple",
        "pool": "h_series",
        "checkpoint": True,
        "inputs": [
            _port("image", "参考图（可选）", "image", required=False),
            _port("multiview", "四视图（可选）", "multiview", required=False),
        ],
        "outputs": [
            _port("model", "三维模型", "model"),
        ],
        "fields": [
            _field("model", "模型版本", "select", HD_H31, options=_opt([(HD_H31, "H3.1 · 最高质量"), (HD_H30, "H3.0 · 均衡稳定")])),
            _field("prompt", "文字描述（无图时必填）", "textarea", "", placeholder="无图片连入时，在此描述想生成的三维物体"),
            _field("negative_prompt", "排除内容（可选，限 255 字）", "text", "", maxLength=255),
            _field("geometry_quality", "几何精度", "select", "standard", options=_opt([("standard", "标准"), ("detailed", "超清")])),
            _field("texture", "生成贴图", "bool", True),
            _field("pbr", "PBR 材质", "bool", True),
            _field("delight", "去光照处理（启用 v3.5 贴图）", "bool", False),
            _field(
                "texture_quality",
                "贴图精度",
                "select",
                "standard",
                options=_opt([("standard", "标准"), ("fast", "快速 (v3.5)"), ("detailed", "高清 4K"), ("extreme", "极致 8K")]),
            ),
            _field("quad", "四边面网格", "bool", False),
            _field("face_limit", "目标面数（留空自动）", "int", None, min=1, max=2_000_000),
            _field("generate_parts", "分部件生成（需关贴图/四边面/低模）", "bool", False),
            _field("smart_low_poly", "智能低模", "bool", False),
            _field("auto_size", "按真实尺寸生成", "bool", False),
            _field("export_uv", "生成 UV", "bool", True),
            _field("enable_image_autofix", "输入图 AI 增强", "bool", False),
            _field("model_seed", "模型随机种子", "int", None, min=0, max=2_147_483_647),
            _field("texture_seed", "纹理随机种子", "int", None, min=0, max=2_147_483_647),
        ],
    },
    "smart_mesh": {
        "type": "smart_mesh",
        "label": "智能网格（Smart Mesh）",
        "shortLabel": "智能网格",
        "description": "P2 / P1 原生低面数与四边面拓扑建模，支持一次生成多候选择优。",
        "category": "model3d",
        "color": "purple",
        "pool": "p_series",
        "checkpoint": True,
        "inputs": [
            _port("image", "参考图（可选）", "image", required=False),
            _port("multiview", "四视图（可选）", "multiview", required=False),
        ],
        "outputs": [
            _port("model", "三维模型", "model"),
        ],
        "fields": [
            _field("model", "模型版本", "select", SMART_P2, options=_opt([(SMART_P2, "P2 · 原生四边面与干净拓扑"), (SMART_P1, "P1 · 轻量低面数")])),
            _field("prompt", "文字描述（无图时必填）", "textarea", ""),
            _field("negative_prompt", "排除内容（可选，限 255 字）", "text", "", maxLength=255),
            _field("quad", "原生四边面（仅 P2）", "bool", True),
            _field("face_limit", "目标面数（留空自动）", "int", 10000, min=48, max=50000),
            _field("texture", "生成贴图", "bool", True),
            _field("pbr", "PBR 材质", "bool", True),
            _field("delight", "去光照处理（启用 v3.5 贴图）", "bool", False),
            _field(
                "texture_quality",
                "贴图精度",
                "select",
                "standard",
                options=_opt([("standard", "标准"), ("fast", "快速 (v3.5)"), ("detailed", "高清 4K"), ("extreme", "极致 8K")]),
            ),
            _field("auto_size", "按真实尺寸生成", "bool", False),
            _field("export_uv", "生成 UV", "bool", True),
            _field("enable_image_autofix", "输入图 AI 增强", "bool", False),
            _field("variants", "候选变体数", "select", 1, options=_opt([(1, "1 个"), (2, "2 个"), (4, "4 个")])),
            _field("model_seed", "模型随机种子", "int", None, min=0, max=2_147_483_647),
            _field("texture_seed", "纹理随机种子", "int", None, min=0, max=2_147_483_647),
        ],
    },
    "segment": {
        "type": "segment",
        "label": "部件拆分",
        "shortLabel": "拆件",
        "description": "对三维模型执行语义拆分，或直接从模型/单图执行端到端智能拆分。",
        "category": "process",
        "color": "cyan",
        "pool": "mesh_ops",
        "checkpoint": True,
        "inputs": [
            _port("model", "输入模型（可选）", "model", accepts=("model", "parts_model"), required=False),
            _port("image", "输入图片（智能拆分/参考图）", "image", required=False),
        ],
        "outputs": [
            _port("parts_model", "分部件模型", "parts_model"),
        ],
        "fields": [
            _field(
                "mode",
                "拆分模式",
                "select",
                "auto",
                options=_opt(
                    [
                        ("auto", "自动选择（有模型用语义拆分，仅图用智能拆分）"),
                        ("semantic", "语义拆分模型（v2.0 · 40 积分）"),
                        ("smart_model", "智能拆分模型（GLB · 55 积分）"),
                        ("smart_image", "从图片智能拆分（85 积分）"),
                    ]
                ),
            ),
            _field("model", "语义拆分版本", "select", SEGMENT_V2, options=_opt([(SEGMENT_V2, "v2.0 语义拆分")])),
            _field(
                "segmentation_granularity",
                "语义拆分粒度",
                "select",
                "balanced",
                options=_opt([("simple", "简略"), ("balanced", "均衡"), ("detailed", "详细")]),
            ),
            _field("split_by_connectivity", "按连通区域拆分", "bool", True),
            _field("granularity", "智能拆分精细度", "select", "medium", options=_opt([("coarse", "粗略"), ("medium", "标准"), ("fine", "精细")])),
            _field("hint", "部件拆分提示（可选）", "text", "", placeholder="例如：头部、盔甲、长剑、披风"),
        ],
    },
    "complete": {
        "type": "complete",
        "label": "部件补全",
        "shortLabel": "补全",
        "description": "对拆分后的独立部件进行 AI 几何补全或快速封口。",
        "category": "process",
        "color": "cyan",
        "pool": "mesh_ops",
        "checkpoint": False,
        "inputs": [
            _port("parts_model", "分部件模型", "parts_model", accepts=("parts_model",), required=True),
        ],
        "outputs": [
            _port("model", "补全后模型", "model"),
        ],
        "fields": [
            _field(
                "completion_mode",
                "补全方式",
                "select",
                "ai_completion",
                options=_opt([("ai_completion", "AI 扩散补全（50 积分）"), ("quick_cap", "快速封口（30 积分）")]),
            ),
            _field("part_names", "指定部件名（逗号分隔，留空补全部）", "text", ""),
        ],
    },
    "retopo": {
        "type": "retopo",
        "label": "重拓扑",
        "shortLabel": "重拓扑",
        "description": "降低模型面数并优化三角面/四边面布线，v3.0 支持顺带展开智能 UV。",
        "category": "process",
        "color": "cyan",
        "pool": "mesh_ops",
        "checkpoint": True,
        "inputs": [
            _port("model", "输入模型", "model", accepts=("model", "parts_model"), required=True),
        ],
        "outputs": [
            _port("model", "重拓扑模型", "model"),
        ],
        "fields": [
            _field(
                "model",
                "重拓扑算法",
                "select",
                "v3.0",
                options=_opt([("v3.0", "v3.0 · 新一代重拓扑"), ("v2.0", "v2.0 · 智能低模"), ("v1.0", "v1.0 · 基础减面")]),
            ),
            _field("face_limit", "目标面数", "int", 5000, min=1, max=2_000_000),
            _field("quad", "输出四边面", "bool", False),
            _field("smart_uv", "同步展开 UV（仅 v3.0）", "bool", False),
            _field("bake", "烘焙原有贴图", "bool", True),
            _field("part_names", "仅处理指定部件（逗号分隔，可选）", "text", ""),
        ],
    },
    "smart_uv": {
        "type": "smart_uv",
        "label": "智能 UV",
        "shortLabel": "智能 UV",
        "description": "重新展开高质量 UV 并保留贴图/骨骼映射，提交前校验 ≤ 80,000 等效三角面。",
        "category": "process",
        "color": "cyan",
        "pool": "mesh_ops",
        "checkpoint": False,
        "inputs": [
            _port("model", "输入模型（≤ 8 万等效面）", "model", accepts=("model", "parts_model"), required=True),
        ],
        "outputs": [
            _port("model", "展开 UV 模型", "model"),
        ],
        "fields": [
            _field("bake", "保留并烘焙贴图与骨骼映射", "bool", True),
        ],
    },
    "texture": {
        "type": "texture",
        "label": "纹理与 PBR",
        "shortLabel": "贴图 PBR",
        "description": "为模型重新生成高精度材质与 PBR 贴图，支持文字、风格图、单图或多视图引导。",
        "category": "process",
        "color": "cyan",
        "pool": "postprocess",
        "checkpoint": False,
        "inputs": [
            _port("model", "输入模型", "model", accepts=("model", "parts_model"), required=True),
            _port("image", "单图/风格参考（可选）", "image", required=False),
            _port("multiview", "多视图参考（可选）", "multiview", required=False),
        ],
        "outputs": [
            _port("model", "带贴图模型", "model"),
        ],
        "fields": [
            _field("prompt", "贴图风格描述（可选）", "textarea", "", placeholder="例如：战损做旧金属铠甲，带皮革绑带细节"),
            _field("pbr_preset", "一键生成 PBR 快捷预设（高清 + 去光 + PBR）", "bool", False),
            _field("pbr", "启用 PBR 材质", "bool", True),
            _field("delight", "去光照处理（启用 v3.5）", "bool", False),
            _field(
                "texture_quality",
                "贴图精度",
                "select",
                "detailed",
                options=_opt([("standard", "标准（10 积分）"), ("fast", "快速 v3.5（10 积分）"), ("detailed", "高清 4K（20 积分）"), ("extreme", "极致 8K（30 积分）")]),
            ),
            _field(
                "texture_alignment",
                "纹理对齐方式",
                "select",
                "original_image",
                options=_opt([("original_image", "优先匹配参考图"), ("geometry", "优先贴合几何体")]),
            ),
            _field("part_names", "指定局部部件（逗号分隔，可选）", "text", ""),
            _field("bake", "烘焙材质贴图", "bool", True),
            _field("texture_seed", "纹理随机种子", "int", None, min=0, max=2_147_483_647),
        ],
    },
    "rig": {
        "type": "rig",
        "label": "骨骼绑定与动画",
        "shortLabel": "绑骨动画",
        "description": "先免费执行可绑定体检，自动匹配 v3.0 / v2.5 骨骼并可选附加预设动画。",
        "category": "process",
        "color": "cyan",
        "pool": "animation",
        "checkpoint": False,
        "inputs": [
            _port("model", "输入模型", "model", accepts=("model", "parts_model"), required=True),
        ],
        "outputs": [
            _port("rigged_model", "已绑骨模型", "rigged_model"),
        ],
        "fields": [
            _field(
                "rig_type",
                "骨架类型",
                "select",
                "biped",
                options=_opt(
                    [
                        ("biped", "双足人形（v3.0）"),
                        ("quadruped", "四足动物（v2.5）"),
                        ("avian", "鸟类/有翼（v2.5）"),
                        ("hexapod", "六足生物（v2.5）"),
                        ("octopod", "八足生物（v2.5）"),
                        ("serpentine", "蛇形生物（v2.5）"),
                        ("aquatic", "水生生物（v2.5）"),
                        ("others", "其他骨架（v3.0）"),
                    ]
                ),
            ),
            _field(
                "spec",
                "人形骨骼规范",
                "select",
                "tripo",
                options=_opt([(s, s.upper() if s == "vrm" else s.capitalize()) for s in RIG_SPECS]),
            ),
            _field(
                "animation",
                "附加动作预设（可选，+10 积分）",
                "select",
                "",
                options=_opt([("", "仅绑骨，不附加动作"), *ANIMATION_PRESETS.items()]),
            ),
            _field("animate_in_place", "原地播放动画（无根骨位移）", "bool", False),
        ],
    },
    "output": {
        "type": "output",
        "label": "进 Blender / 导出",
        "shortLabel": "输出导出",
        "description": "一键导入当前 Blender 场景（支持原位坐标回填）、点选放进 3D 视口，或转换为 FBX/STL/3MF 等格式。",
        "category": "output",
        "color": "green",
        "pool": "postprocess",
        "checkpoint": False,
        "inputs": [
            _port("in", "产物输入", "model", accepts=("model", "parts_model", "rigged_model", "image"), required=True),
        ],
        "outputs": [],
        "fields": [
            _field(
                "output_mode",
                "交付方式",
                "select",
                "blender_import",
                options=_opt(
                    [
                        ("blender_import", "直接导入当前 Blender 场景（免费）"),
                        ("viewport_place", "点选放进 3D 视口（免费）"),
                        ("convert_export", "云端格式转换并导出（10 积分）"),
                    ]
                ),
            ),
            _field("restore_transform", "按原始归一化信息原位回填位置与缩放", "bool", False),
            _field("auto_restore", "视口落点完成后自动恢复画布", "bool", False),
            _field(
                "format",
                "导出格式（转换模式）",
                "select",
                "GLTF",
                options=_opt([(fmt, fmt) for fmt in CONVERT_FORMATS]),
            ),
            _field("quad", "转四边面网格（强制输出 FBX）", "bool", False),
            _field("flatten_bottom", "展平底部（适合 3D 打印）", "bool", False),
            _field("pivot_to_center_bottom", "轴心归底部中心", "bool", False),
            _field("fbx_preset", "FBX 兼容预设", "select", "blender", options=_opt([(p, p) for p in FBX_PRESETS])),
            _field("export_orientation", "前向轴朝向", "select", "+x", options=_opt([(o, o) for o in EXPORT_ORIENTATIONS])),
            _field("texture_size", "导出贴图尺寸", "select", 4096, options=_opt([(1024, "1024"), (2048, "2048"), (4096, "4096")])),
            _field("texture_format", "导出贴图格式", "select", "JPEG", options=_opt([("JPEG", "JPEG"), ("PNG", "PNG"), ("WEBP", "WEBP")])),
            _field("bake", "烘焙材质", "bool", True),
            _field("face_limit", "导出面数上限（可选）", "int", None, min=1, max=2_000_000),
        ],
    },
}


def resolve_output_port_type(node: dict[str, Any], port_id: str) -> str:
    """Resolve the effective output port type of a node, accounting for dynamic input nodes."""
    node_type = node.get("type")
    spec = NODE_CATALOG.get(node_type)
    if spec is None:
        raise ValueError(f"未知节点类型：{node_type}")
    params = node.get("params") if isinstance(node.get("params"), dict) else {}
    if node_type == "upload" and port_id == "out":
        return "model" if params.get("media_kind") == "model" else "image"
    if node_type == "blender_scene" and port_id == "out":
        return "image" if params.get("capture_mode") == "viewport" else "model"
    for port in spec["outputs"]:
        if port["id"] == port_id:
            return port["type"]
    raise ValueError(f"节点「{spec['label']}」不存在输出端口「{port_id}」。")


def find_input_port(node_type: str, port_id: str) -> dict[str, Any] | None:
    spec = NODE_CATALOG.get(node_type)
    if spec is None:
        return None
    for port in spec["inputs"]:
        if port["id"] == port_id:
            return port
    return None


def is_port_compatible(src_type: str, dst_port: dict[str, Any], dst_node_type: str) -> tuple[bool, str]:
    """Check strict typed-port compatibility rules and return (allowed, chinese_reason)."""
    if src_type == "rigged_model" and dst_node_type in RIGGED_FORBIDDEN_TARGETS:
        return False, f"已绑骨模型（rigged_model）禁止接入「{NODE_CATALOG[dst_node_type]['label']}」，请直接接入输出节点。"
    if dst_node_type == "complete" and src_type != "parts_model":
        return False, "「部件补全」仅接受来自「部件拆分」的分部件模型（parts_model）。"
    accepts = set(dst_port.get("accepts") or [dst_port["type"]])
    if src_type in accepts:
        return True, ""
    return False, f"端口类型不兼容：无法将「{src_type}」连接到「{dst_port['label']}（接受：{' / '.join(sorted(accepts))}）」。"


def compatible_next_nodes(port_type: str) -> list[dict[str, Any]]:
    """Return catalog nodes that can legally accept `port_type`, for the canvas quick-add menu."""
    results: list[dict[str, Any]] = []
    for node_type, spec in NODE_CATALOG.items():
        for port in spec["inputs"]:
            ok, _ = is_port_compatible(port_type, port, node_type)
            if ok:
                results.append(
                    {
                        "type": node_type,
                        "label": spec["label"],
                        "category": spec["category"],
                        "color": spec["color"],
                        "targetPort": port["id"],
                        "targetPortLabel": port["label"],
                    }
                )
                break
    return results


def catalog_payload() -> dict[str, Any]:
    """Return frontend-ready catalog metadata including port types and quick-add compatibility map."""
    return {
        "nodes": list(NODE_CATALOG.values()),
        "portTypes": list(PORT_TYPES),
        "compatibleNext": {pt: compatible_next_nodes(pt) for pt in PORT_TYPES},
        "checkpointTypes": sorted(CHECKPOINT_NODE_TYPES),
    }
