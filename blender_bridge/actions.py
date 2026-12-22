# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Bridge RPC action handlers and unified dispatcher for plugin.nexus_tripo_canvas.*."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any, Callable
from uuid import uuid4

from .. import credentials
from ..core.graph import catalog_payload, validate_graph
from ..core.media import (
    IMAGE_EXTENSIONS,
    UPLOAD_MODEL_EXTENSIONS,
    mime_for_extension,
    sniff_file_extension,
)
from ..core.runner import DEFAULT_CREDIT_THRESHOLD
from ..core.templates import (
    blank_graph,
    export_workflow_json,
    get_template,
    import_workflow_json,
    list_templates,
)
from ..core.wire import (
    RESOURCE_REQUEST_ACTIONS,
    decode_action_payload,
    encode_action_response,
)
from ..providers.base import ServiceError
from ..providers.openapi_v3 import OpenAPIv3Provider
from .runtime_host import PLUGIN_ID, WINDOW_KEY, CanvasHost
from .scene_io import (
    capture_selected_mesh,
    capture_viewport_image,
)

_IMAGE_RESOURCE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})


def _parse_int_default(value: Any, default: int) -> int:
    if value in (None, ""):
        return default
    if type(value) is bool:
        raise ValueError("整数参数格式无效。")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("整数参数格式无效。") from exc


def _parse_float_default(value: Any, default: float) -> float:
    if value in (None, ""):
        return default
    if type(value) is bool:
        raise ValueError("数值参数格式无效。")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("数值参数格式无效。") from exc


def wrap_action(
    host: CanvasHost,
    handler: Callable[[CanvasHost, dict[str, Any], Any], dict[str, Any]],
):
    """Wrap bridge action handlers with transparent Resource transport and {ok, data|dataRef|error}."""
    from ..nexus_web import WebOperationError

    def _wrapped(payload: Any, context: Any) -> dict[str, Any]:
        try:
            data = decode_action_payload(payload, context)
            result = handler(host, data, context)
            return encode_action_response(result, host.publish_rpc_json_bytes)
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            RuntimeError,
            sqlite3.Error,
            ServiceError,
            WebOperationError,
        ) as exc:
            return {"ok": False, "error": str(exc)[:350]}

    return _wrapped


# ---------------------------------------------------------------------------
# Account & Bootstrap Actions
# ---------------------------------------------------------------------------


