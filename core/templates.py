# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Four built-in workflow canvas templates and clean portable workflow JSON import/export."""

from __future__ import annotations

import copy
import json
from typing import Any

from .graph import NODE_CATALOG, fit_groups_to_members, validate_graph

SCHEMA_VERSION = "1.0"
_STRIPPED_PARAM_KEYS = frozenset({"assetId", "previewAssetId", "localPath", "sourceTaskId", "filePath"})


def _make_node(node_id: str, node_type: str, x: int, y: int, params: dict[str, Any] | None = None, *, group_id: str | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": node_id,
        "type": node_type,
        "pos": {"x": x, "y": y},
        "params": dict(params or {}),
    }
    if group_id:
        node["groupId"] = group_id
    return node


def _make_edge(edge_id: str, src_node: str, src_port: str, dst_node: str, dst_port: str) -> dict[str, Any]:
    return {
        "id": edge_id,
        "srcNode": src_node,
        "srcPort": src_port,
        "dstNode": dst_node,
        "dstPort": dst_port,
    }


BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "game_character": {
        "id": "game_character",
        "name": "游戏角色全流程",
        "description": "参考图 → 四视图 → Smart Mesh P2 四边面 → 智能 UV → 4K PBR 贴图 → 绑骨与动画 → 进 Blender。",
        "mode": "control",
        "graph": {
            "schema_version": SCHEMA_VERSION,
            "groups": [
                {"id": "grp_concept", "label": "概念与多视角", "pos": {"x": 40, "y": 40}, "size": {"w": 688, "h": 440}},
                {"id": "grp_mesh", "label": "拓扑、UV 与 PBR", "pos": {"x": 784, "y": 40}, "size": {"w": 1032, "h": 440}},
                {"id": "grp_rig", "label": "绑定与交付", "pos": {"x": 1872, "y": 40}, "size": {"w": 688, "h": 440}},
            ],
            "nodes": [
                _make_node("n_upload", "upload", 84, 148, {"media_kind": "image", "auto_import": False}, group_id="grp_concept"),
                _make_node("n_views", "multiview", 428, 148, {}, group_id="grp_concept"),
                _make_node(
                    "n_p2",
                    "smart_mesh",
                    828,
                    148,
                    {
                        "model": "P2-20260801",
                        "quad": True,
                        "face_limit": 12000,
                        "texture": True,
                        "pbr": True,
                        "texture_quality": "standard",
                        "variants": 1,
                    },
                    group_id="grp_mesh",
                ),
                _make_node("n_uv", "smart_uv", 1172, 148, {"bake": True}, group_id="grp_mesh"),
                _make_node(
                    "n_tex",
                    "texture",
                    1516,
                    148,
                    {
                        "pbr_preset": True,
                        "pbr": True,
                        "delight": True,
                        "texture_quality": "detailed",
                        "texture_alignment": "original_image",
                        "bake": True,
                    },
                    group_id="grp_mesh",
                ),
                _make_node(
                    "n_rig",
                    "rig",
                    1916,
                    148,
                    {
                        "rig_type": "biped",
                        "spec": "tripo",
                        "animation": "preset:walk",
                        "animate_in_place": False,
                    },
                    group_id="grp_rig",
                ),
                _make_node(
                    "n_out",
                    "output",
                    2260,
                    148,
                    {"output_mode": "viewport_place", "restore_transform": False, "auto_restore": False},
                    group_id="grp_rig",
                ),
            ],
            "edges": [
                _make_edge("e1", "n_upload", "out", "n_views", "image"),
                _make_edge("e2", "n_views", "multiview", "n_p2", "multiview"),
                _make_edge("e3", "n_p2", "model", "n_uv", "model"),
                _make_edge("e4", "n_uv", "model", "n_tex", "model"),
                _make_edge("e5", "n_upload", "out", "n_tex", "image"),
                _make_edge("e6", "n_tex", "model", "n_rig", "model"),
                _make_edge("e7", "n_rig", "rigged_model", "n_out", "in"),
            ],
        },
    },
    "sketch_to_3d_print": {
        "id": "sketch_to_3d_print",
        "name": "草图到 3D 打印",
        "description": "文生/草图生图 → 高清模型 H3.1 超清几何 → 重拓扑控面 → 展平底部导出 STL。",
        "mode": "control",
        "graph": {
            "schema_version": SCHEMA_VERSION,
            "groups": [
                {"id": "grp_print", "label": "手办建模与打印准备", "pos": {"x": 40, "y": 40}, "size": {"w": 1376, "h": 440}},
            ],
            "nodes": [
                _make_node(
                    "n_img",
                    "generate_image",
                    84,
                    148,
                    {
                        "prompt": "精致树脂手办雕塑，单个主体居中站立，纯白背景，柔和漫反射光，清晰结构细节",
                        "model": "seedream_v5",
                        "ratio": "1:1",
                        "output_format": "png",
                        "template": "figure",
                        "variants": 2,
                    },
                    group_id="grp_print",
                ),
                _make_node(
                    "n_hd",
                    "hd_model",
                    428,
                    148,
                    {
                        "model": "v3.1-20260211",
                        "geometry_quality": "detailed",
                        "texture": False,
                        "pbr": False,
                        "quad": False,
                        "auto_size": True,
                        "export_uv": False,
                    },
                    group_id="grp_print",
                ),
                _make_node(
                    "n_retopo",
                    "retopo",
                    772,
                    148,
                    {
                        "model": "v3.0",
                        "face_limit": 20000,
                        "quad": False,
                        "smart_uv": False,
                        "bake": False,
                    },
                    group_id="grp_print",
                ),
                _make_node(
                    "n_out",
                    "output",
                    1116,
                    148,
                    {
                        "output_mode": "convert_export",
                        "format": "STL",
                        "flatten_bottom": True,
                        "pivot_to_center_bottom": True,
                        "quad": False,
                    },
                    group_id="grp_print",
                ),
            ],
            "edges": [
                _make_edge("e1", "n_img", "image", "n_hd", "image"),
                _make_edge("e2", "n_hd", "model", "n_retopo", "model"),
                _make_edge("e3", "n_retopo", "model", "n_out", "in"),
            ],
        },
    },
    "segment_and_retexture": {
        "id": "segment_and_retexture",
        "name": "拆件与局部换材",
        "description": "单图输入 → 端到端智能拆件 → AI 部件补全 → 指定部件重贴图 → 进 Blender。",
        "mode": "control",
        "graph": {
            "schema_version": SCHEMA_VERSION,
            "groups": [
                {"id": "grp_parts", "label": "拆分、补全与局部材质", "pos": {"x": 40, "y": 40}, "size": {"w": 1720, "h": 440}},
            ],
            "nodes": [
                _make_node("n_upload", "upload", 84, 148, {"media_kind": "image", "auto_import": False}, group_id="grp_parts"),
                _make_node(
                    "n_seg",
                    "segment",
                    428,
                    148,
                    {
                        "mode": "smart_image",
                        "granularity": "medium",
                        "hint": "",
                    },
                    group_id="grp_parts",
                ),
                _make_node(
                    "n_comp",
                    "complete",
                    772,
                    148,
                    {
                        "completion_mode": "ai_completion",
                        "part_names": "",
                    },
                    group_id="grp_parts",
                ),
                _make_node(
                    "n_tex",
                    "texture",
                    1116,
                    148,
                    {
                        "prompt": "写实拉丝金属与哑光皮革质感，细节磨损",
                        "pbr": True,
                        "delight": True,
                        "texture_quality": "detailed",
                        "texture_alignment": "geometry",
                        "part_names": "",
                        "bake": True,
                    },
                    group_id="grp_parts",
                ),
                _make_node(
                    "n_out",
                    "output",
                    1460,
                    148,
                    {"output_mode": "blender_import", "restore_transform": False},
                    group_id="grp_parts",
                ),
            ],
            "edges": [
                _make_edge("e1", "n_upload", "out", "n_seg", "image"),
                _make_edge("e2", "n_seg", "parts_model", "n_comp", "parts_model"),
                _make_edge("e3", "n_comp", "model", "n_tex", "model"),
                _make_edge("e4", "n_tex", "model", "n_out", "in"),
            ],
        },
    },
    "blender_whitebox_ai": {
        "id": "blender_whitebox_ai",
        "name": "Blender 白模 AI 赋能",
        "description": "抓取当前选中白模并云端归一化 → 重拓扑 → 高清 PBR 贴图 → 原位缩放与坐标回填 Blender。",
        "mode": "control",
        "graph": {
            "schema_version": SCHEMA_VERSION,
            "groups": [
                {"id": "grp_roundtrip", "label": "Blender 原位往返工作流", "pos": {"x": 40, "y": 40}, "size": {"w": 1376, "h": 440}},
            ],
            "nodes": [
                _make_node(
                    "n_scene",
                    "blender_scene",
                    84,
                    148,
                    {"capture_mode": "mesh", "normalize_import": True},
                    group_id="grp_roundtrip",
                ),
                _make_node(
                    "n_retopo",
                    "retopo",
                    428,
                    148,
                    {
                        "model": "v3.0",
                        "face_limit": 8000,
                        "quad": True,
                        "smart_uv": True,
                        "bake": False,
                    },
                    group_id="grp_roundtrip",
                ),
                _make_node(
                    "n_tex",
                    "texture",
                    772,
                    148,
                    {
                        "prompt": "次世代游戏写实 PBR 材质，细腻表面纹理与边缘磨损",
                        "pbr_preset": True,
                        "pbr": True,
                        "delight": True,
                        "texture_quality": "detailed",
                        "texture_alignment": "geometry",
                        "bake": True,
                    },
                    group_id="grp_roundtrip",
                ),
                _make_node(
                    "n_out",
                    "output",
                    1116,
                    148,
                    {
                        "output_mode": "blender_import",
                        "restore_transform": True,
                    },
                    group_id="grp_roundtrip",
                ),
            ],
            "edges": [
                _make_edge("e1", "n_scene", "out", "n_retopo", "model"),
                _make_edge("e2", "n_retopo", "model", "n_tex", "model"),
                _make_edge("e3", "n_tex", "model", "n_out", "in"),
            ],
        },
    },
}


