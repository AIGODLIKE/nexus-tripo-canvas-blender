# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Workflow DAG validation, topological sort, stale propagation, normalization math, and quoting."""

from __future__ import annotations

from collections import deque
import hashlib
import json
import math
from typing import Any

from ..providers.contracts import validate_and_build_node
from .catalog import (
    CHECKPOINT_NODE_TYPES,
    IMAGE_MODEL_OPTIONS,
    NODE_CATALOG,
    PORT_TYPES,
    RIGGED_FORBIDDEN_TARGETS,
    catalog_payload,
    compatible_next_nodes,
    find_input_port,
    is_port_compatible,
    resolve_output_port_type,
)
from .media import equivalent_triangles

__all__ = [
    "CHECKPOINT_NODE_TYPES",
    "GROUP_MIN_GAP",
    "GROUP_PAD_BOTTOM",
    "GROUP_PAD_LEFT",
    "GROUP_PAD_RIGHT",
    "GROUP_PAD_TOP",
    "GROUP_PROXIMITY_MARGIN",
    "IMAGE_MODEL_OPTIONS",
    "NODE_CARD_HEIGHT",
    "NODE_CARD_WIDTH",
    "NODE_CATALOG",
    "PORT_TYPES",
    "RIGGED_FORBIDDEN_TARGETS",
    "catalog_payload",
    "compatible_next_nodes",
    "compose_normalize_meta",
    "compute_input_hashes_and_stale",
    "find_input_port",
    "fit_groups_to_members",
    "is_port_compatible",
    "resolve_output_port_type",
    "topological_sort",
    "upstream_subgraph",
    "valid_normalize_meta",
    "validate_graph",
]

NODE_CARD_WIDTH = 256.0
NODE_CARD_HEIGHT = 256.0
GROUP_PAD_LEFT = 40.0
GROUP_PAD_RIGHT = 40.0
GROUP_PAD_TOP = 96.0
GROUP_PAD_BOTTOM = 76.0
GROUP_PROXIMITY_MARGIN = 64.0
GROUP_MIN_GAP = 16.0


def _finite_number(value: Any) -> float | None:
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return None


def _clean_coord(value: float) -> int | float:
    rounded = round(value)
    if abs(value - rounded) < 1e-6:
        return int(rounded)
    return round(value, 2)


def _clamp_disjoint_axis_pair(
    orig_a1: float,
    card_a1: float,
    cur_a1: float,
    orig_b0: float,
    card_b0: float,
    cur_b0: float,
) -> tuple[float, float]:
    """Keep padding expansion of originally disjoint intervals (orig_a1 <= orig_b0) from overlapping."""
    orig_gap = orig_b0 - orig_a1
    if orig_gap < 0.0:
        return cur_a1, cur_b0
    min_gap = min(GROUP_MIN_GAP, orig_gap)
    if cur_b0 - cur_a1 >= min_gap:
        return cur_a1, cur_b0
    want_a = max(0.0, cur_a1 - orig_a1)
    want_b = max(0.0, orig_b0 - cur_b0)
    total_want = want_a + want_b
    if total_want <= 0.0:
        return cur_a1, cur_b0
    avail = max(0.0, orig_gap - min_gap)
    hard_a = max(0.0, card_a1 - orig_a1)
    hard_b = max(0.0, orig_b0 - card_b0)
    if hard_a + hard_b <= avail:
        rem = avail - (hard_a + hard_b)
        pad_a = max(0.0, want_a - hard_a)
        pad_b = max(0.0, want_b - hard_b)
        pad_total = pad_a + pad_b
        if pad_total > 0.0:
            alloc_a = hard_a + rem * (pad_a / pad_total)
            alloc_b = hard_b + rem * (pad_b / pad_total)
        else:
            alloc_a, alloc_b = hard_a, hard_b
    elif hard_a + hard_b <= orig_gap:
        alloc_a, alloc_b = hard_a, hard_b
    else:
        alloc_a = orig_gap * (want_a / total_want)
        alloc_b = orig_gap * (want_b / total_want)
    return orig_a1 + min(want_a, alloc_a), orig_b0 - min(want_b, alloc_b)


