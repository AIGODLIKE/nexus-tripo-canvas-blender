# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Execution runtime primitives: run context, 6-pool semaphores, upload cache, and fan-out execution."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import threading
from typing import Any, Callable

from ..providers.base import TripoProvider
from ..providers.constants import VIEWS
from ..providers.contracts import build_multiview_inputs_payload
from .artifacts import download_output_for_node, persist_task_success
from .media import equivalent_triangles, inspect_image_dimensions
from .poller import BatchPoller
from .storage import CanvasStorage

# Exact Tripo OpenAPI v3 per-category account concurrency caps
POOL_LIMITS: dict[str, int] = {
    "image": 1,
    "p_series": 5,
    "postprocess": 5,
    "h_series": 10,
    "animation": 10,
    "mesh_ops": 10,
}

# Model-processing node types that preserve the external/native origin of their upstream model
_MODEL_PASS_THROUGH_TYPES = frozenset({"retopo", "smart_uv", "complete", "texture", "rig", "output"})

EmitRunUpdate = Callable[[str, str | None, dict[str, Any] | None], None]


@dataclass
class ActiveRunContext:
    """Thread-safe shared state for an active DAG run or inline node action."""

    run_id: str
    project_id: str
    mode: str
    stop_requested: bool = False
    paused: bool = False
    resume_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    upload_cache: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def is_stopped(self) -> bool:
        with self.lock:
            return self.stop_requested

    def is_paused(self) -> bool:
        with self.lock:
            return self.paused

    def request_stop(self) -> None:
        with self.lock:
            self.stop_requested = True
            self.paused = False
            self.resume_event.set()

    def begin_pause(self) -> bool:
        """Mark context paused under lock unless stop was already requested."""
        with self.lock:
            if self.stop_requested:
                return False
            self.paused = True
            self.resume_event.clear()
            return True

    def notify_paused(self) -> None:
        """Signal pause_event after persisted SQLite state reflects status='paused'."""
        with self.lock:
            if self.paused and not self.stop_requested:
                self.pause_event.set()

    def clear_pause(self) -> bool:
        """Clear paused state and wake coordinator; returns True if it was paused."""
        with self.lock:
            if not self.paused:
                return False
            self.paused = False
            self.pause_event.clear()
            self.resume_event.set()
            return True


def can_reuse_source_task(
    asset: dict[str, Any] | None,
    provider: TripoProvider,
    node_run: dict[str, Any] | None = None,
) -> bool:
    """Return True only when an asset's cloud task_id belongs to the exact same API account & region."""
    if not asset or not asset.get("sourceTaskId"):
        return False
    asset_acct = asset.get("sourceAccountId")
    if asset_acct:
        return asset_acct == provider.account_id
    # Legacy rows without sourceAccountId fall back to node_run.accountId if strictly matching
    if node_run is not None and node_run.get("accountId"):
        return node_run.get("accountId") == provider.account_id
    return False


