# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""DAG workflow runner orchestrating concurrency pools, batch polling, Control/Auto modes, and recovery."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
import threading
import time
from typing import Any, Callable

from ..providers.base import TripoProvider
from .catalog import CHECKPOINT_NODE_TYPES, NODE_CATALOG
from .graph import compute_input_hashes_and_stale, validate_graph
from .inline_actions import run_convert_and_export_inline, run_edit_multiview_inline
from .node_executors import (
    POOL_LIMITS,
    ActiveRunContext,
    NodeExecutionEngine,
)
from .poller import (
    ACTIVE_TASK_STATES,
    MAX_UNKNOWN_STATUS_POLLS,
    TERMINAL_TASK_STATES,
    BatchPoller,
)
from .recovery import reconcile_run_status, resume_single_node_run
from .storage import CanvasStorage
from .storage_db import ACTIVE_NODE_RUN_STATUSES

# Backward-compatible private alias used by existing unit tests
_BatchPoller = BatchPoller

DEFAULT_CREDIT_THRESHOLD = 100

__all__ = [
    "ACTIVE_NODE_RUN_STATUSES",
    "ACTIVE_TASK_STATES",
    "DEFAULT_CREDIT_THRESHOLD",
    "MAX_UNKNOWN_STATUS_POLLS",
    "POOL_LIMITS",
    "TERMINAL_TASK_STATES",
    "BatchPoller",
    "WorkflowRunner",
    "_BatchPoller",
]


def _blocked_by_failure(
    pending: set[str],
    deps: dict[str, set[str]],
    failed_nodes: set[str],
) -> set[str]:
    """Return all nodes in failed_nodes or transitively depending on failed_nodes."""
    if not failed_nodes:
        return set()
    blocked = set(failed_nodes)
    changed = True
    while changed:
        changed = False
        for nid in pending:
            if nid not in blocked and (deps[nid] & blocked):
                blocked.add(nid)
                changed = True
    return blocked