def fit_groups_to_members(graph: dict[str, Any]) -> dict[str, Any]:
    """Expand undersized group containers to enclose member 256x256 cards, pills, and docks without shrinking.

    Guards against dragging-away regressions by only considering member nodes (`node.groupId == group.id`)
    that overlap or lie within `GROUP_PROXIMITY_MARGIN` of the group's original bounds (and whose center does
    not sit inside another group), and prevents padding expansion from colliding into initially disjoint
    adjacent groups.
    """
    if not isinstance(graph, dict):
        return graph
    raw_groups = graph.get("groups")
    raw_nodes = graph.get("nodes")
    if not isinstance(raw_groups, list) or not raw_groups or not isinstance(raw_nodes, list) or not raw_nodes:
        return graph

    # Parse original rectangles for valid groups keyed by group id (first occurrence wins).
    entries: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for idx, group in enumerate(raw_groups):
        if not isinstance(group, dict) or not group.get("id"):
            continue
        gid = str(group["id"])
        if gid in by_id:
            continue
        pos = group.get("pos") if isinstance(group.get("pos"), dict) else {}
        size = group.get("size") if isinstance(group.get("size"), dict) else {}
        gx0 = _finite_number(pos.get("x"))
        gy0 = _finite_number(pos.get("y"))
        gw = _finite_number(size.get("w"))
        gh = _finite_number(size.get("h"))
        if gx0 is None or gy0 is None or gw is None or gh is None or gw <= 0.0 or gh <= 0.0:
            continue
        rec = {
            "index": idx,
            "id": gid,
            "orig": (gx0, gy0, gx0 + gw, gy0 + gh),
            "cur": [gx0, gy0, gx0 + gw, gy0 + gh],
            "card": [gx0, gy0, gx0 + gw, gy0 + gh],
        }
        entries.append(rec)
        by_id[gid] = rec

    if not entries:
        return graph

    # Collect qualifying member cards per group.
    members_by_gid: dict[str, list[tuple[float, float, float, float]]] = {}
    for node in raw_nodes:
        if not isinstance(node, dict) or not node.get("groupId"):
            continue
        gid = str(node["groupId"])
        rec = by_id.get(gid)
        if rec is None:
            continue
        pos = node.get("pos") if isinstance(node.get("pos"), dict) else {}
        nx0 = _finite_number(pos.get("x"))
        ny0 = _finite_number(pos.get("y"))
        if nx0 is None or ny0 is None:
            continue
        nx1 = nx0 + NODE_CARD_WIDTH
        ny1 = ny0 + NODE_CARD_HEIGHT
        cx = nx0 + NODE_CARD_WIDTH * 0.5
        cy = ny0 + NODE_CARD_HEIGHT * 0.5
        gx0, gy0, gx1, gy1 = rec["orig"]

        # Skip nodes clearly dragged into another group's original interior.
        in_own_box = gx0 <= cx <= gx1 and gy0 <= cy <= gy1
        if not in_own_box:
            in_other_box = any(
                other["id"] != gid
                and other["orig"][0] <= cx <= other["orig"][2]
                and other["orig"][1] <= cy <= other["orig"][3]
                for other in entries
            )
            if in_other_box:
                continue

        # Skip orphaned groupIds dragged far outside the group's original bounds.
        if (
            nx1 < gx0 - GROUP_PROXIMITY_MARGIN
            or nx0 > gx1 + GROUP_PROXIMITY_MARGIN
            or ny1 < gy0 - GROUP_PROXIMITY_MARGIN
            or ny0 > gy1 + GROUP_PROXIMITY_MARGIN
        ):
            continue

        members_by_gid.setdefault(gid, []).append((nx0, ny0, nx1, ny1))

    if not members_by_gid:
        return graph

    # Expand-only desired bounds for each group with qualifying members.
    for rec in entries:
        cards = members_by_gid.get(rec["id"])
        if not cards:
            continue
        gx0, gy0, gx1, gy1 = rec["orig"]
        min_nx0 = min(c[0] for c in cards)
        min_ny0 = min(c[1] for c in cards)
        max_nx1 = max(c[2] for c in cards)
        max_ny1 = max(c[3] for c in cards)
        rec["card"] = [min(gx0, min_nx0), min(gy0, min_ny0), max(gx1, max_nx1), max(gy1, max_ny1)]
        rec["cur"] = [
            min(gx0, min_nx0 - GROUP_PAD_LEFT),
            min(gy0, min_ny0 - GROUP_PAD_TOP),
            max(gx1, max_nx1 + GROUP_PAD_RIGHT),
            max(gy1, max_ny1 + GROUP_PAD_BOTTOM),
        ]

    # Clamp padding expansion between initially disjoint adjacent groups to prevent overlap.
    n_entries = len(entries)
    for i in range(n_entries):
        a = entries[i]
        for j in range(i + 1, n_entries):
            b = entries[j]
            # Horizontal pair: originally horizontally disjoint, vertically overlapping after expansion.
            if a["cur"][1] < b["cur"][3] and b["cur"][1] < a["cur"][3]:
                if a["orig"][2] <= b["orig"][0]:
                    a["cur"][2], b["cur"][0] = _clamp_disjoint_axis_pair(
                        a["orig"][2], a["card"][2], a["cur"][2],
                        b["orig"][0], b["card"][0], b["cur"][0],
                    )
                elif b["orig"][2] <= a["orig"][0]:
                    b["cur"][2], a["cur"][0] = _clamp_disjoint_axis_pair(
                        b["orig"][2], b["card"][2], b["cur"][2],
                        a["orig"][0], a["card"][0], a["cur"][0],
                    )
            # Vertical pair: originally vertically disjoint, horizontally overlapping after expansion.
            if a["cur"][0] < b["cur"][2] and b["cur"][0] < a["cur"][2]:
                if a["orig"][3] <= b["orig"][1]:
                    a["cur"][3], b["cur"][1] = _clamp_disjoint_axis_pair(
                        a["orig"][3], a["card"][3], a["cur"][3],
                        b["orig"][1], b["card"][1], b["cur"][1],
                    )
                elif b["orig"][3] <= a["orig"][1]:
                    b["cur"][3], a["cur"][1] = _clamp_disjoint_axis_pair(
                        b["orig"][3], b["card"][3], b["cur"][3],
                        a["orig"][1], a["card"][1], a["cur"][1],
                    )

    updates_by_index: dict[int, tuple[float, float, float, float]] = {}
    for rec in entries:
        ox0, oy0, ox1, oy1 = rec["orig"]
        nx0, ny0, nx1, ny1 = rec["cur"]
        if (
            abs(nx0 - ox0) > 1e-6
            or abs(ny0 - oy0) > 1e-6
            or abs(nx1 - ox1) > 1e-6
            or abs(ny1 - oy1) > 1e-6
        ):
            updates_by_index[rec["index"]] = (nx0, ny0, nx1, ny1)

    if not updates_by_index:
        return graph

    fitted_groups: list[Any] = []
    for idx, group in enumerate(raw_groups):
        bounds = updates_by_index.get(idx)
        if bounds is None or not isinstance(group, dict):
            fitted_groups.append(group)
            continue
        nx0, ny0, nx1, ny1 = bounds
        updated = dict(group)
        updated["pos"] = {"x": _clean_coord(nx0), "y": _clean_coord(ny0)}
        updated["size"] = {"w": _clean_coord(nx1 - nx0), "h": _clean_coord(ny1 - ny0)}
        fitted_groups.append(updated)

    result = dict(graph)
    result["groups"] = fitted_groups
    return result