def act_bootstrap(host: CanvasHost, _data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    runner = host.get_runner()
    resumed_ids: list[str] = []

    conn, _, _ = host.resolve_connection()
    if conn is not None and host.online_access_enabled():
        acct = credentials.account_fingerprint(conn)
        provider = OpenAPIv3Provider(conn)
        if host.mark_account_resumed(acct):
            resumed_ids = runner.resume_pending(provider)
        if not host.has_cached_balance(acct):
            host.schedule_balance_refresh(conn, min_interval=0.0)

    return {
        "catalog": catalog_payload(),
        "templates": list_templates(),
        "projects": storage.list_projects(),
        "connection": host.connection_snapshot(),
        "storageStats": storage.storage_stats(),
        "selectedObjects": host.selected_scene_object_names(),
        "resumedNodeRunIds": resumed_ids,
        "windowMode": host.window_mode,
    }


def act_connection_status(host: CanvasHost, _data: dict[str, Any], _context: Any) -> dict[str, Any]:
    return host.connection_snapshot()


def act_save_key(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    region = str(data.get("region") or "global").strip().lower()
    secret = str(data.get("secret") or "").strip()
    conn = credentials.Connection(region, secret)
    credentials.save(conn)
    acct = credentials.account_fingerprint(conn)
    host.clear_balance_cache(acct)
    if host.online_access_enabled():
        try:
            bal = OpenAPIv3Provider(conn).get_balance()
            host.set_balance_cache(acct, balance=bal["balance"], frozen=bal["frozen"], error="")
        except Exception as exc:  # noqa: BLE001
            host.set_balance_cache(acct, balance=None, frozen=None, error=str(exc)[:240])
    return host.connection_snapshot()


def act_forget_key(host: CanvasHost, _data: dict[str, Any], _context: Any) -> dict[str, Any]:
    credentials.forget()
    host.clear_balance_cache()
    host.clear_resumed_accounts()
    return host.connection_snapshot()


def act_refresh_balance(host: CanvasHost, _data: dict[str, Any], _context: Any) -> dict[str, Any]:
    provider = host.build_provider(require_online=True)
    bal = provider.get_balance()
    host.set_balance_cache(provider.account_id, balance=bal["balance"], frozen=bal["frozen"], error="")
    return {"balance": bal["balance"], "frozen": bal["frozen"], "region": provider.region}


# ---------------------------------------------------------------------------
# Project & Workflow Graph Actions
# ---------------------------------------------------------------------------


def act_list_projects(host: CanvasHost, _data: dict[str, Any], _context: Any) -> dict[str, Any]:
    return {"projects": host.get_storage().list_projects()}


def act_create_project(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    template_id = data.get("templateId")
    if isinstance(template_id, str) and template_id.strip():
        tmpl = get_template(template_id.strip())
        name = str(data.get("name") or tmpl["name"]).strip()
        mode = data.get("mode") if data.get("mode") in {"control", "auto"} else tmpl["mode"]
        project = storage.create_project(name, tmpl["graph"], mode=mode)
    else:
        name = str(data.get("name") or "新建工作流").strip()
        mode = data.get("mode") if data.get("mode") in {"control", "auto"} else "control"
        project = storage.create_project(name, blank_graph(), mode=mode)
    return host.project_bundle(project["id"])


def act_load_project(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "")
    if not project_id:
        raise ValueError("缺少项目编号。")
    return host.project_bundle(project_id)


def act_save_graph(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    project_id = str(data.get("projectId") or "")
    graph = data.get("graph")
    if not project_id or not isinstance(graph, dict):
        raise ValueError("保存画布缺少项目编号或图结构。")
    mode = data.get("mode") if data.get("mode") in {"control", "auto"} else None
    name = data.get("name") if isinstance(data.get("name"), str) else None
    project = storage.save_project_graph(project_id, graph, mode=mode, name=name)
    node_states = storage.get_latest_node_states(project_id)
    assets = storage.list_project_assets(project_id)
    validation = validate_graph(project["graph"], assets_by_id=assets, node_states=node_states, for_quote=True)
    return {"project": project, "validation": validation}


def act_rename_project(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "")
    name = str(data.get("name") or "")
    project = host.get_storage().rename_project(project_id, name)
    return {"project": project}


def act_delete_project(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "")
    if not project_id:
        raise ValueError("缺少项目编号。")
    if host.runner is not None and (
        host.runner.has_active_run(project_id) or host.runner.has_resuming_run(project_id)
    ):
        raise ValueError("该项目当前有正在运行的工作流，请先点击停止并等待云端任务结束后再删除。")
    storage = host.get_storage()
    reclaimed = storage.delete_project(project_id)
    return {
        "deletedProjectId": project_id,
        **reclaimed,
        "projects": storage.list_projects(),
        "storageStats": storage.storage_stats(),
    }


def act_export_workflow_json(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "")
    project = host.get_storage().get_project(project_id)
    workflow = export_workflow_json(project)
    return {
        "workflow": workflow,
        "jsonText": json.dumps(workflow, ensure_ascii=False, indent=2),
    }


def act_import_workflow_json(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    raw = data.get("workflow")
    parsed = import_workflow_json(raw)
    custom_name = str(data.get("name") or "").strip()
    project = host.get_storage().create_project(
        custom_name or parsed["name"],
        parsed["graph"],
        mode=parsed["mode"],
    )
    return host.project_bundle(project["id"])


def act_validate_and_quote(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    project_id = str(data.get("projectId") or "")
    project = storage.get_project(project_id) if project_id else None
    graph = data.get("graph") if isinstance(data.get("graph"), dict) else (project["graph"] if project else None)
    if graph is None:
        raise ValueError("缺少待校验的工作流图数据。")
    assets = storage.list_project_assets(project_id) if project_id else {}
    node_states = storage.get_latest_node_states(project_id) if project_id else {}
    target_ids = data.get("targetNodeIds") if isinstance(data.get("targetNodeIds"), list) else None
    for_run = bool(data.get("forRun", False))
    return validate_graph(
        graph,
        assets_by_id=assets,
        node_states=node_states,
        target_node_ids=target_ids,
        for_quote=not for_run,
    )


# ---------------------------------------------------------------------------
# Workflow Execution Actions
# ---------------------------------------------------------------------------


def act_run_workflow(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "")
    if not project_id:
        raise ValueError("缺少项目编号。")
    mode = data.get("mode") if data.get("mode") in {"control", "auto"} else None
    target_ids = data.get("targetNodeIds") if isinstance(data.get("targetNodeIds"), list) else None
    confirmed = bool(data.get("confirmed", False))
    threshold_raw = data.get("creditThreshold", DEFAULT_CREDIT_THRESHOLD)
    credit_threshold = (
        threshold_raw
        if type(threshold_raw) is int and threshold_raw >= 0
        else DEFAULT_CREDIT_THRESHOLD
    )

    conn, _, _ = host.resolve_connection()
    provider = OpenAPIv3Provider(conn) if conn is not None else None
    return host.get_runner().start_run(
        project_id,
        provider,
        mode=mode,
        target_node_ids=target_ids,
        confirmed=confirmed,
        credit_threshold=credit_threshold,
        online_allowed=host.online_access_enabled(),
    )


def act_continue_run(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    run_id = str(data.get("runId") or "")
    if not run_id:
        raise ValueError("缺少运行编号。")
    return {"run": host.get_runner().continue_run(run_id)}


def act_stop_run(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    run_id = str(data.get("runId") or "")
    if not run_id:
        raise ValueError("缺少运行编号。")
    return {"run": host.get_runner().stop_run(run_id)}


def act_select_candidate(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    project_id = str(data.get("projectId") or "")
    node_id = str(data.get("nodeId") or "")
    candidate_id = str(data.get("candidateId") or "")
    node_run = storage.select_node_candidate(project_id, node_id, candidate_id)
    project = storage.get_project(project_id)
    validation = validate_graph(
        project["graph"],
        assets_by_id=storage.list_project_assets(project_id),
        node_states=storage.get_latest_node_states(project_id),
        for_quote=True,
    )
    return {"nodeRun": node_run, "validation": validation}


def act_edit_multiview(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    provider = host.build_provider(require_online=True)
    project_id = str(data.get("projectId") or "")
    node_id = str(data.get("nodeId") or "")
    prompts = data.get("prompts")
    return host.get_runner().edit_multiview_node(project_id, node_id, prompts, provider)


def act_convert_and_export(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    provider = host.build_provider(require_online=True)
    storage = host.get_storage()
    project_id = str(data.get("projectId") or "")
    node_id = str(data.get("nodeId") or "ad_hoc_export")
    asset_id = str(data.get("assetId") or "")
    if not asset_id and project_id and node_id:
        latest = storage.get_latest_node_states(project_id).get(node_id)
        if latest and latest.get("localAssetId"):
            asset_id = str(latest["localAssetId"])
    if not asset_id:
        raise ValueError("缺少待转换的三维模型资产。")
    asset = storage.get_asset(asset_id)
    if not project_id:
        project_id = asset.get("projectId") or ""
    if not project_id:
        raise ValueError("转换导出需要关联有效的项目编号。")

    params = {
        "output_mode": "convert_export",
        "format": data.get("format", "GLTF"),
        "flatten_bottom": bool(data.get("flattenBottom", False)),
        "flatten_bottom_threshold": _parse_float_default(data.get("flattenBottomThreshold"), 0.01),
        "quad": bool(data.get("quad", False)),
        "pivot_to_center_bottom": bool(data.get("pivotToCenterBottom", False)),
        "scale_factor": _parse_float_default(data.get("scaleFactor"), 1.0),
        "fbx_preset": data.get("fbxPreset", "blender"),
        "texture_size": data.get("textureSize", 4096),
        "texture_format": data.get("textureFormat", "JPEG"),
        "bake": bool(data.get("bake", True)),
        "export_orientation": data.get("exportOrientation", "+x"),
        "face_limit": data.get("faceLimit"),
        "part_names": data.get("partNames"),
    }
    return host.get_runner().convert_and_export_node(project_id, node_id, asset_id, params, provider)


# ---------------------------------------------------------------------------
# Resource, File Dialog & Blender Scene Exchange Actions
# ---------------------------------------------------------------------------


def act_upload_resource(host: CanvasHost, data: dict[str, Any], context: Any) -> dict[str, Any]:
    resource_id = data.get("resourceId")
    if not isinstance(resource_id, str) or not resource_id:
        raise ValueError("上传资源缺少有效的 resourceId。")
    taken = context.resource.take(resource_id)
    project_id = str(data.get("projectId") or "") or None
    raw_name = str(data.get("name") or "").strip()
    media_hint = str(data.get("mediaKind") or "").strip().lower()

    mime = (taken.mime or "").lower()
    suffix = Path(raw_name).suffix.lower() if raw_name else taken.path.suffix.lower()
    if not suffix:
        mime_to_ext = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "model/gltf-binary": ".glb",
            "model/gltf+json": ".gltf",
        }
        suffix = mime_to_ext.get(mime) or sniff_file_extension(taken.path, "")

    is_image = suffix in IMAGE_EXTENSIONS or mime in {"image/png", "image/jpeg", "image/webp"}
    is_model = suffix in UPLOAD_MODEL_EXTENSIONS

    if media_hint == "image" and not is_image:
        raise ValueError("该节点仅接受 PNG、JPEG 或 WebP 图片。")
    if media_hint == "model" and not is_model:
        raise ValueError("该节点仅接受 GLB、glTF、FBX、OBJ 或 STL 三维模型。")
    if not is_image and not is_model:
        raise ValueError("不支持的文件格式，请上传 PNG/JPEG/WebP 图片或 GLB/glTF/FBX/OBJ/STL 模型。")

    max_mb = 20 if is_image else 150
    if taken.byte_length <= 0 or taken.byte_length > max_mb * 1024 * 1024:
        raise ValueError(f"文件大小须大于 0 且不超过 {max_mb} MB。")

    kind = "image" if is_image else "model"
    display_name = Path(raw_name).stem[:100] if raw_name else ("粘贴图片" if is_image else "本地模型")
    # Pass extension directly instead of renaming taken.path so Nexus cleans up the staged temp file cleanly
    asset = host.get_storage().store_asset_file(
        taken.path,
        project_id=project_id,
        kind=kind,
        name=display_name,
        extension=suffix,
    )
    return {"asset": asset}


def act_pick_local_file(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    import bpy

    request_id = str(data.get("requestId") or uuid4())
    project_id = str(data.get("projectId") or "")
    media_kind = str(data.get("mediaKind") or "all").lower()
    if media_kind not in {"all", "image", "model"}:
        media_kind = "all"
    target = host.find_view3d_context()
    if target is None:
        raise ValueError("未找到可用的三维视图窗口，无法打开文件选择器。")
    win, area, region = target
    with bpy.context.temp_override(window=win, area=area, region=region):
        result = bpy.ops.nexus_tripo_canvas.pick_file(
            "INVOKE_DEFAULT",
            request_id=request_id,
            project_id=project_id,
            media_kind=media_kind,
        )
    return {"requestId": request_id, "opened": "RUNNING_MODAL" in result}


def act_capture_blender_mesh(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    import bpy

    project_id = str(data.get("projectId") or "") or None
    target = host.find_view3d_context()
    if target is None:
        raise ValueError("未找到可用的三维视图窗口，请先选中要抓取的模型。")
    win, area, region = target
    with bpy.context.temp_override(window=win, area=area, region=region):
        return capture_selected_mesh(bpy.context, host.get_storage(), project_id)


def act_capture_blender_viewport(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    import bpy

    project_id = str(data.get("projectId") or "") or None
    width = _parse_int_default(data.get("width"), 1024)
    height = _parse_int_default(data.get("height"), 1024)
    target = host.find_view3d_context()
    if target is None:
        raise ValueError("未找到可用的三维视图窗口。")
    win, area, region = target
    with bpy.context.temp_override(window=win, area=area, region=region):
        return capture_viewport_image(bpy.context, host.get_storage(), project_id, width=width, height=height)


def act_import_to_blender(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    import bpy

    asset_id = str(data.get("assetId") or "")
    if not asset_id:
        raise ValueError("缺少要导入的资产编号。")
    restore_transform = bool(data.get("restoreTransform", False))
    target = host.find_view3d_context()
    if target is None:
        raise ValueError("未找到可用的三维视图窗口，无法导入到场景。")
    win, area, region = target
    host._last_import_result = None
    host._last_import_error = None
    with bpy.context.temp_override(window=win, area=area, region=region):
        op_res = bpy.ops.nexus_tripo_canvas.import_asset(
            "EXEC_DEFAULT",
            True,
            asset_id=asset_id,
            restore_transform=restore_transform,
        )
        if "FINISHED" not in op_res:
            raise ValueError(host._last_import_error or "导入该资产到 Blender 失败。")
        res = host._last_import_result or {"objectNames": [], "restoredTransform": False}
        area.tag_redraw()
        return res


def act_begin_viewport_place(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    asset_id = str(data.get("assetId") or "")
    if not asset_id:
        raise ValueError("缺少要放置的资产编号。")
    auto_restore = bool(data.get("autoRestore", False))
    return host.get_placer().start(asset_id, auto_restore=auto_restore)


def act_save_asset_to_disk(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    import bpy

    asset_id = str(data.get("assetId") or "")
    if not asset_id:
        raise ValueError("缺少要保存的资产编号。")
    storage = host.get_storage()
    asset = storage.get_asset(asset_id)
    src_path = storage.resolve_asset_path(asset_id, slot="main")
    raw_suggested = str(data.get("suggestedName") or "").strip()
    suggested = Path(raw_suggested.replace("\\", "/")).name.strip() if raw_suggested else ""
    if not suggested or suggested in {".", ".."}:
        safe_stem = "".join(ch if ch.isalnum() or ch in ("_", "-", " ") else "_" for ch in asset["name"]).strip() or "tripo_asset"
        suggested = f"{safe_stem}{src_path.suffix.lower()}"
    elif not Path(suggested).suffix:
        suggested = f"{suggested}{src_path.suffix.lower()}"

    target = host.find_view3d_context()
    if target is None:
        raise ValueError("未找到可用的三维视图窗口，无法打开保存对话框。")
    win, area, region = target
    with bpy.context.temp_override(window=win, area=area, region=region):
        result = bpy.ops.nexus_tripo_canvas.save_asset(
            "INVOKE_DEFAULT",
            asset_id=asset_id,
            filepath=suggested,
        )
    return {"opened": "RUNNING_MODAL" in result, "assetId": asset_id, "suggestedName": suggested}


def act_get_asset_resource(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    storage = host.get_storage()
    asset_id = str(data.get("assetId") or "")
    slot = str(data.get("slot") or "main")
    if not asset_id:
        raise ValueError("缺少资产编号。")
    asset = storage.get_asset(asset_id)
    path = storage.resolve_asset_path(asset_id, slot=slot)
    mime = mime_for_extension(path)
    res_api = host.get_plugin().bridge().resource
    key = f"asset-{asset_id}-{slot}"
    if mime in _IMAGE_RESOURCE_MIMES:
        ref = res_api.image(key, path=str(path), mime=mime, window_key=WINDOW_KEY, ttl_seconds=600)
    else:
        ref = res_api.file(key, path=str(path), mime=mime, kind="binary", window_key=WINDOW_KEY, ttl_seconds=600)
    return {
        "ref": ref,
        "mime": mime,
        "kind": asset["kind"],
        "assetId": asset_id,
        "slot": slot,
        "name": asset["name"],
    }


def act_cleanup_storage(host: CanvasHost, data: dict[str, Any], _context: Any) -> dict[str, Any]:
    project_id = str(data.get("projectId") or "") or None
    unused_only = bool(data.get("unusedCandidatesOnly", True))
    return host.get_storage().cleanup_storage(project_id=project_id, unused_candidates_only=unused_only)


# ---------------------------------------------------------------------------
# Action Registry
# ---------------------------------------------------------------------------

BRIDGE_ACTIONS: dict[str, Callable[[CanvasHost, dict[str, Any], Any], dict[str, Any]]] = {
    "bootstrap": act_bootstrap,
    "connection_status": act_connection_status,
    "save_key": act_save_key,
    "forget_key": act_forget_key,
    "refresh_balance": act_refresh_balance,
    "list_projects": act_list_projects,
    "create_project": act_create_project,
    "load_project": act_load_project,
    "save_graph": act_save_graph,
    "rename_project": act_rename_project,
    "delete_project": act_delete_project,
    "export_workflow_json": act_export_workflow_json,
    "import_workflow_json": act_import_workflow_json,
    "validate_and_quote": act_validate_and_quote,
    "run_workflow": act_run_workflow,
    "continue_run": act_continue_run,
    "stop_run": act_stop_run,
    "select_candidate": act_select_candidate,
    "edit_multiview": act_edit_multiview,
    "upload_resource": act_upload_resource,
    "pick_local_file": act_pick_local_file,
    "capture_blender_mesh": act_capture_blender_mesh,
    "capture_blender_viewport": act_capture_blender_viewport,
    "import_to_blender": act_import_to_blender,
    "begin_viewport_place": act_begin_viewport_place,
    "convert_and_export": act_convert_and_export,
    "save_asset_to_disk": act_save_asset_to_disk,
    "get_asset_resource": act_get_asset_resource,
    "cleanup_storage": act_cleanup_storage,
}


def register_bridge_actions(bridge: Any, host: CanvasHost) -> None:
    """Attach all plugin.nexus_tripo_canvas.* actions to a Nexus WebUI bridge."""
    for action_name, handler in BRIDGE_ACTIONS.items():
        full_name = f"plugin.{PLUGIN_ID}.{action_name}"
        wrapped = wrap_action(host, handler)
        if action_name in RESOURCE_REQUEST_ACTIONS:
            bridge.action(
                full_name,
                wrapped,
                permissions=("nexus_web.action.plugin.call", "nexus_web.resource.write"),
            )
        else:
            bridge.action(full_name, wrapped)