def list_templates() -> list[dict[str, Any]]:
    """Return metadata summaries of all built-in templates."""
    items: list[dict[str, Any]] = []
    for tmpl in BUILTIN_TEMPLATES.values():
        quote = validate_graph(tmpl["graph"], for_quote=True)
        items.append(
            {
                "id": tmpl["id"],
                "name": tmpl["name"],
                "description": tmpl["description"],
                "mode": tmpl["mode"],
                "nodeCount": len(tmpl["graph"]["nodes"]),
                "estimatedCredits": quote["fullGraphCredits"],
            }
        )
    return items


def get_template(template_id: str) -> dict[str, Any]:
    tmpl = BUILTIN_TEMPLATES.get(template_id)
    if tmpl is None:
        raise ValueError(f"内置模板不存在：{template_id}。")
    return copy.deepcopy(tmpl)


def blank_graph() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "groups": [],
        "nodes": [],
        "edges": [],
    }


def export_workflow_json(project: dict[str, Any]) -> dict[str, Any]:
    """Produce a clean shareable workflow JSON stripped of all local asset IDs and disk paths."""
    graph = project.get("graph") or {}
    clean_nodes: list[dict[str, Any]] = []
    for node in graph.get("nodes", []):
        if not isinstance(node, dict) or node.get("type") not in NODE_CATALOG:
            continue
        raw_params = node.get("params") if isinstance(node.get("params"), dict) else {}
        clean_params = {
            k: copy.deepcopy(v)
            for k, v in raw_params.items()
            if k not in _STRIPPED_PARAM_KEYS
        }
        entry: dict[str, Any] = {
            "id": str(node["id"]),
            "type": str(node["type"]),
            "pos": copy.deepcopy(node.get("pos") or {"x": 0, "y": 0}),
            "params": clean_params,
        }
        if node.get("groupId"):
            entry["groupId"] = str(node["groupId"])
        clean_nodes.append(entry)

    clean_edges = [
        {
            "id": str(e.get("id") or f"e_{idx}"),
            "srcNode": str(e["srcNode"]),
            "srcPort": str(e["srcPort"]),
            "dstNode": str(e["dstNode"]),
            "dstPort": str(e["dstPort"]),
        }
        for idx, e in enumerate(graph.get("edges", []))
        if isinstance(e, dict)
        and e.get("srcNode")
        and e.get("dstNode")
        and e.get("srcPort")
        and e.get("dstPort")
    ]
    clean_groups = [
        copy.deepcopy(g)
        for g in graph.get("groups", [])
        if isinstance(g, dict) and g.get("id")
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "name": str(project.get("name") or "导出工作流"),
        "mode": project.get("mode") if project.get("mode") in {"control", "auto"} else "control",
        "groups": clean_groups,
        "nodes": clean_nodes,
        "edges": clean_edges,
    }