def valid_normalize_meta(meta: Any) -> bool:
    if not isinstance(meta, dict):
        return False
    scale = meta.get("scale")
    trans = meta.get("translation")
    return (
        type(scale) in (int, float)
        and math.isfinite(scale)
        and scale > 0
        and isinstance(trans, list)
        and len(trans) == 3
        and all(type(v) in (int, float) and math.isfinite(v) for v in trans)
    )


def compose_normalize_meta(
    parent_meta: dict[str, Any] | None,
    new_scale: float | None = None,
    new_translation: list[float] | None = None,
) -> dict[str, Any] | None:
    """Carry forward or compose Tripo normalization scale/translation across model nodes."""
    has_parent = valid_normalize_meta(parent_meta)
    candidate_new = (
        {"scale": new_scale, "translation": new_translation}
        if new_scale is not None and new_translation is not None
        else None
    )
    has_new = valid_normalize_meta(candidate_new)
    if has_parent and has_new:
        p_scale = float(parent_meta["scale"])
        p_trans = [float(v) for v in parent_meta["translation"]]
        n_scale = float(new_scale)
        n_trans = [float(v) for v in new_translation]
        return {
            "scale": p_scale * n_scale,
            "translation": [v * n_scale + d for v, d in zip(p_trans, n_trans)],
        }
    if has_new:
        return {
            "scale": float(new_scale),
            "translation": [float(v) for v in new_translation],
        }
    if has_parent:
        return {
            "scale": float(parent_meta["scale"]),
            "translation": [float(v) for v in parent_meta["translation"]],
        }
    return None


