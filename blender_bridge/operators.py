# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Blender operators, file dialogs, top-right 3D Viewport header launcher, and load_pre hook."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sqlite3

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from ..core.media import IMAGE_EXTENSIONS, UPLOAD_MODEL_EXTENSIONS
from ..nexus_web import WebOperationError
from .drop_controls import cancel_active_stretch
from .node_editor import get_carrier
from .runtime_host import PLUGIN_ID, WINDOW_KEY, CanvasHost
from .scene_io import import_asset_to_scene

_active_host: CanvasHost | None = None


def set_host(host: CanvasHost | None) -> None:
    global _active_host
    _active_host = host


def get_host() -> CanvasHost | None:
    return _active_host


def _require_host() -> CanvasHost:
    if _active_host is None:
        raise RuntimeError("Nexus Tripo Canvas 扩展尚未初始化。")
    return _active_host


class NEXUS_TRIPO_CANVAS_OT_open_window(bpy.types.Operator):
    """Open, restore, or close the Nexus Tripo Canvas floating window."""

    bl_idname = "nexus_tripo_canvas.open_window"
    bl_label = "打开 / 关闭 Tripo 画布"
    bl_description = "打开、恢复或关闭 Nexus Tripo Canvas 节点式 AI 3D 画布"

    sidebar_feedback: BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        del context
        if _active_host is not None and properties.sidebar_feedback:
            opening = _active_host.get_opening()
            if opening.failed:
                return opening.message
        return cls.bl_description

    def execute(self, context):
        host = _require_host()
        opening = host.get_opening()
        interactive = self.sidebar_feedback and context.window and context.area and context.region
        if opening.cancel_queued():
            return {"FINISHED"}
        retry = interactive and opening.failed
        opening.clear()
        operation = "close"
        try:
            plugin = host.get_plugin()
            # If the window was temporarily hidden for viewport placement, restore it cleanly
            if plugin.is_window_hidden(WINDOW_KEY):
                if host.placer is not None:
                    host.placer.cancel()
                plugin.show_window(WINDOW_KEY)
                return {"FINISHED"}

            # If currently embedded in a Node Editor area, switch cleanly to the 3D View floating window
            was_editor_mode = host.window_mode == "editor"
            if was_editor_mode:
                get_carrier().suppress_live_editors()

            closed = plugin.close_window(WINDOW_KEY)
            if not closed.ok:
                detail = closed.message or "关闭画布窗口失败"
                if closed.hint:
                    detail = f"{detail}（{closed.hint}）"
                self.report({"ERROR"}, detail)
                return {"CANCELLED"}
            if host.placer is not None:
                host.placer.cancel()
            host.window_mode = "floating"
            if closed.closed and not retry and not was_editor_mode:
                return {"FINISHED"}

            if context.window and context.area and context.area.type == "VIEW_3D":
                host.owner_view3d = (
                    context.window.as_pointer(),
                    context.area.spaces.active.as_pointer(),
                )

            operation = "open"
            if interactive:
                opening.start(context, lambda: host.open_page(plugin), plugin.browser(WINDOW_KEY))
                return {"FINISHED"}
            result = host.open_page(plugin)
        except WebOperationError as exc:
            detail = exc.info.message or f"窗口操作（{operation}）失败"
            if exc.info.hint:
                detail = f"{detail}（{exc.info.hint}）"
            self.report({"ERROR"}, detail)
            return {"CANCELLED"}
        if not result.ok:
            detail = result.message or "打开画布窗口失败"
            if result.hint:
                detail = f"{detail}（{result.hint}）"
            self.report({"ERROR"}, detail)
            return {"CANCELLED"}
        return {"FINISHED"}


class NEXUS_TRIPO_CANVAS_OT_restore_window(bpy.types.Operator):
    """Restore the hidden Nexus Tripo Canvas window without reopening or reloading it."""

    bl_idname = "nexus_tripo_canvas.restore_window"
    bl_label = "恢复 Tripo 画布"
    bl_description = "无损恢复暂时隐藏的 Nexus Tripo Canvas 画布窗口"

    def execute(self, context):
        del context
        host = _require_host()
        if host.placer is not None:
            host.placer.cancel()
        if host.plugin is not None and not host.plugin.disposed and host.plugin.is_window_hidden(WINDOW_KEY):
            host.plugin.show_window(WINDOW_KEY)
        return {"FINISHED"}


