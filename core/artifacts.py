# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Immediate cloud artifact downloading, format sniffing, and managed asset persistence."""

from __future__ import annotations

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import Any, Callable

from ..providers.base import ServiceError, TripoProvider
from ..providers.constants import VIEWS, parse_part_names
from .catalog import NODE_CATALOG
from .graph import compose_normalize_meta
from .media import IMAGE_EXTENSIONS, sniff_file_extension
from .storage import CanvasStorage

EmitRunUpdate = Callable[[str, str | None, dict[str, Any] | None], None]


def download_multiview_result(
    storage: CanvasStorage,
    provider: TripoProvider,
    project_id: str,
    task_id: str,
    output: dict[str, Any],
    *,
    fallback_asset: dict[str, Any] | None = None,
    base_multiview_task_id: str | None = None,
    is_edit: bool = False,
) -> dict[str, Any]:
    """Download 4-view images (preserving unedited views on edit-multiview) and store as an asset."""
    views_obj = output.get("edit_multiview_image") or output.get("generate_multiview_image") or {}
    with TemporaryDirectory(prefix="canvas-mv-") as tmp:
        tmp_dir = Path(tmp)
        view_files: dict[str, Path] = {}
        for view in VIEWS:
            url = views_obj.get(f"{view}_view_url")
            if url:
                raw_path = tmp_dir / f"{view}.bin"
                provider.download_file(url, raw_path)
                ext = sniff_file_extension(raw_path, ".png")
                final_path = tmp_dir / f"{view}{ext}"
                raw_path.replace(final_path)
                view_files[view] = final_path
            elif is_edit and fallback_asset is not None:
                try:
                    orig = storage.resolve_asset_path(fallback_asset["id"], slot=view)
                    copied = tmp_dir / f"{view}{orig.suffix}"
                    shutil.copyfile(orig, copied)
                    view_files[view] = copied
                except ValueError:
                    pass
        if "front" not in view_files or (not is_edit and len(view_files) < 4):
            raise ServiceError("多视图产物未完整返回，请重试。")
        return storage.store_multiview_asset(
            view_files,
            project_id=project_id,
            name="多视图微调" if is_edit else "四视图",
            source_task_id=task_id,
            source_account_id=provider.account_id,
            base_multiview_task_id=base_multiview_task_id or task_id,
        )


def _fallback_model_extension(node_type: str, output_meta: dict[str, Any]) -> str:
    if node_type == "output" and output_meta.get("format"):
        return {
            "GLTF": ".glb",
            "FBX": ".fbx",
            "OBJ": ".obj",
            "USDZ": ".usdz",
            "STL": ".stl",
            "3MF": ".3mf",
        }.get(str(output_meta["format"]).upper(), ".glb")
    if output_meta.get("quad") and node_type in {"hd_model", "smart_mesh", "retopo"}:
        return ".fbx"
    return ".glb"