def topological_sort(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> tuple[list[str], bool]:
    """Kahn's topological sort returning (ordered_node_ids, has_cycle)."""
    node_ids = [str(n["id"]) for n in nodes if isinstance(n, dict) and n.get("id")]
    id_set = set(node_ids)
    in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("srcNode") or "")
        dst = str(edge.get("dstNode") or "")
        if src in id_set and dst in id_set:
            adj[src].append(dst)
            in_degree[dst] += 1

    queue = deque(nid for nid in node_ids if in_degree[nid] == 0)
    order: list[str] = []
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in adj[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)
    return order, len(order) != len(node_ids)


def upstream_subgraph(target_node_ids: list[str], edges: list[dict[str, Any]], all_node_ids: set[str]) -> set[str]:
    """Return target nodes plus all transitive upstream ancestors."""
    parents: dict[str, list[str]] = {}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("srcNode") or "")
        dst = str(edge.get("dstNode") or "")
        if src in all_node_ids and dst in all_node_ids:
            parents.setdefault(dst, []).append(src)
    visited: set[str] = set()
    stack = [nid for nid in target_node_ids if nid in all_node_ids]
    while stack:
        nid = stack.pop()
        if nid in visited:
            continue
        visited.add(nid)
        for parent in parents.get(nid, []):
            if parent not in visited:
                stack.append(parent)
    return visited


def _canonical_params(node: dict[str, Any]) -> dict[str, Any]:
    """Strip purely visual keys before hashing node parameters."""
    params = node.get("params")
    if not isinstance(params, dict):
        return {}
    ignored = {"uiCollapsed", "label", "notes"}
    return {k: v for k, v in sorted(params.items()) if k not in ignored}