def is_external_model_lineage(graph: dict[str, Any], start_node_id: str) -> bool:
    """Trace model-port edges upstream to detect models originating from upload or blender_scene."""
    nodes_by_id = {str(n["id"]): n for n in (graph.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    edges = graph.get("edges") or []
    incoming_model_parents: dict[str, list[str]] = {}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        dst = str(edge.get("dstNode") or "")
        src = str(edge.get("srcNode") or "")
        dst_port = str(edge.get("dstPort") or "")
        if dst_port in {"model", "parts_model", "in"} and src in nodes_by_id and dst in nodes_by_id:
            incoming_model_parents.setdefault(dst, []).append(src)

    visited: set[str] = set()
    stack = [start_node_id]
    while stack:
        nid = stack.pop()
        if nid in visited:
            continue
        visited.add(nid)
        node = nodes_by_id.get(nid)
        if node is None:
            continue
        ntype = node.get("type")
        if ntype in {"upload", "blender_scene"}:
            return True
        if ntype in {"hd_model", "smart_mesh"}:
            continue
        if ntype == "segment":
            params = node.get("params") or {}
            seg_mode = str(params.get("mode") or "auto")
            # smart_image generates a native Tripo segmented mesh from an image
            if seg_mode == "smart_image":
                continue
            if seg_mode == "auto" and not incoming_model_parents.get(nid):
                continue
            stack.extend(incoming_model_parents.get(nid, []))
            continue
        if ntype in _MODEL_PASS_THROUGH_TYPES:
            stack.extend(incoming_model_parents.get(nid, []))
    return False


class ExecutionRuntime:
    """Shared execution primitives: 6-pool semaphores, upload cache, standard & multi-candidate runs."""

    def __init__(
        self,
        storage: CanvasStorage,
        poller: BatchPoller,
        candidate_executor: ThreadPoolExecutor,
        emit_run_update: EmitRunUpdate,
    ) -> None:
        self.storage = storage
        self.poller = poller
        self.candidate_executor = candidate_executor
        self.emit_run_update = emit_run_update
        self._semaphores: dict[str, threading.Semaphore] = {
            pool: threading.Semaphore(limit) for pool, limit in POOL_LIMITS.items()
        }

    def acquire_pool(self, pool_name: str) -> threading.Semaphore | None:
        sem = self._semaphores.get(pool_name)
        if sem is not None:
            sem.acquire()
        return sem

    def upload_cached(
        self,
        provider: TripoProvider,
        asset_id: str,
        ctx: ActiveRunContext | None,
        slot: str = "main",
    ) -> str:
        cache_key = f"{provider.account_id}:{asset_id}:{slot}"
        if ctx is not None:
            with ctx.lock:
                cached = ctx.upload_cache.get(cache_key)
                if cached:
                    return cached
        path = self.storage.resolve_asset_path(asset_id, slot=slot)
        token = provider.upload_file(path)
        if ctx is not None:
            with ctx.lock:
                ctx.upload_cache[cache_key] = token
        return token

    @staticmethod
    def parent_normalize_meta(upstream_model_entry: dict[str, Any] | None) -> dict[str, Any] | None:
        if not upstream_model_entry:
            return None
        nr = upstream_model_entry.get("nodeRun")
        if nr and nr.get("normalizeMeta"):
            return nr["normalizeMeta"]
        asset = upstream_model_entry.get("asset")
        if asset and asset.get("normalizeMeta"):
            return asset["normalizeMeta"]
        return None

    def resolve_model_input_ref(
        self,
        provider: TripoProvider,
        upstream_entry: dict[str, Any],
        ctx: ActiveRunContext,
        *,
        require_glb_upload: bool = False,
    ) -> str:
        asset = upstream_entry.get("asset")
        nr = upstream_entry.get("nodeRun")
        if asset is None:
            raise ValueError("上游缺少有效的三维模型文件。")
        if not require_glb_upload and can_reuse_source_task(asset, provider, nr):
            return str(asset["sourceTaskId"])
        return self.upload_cached(provider, asset["id"], ctx, slot="main")

    def collect_upstream_by_port(
        self,
        incoming_edges: list[dict[str, Any]],
        completed: dict[str, dict[str, Any]],
        project: dict[str, Any],
    ) -> dict[str, list[dict[str, Any]]]:
        nodes_by_id = {str(n["id"]): n for n in project["graph"]["nodes"]}
        by_port: dict[str, list[dict[str, Any]]] = {}
        for edge in incoming_edges:
            src_id = str(edge["srcNode"])
            dst_port = str(edge["dstPort"])
            src_nr = completed.get(src_id)
            src_node = nodes_by_id.get(src_id) or {}
            asset_id = (src_nr.get("localAssetId") if src_nr else None) or (src_node.get("params") or {}).get("assetId")
            asset = self.storage.find_asset(asset_id) if asset_id else None
            eq_tris = None
            if asset is not None and (asset.get("triCount", 0) > 0 or asset.get("quadCount", 0) > 0):
                eq_tris = equivalent_triangles(asset.get("triCount", 0), asset.get("quadCount", 0))
            by_port.setdefault(dst_port, []).append(
                {
                    "srcNode": src_id,
                    "srcType": src_node.get("type"),
                    "srcPort": edge["srcPort"],
                    "nodeRun": src_nr,
                    "asset": asset,
                    "equivalent_triangles": eq_tris,
                }
            )
        return by_port

    def attach_3d_generation_inputs(
        self,
        body: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        provider: TripoProvider,
        ctx: ActiveRunContext,
    ) -> None:
        mv_entries = upstream.get("multiview") or []
        img_entries = upstream.get("image") or []
        if mv_entries:
            entry = mv_entries[0]
            asset = entry.get("asset")
            nr = entry.get("nodeRun")
            if asset is None:
                raise ValueError("多视图输入缺少文件。")
            if can_reuse_source_task(asset, provider, nr):
                body["inputs"] = build_multiview_inputs_payload(multiview_task_id=str(asset["sourceTaskId"]))
            else:
                view_tokens: dict[str, str] = {}
                for view in VIEWS:
                    if view in (asset.get("extraFiles") or {}):
                        view_tokens[view] = self.upload_cached(provider, asset["id"], ctx, slot=view)
                body["inputs"] = build_multiview_inputs_payload(view_tokens=view_tokens)
        elif img_entries:
            entry = img_entries[0]
            asset = entry.get("asset")
            if asset is None:
                raise ValueError("参考图输入缺少文件。")
            body["input"] = self.upload_cached(provider, asset["id"], ctx)

    def run_standard_cloud_task(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        provider: TripoProvider,
        *,
        pool: str,
        endpoint: str,
        body: dict[str, Any],
        output_meta: dict[str, Any],
        parent_norm: dict[str, Any] | None,
    ) -> dict[str, Any]:
        nrid = node_run["id"]
        sem = self.acquire_pool(pool)
        try:
            if ctx.is_stopped():
                nr = self.storage.update_node_run(nrid, status="cancelled")
                self.emit_run_update(ctx.project_id, ctx.run_id, nr)
                return nr
            task_id = provider.submit_task(endpoint, body)
            nr = self.storage.update_node_run(
                nrid,
                taskId=task_id,
                status="running",
                normalizeMeta=parent_norm,
                outputMeta=output_meta,
            )
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)

            def _on_prog(prog: int, st: str) -> None:
                u = self.storage.update_node_run(
                    nrid,
                    progress=prog,
                    status="queued" if st == "queued" else "running",
                )
                self.emit_run_update(ctx.project_id, ctx.run_id, u)

            task_data = self.poller.wait_for(provider, task_id, on_progress=_on_prog)
        finally:
            if sem is not None:
                sem.release()

        if task_data.get("status") != "success":
            err_msg = str(task_data.get("error_message") or "云端任务执行失败。")
            nr = self.storage.update_node_run(nrid, status="failed", error=err_msg)
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)
            return nr

        return persist_task_success(
            self.storage,
            self.emit_run_update,
            nr,
            task_id,
            task_data,
            provider,
            output_meta,
            parent_norm,
        )

    def execute_multi_candidate_node(
        self,
        ctx: ActiveRunContext,
        ntype: str,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        variants = int(spec["variants"])
        endpoint = str(spec["endpoint"])
        base_body = dict(spec["body"])
        pool = "image" if ntype == "generate_image" else "p_series"
        meta = dict(spec["meta"])

        if ntype == "generate_image":
            img_entries = upstream.get("image") or []
            if img_entries:
                tokens: list[str] = []
                for entry in img_entries:
                    asset = entry.get("asset")
                    if asset is None:
                        raise ValueError("参考图输入无效。")
                    path = self.storage.resolve_asset_path(asset["id"], slot="main")
                    if path.suffix.lower() == ".webp":
                        raise ValueError("图生图编辑暂不支持 WebP，请使用 PNG 或 JPEG 图片。")
                    w, h = inspect_image_dimensions(path)
                    if min(w, h) < 14 or w * h > 36_000_000 or max(w, h) > 3 * min(w, h):
                        raise ValueError("图生图输入尺寸须满足宽高 ≥ 14px、总像素 ≤ 3600 万且长宽比不超过 3:1。")
                    tokens.append(self.upload_cached(provider, asset["id"], ctx))
                if len(tokens) == 1:
                    base_body["input"] = tokens[0]
                else:
                    base_body["inputs"] = tokens
        else:
            self.attach_3d_generation_inputs(base_body, upstream, provider, ctx)

        candidates: list[dict[str, Any]] = [
            {
                "candidateId": f"cand_{i + 1}",
                "index": i + 1,
                "status": "queued",
                "taskId": None,
                "assetId": None,
                "credits": 0.0,
                "progress": 0,
                "error": "",
                "normalizeMeta": None,
            }
            for i in range(variants)
        ]
        cand_lock = threading.Lock()
        nr = self.storage.update_node_run(
            node_run["id"],
            status="queued",
            candidates=candidates,
            outputMeta=meta,
        )
        self.emit_run_update(ctx.project_id, ctx.run_id, nr)

        def _persist_locked(**extra_updates: Any) -> dict[str, Any]:
            snap = [dict(c) for c in candidates]
            return self.storage.update_node_run(node_run["id"], candidates=snap, **extra_updates)

        def _run_candidate(index: int) -> None:
            cand_body = dict(base_body)
            if variants > 1 and isinstance(cand_body.get("model_seed"), int) and index > 0:
                cand_body["model_seed"] = (cand_body["model_seed"] + index) % 2_147_483_647

            sem = self.acquire_pool(pool)
            task_id: str | None = None
            task_data: dict[str, Any] | None = None
            try:
                if ctx.is_stopped():
                    with cand_lock:
                        candidates[index]["status"] = "cancelled"
                    return
                task_id = provider.submit_task(endpoint, cand_body)
                with cand_lock:
                    candidates[index]["taskId"] = task_id
                    candidates[index]["status"] = "running"
                    lead_tid = candidates[0].get("taskId") or task_id
                    updated = _persist_locked(status="running", taskId=lead_tid)
                self.emit_run_update(ctx.project_id, ctx.run_id, updated)

                def _on_prog(prog: int, st: str) -> None:
                    with cand_lock:
                        candidates[index]["progress"] = prog
                        candidates[index]["status"] = "queued" if st == "queued" else "running"
                        avg = round(sum(int(c.get("progress") or 0) for c in candidates) / len(candidates))
                        u = _persist_locked(progress=avg)
                    self.emit_run_update(ctx.project_id, ctx.run_id, u)

                task_data = self.poller.wait_for(provider, task_id, on_progress=_on_prog)
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)[:350]
                with cand_lock:
                    candidates[index]["status"] = "failed"
                    candidates[index]["error"] = err_msg
                    u = _persist_locked()
                self.emit_run_update(ctx.project_id, ctx.run_id, u)
                return
            finally:
                if sem is not None:
                    sem.release()

            if task_data is None or task_data.get("status") != "success":
                err_msg = str((task_data or {}).get("error_message") or "云端生成任务失败。")
                with cand_lock:
                    candidates[index]["status"] = "failed"
                    candidates[index]["error"] = err_msg
                    u = _persist_locked()
                self.emit_run_update(ctx.project_id, ctx.run_id, u)
                return

            try:
                asset, norm = download_output_for_node(
                    self.storage,
                    ntype,
                    provider,
                    ctx.project_id,
                    str(task_id),
                    task_data.get("output") or {},
                    meta,
                    None,
                )
                credits = float(task_data.get("credits_consumed") or 0.0)
                with cand_lock:
                    candidates[index]["status"] = "succeeded"
                    candidates[index]["progress"] = 100
                    candidates[index]["assetId"] = asset["id"]
                    candidates[index]["credits"] = credits
                    candidates[index]["normalizeMeta"] = norm
                    avg = round(sum(int(c.get("progress") or 0) for c in candidates) / len(candidates))
                    u = _persist_locked(progress=avg)
                self.emit_run_update(ctx.project_id, ctx.run_id, u)
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)[:350]
                with cand_lock:
                    candidates[index]["status"] = "failed"
                    candidates[index]["error"] = err_msg
                    u = _persist_locked()
                self.emit_run_update(ctx.project_id, ctx.run_id, u)

        if variants == 1:
            _run_candidate(0)
        else:
            futs = [self.candidate_executor.submit(_run_candidate, i) for i in range(variants)]
            for fut in futs:
                try:
                    fut.result()
                except Exception:  # noqa: BLE001
                    pass

        first_ok = next((c for c in candidates if c.get("status") == "succeeded"), None)
        total_actual = sum(float(c.get("credits") or 0.0) for c in candidates)
        if first_ok is None:
            if all(c.get("status") == "cancelled" for c in candidates):
                nr = self.storage.update_node_run(
                    node_run["id"],
                    status="cancelled",
                    candidates=candidates,
                    actualCredits=total_actual,
                )
            else:
                first_err = next((c.get("error") for c in candidates if c.get("error")), "生成失败。")
                nr = self.storage.update_node_run(
                    node_run["id"],
                    status="failed",
                    candidates=candidates,
                    actualCredits=total_actual,
                    error=first_err,
                )
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)
            return nr

        nr = self.storage.update_node_run(
            node_run["id"],
            status="succeeded",
            progress=100,
            candidates=candidates,
            selectedCandidateId=first_ok["candidateId"],
            localAssetId=first_ok["assetId"],
            taskId=first_ok["taskId"],
            actualCredits=total_actual,
            normalizeMeta=first_ok.get("normalizeMeta"),
        )
        self.emit_run_update(ctx.project_id, ctx.run_id, nr)
        return nr
