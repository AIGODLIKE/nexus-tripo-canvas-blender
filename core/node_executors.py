# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Per-stage node executors for all 13 workflow node types."""

from __future__ import annotations

from typing import Any

from ..providers.base import ServiceError, TripoProvider
from ..providers.constants import SMART_UV_MAX_TRIANGLES, VIEWS
from ..providers.contracts import build_multiview_inputs_payload, validate_and_build_node
from .artifacts import persist_task_success
from .exec_runtime import (
    POOL_LIMITS,
    ActiveRunContext,
    EmitRunUpdate,
    ExecutionRuntime,
    can_reuse_source_task,
    is_external_model_lineage,
)
from .graph import compose_normalize_meta
from .media import equivalent_triangles, inspect_model_faces

__all__ = [
    "POOL_LIMITS",
    "ActiveRunContext",
    "EmitRunUpdate",
    "NodeExecutionEngine",
    "can_reuse_source_task",
    "is_external_model_lineage",
]


class NodeExecutionEngine(ExecutionRuntime):
    """Dispatches and executes individual DAG node types using ExecutionRuntime primitives."""

    def execute_single_node(
        self,
        ctx: ActiveRunContext,
        node: dict[str, Any],
        node_run: dict[str, Any],
        incoming_edges: list[dict[str, Any]],
        completed: dict[str, dict[str, Any]],
        provider: TripoProvider | None,
    ) -> dict[str, Any]:
        nrid = node_run["id"]
        project_id = ctx.project_id
        run_id = ctx.run_id
        ntype = node["type"]
        params = dict(node.get("params") or {})
        project = self.storage.get_project(project_id)
        upstream = self.collect_upstream_by_port(incoming_edges, completed, project)

        with self.storage.node_run_lock(nrid, blocking=True):
            try:
                spec = validate_and_build_node(ntype, params, connected_inputs=upstream, for_quote=False)
                if ntype in {"upload", "blender_scene"}:
                    return self.execute_input_node(ctx, params, node_run, spec, provider)
                if ntype == "output":
                    return self.execute_output_node(ctx, params, node_run, upstream, spec, provider)
                if provider is None:
                    raise ValueError("请先配置 Tripo API 密钥。")
                if ntype in {"generate_image", "smart_mesh"}:
                    return self.execute_multi_candidate_node(ctx, ntype, node_run, upstream, spec, provider)
                if ntype == "multiview":
                    return self.execute_multiview_node(ctx, node_run, upstream, provider)
                if ntype == "hd_model":
                    return self.execute_hd_model_node(ctx, node_run, upstream, spec, provider)
                if ntype == "segment":
                    return self.execute_segment_node(ctx, node_run, upstream, spec, provider)
                if ntype == "complete":
                    return self.execute_complete_node(ctx, node_run, upstream, spec, provider)
                if ntype == "retopo":
                    return self.execute_retopo_node(ctx, node_run, upstream, spec, provider)
                if ntype == "smart_uv":
                    return self.execute_smart_uv_node(ctx, node_run, upstream, spec, provider)
                if ntype == "texture":
                    return self.execute_texture_node(ctx, node_run, upstream, spec, provider, project["graph"])
                if ntype == "rig":
                    return self.execute_rig_node(ctx, node_run, upstream, spec, provider)
                raise ValueError(f"未实现的节点类型：{ntype}。")
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)[:350]
                nr = self.storage.update_node_run(nrid, status="failed", error=err_msg)
                self.emit_run_update(project_id, run_id, nr)
                return nr

    def execute_input_node(
        self,
        ctx: ActiveRunContext,
        params: dict[str, Any],
        node_run: dict[str, Any],
        spec: dict[str, Any],
        provider: TripoProvider | None,
    ) -> dict[str, Any]:
        asset_id = params.get("assetId")
        if not isinstance(asset_id, str) or not asset_id:
            raise ValueError("输入节点尚未关联本地素材文件。")
        asset = self.storage.get_asset(asset_id)
        norm_meta = asset.get("normalizeMeta")
        task_id = asset.get("sourceTaskId")

        can_reuse = provider is not None and can_reuse_source_task(asset, provider)
        if spec["endpoint"] == "/models/import" and not can_reuse:
            if provider is None:
                raise ValueError("执行云端导入归一化前请先配置 Tripo API 密钥。")
            sem = self.acquire_pool("postprocess")
            try:
                if ctx.is_stopped():
                    nr = self.storage.update_node_run(node_run["id"], status="cancelled")
                    self.emit_run_update(ctx.project_id, ctx.run_id, nr)
                    return nr
                token = self.upload_cached(provider, asset_id, ctx)
                task_id = provider.import_model(token)
                nr = self.storage.update_node_run(
                    node_run["id"],
                    taskId=task_id,
                    status="running",
                    stage="import",
                    localAssetId=asset_id,
                )
                self.emit_run_update(ctx.project_id, ctx.run_id, nr)

                def _on_prog(prog: int, st: str) -> None:
                    updated = self.storage.update_node_run(
                        node_run["id"],
                        progress=prog,
                        status="queued" if st == "queued" else "running",
                    )
                    self.emit_run_update(ctx.project_id, ctx.run_id, updated)

                task_data = self.poller.wait_for(provider, task_id, on_progress=_on_prog)
                if task_data.get("status") != "success":
                    raise ServiceError(str(task_data.get("error_message") or "云端模型导入归一化失败。"))
                output = task_data.get("output") or {}
                norm_meta = compose_normalize_meta(
                    norm_meta,
                    output.get("normalize_scale"),
                    output.get("normalize_translation"),
                )
                self.storage.update_asset(
                    asset_id,
                    sourceTaskId=task_id,
                    sourceAccountId=provider.account_id,
                    normalizeMeta=norm_meta,
                )
            finally:
                if sem is not None:
                    sem.release()

        nr = self.storage.update_node_run(
            node_run["id"],
            status="succeeded",
            progress=100,
            taskId=task_id if can_reuse or spec["endpoint"] == "/models/import" else None,
            localAssetId=asset_id,
            normalizeMeta=norm_meta,
            actualCredits=0,
        )
        self.emit_run_update(ctx.project_id, ctx.run_id, nr)
        return nr

    def execute_output_node(
        self,
        ctx: ActiveRunContext,
        params: dict[str, Any],
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider | None,
    ) -> dict[str, Any]:
        in_list = upstream.get("in") or []
        if not in_list or not in_list[0].get("asset"):
            raise ValueError("输出节点缺少有效的上游产物。")
        entry = in_list[0]
        asset = entry["asset"]
        parent_norm = self.parent_normalize_meta(entry)
        output_mode = spec["meta"]["output_mode"]

        if output_mode != "convert_export":
            nr = self.storage.update_node_run(
                node_run["id"],
                status="succeeded",
                progress=100,
                localAssetId=asset["id"],
                normalizeMeta=parent_norm,
                outputMeta={"outputMode": output_mode, "restoreTransform": bool(params.get("restore_transform"))},
                actualCredits=0,
            )
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)
            return nr

        if asset.get("kind") == "image":
            raise ValueError("云端格式转换导出仅支持三维模型，图片请直接导入 Blender 或保存到本机。")
        if provider is None:
            raise ValueError("执行格式转换导出前请先配置 Tripo API 密钥。")
        body = dict(spec["body"])
        body["input"] = self.resolve_model_input_ref(provider, entry, ctx)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="postprocess",
            endpoint="/models/convert",
            body=body,
            output_meta={"format": spec["meta"]["effective_format"], "outputMode": "convert_export"},
            parent_norm=parent_norm,
        )

    def execute_multiview_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        img_entries = upstream.get("image") or []
        if not img_entries or not img_entries[0].get("asset"):
            raise ValueError("多视图生成节点缺少参考图输入。")
        token = self.upload_cached(provider, img_entries[0]["asset"]["id"], ctx)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="image",
            endpoint="/generation/image-to-multiview",
            body={"input": token},
            output_meta={"mode": "image_to_multiview"},
            parent_norm=None,
        )

    def execute_hd_model_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        body = dict(spec["body"])
        self.attach_3d_generation_inputs(body, upstream, provider, ctx)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="h_series",
            endpoint=str(spec["endpoint"]),
            body=body,
            output_meta=dict(spec["meta"]),
            parent_norm=None,
        )

    def execute_segment_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        seg_mode = spec["meta"]["segment_mode"]
        body = dict(spec["body"])
        parent_norm: dict[str, Any] | None = None

        if seg_mode == "smart_image":
            img_entries = upstream.get("image") or []
            if not img_entries or not img_entries[0].get("asset"):
                raise ValueError("从图片智能拆分缺少输入图片。")
            body["input"] = self.upload_cached(provider, img_entries[0]["asset"]["id"], ctx)
        elif seg_mode == "smart_model":
            model_entries = upstream.get("model") or []
            if not model_entries or not model_entries[0].get("asset"):
                raise ValueError("智能拆分模型缺少三维模型输入。")
            entry = model_entries[0]
            parent_norm = self.parent_normalize_meta(entry)
            path = self.storage.resolve_asset_path(entry["asset"]["id"])
            if path.suffix.lower() != ".glb":
                raise ValueError("智能拆分模型（smartsegment）仅接受 GLB 格式模型。")
            body["input"] = self.resolve_model_input_ref(provider, entry, ctx)
        else:
            model_entries = upstream.get("model") or []
            if not model_entries or not model_entries[0].get("asset"):
                raise ValueError("语义拆分缺少三维模型输入。")
            entry = model_entries[0]
            parent_norm = self.parent_normalize_meta(entry)
            body["input"] = self.resolve_model_input_ref(provider, entry, ctx)
            img_entries = upstream.get("image") or []
            if img_entries and img_entries[0].get("asset"):
                body["ref_image"] = self.upload_cached(provider, img_entries[0]["asset"]["id"], ctx)
                body.pop("segmentation_granularity", None)
                body.pop("split_by_connectivity", None)

        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="mesh_ops",
            endpoint=str(spec["endpoint"]),
            body=body,
            output_meta=dict(spec["meta"]),
            parent_norm=parent_norm,
        )

    def execute_complete_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        entries = upstream.get("parts_model") or []
        if not entries or not entries[0].get("asset"):
            raise ValueError("部件补全缺少来自「部件拆分」的分部件模型。")
        entry = entries[0]
        asset = entry["asset"]
        if not can_reuse_source_task(asset, provider, entry.get("nodeRun")):
            raise ValueError("上游拆分模型由其他 API 密钥或站点生成，无法直接补全，请重新运行拆分节点。")
        seg_task_id = asset.get("segmentTaskId")
        if not seg_task_id:
            raise ValueError("上游分部件模型缺少分割任务编号（segment_task_id），无法执行部件补全。")
        body = dict(spec["body"])
        body["input"] = str(seg_task_id)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="mesh_ops",
            endpoint="/mesh/complete",
            body=body,
            output_meta=dict(spec["meta"]),
            parent_norm=self.parent_normalize_meta(entry),
        )

    def execute_retopo_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        entries = upstream.get("model") or []
        if not entries or not entries[0].get("asset"):
            raise ValueError("重拓扑节点缺少三维模型输入。")
        entry = entries[0]
        body = dict(spec["body"])
        body["input"] = self.resolve_model_input_ref(provider, entry, ctx)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="mesh_ops",
            endpoint="/mesh/decimate",
            body=body,
            output_meta=dict(spec["meta"]),
            parent_norm=self.parent_normalize_meta(entry),
        )

    def execute_smart_uv_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        entries = upstream.get("model") or []
        if not entries or not entries[0].get("asset"):
            raise ValueError("智能 UV 节点缺少三维模型输入。")
        entry = entries[0]
        asset = entry["asset"]
        eq_tris = equivalent_triangles(asset.get("triCount", 0), asset.get("quadCount", 0))
        if eq_tris <= 0:
            path = self.storage.resolve_asset_path(asset["id"])
            info = inspect_model_faces(path)
            if info.get("known"):
                eq_tris = int(info["equivalent_triangles"])
                self.storage.update_asset(
                    asset["id"],
                    triCount=int(info["tri_count"]),
                    quadCount=int(info["quad_count"]),
                )
            else:
                up_meta = (entry.get("nodeRun") or {}).get("outputMeta") or {}
                if type(up_meta.get("face_limit")) is int:
                    fl = int(up_meta["face_limit"])
                    eq_tris = fl * 2 if up_meta.get("quad") else fl
        if eq_tris > SMART_UV_MAX_TRIANGLES:
            raise ValueError(
                f"输入模型等效三角面数为 {eq_tris:,}，超过智能 UV 上限 {SMART_UV_MAX_TRIANGLES:,}（四边面按 2 计），"
                "已拦截提交，请先接入「重拓扑」节点降低面数。"
            )
        body = dict(spec["body"])
        body["input"] = self.resolve_model_input_ref(provider, entry, ctx)
        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="mesh_ops",
            endpoint="/mesh/uv",
            body=body,
            output_meta={},
            parent_norm=self.parent_normalize_meta(entry),
        )

    def execute_texture_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
        graph: dict[str, Any],
    ) -> dict[str, Any]:
        model_entries = upstream.get("model") or []
        if not model_entries or not model_entries[0].get("asset"):
            raise ValueError("纹理与 PBR 节点缺少三维模型输入。")
        entry = model_entries[0]
        asset = entry["asset"]
        upstream_nr = entry.get("nodeRun") or {}
        body = dict(spec["body"])
        prompt_mode = spec["meta"]["prompt_mode"]
        img_entries = upstream.get("image") or []
        mv_entries = upstream.get("multiview") or []

        # External / Blender-imported models (including through retopo/UV) lack an original Tripo generation image.
        is_external_model = (
            not can_reuse_source_task(asset, provider, upstream_nr)
            or entry.get("srcType") in {"upload", "blender_scene"}
            or upstream_nr.get("nodeType") in {"upload", "blender_scene"}
            or bool(self.parent_normalize_meta(entry))
            or is_external_model_lineage(graph, str(entry.get("srcNode") or ""))
        )
        has_guide = bool(
            (body.get("texture_prompt") or {}).get("text")
            or (img_entries and img_entries[0].get("asset"))
            or (mv_entries and mv_entries[0].get("asset"))
        )
        if is_external_model and not has_guide:
            raise ValueError("对外部或 Blender 导入的模型生成纹理时，请填写贴图描述或连入参考图。")

        body["input"] = self.resolve_model_input_ref(provider, entry, ctx)

        if prompt_mode == "text_with_style" and img_entries and img_entries[0].get("asset"):
            style_token = self.upload_cached(provider, img_entries[0]["asset"]["id"], ctx)
            tp = dict(body.get("texture_prompt") or {})
            tp["style_image"] = {"file_token": style_token}
            body["texture_prompt"] = tp
        elif prompt_mode == "image" and img_entries and img_entries[0].get("asset"):
            guide_token = self.upload_cached(provider, img_entries[0]["asset"]["id"], ctx)
            body["texture_prompt"] = {"image": {"file_token": guide_token}}
        elif prompt_mode == "images" and mv_entries and mv_entries[0].get("asset"):
            mv_asset = mv_entries[0]["asset"]
            view_tokens: dict[str, str] = {}
            for view in VIEWS:
                if view in (mv_asset.get("extraFiles") or {}):
                    view_tokens[view] = self.upload_cached(provider, mv_asset["id"], ctx, slot=view)
            body["texture_prompt"] = {"images": build_multiview_inputs_payload(view_tokens=view_tokens)}

        body.pop("compress", None)

        return self.run_standard_cloud_task(
            ctx,
            node_run,
            provider,
            pool="postprocess",
            endpoint="/models/texture",
            body=body,
            output_meta=dict(spec["meta"]),
            parent_norm=self.parent_normalize_meta(entry),
        )

    def execute_rig_node(
        self,
        ctx: ActiveRunContext,
        node_run: dict[str, Any],
        upstream: dict[str, list[dict[str, Any]]],
        spec: dict[str, Any],
        provider: TripoProvider,
    ) -> dict[str, Any]:
        model_entries = upstream.get("model") or []
        if not model_entries or not model_entries[0].get("asset"):
            raise ValueError("骨骼绑定节点缺少三维模型输入。")
        entry = model_entries[0]
        asset = entry["asset"]
        if not can_reuse_source_task(asset, provider, entry.get("nodeRun")):
            local_path = self.storage.resolve_asset_path(asset["id"])
            if local_path.suffix.lower() == ".gltf":
                raise ValueError("骨骼绑定不支持 .gltf 文件，请改用 .glb、.fbx、.obj 或 .stl 模型。")

        parent_norm = self.parent_normalize_meta(entry)
        model_ref = self.resolve_model_input_ref(provider, entry, ctx)

        rig_body = dict(spec["body"])
        rig_body["input"] = model_ref
        retarget_body = spec["meta"].get("retarget_body")
        output_meta = {
            "rigType": spec["meta"]["rig_type"],
            "rigModel": spec["meta"]["rig_model"],
            "preparedRigBody": rig_body,
            "retargetBody": retarget_body,
        }

        sem = self.acquire_pool("animation")
        try:
            if ctx.is_stopped():
                nr = self.storage.update_node_run(node_run["id"], status="cancelled")
                self.emit_run_update(ctx.project_id, ctx.run_id, nr)
                return nr
            check_tid = provider.submit_task("/animations/rig-check", {"input": model_ref})
            nr = self.storage.update_node_run(
                node_run["id"],
                precheckTaskId=check_tid,
                status="checking",
                stage="rig_check",
                progress=5,
                normalizeMeta=parent_norm,
                outputMeta=output_meta,
            )
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)

            check_data = self.poller.wait_for(provider, check_tid)
            if check_data.get("status") != "success":
                raise ServiceError(str(check_data.get("error_message") or "云端绑定前检查失败，未发起付费绑骨。"))
            if (check_data.get("output") or {}).get("riggable") is not True:
                raise ValueError("该模型未通过绑定前检查（不可绑骨），已取消提交且未消耗积分。")

            if ctx.is_stopped():
                nr = self.storage.update_node_run(node_run["id"], status="cancelled")
                self.emit_run_update(ctx.project_id, ctx.run_id, nr)
                return nr

            rig_tid = provider.submit_task("/animations/rig", rig_body)
            nr = self.storage.update_node_run(
                node_run["id"],
                taskId=rig_tid,
                status="running",
                stage="rig",
                progress=15,
            )
            self.emit_run_update(ctx.project_id, ctx.run_id, nr)

            return self.finish_rig_after_submit(nr, provider, output_meta, parent_norm, stop_ctx=ctx)
        finally:
            if sem is not None:
                sem.release()

    def finish_rig_after_submit(
        self,
        node_run: dict[str, Any],
        provider: TripoProvider,
        output_meta: dict[str, Any],
        parent_norm: dict[str, Any] | None,
        *,
        stop_ctx: ActiveRunContext | None = None,
    ) -> dict[str, Any]:
        nrid = node_run["id"]
        project_id = node_run["projectId"]
        run_id = node_run["runId"]
        rig_tid = str(node_run["taskId"])
        retarget_spec = output_meta.get("retargetBody")

        def _on_rig_prog(prog: int, st: str) -> None:
            scaled = int(15 + prog * (0.55 if retarget_spec else 0.85))
            u = self.storage.update_node_run(
                nrid,
                progress=min(99, scaled),
                status="queued" if st == "queued" else "running",
            )
            self.emit_run_update(project_id, run_id, u)

        rig_data = self.poller.wait_for(provider, rig_tid, on_progress=_on_rig_prog)
        if rig_data.get("status") != "success":
            raise ServiceError(str(rig_data.get("error_message") or "骨骼绑定任务失败。"))

        rig_credits = float(rig_data.get("credits_consumed") or 25.0)
        rig_out = rig_data.get("output") or {}
        norm_after_rig = compose_normalize_meta(
            parent_norm,
            rig_out.get("normalize_scale"),
            rig_out.get("normalize_translation"),
        )

        # If user requested stop while rig was running, preserve the paid rigged model without spending +10 on retarget
        if isinstance(retarget_spec, dict) and not (stop_ctx and stop_ctx.is_stopped()):
            rt_body = dict(retarget_spec)
            rt_body["input"] = rig_tid
            rt_tid = provider.submit_task("/animations/retarget", rt_body)
            nr = self.storage.update_node_run(
                nrid,
                retargetTaskId=rt_tid,
                status="retargeting",
                stage="retarget",
                progress=72,
                actualCredits=rig_credits,
                normalizeMeta=norm_after_rig,
            )
            self.emit_run_update(project_id, run_id, nr)
            return self.finish_retarget_task(
                nr,
                rt_tid,
                provider,
                output_meta,
                norm_after_rig,
                prior_credits=rig_credits,
            )

        return persist_task_success(
            self.storage,
            self.emit_run_update,
            node_run,
            rig_tid,
            rig_data,
            provider,
            output_meta,
            parent_norm,
        )

    def finish_retarget_task(
        self,
        node_run: dict[str, Any],
        retarget_tid: str,
        provider: TripoProvider,
        output_meta: dict[str, Any],
        parent_norm: dict[str, Any] | None,
        *,
        prior_credits: float | None = None,
    ) -> dict[str, Any]:
        nrid = node_run["id"]
        project_id = node_run["projectId"]
        run_id = node_run["runId"]

        def _on_rt_prog(prog: int, st: str) -> None:
            del st
            scaled = int(72 + prog * 0.28)
            u = self.storage.update_node_run(nrid, progress=min(99, scaled), status="retargeting")
            self.emit_run_update(project_id, run_id, u)

        rt_data = self.poller.wait_for(provider, retarget_tid, on_progress=_on_rt_prog)
        if rt_data.get("status") != "success":
            raise ServiceError(str(rt_data.get("error_message") or "动作迁移任务失败。"))

        base_credits = prior_credits if prior_credits is not None else float(node_run.get("actualCredits") or 25.0)
        rt_credits = float(rt_data.get("credits_consumed") or 10.0)
        return persist_task_success(
            self.storage,
            self.emit_run_update,
            node_run,
            retarget_tid,
            rt_data,
            provider,
            output_meta,
            parent_norm,
            override_credits=base_credits + rt_credits,
        )