def compute_input_hashes_and_stale(
    graph: dict[str, Any],
    node_states: dict[str, dict[str, Any]] | None = None,
    assets_by_id: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, bool]]:
    """Compute deterministic per-node input hashes and stale flags without auto-running anything."""
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    states = node_states or {}
    assets = assets_by_id or {}

    by_id = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
    order, _ = topological_sort(nodes, edges)
    incoming: dict[str, list[dict[str, Any]]] = {nid: [] for nid in by_id}
    for edge in edges:
        if isinstance(edge, dict) and edge.get("dstNode") in incoming and edge.get("srcNode") in by_id:
            incoming[str(edge["dstNode"])].append(edge)

    input_hashes: dict[str, str] = {}
    stale_map: dict[str, bool] = {}

    for nid in order:
        node = by_id[nid]
        upstream_entries = []
        any_upstream_stale = False
        for edge in sorted(
            incoming[nid],
            key=lambda x: (str(x.get("dstPort")), str(x.get("srcNode")), str(x.get("srcPort"))),
        ):
            src_id = str(edge["srcNode"])
            src_state = states.get(src_id) or {}
            src_node = by_id[src_id]
            src_asset_id = src_state.get("localAssetId") or (src_node.get("params") or {}).get("assetId")
            if stale_map.get(src_id):
                any_upstream_stale = True
            upstream_entries.append(
                {
                    "srcNode": src_id,
                    "srcPort": edge.get("srcPort"),
                    "dstPort": edge.get("dstPort"),
                    "srcHash": input_hashes.get(src_id, ""),
                    "srcSelectedCandidate": src_state.get("selectedCandidateId"),
                    "srcAssetId": src_asset_id,
                    "srcTaskId": src_state.get("taskId"),
                }
            )

        canonical = _canonical_params(node)
        asset_id = canonical.get("assetId")
        asset_sig = None
        if isinstance(asset_id, str) and asset_id in assets:
            asset_sig = {
                "id": asset_id,
                "sizeBytes": assets[asset_id].get("sizeBytes"),
                "sourceTaskId": assets[asset_id].get("sourceTaskId"),
            }

        payload = {
            "type": node.get("type"),
            "params": canonical,
            "asset": asset_sig,
            "inputs": upstream_entries,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        input_hashes[nid] = digest

        prev_state = states.get(nid)
        if prev_state and prev_state.get("status") == "succeeded":
            prev_hash = prev_state.get("inputHash") or ""
            stale_map[nid] = any_upstream_stale or (prev_hash != digest)
        else:
            stale_map[nid] = False

    return input_hashes, stale_map


def _empty_validation_report(
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "errors": errors,
        "warnings": warnings or [],
        "order": [],
        "targetOrder": [],
        "nodeQuotes": {},
        "pendingQuotes": {},
        "totalCredits": 0,
        "fullGraphCredits": 0,
        "staleNodes": {},
        "inputHashes": {},
    }


def _collect_valid_nodes(
    raw_nodes: list[Any],
    errors: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for node in raw_nodes:
        if not isinstance(node, dict) or not node.get("id"):
            errors.append({"nodeId": None, "code": "invalid_node", "message": "存在缺少编号的无效节点。"})
            continue
        nid = str(node["id"])
        if nid in nodes_by_id:
            errors.append({"nodeId": nid, "code": "duplicate_node", "message": f"节点编号重复：{nid}。"})
            continue
        ntype = node.get("type")
        if ntype not in NODE_CATALOG:
            errors.append({"nodeId": nid, "code": "unknown_node_type", "message": f"不支持的节点类型：{ntype}。"})
            continue
        nodes_by_id[nid] = node
    return nodes_by_id


def _validate_edges(
    raw_edges: list[Any],
    nodes_by_id: dict[str, dict[str, Any]],
    errors: list[dict[str, Any]],
) -> tuple[dict[tuple[str, str], list[dict[str, Any]]], list[dict[str, Any]]]:
    incoming_by_node_port: dict[tuple[str, str], list[dict[str, Any]]] = {}
    valid_edges: list[dict[str, Any]] = []
    for edge in raw_edges:
        if not isinstance(edge, dict):
            errors.append({"nodeId": None, "code": "invalid_edge", "message": "连线结构无效。"})
            continue
        eid = edge.get("id")
        src_id = str(edge.get("srcNode") or "")
        dst_id = str(edge.get("dstNode") or "")
        src_port = str(edge.get("srcPort") or "")
        dst_port = str(edge.get("dstPort") or "")
        if src_id not in nodes_by_id or dst_id not in nodes_by_id:
            errors.append({"nodeId": dst_id or src_id or None, "edgeId": eid, "code": "dangling_edge", "message": "连线指向不存在的节点。"})
            continue
        if src_id == dst_id:
            errors.append({"nodeId": src_id, "edgeId": eid, "code": "self_loop", "message": "节点不能连接到自身。"})
            continue

        src_node = nodes_by_id[src_id]
        dst_node = nodes_by_id[dst_id]
        try:
            src_type = resolve_output_port_type(src_node, src_port)
        except ValueError as exc:
            errors.append({"nodeId": src_id, "edgeId": eid, "code": "invalid_port", "message": str(exc)})
            continue

        dst_port_def = find_input_port(dst_node["type"], dst_port)
        if dst_port_def is None:
            errors.append(
                {
                    "nodeId": dst_id,
                    "edgeId": eid,
                    "code": "invalid_port",
                    "message": f"节点「{NODE_CATALOG[dst_node['type']]['label']}」不存在输入端口「{dst_port}」。",
                }
            )
            continue

        ok, reason = is_port_compatible(src_type, dst_port_def, dst_node["type"])
        if not ok:
            errors.append({"nodeId": dst_id, "edgeId": eid, "code": "port_mismatch", "message": reason})
            continue

        key = (dst_id, dst_port)
        existing = incoming_by_node_port.setdefault(key, [])
        if not dst_port_def.get("multiple") and len(existing) >= 1:
            errors.append(
                {
                    "nodeId": dst_id,
                    "edgeId": eid,
                    "code": "multiple_inputs",
                    "message": f"端口「{dst_port_def['label']}」仅允许连接 1 条输入线。",
                }
            )
            continue

        existing.append({"edge": edge, "srcNode": src_id, "srcPort": src_port, "srcType": src_type})
        valid_edges.append(edge)
    return incoming_by_node_port, valid_edges


def _check_required_node_inputs(
    nid: str,
    ntype: str,
    params: dict[str, Any],
    connected_inputs: dict[str, list[dict[str, Any]]],
    errors: list[dict[str, Any]],
) -> None:
    if ntype == "segment":
        seg_mode = str(params.get("mode") or "auto")
        has_model = bool(connected_inputs.get("model"))
        has_image = bool(connected_inputs.get("image"))
        if seg_mode == "smart_image" and not has_image:
            errors.append({"nodeId": nid, "code": "missing_input", "message": "「从图片智能拆分」需要连入图片输入。"})
        elif seg_mode in {"semantic", "smart_model"} and not has_model:
            errors.append({"nodeId": nid, "code": "missing_input", "message": "所选拆分模式需要连入三维模型输入。"})
        elif seg_mode == "auto" and not has_model and not has_image:
            errors.append({"nodeId": nid, "code": "missing_input", "message": "「部件拆分」需要连入模型或图片输入。"})
    elif ntype == "upload" and not params.get("assetId"):
        errors.append({"nodeId": nid, "code": "missing_asset", "message": "「上传素材」节点尚未载入本机文件。"})
    elif ntype == "blender_scene" and not params.get("assetId"):
        errors.append({"nodeId": nid, "code": "missing_asset", "message": "「Blender 场景」节点尚未抓取选中网格或视口图像，请先点击抓取。"})


def _update_inferred_face_budget(
    nid: str,
    ntype: str,
    params: dict[str, Any],
    connected_inputs: dict[str, list[dict[str, Any]]],
    assets: dict[str, dict[str, Any]],
    inferred_face_budget: dict[str, int | None],
) -> None:
    if ntype in {"hd_model", "smart_mesh", "retopo"} and type(params.get("face_limit")) is int:
        fl = int(params["face_limit"])
        inferred_face_budget[nid] = fl * 2 if params.get("quad") else fl
    elif ntype in {"upload", "blender_scene"}:
        aid = params.get("assetId")
        if isinstance(aid, str) and aid in assets:
            asset = assets[aid]
            if asset.get("triCount", 0) > 0 or asset.get("quadCount", 0) > 0:
                inferred_face_budget[nid] = equivalent_triangles(asset.get("triCount", 0), asset.get("quadCount", 0))
    elif ntype == "texture":
        model_conns = connected_inputs.get("model") or []
        if model_conns and model_conns[0].get("equivalent_triangles") is not None:
            inferred_face_budget[nid] = model_conns[0]["equivalent_triangles"]


def validate_graph(
    graph: dict[str, Any],
    *,
    assets_by_id: dict[str, dict[str, Any]] | None = None,
    node_states: dict[str, dict[str, Any]] | None = None,
    target_node_ids: list[str] | None = None,
    for_quote: bool = True,
) -> dict[str, Any]:
    """Validate workflow DAG structure, port types, Tripo v3 params, and compute credit quotes."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    assets = assets_by_id or {}
    states = node_states or {}

    if not isinstance(graph, dict):
        return _empty_validation_report(
            [{"nodeId": None, "code": "invalid_graph", "message": "工作流图结构必须为对象。"}]
        )

    raw_nodes = graph.get("nodes") or []
    raw_edges = graph.get("edges") or []
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        return _empty_validation_report(
            [{"nodeId": None, "code": "invalid_graph", "message": "节点或连线列表格式无效。"}]
        )

    nodes_by_id = _collect_valid_nodes(raw_nodes, errors)
    incoming_by_node_port, valid_edges = _validate_edges(raw_edges, nodes_by_id, errors)

    order, has_cycle = topological_sort(list(nodes_by_id.values()), valid_edges)
    if has_cycle:
        errors.append({"nodeId": None, "code": "cycle_detected", "message": "工作流存在循环依赖，请断开回环连线。"})
        return _empty_validation_report(errors, warnings)

    if target_node_ids:
        unknown_targets = [tid for tid in target_node_ids if tid not in nodes_by_id]
        if unknown_targets:
            errors.append({"nodeId": unknown_targets[0], "code": "unknown_target", "message": f"目标节点不存在：{unknown_targets[0]}。"})
        scope_set = upstream_subgraph(target_node_ids, valid_edges, set(nodes_by_id))
        target_order = [nid for nid in order if nid in scope_set]
    else:
        scope_set = set(order)
        target_order = list(order)

    input_hashes, stale_map = compute_input_hashes_and_stale(graph, states, assets)

    node_quotes: dict[str, int] = {}
    pending_quotes: dict[str, int] = {}
    inferred_face_budget: dict[str, int | None] = {}

    for nid in order:
        node = nodes_by_id[nid]
        ntype = node["type"]
        spec = NODE_CATALOG[ntype]
        params = node.get("params") if isinstance(node.get("params"), dict) else {}
        in_scope = nid in scope_set

        connected_inputs: dict[str, list[dict[str, Any]]] = {}
        for port in spec["inputs"]:
            pid = port["id"]
            conns = incoming_by_node_port.get((nid, pid), [])
            enriched: list[dict[str, Any]] = []
            for conn in conns:
                src_id = conn["srcNode"]
                src_state = states.get(src_id) or {}
                src_node_params = nodes_by_id[src_id].get("params") or {}
                asset_id = src_state.get("localAssetId") or src_node_params.get("assetId")
                asset = assets.get(asset_id) if isinstance(asset_id, str) else None
                eq_tris: int | None = None
                if asset is not None and (asset.get("triCount", 0) > 0 or asset.get("quadCount", 0) > 0):
                    eq_tris = equivalent_triangles(asset.get("triCount", 0), asset.get("quadCount", 0))
                elif src_id in inferred_face_budget and inferred_face_budget[src_id] is not None:
                    eq_tris = inferred_face_budget[src_id]
                enriched.append(
                    {
                        "srcNode": src_id,
                        "srcPort": conn["srcPort"],
                        "srcType": conn["srcType"],
                        "asset": asset,
                        "equivalent_triangles": eq_tris,
                    }
                )
            connected_inputs[pid] = enriched

            if port.get("required") and not conns and not for_quote and in_scope:
                errors.append(
                    {
                        "nodeId": nid,
                        "code": "missing_input",
                        "message": f"节点「{spec['label']}」缺少必需输入「{port['label']}」。",
                    }
                )

        if not for_quote and in_scope:
            _check_required_node_inputs(nid, ntype, params, connected_inputs, errors)

        _update_inferred_face_budget(nid, ntype, params, connected_inputs, assets, inferred_face_budget)

        try:
            validated = validate_and_build_node(
                ntype,
                params,
                connected_inputs=connected_inputs,
                for_quote=for_quote,
            )
            node_quotes[nid] = int(validated["estimated_credits"])
            for msg in validated["warnings"]:
                warnings.append({"nodeId": nid, "code": "contract_warning", "message": msg})
        except ValueError as exc:
            node_quotes[nid] = 0
            if in_scope or not target_node_ids:
                errors.append({"nodeId": nid, "code": "invalid_params", "message": str(exc)})
            continue

        if in_scope:
            prev = states.get(nid)
            is_cached = (
                prev is not None
                and prev.get("status") == "succeeded"
                and not stale_map.get(nid, False)
                and (prev.get("inputHash") == input_hashes.get(nid))
            )
            pending_quotes[nid] = 0 if is_cached else node_quotes[nid]

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "order": order,
        "targetOrder": target_order,
        "nodeQuotes": node_quotes,
        "pendingQuotes": pending_quotes,
        "totalCredits": sum(pending_quotes.values()),
        "fullGraphCredits": sum(node_quotes.values()),
        "staleNodes": stale_map,
        "inputHashes": input_hashes,
    }
