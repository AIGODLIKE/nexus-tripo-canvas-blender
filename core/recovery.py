# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Crash recovery for persisted Tripo cloud tasks and parent run reconciliation."""

from __future__ import annotations

import threading
from typing import Any, Callable

from ..providers.base import ServiceError, TripoProvider
from .artifacts import download_multiview_result, download_output_for_node, persist_task_success
from .graph import compose_normalize_meta
from .node_executors import EmitRunUpdate, NodeExecutionEngine
from .storage import CanvasStorage
from .storage_db import ACTIVE_NODE_RUN_STATUSES


def reconcile_run_status(
    storage: CanvasStorage,
    emit_run_update: EmitRunUpdate,
    is_active_run: Callable[[str], bool],
    run_id: str,
) -> None:
    """Transition a non-active parent run to terminal status once all its node_runs have settled."""
    if is_active_run(run_id):
        return
    try:
        run = storage.get_run(run_id)
    except ValueError:
        return
    if run["status"] not in {"running", "paused", "stopping"}:
        return

    nr_map = storage.get_node_runs_for_run(run_id)
    node_runs = list(nr_map.values())
    if any(nr["status"] in ACTIVE_NODE_RUN_STATUSES for nr in node_runs):
        return

    total_actual = sum(float(nr.get("actualCredits") or 0.0) for nr in node_runs)
    failed = [nr for nr in node_runs if nr["status"] == "failed"]
    cancelled = [nr for nr in node_runs if nr["status"] == "cancelled"]
    if failed:
        final_status = "failed"
        final_error = failed[0].get("error") or "部分节点执行失败。"
    elif run["status"] == "stopping" or cancelled or not node_runs:
        final_status = "stopped"
        final_error = ""
    else:
        final_status = "succeeded"
        final_error = ""

    storage.update_run(
        run_id,
        status=final_status,
        actualCredits=total_actual,
        pausedNodeId=None,
        error=final_error,
    )
    emit_run_update(run["projectId"], run_id, None)


def _resume_import_stage(
    engine: NodeExecutionEngine,
    latest: dict[str, Any],
    provider: TripoProvider,
) -> None:
    nrid = latest["id"]
    project_id = latest["projectId"]
    run_id = latest["runId"]
    task_id = str(latest["taskId"])
    asset_id = latest.get("localAssetId")
    if not asset_id:
        nr = engine.storage.update_node_run(nrid, status="failed", error="恢复导入任务时缺少本地资产编号。")
        engine.emit_run_update(project_id, run_id, nr)
        return

    def _on_prog(prog: int, st: str) -> None:
        updated = engine.storage.update_node_run(
            nrid,
            progress=prog,
            status="queued" if st == "queued" else "running",
        )
        engine.emit_run_update(project_id, run_id, updated)

    task_data = engine.poller.wait_for(provider, task_id, on_progress=_on_prog)
    if task_data.get("status") != "success":
        err_msg = str(task_data.get("error_message") or "云端模型导入归一化失败。")
        nr = engine.storage.update_node_run(nrid, status="failed", error=err_msg)
        engine.emit_run_update(project_id, run_id, nr)
        return

    asset = engine.storage.get_asset(asset_id)
    output = task_data.get("output") or {}
    norm_meta = compose_normalize_meta(
        asset.get("normalizeMeta") or latest.get("normalizeMeta"),
        output.get("normalize_scale"),
        output.get("normalize_translation"),
    )
    engine.storage.update_asset(
        asset_id,
        sourceTaskId=task_id,
        sourceAccountId=provider.account_id,
        normalizeMeta=norm_meta,
    )
    nr = engine.storage.update_node_run(
        nrid,
        status="succeeded",
        progress=100,
        taskId=task_id,
        localAssetId=asset_id,
        normalizeMeta=norm_meta,
        actualCredits=0,
    )
    engine.emit_run_update(project_id, run_id, nr)


def _resume_edit_multiview_stage(
    engine: NodeExecutionEngine,
    latest: dict[str, Any],
    provider: TripoProvider,
    output_meta: dict[str, Any],
) -> None:
    nrid = latest["id"]
    project_id = latest["projectId"]
    run_id = latest["runId"]
    task_id = str(latest["taskId"])

    def _on_prog(prog: int, st: str) -> None:
        updated = engine.storage.update_node_run(
            nrid,
            progress=prog,
            status="queued" if st == "queued" else "running",
        )
        engine.emit_run_update(project_id, run_id, updated)

    task_data = engine.poller.wait_for(provider, task_id, on_progress=_on_prog)
    if task_data.get("status") != "success":
        err_msg = str(task_data.get("error_message") or "多视图微调任务失败。")
        nr = engine.storage.update_node_run(nrid, status="failed", error=err_msg)
        engine.emit_run_update(project_id, run_id, nr)
        return

    actual = float(task_data.get("credits_consumed") or 5.0)
    nr = engine.storage.update_node_run(nrid, status="downloading", progress=100, actualCredits=actual)
    engine.emit_run_update(project_id, run_id, nr)

    source_asset_id = output_meta.get("sourceAssetId")
    fallback_asset = engine.storage.find_asset(source_asset_id) if isinstance(source_asset_id, str) else None
    base_task_id = str(output_meta.get("baseMultiviewTaskId") or task_id)
    asset = download_multiview_result(
        engine.storage,
        provider,
        project_id,
        task_id,
        task_data.get("output") or {},
        fallback_asset=fallback_asset,
        base_multiview_task_id=base_task_id,
        is_edit=True,
    )
    merged_meta = dict(output_meta)
    merged_meta.update({"taskId": task_id, "baseMultiviewTaskId": base_task_id, "edited": True})
    nr = engine.storage.update_node_run(
        nrid,
        status="succeeded",
        progress=100,
        localAssetId=asset["id"],
        actualCredits=actual,
        outputMeta=merged_meta,
    )
    engine.emit_run_update(project_id, run_id, nr)