class NEXUS_TRIPO_CANVAS_OT_pick_file(bpy.types.Operator, ImportHelper):
    """Native Blender file picker supporting images and >64 MiB 3D model files up to 150 MB."""

    bl_idname = "nexus_tripo_canvas.pick_file"
    bl_label = "选择本机素材文件"
    filename_ext = ""
    filter_glob: StringProperty(
        default="*.glb;*.gltf;*.fbx;*.obj;*.stl;*.png;*.jpg;*.jpeg;*.webp",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    request_id: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    project_id: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    media_kind: StringProperty(default="all", options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        if self.media_kind == "image":
            self.filter_glob = "*.png;*.jpg;*.jpeg;*.webp"
        elif self.media_kind == "model":
            self.filter_glob = "*.glb;*.gltf;*.fbx;*.obj;*.stl"
        else:
            self.filter_glob = "*.glb;*.gltf;*.fbx;*.obj;*.stl;*.png;*.jpg;*.jpeg;*.webp"
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        del context
        host = _require_host()
        try:
            path = Path(self.filepath)
            if not path.is_file():
                raise ValueError("所选文件不存在。")
            suffix = path.suffix.lower()
            is_image = suffix in IMAGE_EXTENSIONS
            is_model = suffix in UPLOAD_MODEL_EXTENSIONS
            if self.media_kind == "image" and not is_image:
                raise ValueError("请选择 PNG、JPEG 或 WebP 图片。")
            if self.media_kind == "model" and not is_model:
                raise ValueError("请选择 GLB、glTF、FBX、OBJ 或 STL 模型文件。")
            if not is_image and not is_model:
                raise ValueError("仅支持 PNG/JPEG/WebP 图片或 GLB/glTF/FBX/OBJ/STL 模型。")
            size = path.stat().st_size
            max_mb = 20 if is_image else 150
            if size <= 0 or size > max_mb * 1024 * 1024:
                raise ValueError(f"文件大小须大于 0 且不超过 {max_mb} MB。")
            asset = host.get_storage().store_asset_file(
                path,
                project_id=self.project_id or None,
                kind="image" if is_image else "model",
                name=path.stem[:100],
            )
            host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_picked",
                {"requestId": self.request_id, "ok": True, "cancelled": False, "asset": asset},
            )
            return {"FINISHED"}
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_picked",
                {"requestId": self.request_id, "ok": False, "cancelled": False, "error": str(exc)[:350]},
            )
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    def cancel(self, context):
        del context
        if _active_host is not None:
            _active_host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_picked",
                {"requestId": self.request_id, "ok": True, "cancelled": True},
            )


class NEXUS_TRIPO_CANVAS_OT_save_asset(bpy.types.Operator, ExportHelper):
    """Native Blender file-save dialog for exporting local generated/converted assets (including 3MF/USDZ)."""

    bl_idname = "nexus_tripo_canvas.save_asset"
    bl_label = "保存资产到本机"
    filename_ext = ""
    use_filter_folder = False
    asset_id: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        del context
        host = _require_host()
        try:
            src_path = host.get_storage().resolve_asset_path(self.asset_id, slot="main")
            dst_path = Path(self.filepath)
            if not dst_path.suffix and src_path.suffix:
                dst_path = dst_path.with_suffix(src_path.suffix)
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            if src_path.resolve() != dst_path.resolve():
                shutil.copyfile(src_path, dst_path)
            host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_saved",
                {"ok": True, "cancelled": False, "assetId": self.asset_id, "fileName": dst_path.name},
            )
            return {"FINISHED"}
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_saved",
                {"ok": False, "cancelled": False, "assetId": self.asset_id, "error": str(exc)[:350]},
            )
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    def cancel(self, context):
        del context
        if _active_host is not None:
            _active_host.enqueue_event(
                f"plugin.{PLUGIN_ID}.file_saved",
                {"ok": True, "cancelled": True, "assetId": self.asset_id},
            )