class WorkflowRunner:
    """Background DAG orchestrator managing Control/Auto modes, cost guards, inline actions, and crash recovery."""

    def __init__(
        self,
        storage: CanvasStorage,
        *,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        poll_interval: float = 1.5,
        max_workers: int = 16,
        max_candidate_workers: int = 16,
        max_unknown_polls: int = MAX_UNKNOWN_STATUS_POLLS,
    ) -> None:
        self.storage = storage
        self._on_event = on_event
        self._poller = BatchPoller(poll_interval=poll_interval, max_unknown_polls=max_unknown_polls)
        # Separate executors for node workers vs multi-candidate fan-out prevent nested pool deadlocks.
        self._node_executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="CanvasNode")
        self._candidate_executor = ThreadPoolExecutor(
            max_workers=max_candidate_workers, thread_name_prefix="CanvasCand"
        )
        self._engine = NodeExecutionEngine(
            storage,
            self._poller,
            self._candidate_executor,
            self._emit_run_update,
        )
        self._lock = threading.Lock()
        self._active_runs: dict[str, ActiveRunContext] = {}
        self._active_project_runs: dict[str, str] = {}
        self._resuming_node_runs: dict[str, str] = {}
        self._closed = False

    def close(self) -> None:
        self._closed = True
        with self._lock:
            contexts = list(self._active_runs.values())
        for ctx in contexts:
            ctx.request_stop()
        self._poller.close()
        self._node_executor.shutdown(wait=False, cancel_futures=True)
        self._candidate_executor.shutdown(wait=False, cancel_futures=True)

    def _emit(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._on_event is None or self._closed:
            return
        try:
            self._on_event(event_name, payload)
        except Exception:  # noqa: BLE001
            pass

    def _emit_run_update(self, project_id: str, run_id: str | None = None, node_run: dict[str, Any] | None = None) -> None:
        run = self.storage.get_run(run_id) if run_id else None
        payload: dict[str, Any] = {
            "projectId": project_id,
            "run": run,
            "nodeRun": node_run,
        }
        self._emit("plugin.nexus_tripo_canvas.run_update", payload)

    def _reserve_project_run(self, project_id: str, ctx: ActiveRunContext) -> None:
        with self._lock:
            existing_run_id = self._active_project_runs.get(project_id)
            if existing_run_id is not None:
                raise ValueError("当前项目已有进行中的工作流，请等待完成或先点击停止后再发起新任务。")
            self._active_project_runs[project_id] = ctx.run_id
            self._active_runs[ctx.run_id] = ctx

    def _release_project_run(self, ctx: ActiveRunContext) -> None:
        ctx.done_event.set()
        with self._lock:
            self._active_runs.pop(ctx.run_id, None)
            if self._active_project_runs.get(ctx.project_id) == ctx.run_id:
                self._active_project_runs.pop(ctx.project_id, None)

    def _is_active_run(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._active_runs

    def has_active_run(self, project_id: str) -> bool:
        with self._lock:
            return project_id in self._active_project_runs

    def has_resuming_run(self, project_id: str) -> bool:
        with self._lock:
            return project_id in self._resuming_node_runs.values()

    def wait_for_run(self, run_id: str, timeout: float | None = None) -> dict[str, Any]:
        """Block until a run reaches a terminal state (primarily for tests)."""
        with self._lock:
            ctx = self._active_runs.get(run_id)
        if ctx is not None:
            ctx.done_event.wait(timeout=timeout)
        return self.storage.get_run(run_id)

    def wait_for_pause(self, run_id: str, timeout: float | None = None) -> dict[str, Any]:
        """Block until a Control Mode run pauses at a checkpoint or finishes."""
        with self._lock:
            ctx = self._active_runs.get(run_id)
        if ctx is not None:
            deadline = None if timeout is None else time.monotonic() + timeout
            while not ctx.pause_event.is_set() and not ctx.done_event.is_set():
                remaining = 0.05 if deadline is None else max(0.0, min(0.05, deadline - time.monotonic()))
                if remaining <= 0 and deadline is not None:
                    break
                ctx.pause_event.wait(timeout=remaining)
        return self.storage.get_run(run_id)

    # ------------------------------------------------------------------
    # Public Run Controls
    # ------------------------------------------------------------------

    def start_run(
        self,
        project_id: str,
        provider: TripoProvider | None,
        *,
        mode: str | None = None,
        target_node_ids: list[str] | None = None,
        confirmed: bool = False,
        credit_threshold: int = DEFAULT_CREDIT_THRESHOLD,
        online_allowed: bool = True,
    ) -> dict[str, Any]:
        """Validate graph, enforce per-project & Auto Mode guards, and start background DAG execution."""
        if self.has_active_run(project_id):
            raise ValueError("当前项目已有进行中的工作流，请等待完成或先点击停止后再发起新任务。")

        project = self.storage.get_project(project_id)
        graph = project["graph"]
        run_mode = mode if mode in {"control", "auto"} else project.get("mode", "control")
        assets_by_id = self.storage.list_project_assets(project_id)
        node_states = self.storage.get_latest_node_states(project_id)

        report = validate_graph(
            graph,
            assets_by_id=assets_by_id,
            node_states=node_states,
            target_node_ids=target_node_ids,
            for_quote=False,
        )
        if not report["ok"]:
            raise ValueError(report["errors"][0]["message"])

        target_order: list[str] = report["targetOrder"]
        if not target_order:
            raise ValueError("当前画布中没有可执行的节点。")

        nodes_by_id = {str(n["id"]): n for n in graph["nodes"]}
        pending_nodes = [
            nid
            for nid in target_order
            if not (
                node_states.get(nid)
                and node_states[nid].get("status") == "succeeded"
                and not report["staleNodes"].get(nid, False)
                and node_states[nid].get("inputHash") == report["inputHashes"].get(nid)
            )
        ]

        needs_cloud = any(self._node_needs_cloud(nodes_by_id[nid]) for nid in pending_nodes)
        total_credits = int(report["totalCredits"])

        if needs_cloud:
            if not online_allowed:
                raise ValueError("请先在 Blender 设置中允许联网后再执行云端节点。")
            if provider is None:
                raise ValueError("请先配置 Tripo API 密钥后再执行云端节点。")

        balance_val: float | None = None
        if run_mode == "auto" and total_credits > 0 and provider is not None:
            bal = provider.get_balance()
            balance_val = float(bal.get("balance", 0.0))
            if balance_val < total_credits:
                raise ValueError(
                    f"当前 API 可用余额（{balance_val:.2f} 积分）不足以覆盖本次预估费用（{total_credits} 积分），已阻止启动。"
                )
            if total_credits > credit_threshold and not confirmed:
                return {
                    "started": False,
                    "needsConfirmation": True,
                    "mode": run_mode,
                    "estimatedCredits": total_credits,
                    "balance": balance_val,
                    "creditThreshold": credit_threshold,
                    "nodeQuotes": report["pendingQuotes"],
                    "warnings": report["warnings"],
                }

        run = self.storage.create_run(
            project_id,
            mode=run_mode,
            status="running",
            target_node_ids=target_order,
            estimated_credits=total_credits,
        )
        ctx = ActiveRunContext(run_id=run["id"], project_id=project_id, mode=run_mode)
        try:
            self._reserve_project_run(project_id, ctx)
        except ValueError:
            self.storage.update_run(run["id"], status="stopped", error="项目已有运行中的任务。")
            raise

        self._emit_run_update(project_id, run["id"])

        coord = threading.Thread(
            target=self._execute_run_dag,
            args=(ctx, project, report, provider),
            name=f"CanvasCoord-{run['id'][:8]}",
            daemon=True,
        )
        coord.start()
        return {
            "started": True,
            "needsConfirmation": False,
            "run": run,
            "estimatedCredits": total_credits,
            "balance": balance_val,
            "warnings": report["warnings"],
        }

    def continue_run(self, run_id: str) -> dict[str, Any]:
        """Resume a run paused at a Control Mode checkpoint."""
        with self._lock:
            ctx = self._active_runs.get(run_id)
        if ctx is None:
            raise ValueError("该运行已结束或未处于可继续状态。")
        if not ctx.clear_pause():
            return self.storage.get_run(run_id)
        self.storage.update_run(run_id, status="running", pausedNodeId=None, notice="")
        self._emit_run_update(ctx.project_id, run_id)
        return self.storage.get_run(run_id)

    def stop_run(self, run_id: str) -> dict[str, Any]:
        """Gracefully stop scheduling unstarted downstream nodes while letting in-flight cloud tasks finish."""
        with self._lock:
            ctx = self._active_runs.get(run_id)
        notice = "已停止调度后续节点；进行中的云端任务将继续完成并落盘保存，避免浪费积分。"
        if ctx is None:
            run = self.storage.get_run(run_id)
            if run["status"] in {"running", "paused"}:
                run = self.storage.update_run(run_id, status="stopped", pausedNodeId=None, notice=notice)
            return run
        ctx.request_stop()
        run = self.storage.update_run(run_id, status="stopping", pausedNodeId=None, notice=notice)
        self._emit_run_update(ctx.project_id, run_id)
        return run

    def edit_multiview_node(
        self,
        project_id: str,
        node_id: str,
        prompts: list[dict[str, str]],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        """Run inline /generation/edit-multiview targeting the original base image-to-multiview task ID."""
        return run_edit_multiview_inline(
            engine=self._engine,
            node_executor=self._node_executor,
            has_active_run=self.has_active_run,
            reserve_project_run=self._reserve_project_run,
            release_project_run=self._release_project_run,
            project_id=project_id,
            node_id=node_id,
            prompts=prompts,
            provider=provider,
        )

    def convert_and_export_node(
        self,
        project_id: str,
        node_id: str,
        asset_id: str,
        params: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        """Execute /models/convert under the project run guard, pool semaphore, and accurate inputHash."""
        return run_convert_and_export_inline(
            engine=self._engine,
            node_executor=self._node_executor,
            has_active_run=self.has_active_run,
            reserve_project_run=self._reserve_project_run,
            release_project_run=self._release_project_run,
            project_id=project_id,
            node_id=node_id,
            asset_id=asset_id,
            params=params,
            provider=provider,
        )

    def resume_pending(self, provider: TripoProvider) -> list[str]:
        """Crash recovery: resume persisted cloud task_ids without duplicate submission & reconcile parent runs."""
        active_rows = self.storage.list_active_node_runs(account_id=provider.account_id)
        resumed: list[str] = []

        def _on_resume_done(nrid: str, run_id: str) -> None:
            with self._lock:
                self._resuming_node_runs.pop(nrid, None)
            reconcile_run_status(self.storage, self._emit_run_update, self._is_active_run, run_id)

        for nr in active_rows:
            nrid = nr["id"]
            with self._lock:
                if nrid in self._resuming_node_runs:
                    continue
                self._resuming_node_runs[nrid] = str(nr.get("projectId") or "")
            resumed.append(nrid)
            self._node_executor.submit(
                resume_single_node_run,
                self._engine,
                nr,
                provider,
                on_finished=_on_resume_done,
            )

        for run in self.storage.list_non_terminal_runs():
            reconcile_run_status(self.storage, self._emit_run_update, self._is_active_run, run["id"])
        return resumed

    # ------------------------------------------------------------------
    # DAG Coordinator
    # ------------------------------------------------------------------

    @staticmethod
    def _node_needs_cloud(node: dict[str, Any]) -> bool:
        ntype = node["type"]
        params = node.get("params") or {}
        if ntype == "upload":
            return params.get("media_kind") == "model" and bool(params.get("auto_import"))
        if ntype == "blender_scene":
            return params.get("capture_mode", "mesh") == "mesh" and bool(params.get("normalize_import", True))
        if ntype == "output":
            return params.get("output_mode") == "convert_export"
        return True

    def _reload_live_state(
        self,
        project_id: str,
        target_set: set[str],
        completed: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, str]]:
        project = self.storage.get_project(project_id)
        graph = project["graph"]
        nodes_by_id = {str(n["id"]): n for n in graph.get("nodes") or []}
        incoming_edges: dict[str, list[dict[str, Any]]] = {nid: [] for nid in target_set}
        for edge in graph.get("edges") or []:
            dst = str(edge.get("dstNode") or "")
            if dst in target_set:
                incoming_edges[dst].append(edge)
        latest_states = self.storage.get_latest_node_states(project_id)
        for cid in list(completed.keys()):
            if cid in latest_states:
                completed[cid] = latest_states[cid]
        live_assets = self.storage.list_project_assets(project_id)
        live_hashes, _ = compute_input_hashes_and_stale(graph, completed, live_assets)
        return graph, nodes_by_id, incoming_edges, live_hashes

    def _execute_run_dag(
        self,
        ctx: ActiveRunContext,
        project: dict[str, Any],
        report: dict[str, Any],
        provider: TripoProvider | None,
    ) -> None:
        project_id = ctx.project_id
        run_id = ctx.run_id
        target_order: list[str] = list(report["targetOrder"])
        target_set = set(target_order)
        graph = project["graph"]
        nodes_by_id = {str(n["id"]): n for n in graph["nodes"]}

        deps: dict[str, set[str]] = {nid: set() for nid in target_order}
        children: dict[str, set[str]] = {nid: set() for nid in target_order}
        incoming_edges: dict[str, list[dict[str, Any]]] = {nid: [] for nid in target_order}
        for edge in graph.get("edges") or []:
            src = str(edge.get("srcNode") or "")
            dst = str(edge.get("dstNode") or "")
            if src in target_set and dst in target_set:
                deps[dst].add(src)
                children[src].add(dst)
            if dst in target_set:
                incoming_edges[dst].append(edge)

        prior_states = self.storage.get_latest_node_states(project_id)
        completed: dict[str, dict[str, Any]] = {}
        failed_nodes: set[str] = set()
        pending: set[str] = set(target_order)
        in_flight: dict[Future, str] = {}
        total_actual_credits = 0.0

        for nid in list(target_order):
            prev = prior_states.get(nid)
            if (
                prev is not None
                and prev.get("status") == "succeeded"
                and not report["staleNodes"].get(nid, False)
                and prev.get("inputHash") == report["inputHashes"].get(nid)
            ):
                completed[nid] = prev
                pending.discard(nid)

        try:
            while pending or in_flight:
                blocked = _blocked_by_failure(pending, deps, failed_nodes)
                unblocked_pending = pending - blocked

                if not ctx.is_stopped() and not ctx.is_paused():
                    ready = [
                        nid
                        for nid in target_order
                        if nid in unblocked_pending and deps[nid].issubset(completed.keys())
                    ]
                    if ready:
                        graph, nodes_by_id, incoming_edges, live_hashes = self._reload_live_state(
                            project_id, target_set, completed
                        )
                        for nid in ready:
                            pending.discard(nid)
                            node = nodes_by_id.get(nid)
                            if node is None:
                                continue
                            node_run = self.storage.create_node_run(
                                run_id=run_id,
                                project_id=project_id,
                                node_id=nid,
                                node_type=node["type"],
                                input_hash=live_hashes.get(nid, report["inputHashes"].get(nid, "")),
                                status="queued",
                                estimated_credits=float(report["nodeQuotes"].get(nid, 0)),
                                account_id=provider.account_id if provider else "",
                            )
                            self._emit_run_update(project_id, run_id, node_run)
                            fut = self._node_executor.submit(
                                self._engine.execute_single_node,
                                ctx,
                                node,
                                node_run,
                                list(incoming_edges[nid]),
                                dict(completed),
                                provider,
                            )
                            in_flight[fut] = nid

                if ctx.is_stopped() and pending:
                    pending.clear()

                if not in_flight:
                    blocked = _blocked_by_failure(pending, deps, failed_nodes)
                    unblocked_pending = pending - blocked
                    if not unblocked_pending:
                        if ctx.clear_pause():
                            self.storage.update_run(run_id, pausedNodeId=None, notice="")
                        break
                    if ctx.is_paused() and not ctx.is_stopped():
                        ctx.resume_event.wait(timeout=0.25)
                        ctx.resume_event.clear()
                        continue
                    if not any(deps[nid].issubset(completed.keys()) for nid in unblocked_pending):
                        break
                    continue

                done_future = next(as_completed(list(in_flight.keys())))
                nid = in_flight.pop(done_future)
                try:
                    finished_nr = done_future.result()
                except Exception as exc:  # noqa: BLE001
                    failed_nodes.add(nid)
                    err = str(exc)[:350]
                    cur_map = self.storage.get_node_runs_for_run(run_id)
                    if nid in cur_map:
                        nr = self.storage.update_node_run(cur_map[nid]["id"], status="failed", error=err)
                        self._emit_run_update(project_id, run_id, nr)
                    continue

                total_actual_credits += float(finished_nr.get("actualCredits") or 0.0)
                self.storage.update_run(run_id, actualCredits=total_actual_credits)

                if finished_nr.get("status") == "succeeded":
                    completed[nid] = finished_nr
                    blocked = _blocked_by_failure(pending, deps, failed_nodes)
                    unblocked_pending = pending - blocked
                    has_unblocked_downstream = bool(children[nid] & unblocked_pending)
                    node_type = nodes_by_id.get(nid, {}).get("type") or finished_nr.get("nodeType")
                    if (
                        ctx.mode == "control"
                        and node_type in CHECKPOINT_NODE_TYPES
                        and has_unblocked_downstream
                        and ctx.begin_pause()
                    ):
                        self.storage.update_run(
                            run_id,
                            status="paused",
                            pausedNodeId=nid,
                            notice=f"已在「{NODE_CATALOG[node_type]['label']}」检查点暂停，请检视成品或切换候选后点击继续。",
                        )
                        ctx.notify_paused()
                        self._emit_run_update(project_id, run_id, finished_nr)
                else:
                    failed_nodes.add(nid)
                    blocked = _blocked_by_failure(pending, deps, failed_nodes)
                    if not (pending - blocked) and ctx.clear_pause():
                        self.storage.update_run(run_id, status="running", pausedNodeId=None, notice="")

            if ctx.is_stopped():
                final_status = "stopped"
                final_error = ""
            elif failed_nodes:
                final_status = "failed"
                first_failed = next(iter(failed_nodes))
                nr_map = self.storage.get_node_runs_for_run(run_id)
                final_error = nr_map.get(first_failed, {}).get("error") or "部分节点执行失败。"
            else:
                final_status = "succeeded"
                final_error = ""

            self.storage.update_run(
                run_id,
                status=final_status,
                actualCredits=total_actual_credits,
                pausedNodeId=None,
                error=final_error,
            )
            self._emit_run_update(project_id, run_id)
        finally:
            self._release_project_run(ctx)