def resume_candidates(
    engine: NodeExecutionEngine,
    latest: dict[str, Any],
    provider: TripoProvider,
    output_meta: dict[str, Any],
    parent_norm: dict[str, Any] | None,
) -> None:
    """Concurrently resume all in-flight candidate tasks so they batch-poll and download immediately."""
    nrid = latest["id"]
    project_id = latest["projectId"]
    run_id = latest["runId"]
    ntype = latest["nodeType"]
    candidates = [dict(c) for c in (latest.get("candidates") or [])]
    cand_lock = threading.Lock()

    # Mark any unsubmitted candidate slots as cancelled (never silently re-submit)
    for cand in candidates:
        if not cand.get("taskId") and cand.get("status") not in {"succeeded", "failed", "cancelled"}:
            cand["status"] = "cancelled"
            cand["error"] = "进程中断前尚未提交云端。"

    in_flight_indices = [
        idx
        for idx, cand in enumerate(candidates)
        if cand.get("taskId") and cand.get("status") not in {"succeeded", "failed", "cancelled"}
    ]

    def _resume_one(index: int) -> None:
        tid = str(candidates[index]["taskId"])

        def _on_prog(prog: int, st: str) -> None:
            with cand_lock:
                candidates[index]["progress"] = prog
                candidates[index]["status"] = "queued" if st == "queued" else "running"
                avg = round(sum(int(c.get("progress") or 0) for c in candidates) / len(candidates))
                snap = [dict(c) for c in candidates]
                u = engine.storage.update_node_run(nrid, progress=avg, candidates=snap)
            engine.emit_run_update(project_id, run_id, u)

        try:
            task_data = engine.poller.wait_for(provider, tid, on_progress=_on_prog)
            if task_data.get("status") == "success":
                asset, norm = download_output_for_node(
                    engine.storage,
                    ntype,
                    provider,
                    project_id,
                    tid,
                    task_data.get("output") or {},
                    output_meta,
                    parent_norm,
                )
                credits = float(task_data.get("credits_consumed") or 0.0)
                with cand_lock:
                    candidates[index].update(
                        {
                            "status": "succeeded",
                            "progress": 100,
                            "assetId": asset["id"],
                            "credits": credits,
                            "normalizeMeta": norm,
                        }
                    )
                    avg = round(sum(int(c.get("progress") or 0) for c in candidates) / len(candidates))
                    snap = [dict(c) for c in candidates]
                    u = engine.storage.update_node_run(nrid, progress=avg, candidates=snap)
                engine.emit_run_update(project_id, run_id, u)
            else:
                err_msg = str(task_data.get("error_message") or "候选任务失败。")
                with cand_lock:
                    candidates[index].update({"status": "failed", "error": err_msg})
                    snap = [dict(c) for c in candidates]
                    u = engine.storage.update_node_run(nrid, candidates=snap)
                engine.emit_run_update(project_id, run_id, u)
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)[:350]
            with cand_lock:
                candidates[index].update({"status": "failed", "error": err_msg})
                snap = [dict(c) for c in candidates]
                u = engine.storage.update_node_run(nrid, candidates=snap)
            engine.emit_run_update(project_id, run_id, u)

    if len(in_flight_indices) == 1:
        _resume_one(in_flight_indices[0])
    elif len(in_flight_indices) > 1:
        futs = [engine.candidate_executor.submit(_resume_one, idx) for idx in in_flight_indices]
        for fut in futs:
            try:
                fut.result()
            except Exception:  # noqa: BLE001
                pass

    succeeded = [c for c in candidates if c.get("status") == "succeeded" and c.get("assetId")]
    total_actual = sum(float(c.get("credits") or 0.0) for c in candidates)
    if succeeded:
        prev_selected_id = latest.get("selectedCandidateId")
        chosen = next(
            (c for c in succeeded if c.get("candidateId") == prev_selected_id),
            succeeded[0],
        )
        nr = engine.storage.update_node_run(
            nrid,
            status="succeeded",
            progress=100,
            candidates=candidates,
            selectedCandidateId=chosen["candidateId"],
            localAssetId=chosen["assetId"],
            taskId=chosen["taskId"],
            actualCredits=total_actual,
            normalizeMeta=chosen.get("normalizeMeta"),
        )
    else:
        nr = engine.storage.update_node_run(
            nrid,
            status="failed",
            candidates=candidates,
            actualCredits=total_actual,
            error="已提交的候选任务均未成功。",
        )
    engine.emit_run_update(project_id, run_id, nr)