class NEXUS_TRIPO_CANVAS_OT_import_asset(bpy.types.Operator):
    """Import a Canvas model or image board into the scene as a single undoable Blender action."""

    bl_idname = "nexus_tripo_canvas.import_asset"
    bl_label = "导入 Tripo 画布资产"
    bl_options = {"INTERNAL", "UNDO"}

    asset_id: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    restore_transform: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        host = _require_host()
        host._last_import_result = None
        host._last_import_error = None
        try:
            host._last_import_result = import_asset_to_scene(
                context,
                host.get_storage(),
                self.asset_id,
                restore_transform=bool(self.restore_transform),
            )
            return {"FINISHED"}
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            host._last_import_error = str(exc)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class NEXUS_TRIPO_CANVAS_OT_place_asset(bpy.types.Operator):
    """Place a Canvas model or image board at the chosen 3D Viewport destination with one-step undo."""

    bl_idname = "nexus_tripo_canvas.place_asset"
    bl_label = "放置 Tripo 画布资产"
    bl_options = {"INTERNAL", "UNDO"}

    asset_id: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    destination_json: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        host = _require_host()
        placer = host.get_placer()
        placer._last_result = None
        placer._last_error = None
        try:
            dest = json.loads(self.destination_json) if self.destination_json else None
            if not isinstance(dest, dict):
                raise ValueError("缺少有效的放置目标位置。")
            placer._last_result = import_asset_to_scene(
                context,
                host.get_storage(),
                self.asset_id,
                destination=dest,
            )
            return {"FINISHED"}
        except (OSError, ValueError, RuntimeError, sqlite3.Error, json.JSONDecodeError) as exc:
            placer._last_error = str(exc)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class NEXUS_TRIPO_CANVAS_OT_place_input(bpy.types.Operator):
    """Intercept scroll wheel / trackpad rotation during click-to-place while passing navigation/cancel through."""

    bl_idname = "nexus_tripo_canvas.place_input"
    bl_label = "放置资产旋转控制"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        del event
        host = _active_host
        if host is None or host.placer is None or not host.placer.is_active:
            return {"CANCELLED"}
        self._placer = host.placer
        self._placer.observer = self
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        del context
        placer = getattr(self, "_placer", None)
        if placer is None or placer.observer is not self or not placer.is_active:
            return {"FINISHED", "PASS_THROUGH"}
        if placer.wheel(event):
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


def draw_header(self, context) -> None:
    """Top-right 3D Viewport header launcher matching Nexus Tripo & Nexus Comfy (NO N-panel tab)."""
    del context
    if _active_host is None:
        return
    icons = _active_host.icons
    if icons is not None and "canvas" in icons:
        self.layout.operator(
            NEXUS_TRIPO_CANVAS_OT_open_window.bl_idname,
            text="",
            icon_value=icons["canvas"].icon_id,
        )
    else:
        self.layout.operator(
            NEXUS_TRIPO_CANVAS_OT_open_window.bl_idname,
            text="",
            icon="NODETREE",
        )
    if _active_host.is_window_hidden():
        self.layout.operator(
            NEXUS_TRIPO_CANVAS_OT_restore_window.bl_idname,
            text="恢复画布",
            icon="HIDE_OFF",
        )


@persistent
def before_history(_unused) -> None:
    cancel_active_stretch()
    if _active_host is not None and _active_host.placer is not None:
        _active_host.placer.cancel()


@persistent
def before_file_load(_unused) -> None:
    cancel_active_stretch()
    if _active_host is None:
        return
    if _active_host.opening is not None:
        _active_host.opening.clear()
    if _active_host.placer is not None:
        _active_host.placer.close()
    get_carrier().on_file_load()


OPERATOR_CLASSES = (
    NEXUS_TRIPO_CANVAS_OT_open_window,
    NEXUS_TRIPO_CANVAS_OT_restore_window,
    NEXUS_TRIPO_CANVAS_OT_pick_file,
    NEXUS_TRIPO_CANVAS_OT_save_asset,
    NEXUS_TRIPO_CANVAS_OT_import_asset,
    NEXUS_TRIPO_CANVAS_OT_place_asset,
    NEXUS_TRIPO_CANVAS_OT_place_input,
)