def _sanitize_xy(raw: Any, default_x: float = 0.0, default_y: float = 0.0) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {"x": default_x, "y": default_y}
    x = raw.get("x", default_x)
    y = raw.get("y", default_y)
    try:
        fx = float(x) if type(x) is not bool else default_x
        fy = float(y) if type(y) is not bool else default_y
    except (TypeError, ValueError):
        return {"x": default_x, "y": default_y}
    if not (fx == fx and fy == fy and abs(fx) != float("inf") and abs(fy) != float("inf")):
        return {"x": default_x, "y": default_y}
    return {"x": fx, "y": fy}


def _sanitize_wh(raw: Any, default_w: float = 420.0, default_h: float = 300.0) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {"w": default_w, "h": default_h}
    w = raw.get("w", default_w)
    h = raw.get("h", default_h)
    try:
        fw = float(w) if type(w) is not bool else default_w
        fh = float(h) if type(h) is not bool else default_h
    except (TypeError, ValueError):
        return {"w": default_w, "h": default_h}
    if not (fw == fw and fh == fh and 0 < fw < 1e7 and 0 < fh < 1e7):
        return {"w": default_w, "h": default_h}
    return {"w": fw, "h": fh}


def import_workflow_json(raw: dict[str, Any] | str) -> dict[str, Any]:
    """Parse, sanitize, and strictly validate a workflow JSON document for import."""
    if isinstance(raw, str):
        try:
            doc = json.loads(raw)
        except ValueError as exc:
            raise ValueError("工作流 JSON 格式无法解析，请检查文件内容。") from exc
    elif isinstance(raw, dict):
        doc = raw
    else:
        raise ValueError("工作流数据格式无效。")

    if not isinstance(doc, dict):
        raise ValueError("工作流 JSON 根节点必须为对象。")

    version = str(doc.get("schema_version") or "")
    if version != SCHEMA_VERSION:
        raise ValueError(f"不支持的工作流协议版本：{version or '缺失'}（当前支持 {SCHEMA_VERSION}）。")

    name = str(doc.get("name") or "导入的工作流").strip()[:120] or "导入的工作流"
    mode = doc.get("mode") if doc.get("mode") in {"control", "auto"} else "control"

    raw_nodes = doc.get("nodes")
    raw_edges = doc.get("edges")
    raw_groups = doc.get("groups")
    if raw_nodes is not None and not isinstance(raw_nodes, list):
        raise ValueError("工作流节点列表格式无效。")
    if raw_edges is not None and not isinstance(raw_edges, list):
        raise ValueError("工作流连线列表格式无效。")
    if raw_groups is not None and not isinstance(raw_groups, list):
        raise ValueError("工作流分组列表格式无效。")

    # Strip any private local paths or asset IDs that might exist in third-party JSON
    sanitized_nodes: list[dict[str, Any]] = []
    for node in raw_nodes or []:
        if not isinstance(node, dict):
            raise ValueError("工作流包含格式错误的节点。")
        raw_params = node.get("params") if isinstance(node.get("params"), dict) else {}
        clean_params = {k: v for k, v in raw_params.items() if k not in _STRIPPED_PARAM_KEYS}
        entry = {
            "id": str(node.get("id") or ""),
            "type": str(node.get("type") or ""),
            "pos": _sanitize_xy(node.get("pos")),
            "params": clean_params,
        }
        if node.get("groupId"):
            entry["groupId"] = str(node["groupId"])
        sanitized_nodes.append(entry)

    sanitized_edges: list[dict[str, Any]] = []
    for idx, edge in enumerate(raw_edges or []):
        if not isinstance(edge, dict):
            raise ValueError("工作流包含格式错误的连线。")
        sanitized_edges.append(
            {
                "id": str(edge.get("id") or f"e_{idx}"),
                "srcNode": str(edge.get("srcNode") or ""),
                "srcPort": str(edge.get("srcPort") or ""),
                "dstNode": str(edge.get("dstNode") or ""),
                "dstPort": str(edge.get("dstPort") or ""),
            }
        )

    sanitized_groups: list[dict[str, Any]] = []
    for group in raw_groups or []:
        if not isinstance(group, dict) or not group.get("id"):
            continue
        sanitized_groups.append(
            {
                "id": str(group["id"]),
                "label": str(group.get("label") or "")[:120],
                "pos": _sanitize_xy(group.get("pos")),
                "size": _sanitize_wh(group.get("size")),
            }
        )

    graph = fit_groups_to_members(
        {
            "schema_version": SCHEMA_VERSION,
            "groups": sanitized_groups,
            "nodes": sanitized_nodes,
            "edges": sanitized_edges,
        }
    )

    report = validate_graph(graph, for_quote=True)
    if not report["ok"]:
        first_err = report["errors"][0]["message"]
        raise ValueError(f"工作流校验未通过：{first_err}")

    return {"name": name, "mode": mode, "graph": graph}
