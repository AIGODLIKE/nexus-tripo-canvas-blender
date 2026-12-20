# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Wire-limit guards and transparent Resource-backed JSON transport for Nexus UI Web Bridge.

Nexus UI Web enforces strict per-message wire ceilings on Bridge JSON frames:
- 32 KiB UTF-8 payload bytes
- Max nesting depth 10 (including outer host response/request/event wrapper)
- Max 1,024 recursive JSON values

This module keeps all Bridge responses, large requests, and pushed events safely
under those ceilings without changing any application-level contracts.
"""

from __future__ import annotations

import json
from typing import Any, Callable
from uuid import uuid4

# Conservative margins leaving room for Nexus outer protocol frames
# (e.g. {"type": "response", "requestId": ..., "ok": true, "result": <envelope>}).
RPC_RESPONSE_MAX_ITEMS = 700
RPC_RESPONSE_MAX_DEPTH = 7
RPC_RESPONSE_MAX_BYTES = 24_000

EVENT_MAX_ITEMS = 500
EVENT_MAX_DEPTH = 7
EVENT_MAX_BYTES = 20_000

# Actions permitted to receive oversized JSON request payloads via callWithResource.
RESOURCE_REQUEST_ACTIONS = frozenset(
    {
        "save_graph",
        "validate_and_quote",
        "import_workflow_json",
        "run_workflow",
        "edit_multiview",
        "convert_and_export",
        "upload_resource",
    }
)


def json_wire_stats(value: Any) -> tuple[int, int, int]:
    """Return (recursive_item_count, max_depth, utf8_byte_length) for a JSON-compatible value."""
    items = 0
    max_depth = 0

    def _walk(node: Any, depth: int) -> None:
        nonlocal items, max_depth
        items += 1
        if depth > max_depth:
            max_depth = depth
        if isinstance(node, list):
            next_depth = depth + 1
            for elem in node:
                _walk(elem, next_depth)
        elif isinstance(node, dict):
            next_depth = depth + 1
            for elem in node.values():
                _walk(elem, next_depth)

    _walk(value, 0)
    raw_bytes = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return items, max_depth, len(raw_bytes)


def fits_wire_limits(
    value: Any,
    *,
    max_items: int = RPC_RESPONSE_MAX_ITEMS,
    max_depth: int = RPC_RESPONSE_MAX_DEPTH,
    max_bytes: int = RPC_RESPONSE_MAX_BYTES,
) -> bool:
    """Return True when ``value`` sits comfortably within the given Nexus wire ceilings."""
    items, depth, size_bytes = json_wire_stats(value)
    return items <= max_items and depth <= max_depth and size_bytes <= max_bytes


def decode_action_payload(payload: Any, context: Any) -> dict[str, Any]:
    """Decode normal dict payloads or transparently unpack __payloadFromResource JSON uploads."""
    if not isinstance(payload, dict):
        return {}
    if payload.get("__payloadFromResource") and payload.get("resourceId"):
        resource_id = payload.get("resourceId")
        if not isinstance(resource_id, str) or not resource_id:
            raise ValueError("请求资源缺少有效的 resourceId。")
        taken = context.resource.take(resource_id)
        try:
            decoded = json.loads(taken.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"解析大体积请求负载失败：{exc}") from exc
        if not isinstance(decoded, dict):
            raise ValueError("请求负载必须为 JSON 对象。")
        return decoded
    return payload


def encode_action_response(
    result: Any,
    publish_json_bytes: Callable[[str, bytes], dict[str, Any]],
) -> dict[str, Any]:
    """Return {ok: True, data: ...} inline if small, or {ok: True, dataRef: ...} via Resource bytes."""
    envelope = {"ok": True, "data": result}
    if fits_wire_limits(
        envelope,
        max_items=RPC_RESPONSE_MAX_ITEMS,
        max_depth=RPC_RESPONSE_MAX_DEPTH,
        max_bytes=RPC_RESPONSE_MAX_BYTES,
    ):
        return envelope
    raw_bytes = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ref = publish_json_bytes(f"rpc-{uuid4().hex}", raw_bytes)
    return {"ok": True, "dataRef": ref}


def _trim_node_run_for_event(nr: dict[str, Any]) -> dict[str, Any]:
    out = dict(nr)
    if isinstance(out.get("error"), str) and len(out["error"]) > 400:
        out["error"] = out["error"][:400]

    # Trim candidates to UI-relevant fields only
    cands = out.get("candidates")
    if isinstance(cands, list):
        trimmed_cands: list[dict[str, Any]] = []
        for c in cands[:16]:
            if not isinstance(c, dict):
                continue
            trimmed_cands.append(
                {
                    "candidateId": c.get("candidateId"),
                    "taskId": c.get("taskId"),
                    "status": c.get("status"),
                    "progress": c.get("progress", 0),
                    "assetId": c.get("assetId"),
                    "error": str(c.get("error") or "")[:200],
                    "credits": c.get("credits", 0),
                }
            )
        out["candidates"] = trimmed_cands

    # Keep only lightweight metadata keys needed by incremental UI updates
    meta = out.get("outputMeta")
    if isinstance(meta, dict):
        slim_meta: dict[str, Any] = {}
        for k in (
            "taskId",
            "baseMultiviewTaskId",
            "segmentTaskId",
            "edited",
            "format",
            "outputMode",
            "restoreTransform",
            "rigType",
            "rigModel",
        ):
            if k in meta:
                slim_meta[k] = meta[k]
        if isinstance(meta.get("partNames"), list):
            slim_meta["partNames"] = [str(p)[:80] for p in meta["partNames"][:32]]
        out["outputMeta"] = slim_meta
    return out


def _trim_run_for_event(run: dict[str, Any]) -> dict[str, Any]:
    out = dict(run)
    if isinstance(out.get("error"), str) and len(out["error"]) > 400:
        out["error"] = out["error"][:400]
    targets = out.get("targetNodeIds")
    if isinstance(targets, list) and len(targets) > 48:
        out["targetNodeIds"] = targets[:48]
    return out


def _trim_asset_for_event(asset: dict[str, Any]) -> dict[str, Any]:
    out = dict(asset)
    if isinstance(out.get("partNames"), list) and len(out["partNames"]) > 32:
        out["partNames"] = [str(p)[:80] for p in out["partNames"][:32]]
    return out


def _clamp_generic(value: Any, *, depth: int = 0) -> Any:
    if depth >= EVENT_MAX_DEPTH - 1:
        if isinstance(value, (dict, list)):
            return None
        return value
    if isinstance(value, str):
        return value[:500] if len(value) > 500 else value
    if isinstance(value, list):
        return [_clamp_generic(item, depth=depth + 1) for item in value[:32]]
    if isinstance(value, dict):
        return {str(k): _clamp_generic(v, depth=depth + 1) for k, v in list(value.items())[:32]}
    return value


def sanitize_event_payload(event_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Keep pushed Bridge event payloads lean and guaranteed within Nexus wire ceilings."""
    out = dict(payload)
    if event_name.endswith(".run_update"):
        if isinstance(out.get("run"), dict):
            out["run"] = _trim_run_for_event(out["run"])
        if isinstance(out.get("nodeRun"), dict):
            out["nodeRun"] = _trim_node_run_for_event(out["nodeRun"])
    elif event_name.endswith(".file_picked"):
        if isinstance(out.get("asset"), dict):
            out["asset"] = _trim_asset_for_event(out["asset"])

    if fits_wire_limits(
        out,
        max_items=EVENT_MAX_ITEMS,
        max_depth=EVENT_MAX_DEPTH,
        max_bytes=EVENT_MAX_BYTES,
    ):
        return out

    # Last-resort structural clamp so bridge.event.emit can never raise PAYLOAD_TOO_LARGE
    clamped = _clamp_generic(out, depth=0)
    if isinstance(clamped, dict) and fits_wire_limits(
        clamped,
        max_items=EVENT_MAX_ITEMS,
        max_depth=EVENT_MAX_DEPTH,
        max_bytes=EVENT_MAX_BYTES,
    ):
        return clamped
    return {"projectId": str(out.get("projectId") or ""), "truncated": True}