def resume_single_node_run(
    engine: NodeExecutionEngine,
    node_run: dict[str, Any],
    provider: TripoProvider,
    *,
    on_finished: Callable[[str, str], None],
) -> None:
    """Resume a single persisted active node_run under a non-blocking cross-process lock."""
    nrid = node_run["id"]
    project_id = node_run["projectId"]
    run_id = node_run["runId"]
    try:
        with engine.storage.node_run_lock(nrid, blocking=False) as acquired:
            if not acquired:
                return
            latest = engine.storage.get_node_run(nrid)
            if latest["status"] in {"succeeded", "failed", "cancelled"}:
                return

            ntype = latest["nodeType"]
            stage = latest.get("stage") or ""
            output_meta = dict(latest.get("outputMeta") or {})
            parent_norm = latest.get("normalizeMeta")

            # Case 1: Input node /models/import normalization task
            if stage == "import" and latest.get("taskId"):
                _resume_import_stage(engine, latest, provider)
                return

            # Case 2: Multiview inline edit (/generation/edit-multiview)
            if ntype == "multiview" and (stage == "edit_multiview" or output_meta.get("edited")) and latest.get("taskId"):
                _resume_edit_multiview_stage(engine, latest, provider, output_meta)
                return

            # Case 3: Rig precheck still in progress -> finish check, then submit rig
            if ntype == "rig" and latest.get("precheckTaskId") and not latest.get("taskId"):
                sem = engine.acquire_pool("animation")
                try:
                    check_data = engine.poller.wait_for(provider, latest["precheckTaskId"])
                    if check_data.get("status") != "success" or (check_data.get("output") or {}).get("riggable") is not True:
                        nr = engine.storage.update_node_run(nrid, status="failed", error="绑定检查未通过，未发起付费绑骨。")
                        engine.emit_run_update(project_id, run_id, nr)
                        return
                    rig_body = output_meta.get("preparedRigBody")
                    if not isinstance(rig_body, dict):
                        nr = engine.storage.update_node_run(nrid, status="failed", error="缺少绑骨参数快照，请重新运行该节点。")
                        engine.emit_run_update(project_id, run_id, nr)
                        return
                    rig_tid = provider.submit_task("/animations/rig", rig_body)
                    latest = engine.storage.update_node_run(nrid, taskId=rig_tid, status="running", stage="rig")
                    engine.emit_run_update(project_id, run_id, latest)
                    engine.finish_rig_after_submit(latest, provider, output_meta, parent_norm)
                finally:
                    if sem is not None:
                        sem.release()
                return

            # Case 4: Rig retarget already submitted -> finish under animation pool
            if ntype == "rig" and latest.get("retargetTaskId"):
                sem = engine.acquire_pool("animation")
                try:
                    engine.finish_retarget_task(latest, latest["retargetTaskId"], provider, output_meta, parent_norm)
                finally:
                    if sem is not None:
                        sem.release()
                return

            # Case 5: Rig main task already submitted -> route through finish_rig_after_submit
            if ntype == "rig" and latest.get("taskId"):
                sem = engine.acquire_pool("animation")
                try:
                    engine.finish_rig_after_submit(latest, provider, output_meta, parent_norm)
                finally:
                    if sem is not None:
                        sem.release()
                return

            # Case 6: Multi-candidate node with tracked candidates
            candidates = list(latest.get("candidates") or [])
            if candidates:
                resume_candidates(engine, latest, provider, output_meta, parent_norm)
                return

            # Case 7: Standard single task_id
            task_id = latest.get("taskId")
            if not task_id:
                return

            def _on_prog(prog: int, st: str) -> None:
                updated = engine.storage.update_node_run(
                    nrid,
                    progress=prog,
                    status="queued" if st == "queued" else "running",
                )
                engine.emit_run_update(project_id, run_id, updated)

            task_data = engine.poller.wait_for(provider, task_id, on_progress=_on_prog)
            if task_data.get("status") != "success":
                err_msg = str(task_data.get("error_message") or "云端任务执行失败。")
                nr = engine.storage.update_node_run(nrid, status="failed", error=err_msg)
                engine.emit_run_update(project_id, run_id, nr)
                return

            persist_task_success(
                engine.storage,
                engine.emit_run_update,
                latest,
                task_id,
                task_data,
                provider,
                output_meta,
                parent_norm,
            )
    except Exception as exc:  # noqa: BLE001
        try:
            nr = engine.storage.update_node_run(nrid, status="failed", error=str(exc)[:350])
            engine.emit_run_update(project_id, run_id, nr)
        except Exception:  # noqa: BLE001
            pass
    finally:
        on_finished(nrid, run_id)
