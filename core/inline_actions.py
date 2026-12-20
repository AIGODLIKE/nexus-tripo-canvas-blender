# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Inline single-node cloud actions: edit-multiview and format convert-and-export."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from ..providers.base import TripoProvider
from ..providers.contracts import validate_and_build_node, validate_edit_multiview_prompts
from .artifacts import download_multiview_result
from .graph import compute_input_hashes_and_stale
from .node_executors import ActiveRunContext, NodeExecutionEngine, can_reuse_source_task


def run_edit_multiview_inline(
    *,
    engine: NodeExecutionEngine,
    node_executor: ThreadPoolExecutor,
    has_active_run: Callable[[str], bool],
    reserve_project_run: Callable[[str, ActiveRunContext], None],
    release_project_run: Callable[[ActiveRunContext], None],
    project_id: str,
    node_id: str,
    prompts: list[dict[str, str]],
    provider: TripoProvider,
) -> dict[str, Any]:
    """Run inline /generation/edit-multiview targeting the original base image-to-multiview task ID."""
    if has_active_run(project_id):
        raise ValueError("当前项目已有进行中的工作流，请等待完成或先点击停止后再微调多视图。")

    normalized_prompts = validate_edit_multiview_prompts(prompts)
    latest = engine.storage.get_latest_node_states(project_id).get(node_id)
    if latest is None or latest.get("nodeType") != "multiview" or latest.get("status") != "succeeded":
        raise ValueError("请先完成多视图生成，再进行单视角微调。")
    source_asset_id = latest.get("localAssetId")
    source_asset = engine.storage.get_asset(source_asset_id) if source_asset_id else None
    if source_asset is None or not can_reuse_source_task(source_asset, provider, latest):
        raise ValueError("该多视图由其他 API 密钥或站点生成，无法直接微调，请重新生成多视图。")

    base_task_id = str(
        source_asset.get("baseMultiviewTaskId")
        or source_asset.get("sourceTaskId")
        or latest.get("taskId")
        or ""
    )
    if not base_task_id:
        raise ValueError("当前多视图缺少原始多视图任务编号，无法微调。")

    run = engine.storage.create_run(
        project_id,
        mode="control",
        status="running",
        target_node_ids=[node_id],
        estimated_credits=5,
    )
    ctx = ActiveRunContext(run_id=run["id"], project_id=project_id, mode="control")
    try:
        reserve_project_run(project_id, ctx)
    except ValueError:
        engine.storage.update_run(run["id"], status="stopped", error="项目已有运行中的任务。")
        raise

    node_run = engine.storage.create_node_run(
        run_id=run["id"],
        project_id=project_id,
        node_id=node_id,
        node_type="multiview",
        input_hash=latest.get("inputHash", ""),
        status="queued",
        estimated_credits=5,
        account_id=provider.account_id,
    )
    engine.emit_run_update(project_id, run["id"], node_run)

    def _worker() -> None:
        sem = engine.acquire_pool("image")
        try:
            with engine.storage.node_run_lock(node_run["id"], blocking=True):
                if ctx.is_stopped():
                    nr = engine.storage.update_node_run(node_run["id"], status="cancelled")
                    engine.storage.update_run(run["id"], status="stopped")
                    engine.emit_run_update(project_id, run["id"], nr)
                    return
                task_id = provider.submit_task(
                    "/generation/edit-multiview",
                    {"input": base_task_id, "prompts": normalized_prompts},
                )
                edit_meta = {
                    "baseMultiviewTaskId": base_task_id,
                    "sourceAssetId": source_asset["id"],
                    "edited": True,
                }
                nr = engine.storage.update_node_run(
                    node_run["id"],
                    taskId=task_id,
                    status="running",
                    stage="edit_multiview",
                    outputMeta=edit_meta,
                )
                engine.emit_run_update(project_id, run["id"], nr)

                def _on_prog(prog: int, st: str) -> None:
                    updated = engine.storage.update_node_run(
                        node_run["id"],
                        progress=prog,
                        status="queued" if st == "queued" else "running",
                    )
                    engine.emit_run_update(project_id, run["id"], updated)

                task_data = engine.poller.wait_for(provider, task_id, on_progress=_on_prog)
                if task_data.get("status") != "success":
                    err_msg = str(task_data.get("error_message") or "多视图微调任务失败。")
                    nr = engine.storage.update_node_run(node_run["id"], status="failed", error=err_msg)
                    engine.storage.update_run(run["id"], status="failed", error=err_msg)
                    engine.emit_run_update(project_id, run["id"], nr)
                    return

                actual = float(task_data.get("credits_consumed") or 5.0)
                nr = engine.storage.update_node_run(
                    node_run["id"], status="downloading", progress=100, actualCredits=actual
                )
                engine.emit_run_update(project_id, run["id"], nr)

                asset = download_multiview_result(
                    engine.storage,
                    provider,
                    project_id,
                    task_id,
                    task_data.get("output") or {},
                    fallback_asset=source_asset,
                    base_multiview_task_id=base_task_id,
                    is_edit=True,
                )
                nr = engine.storage.update_node_run(
                    node_run["id"],
                    status="succeeded",
                    progress=100,
                    localAssetId=asset["id"],
                    outputMeta={**edit_meta, "taskId": task_id},
                )
                engine.storage.update_run(
                    run["id"],
                    status="stopped" if ctx.is_stopped() else "succeeded",
                    actualCredits=actual,
                )
                engine.emit_run_update(project_id, run["id"], nr)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)[:350]
            nr = engine.storage.update_node_run(node_run["id"], status="failed", error=err)
            engine.storage.update_run(run["id"], status="failed", error=err)
            engine.emit_run_update(project_id, run["id"], nr)
        finally:
            if sem is not None:
                sem.release()
            release_project_run(ctx)

    node_executor.submit(_worker)
    return {"run": run, "nodeRun": node_run}