def download_output_for_node(
    storage: CanvasStorage,
    node_type: str,
    provider: TripoProvider,
    project_id: str,
    task_id: str,
    output: dict[str, Any],
    output_meta: dict[str, Any],
    parent_norm: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Download node output files immediately on task success and persist to managed storage."""
    if node_type == "multiview":
        is_edit = bool(output_meta.get("edited"))
        fallback_asset = (
            storage.find_asset(output_meta.get("sourceAssetId"))
            if is_edit and output_meta.get("sourceAssetId")
            else None
        )
        asset = download_multiview_result(
            storage,
            provider,
            project_id,
            task_id,
            output,
            fallback_asset=fallback_asset,
            base_multiview_task_id=str(output_meta.get("baseMultiviewTaskId") or task_id),
            is_edit=is_edit,
        )
        return asset, None

    if node_type == "generate_image":
        img_url = output.get("generated_image_url")
        if not img_url:
            raise ServiceError("图像任务已完成，但未返回图片链接。")
        with TemporaryDirectory(prefix="canvas-img-") as tmp:
            tmp_dir = Path(tmp)
            raw = tmp_dir / "image.bin"
            provider.download_file(img_url, raw)
            ext = sniff_file_extension(raw, ".png")
            if ext not in IMAGE_EXTENSIONS:
                ext = ".png"
            final = tmp_dir / f"image{ext}"
            raw.replace(final)
            asset = storage.store_asset_file(
                final,
                project_id=project_id,
                kind="image",
                name="生成图片",
                source_task_id=task_id,
                source_account_id=provider.account_id,
            )
        return asset, None

    model_url = output.get("model_url") or output.get("seg_model_url")
    if not model_url:
        raise ServiceError("云端任务已完成，但未返回模型文件地址。")

    composed_norm = compose_normalize_meta(
        parent_norm,
        output.get("normalize_scale"),
        output.get("normalize_translation"),
    )
    fmt_ext = _fallback_model_extension(node_type, output_meta)

    with TemporaryDirectory(prefix="canvas-model-") as tmp:
        tmp_dir = Path(tmp)
        raw_model = tmp_dir / "model.bin"
        provider.download_file(model_url, raw_model)
        ext = sniff_file_extension(raw_model, fmt_ext)
        final_model = tmp_dir / f"model{ext}"
        raw_model.replace(final_model)

        preview_file: Path | None = None
        extra_files: dict[str, Path] = {}
        for key in ("rendered_image_url", "uv_render_url", "mask_url"):
            p_url = output.get(key)
            if not p_url:
                continue
            try:
                p_raw = tmp_dir / f"{key}.bin"
                provider.download_file(p_url, p_raw)
                p_ext = sniff_file_extension(p_raw, ".webp" if key == "uv_render_url" else ".png")
                p_final = tmp_dir / f"{key}{p_ext}"
                p_raw.replace(p_final)
                if preview_file is None:
                    preview_file = p_final
                if key == "uv_render_url":
                    extra_files["uv_render"] = p_final
                elif key == "mask_url":
                    extra_files["mask"] = p_final
            except Exception:  # noqa: BLE001
                pass

        kind = "model"
        segment_task_id: str | None = None
        part_names: list[str] = []
        rig_type: str | None = None
        rig_model: str | None = None

        if node_type == "segment":
            kind = "parts_model"
            seg_mode = output_meta.get("segment_mode")
            if seg_mode in {"smart_image", "smart_model"}:
                # SmartSegment requires output.seg_task_id; parent smartsegment task_id is invalid for /mesh/complete.
                raw_seg_tid = output.get("seg_task_id")
                segment_task_id = str(raw_seg_tid) if raw_seg_tid else None
            else:
                segment_task_id = str(output.get("seg_task_id") or task_id)
            if isinstance(output.get("prompt"), str):
                part_names = parse_part_names(output["prompt"])
        elif node_type == "rig":
            kind = "rigged_model"
            rig_type = output_meta.get("rigType")
            rig_model = output_meta.get("rigModel")
        elif node_type == "output":
            kind = "export"

        asset = storage.store_asset_file(
            final_model,
            project_id=project_id,
            kind=kind,
            name=NODE_CATALOG[node_type]["label"],
            preview_src_path=preview_file,
            extra_files=extra_files,
            source_task_id=task_id,
            source_account_id=provider.account_id,
            segment_task_id=segment_task_id,
            rig_type=rig_type,
            rig_model=rig_model,
            part_names=part_names,
            normalize_meta=composed_norm,
        )
        return asset, composed_norm


def persist_task_success(
    storage: CanvasStorage,
    emit_run_update: EmitRunUpdate,
    node_run: dict[str, Any],
    task_id: str,
    task_data: dict[str, Any],
    provider: TripoProvider,
    output_meta: dict[str, Any],
    parent_norm: dict[str, Any] | None,
    *,
    override_credits: float | None = None,
) -> dict[str, Any]:
    """Download completed task artifacts, update node_run to succeeded, and emit run_update."""
    nrid = node_run["id"]
    project_id = node_run["projectId"]
    run_id = node_run["runId"]
    ntype = node_run["nodeType"]

    actual = override_credits if override_credits is not None else float(task_data.get("credits_consumed") or 0.0)
    nr = storage.update_node_run(nrid, status="downloading", progress=100, actualCredits=actual)
    emit_run_update(project_id, run_id, nr)

    asset, composed_norm = download_output_for_node(
        storage,
        ntype,
        provider,
        project_id,
        task_id,
        task_data.get("output") or {},
        output_meta,
        parent_norm,
    )
    merged_meta = dict(output_meta)
    merged_meta["taskId"] = task_id
    if ntype == "rig":
        # Drop internal recovery-only request payloads once rig finishes
        merged_meta.pop("preparedRigBody", None)
        merged_meta.pop("retargetBody", None)
    if asset.get("partNames"):
        merged_meta["partNames"] = asset["partNames"]
    if asset.get("segmentTaskId"):
        merged_meta["segmentTaskId"] = asset["segmentTaskId"]
    if asset.get("baseMultiviewTaskId"):
        merged_meta["baseMultiviewTaskId"] = asset["baseMultiviewTaskId"]

    nr = storage.update_node_run(
        nrid,
        status="succeeded",
        progress=100,
        localAssetId=asset["id"],
        actualCredits=actual,
        normalizeMeta=composed_norm,
        outputMeta=merged_meta,
    )
    emit_run_update(project_id, run_id, nr)
    return nr