def run_convert_and_export_inline(
    *,
    engine: NodeExecutionEngine,
    node_executor: ThreadPoolExecutor,
    has_active_run: Callable[[str], bool],
    reserve_project_run: Callable[[str, ActiveRunContext], None],
    release_project_run: Callable[[ActiveRunContext], None],
    project_id: str,
    node_id: str,
    asset_id: str,
    params: dict[str, Any],
    provider: TripoProvider,
) -> dict[str, Any]:
    """Execute /models/convert under the project run guard, pool semaphore, and accurate inputHash."""
    if has_active_run(project_id):
        raise ValueError("当前项目已有进行中的工作流，请等待完成或先点击停止后再执行格式转换。")

    asset = engine.storage.get_asset(asset_id)
    if asset.get("kind") == "image":
        raise ValueError("云端格式转换导出仅支持三维模型，图片请直接导入 Blender 或保存到本机。")
    spec = validate_and_build_node("output", params, for_quote=False)
    effective_format = spec["meta"]["effective_format"]

    project = engine.storage.get_project(project_id)
    graph = project["graph"]
    assets_map = engine.storage.list_project_assets(project_id)
    node_states = engine.storage.get_latest_node_states(project_id)
    hashes, _ = compute_input_hashes_and_stale(graph, node_states, assets_map)
    node_input_hash = hashes.get(node_id, "")

    run = engine.storage.create_run(
        project_id,
        mode="auto",
        status="running",
        target_node_ids=[node_id],
        estimated_credits=spec["estimated_credits"],
    )
    ctx = ActiveRunContext(run_id=run["id"], project_id=project_id, mode="auto")
    try:
        reserve_project_run(project_id, ctx)
    except ValueError:
        engine.storage.update_run(run["id"], status="stopped", error="项目已有运行中的任务。")
        raise

    node_run = engine.storage.create_node_run(
        run_id=run["id"],
        project_id=project_id,
        node_id=node_id,
        node_type="output",
        input_hash=node_input_hash,
        status="queued",
        estimated_credits=spec["estimated_credits"],
        account_id=provider.account_id,
    )
    engine.emit_run_update(project_id, run["id"], node_run)

    def _worker() -> None:
        try:
            with engine.storage.node_run_lock(node_run["id"], blocking=True):
                if ctx.is_stopped():
                    nr = engine.storage.update_node_run(node_run["id"], status="cancelled")
                    engine.storage.update_run(run["id"], status="stopped")
                    engine.emit_run_update(project_id, run["id"], nr)
                    return
                body = dict(spec["body"])
                if can_reuse_source_task(asset, provider):
                    body["input"] = str(asset["sourceTaskId"])
                else:
                    body["input"] = engine.upload_cached(provider, asset_id, ctx)

                nr = engine.run_standard_cloud_task(
                    ctx,
                    node_run,
                    provider,
                    pool="postprocess",
                    endpoint="/models/convert",
                    body=body,
                    output_meta={"format": effective_format, "outputMode": "convert_export"},
                    parent_norm=asset.get("normalizeMeta"),
                )
                final_status = (
                    "stopped"
                    if ctx.is_stopped() and nr["status"] == "cancelled"
                    else "succeeded"
                    if nr["status"] == "succeeded"
                    else "failed"
                )
                engine.storage.update_run(
                    run["id"],
                    status=final_status,
                    actualCredits=float(nr.get("actualCredits") or 0),
                    error=nr.get("error") or "",
                )
                engine.emit_run_update(project_id, run["id"], nr)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)[:350]
            nr = engine.storage.update_node_run(node_run["id"], status="failed", error=err)
            engine.storage.update_run(run["id"], status="failed", error=err)
            engine.emit_run_update(project_id, run["id"], nr)
        finally:
            release_project_run(ctx)

    node_executor.submit(_worker)
    return {
        "run": run,
        "nodeRun": node_run,
        "effectiveFormat": effective_format,
        "warnings": spec["warnings"],
    }
