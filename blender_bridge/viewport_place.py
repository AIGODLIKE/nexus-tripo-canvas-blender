# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Click-to-place into Blender's 3D Viewport with live 3D model/board preview, wheel rotation, and undo."""

from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from ..core.media import BLENDER_IMPORTABLE_MODEL_EXTENSIONS, write_placeholder_png
from ..core.storage import CanvasStorage
from .drop_preview import DropPreview


def _resolve_view3d_target(target):
    """Resolve transient Nexus WebDragTarget pointers to live (window, area, region) in Blender."""
    import bpy

    if target is None or target.over_web or target.area_type != "VIEW_3D":
        return None
    window = next(
        (w for w in bpy.context.window_manager.windows if w.as_pointer() == target.window_pointer),
        None,
    )
    if window is None or window.screen is None:
        return None
    for area in window.screen.areas:
        if area.as_pointer() != target.area_pointer or area.type != "VIEW_3D":
            continue
        regions = [
            r
            for r in area.regions
            if r.type == "WINDOW"
            and (target.region_pointer is None or r.as_pointer() == target.region_pointer)
        ]
        if (
            len(regions) == 1
            and 0 <= target.x < regions[0].width
            and 0 <= target.y < regions[0].height
        ):
            return window, area, regions[0]
    return None


def viewport_ray(context, xy: tuple[float, float]):
    """Cast a 3D viewport ray and return (hit, point, normal, original_obj, fallback)."""
    from bpy_extras import view3d_utils

    region = context.region
    view = context.region_data
    depsgraph = context.evaluated_depsgraph_get()
    origin = view3d_utils.region_2d_to_origin_3d(region, view, xy)
    direction = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    distance = -origin.z / direction.z if abs(direction.z) > 1e-4 else -1.0
    depth_point = view3d_utils.region_2d_to_location_3d(region, view, xy, view.view_location)
    fallback = depth_point
    if distance >= 0.0:
        start = origin if view.is_perspective else depth_point
        step = -start.z / direction.z
        if abs(step) <= context.space_data.clip_end:
            fallback = start + direction * step

    hit, point, normal, _, obj, _ = context.scene.ray_cast(depsgraph, origin, direction)
    if hit and obj is not None and not obj.original.visible_get(
        view_layer=context.view_layer, viewport=context.space_data
    ):
        hit, obj, nearest = False, None, math.inf
        for instance in depsgraph.object_instances:
            mesh_obj = instance.object
            owner = instance.parent if instance.is_instance else mesh_obj
            if mesh_obj.type != "MESH" or not owner.original.visible_get(
                view_layer=context.view_layer, viewport=context.space_data
            ):
                continue
            world = instance.matrix_world
            inv = world.inverted_safe()
            found, local, n, _ = mesh_obj.ray_cast(inv @ origin, inv.to_3x3() @ direction)
            if found:
                projected = world @ local
                dist_sq = (projected - origin).length_squared
                if dist_sq < nearest:
                    nearest = dist_sq
                    hit = True
                    point = projected
                    obj = mesh_obj
                    normal = (inv.to_3x3().transposed() @ n).normalized()

    return hit, point, normal, obj.original if obj else None, fallback


class ViewportPlacer:
    """Manages click-to-place into a Blender 3D Viewport with live 3D/board preview & wheel rotation."""

    def __init__(
        self,
        get_plugin: Callable[[], Any],
        window_key: str,
        storage: CanvasStorage,
        *,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        find_view3d: Callable[[], Any] | None = None,
        get_window_mode: Callable[[], str] | None = None,
    ) -> None:
        self._get_plugin = get_plugin
        self._window_key = window_key
        self._storage = storage
        self._on_event = on_event
        self._find_view3d = find_view3d
        self._get_window_mode = get_window_mode
        self._active: dict[str, Any] | None = None
        self._marker: tuple[Any, dict[str, Any]] | None = None
        self._handler: Any = None
        self._board: Any = None
        self._preview = DropPreview()
        self.observer: Any = None
        self._poll_timer = self._poll
        self._last_result: dict[str, Any] | None = None
        self._last_error: str | None = None

    @property
    def is_active(self) -> bool:
        return self._active is not None

    def _emit(self, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                self._on_event("plugin.nexus_tripo_canvas.viewport_place_done", payload)
            except Exception:  # noqa: BLE001
                pass

    def _prepare_cursor_stub(self) -> Path:
        stub = self._storage.root / ".drag_cursor_stub.png"
        if not stub.is_file():
            write_placeholder_png(stub)
        return stub

    def _tag_all_view3d(self) -> None:
        import bpy

        for window in bpy.context.window_manager.windows:
            if window.screen is None:
                continue
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()

    def _resolve_destination(self, context, target) -> dict[str, Any] | None:
        from mathutils import Quaternion, Vector
        from . import image_board
        from .studio_drop import studio_blocks, studio_landing, visible_studio

        active = self._active
        if active is None:
            return None
        col = context.collection
        active_layer_col = context.view_layer.active_layer_collection
        if (
            not context.region_data
            or context.mode != "OBJECT"
            or not context.scene.is_editable
            or col is None
            or not col.is_editable
            or col.hide_viewport
            or col.hide_select
            or (active_layer_col is not None and not active_layer_col.visible_get())
        ):
            return None

        xy = (target.x, target.y)
        event = SimpleNamespace(
            type="MOUSEMOVE",
            value="NOTHING",
            mouse_region_x=xy[0],
            mouse_region_y=xy[1],
            mouse_x=round(context.region.x + xy[0]),
            mouse_y=round(context.region.y + xy[1]),
        )
        app = visible_studio(context)
        if studio_blocks(app, event):
            return None

        ray = viewport_ray(context, xy)
        angle = float(active.get("angle", 0.0))
        if active["kind"] == "image":
            dest = image_board.destination(context, ray, angle)
            dest.update(scene=context.scene.session_uid, collection=col.session_uid)
            return dest

        hit, point, _, _, fallback = ray
        rotation = Quaternion((0.0, 0.0, 1.0), angle)
        dest: dict[str, Any] = {"position": list(point if hit else fallback)}
        existing = studio_landing(app, context, ray, media_kind="model")
        if existing:
            landing, clearance = existing
            dest.update(
                position=list(landing.location),
                ground=landing.ground,
                push=list(landing.push),
                clearance=clearance,
            )
            if landing.align_to_normal:
                rotation = (
                    Vector((0.0, 0.0, 1.0)).rotation_difference(
                        Vector(landing.normal).normalized()
                    )
                    @ rotation
                )
        dest.update(
            rotation=list(rotation),
            scene=context.scene.session_uid,
            collection=col.session_uid,
        )
        return dest

    def _validate_target(self, target):
        import bpy
        from ..nexus_web import WebDragFeedback

        parts = _resolve_view3d_target(target)
        if parts is None:
            self._marker = None
            return WebDragFeedback(allowed=False, label="请将光标移至 3D 视口空白或物体表面")
        window, area, region = parts
        with bpy.context.temp_override(window=window, area=area, region=region):
            ctx = bpy.context
            if ctx.mode != "OBJECT":
                self._marker = None
                return WebDragFeedback(allowed=False, label="请先切回物体模式（Object Mode）")
            dest = self._resolve_destination(ctx, target)
            if dest is None:
                self._marker = None
                return WebDragFeedback(allowed=False, label="当前目标位置不可放置（集合锁定或界面遮挡）")
            self._marker = (target, dest)
            area.tag_redraw()
        return WebDragFeedback(
            allowed=True,
            label="滚轮旋转（Shift 微调）· 左键放置 · 右键 / Esc 取消",
        )

    def _draw_post_view(self) -> None:
        import bpy

        marker = self._marker
        active = self._active
        if marker is None or active is None:
            return
        target, dest = marker
        ctx = bpy.context
        if (
            ctx.window is None
            or ctx.area is None
            or ctx.region is None
            or ctx.window.as_pointer() != target.window_pointer
            or ctx.area.as_pointer() != target.area_pointer
            or (target.region_pointer is not None and ctx.region.as_pointer() != target.region_pointer)
        ):
            return
        if active["kind"] == "image":
            if self._board is not None:
                try:
                    self._board.draw(dest)
                except (MemoryError, RuntimeError):
                    self._close_board()
        else:
            self._preview.draw(ctx, dest)

    def wheel(self, event) -> bool:
        if self._active is None or self._marker is None:
            return False
        if event.type not in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            return False
        if event.type == "TRACKPADPAN":
            step = (event.mouse_y - event.mouse_prev_y) * 0.5
        else:
            step = 1.0 if event.type == "WHEELUPMOUSE" else -1.0
            step *= 1.0 if event.shift else 15.0
        self._active["angle"] = float(self._active.get("angle", 0.0)) + math.radians(step)
        # Re-resolve marker immediately so the user sees crisp rotation feedback on the very next redraw
        target, _ = self._marker
        parts = _resolve_view3d_target(target)
        if parts is not None:
            import bpy

            window, area, region = parts
            with bpy.context.temp_override(window=window, area=area, region=region):
                updated = self._resolve_destination(bpy.context, target)
                if updated is not None:
                    self._marker = (target, updated)
                area.tag_redraw()
        return True

    def start(self, asset_id: str, *, auto_restore: bool = False) -> dict[str, Any]:
        """Enter native click-to-place with live 3D/board preview (hiding the floating window when not embedded)."""
        import bpy
        from ..nexus_web import WebDragPreview
        from . import image_board
        from .drop_controls import cancel_active_stretch

        cancel_active_stretch()
        self.cancel()

        asset = self._storage.get_asset(asset_id)
        main_path = self._storage.resolve_asset_path(asset_id, slot="main")
        is_image = asset["kind"] == "image"
        if not is_image and main_path.suffix.lower() not in BLENDER_IMPORTABLE_MODEL_EXTENSIONS:
            raise ValueError(
                f"Blender 暂不支持直接导入 {main_path.suffix.upper()} 格式，请点击“保存到本机”导出文件。"
            )

        window_mode = self._get_window_mode() if self._get_window_mode is not None else "floating"
        is_editor_mode = window_mode == "editor"
        view3d = self._find_view3d() if self._find_view3d is not None else None
        if is_editor_mode and view3d is None:
            raise ValueError("当前布局没有可见的 3D 视图，请先分出一个 3D 视图后再点选放置（或点击「直接导入」）。")

        if is_image:
            self._board = image_board.BoardPreview(main_path)
        else:
            self._preview.prepare(main_path, bpy.context.scene)

        stub_path = self._prepare_cursor_stub()
        plugin = self._get_plugin()
        drag_state = plugin.begin_drag(
            self._window_key,
            preview=WebDragPreview(
                path=stub_path,
                size=(1.0, 1.0),
                opacity=0.0,
                offset=(0.0, 0.0),
            ),
            mode="click",
            hide_source=not is_editor_mode,
            validate_target=self._validate_target,
        )
        self._active = {
            "dragId": drag_state.drag_id,
            "assetId": asset["id"],
            "kind": "image" if is_image else "model",
            "autoRestore": bool(auto_restore),
            "angle": 0.0,
        }
        self._handler = bpy.types.SpaceView3D.draw_handler_add(
            self._draw_post_view, (), "WINDOW", "POST_VIEW"
        )
        # Attach modal input listener for wheel rotation during click-to-place
        try:
            if view3d is not None:
                win, area, region = view3d
                with bpy.context.temp_override(window=win, area=area, region=region):
                    bpy.ops.nexus_tripo_canvas.place_input("INVOKE_DEFAULT")
            else:
                bpy.ops.nexus_tripo_canvas.place_input("INVOKE_DEFAULT")
        except RuntimeError:
            pass
        if not bpy.app.timers.is_registered(self._poll_timer):
            bpy.app.timers.register(self._poll_timer, first_interval=0.02)
        return {"dragId": drag_state.drag_id, "assetId": asset["id"]}

    def _poll(self):
        import bpy

        active = self._active
        if active is None:
            return None
        drag_id = active.get("dragId")
        if not drag_id:
            self._end(in_poll=True)
            return None

        plugin = self._get_plugin()
        if plugin is None or plugin.disposed:
            self._end(in_poll=True)
            return None

        if active["kind"] != "image":
            self._preview.load()

        state = plugin.drag_state(drag_id)
        if state is None:
            asset_id = active["assetId"]
            self._end(in_poll=True)
            self._emit({"ok": True, "status": "cancelled", "assetId": asset_id})
            return None

        if state.phase == "dragging":
            if state.target is not None:
                parts = _resolve_view3d_target(state.target)
                if parts is not None:
                    window, area, region = parts
                    with bpy.context.temp_override(window=window, area=area, region=region):
                        dest = self._resolve_destination(bpy.context, state.target)
                        self._marker = (state.target, dest) if dest is not None else None
                        area.tag_redraw()
                else:
                    self._marker = None
            return 0.025

        # Terminal state: consume immediately before calling Blender operators (undo can re-enter)
        asset_id = active["assetId"]
        auto_restore = bool(active["autoRestore"])
        saved_marker = self._marker
        active.pop("dragId", None)

        if state.phase == "cancelled":
            self._end(in_poll=True)
            self._emit({"ok": True, "status": "cancelled", "assetId": asset_id})
            return None

        if state.phase == "dropped":
            parts = _resolve_view3d_target(state.target)
            if parts is None:
                self._end(in_poll=True)
                if auto_restore and plugin.is_window_hidden(self._window_key):
                    plugin.show_window(self._window_key)
                self._emit(
                    {
                        "ok": False,
                        "status": "cancelled",
                        "assetId": asset_id,
                        "error": "未落在有效的 3D 视口区域内，已取消放置。",
                    }
                )
                return None

            window, area, region = parts
            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    dest = self._resolve_destination(bpy.context, state.target)
                    if dest is None and saved_marker is not None:
                        dest = saved_marker[1]
                    if dest is None:
                        raise ValueError("当前落点不可放置，请重新选择位置。")
                    self._end(in_poll=True)
                    self._last_result = None
                    self._last_error = None
                    op_res = bpy.ops.nexus_tripo_canvas.place_asset(
                        "EXEC_DEFAULT",
                        True,
                        asset_id=asset_id,
                        destination_json=json.dumps(dest),
                    )
                    if "FINISHED" not in op_res:
                        raise ValueError(self._last_error or "未能放置该资产。")
                    result = self._last_result or {"objectNames": []}
                    area.tag_redraw()
                if auto_restore and plugin.is_window_hidden(self._window_key):
                    plugin.show_window(self._window_key)
                self._emit(
                    {
                        "ok": True,
                        "status": "placed",
                        "assetId": asset_id,
                        "objectNames": result.get("objectNames", []),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                self._end(in_poll=True)
                if plugin.is_window_hidden(self._window_key):
                    plugin.show_window(self._window_key)
                self._emit(
                    {
                        "ok": False,
                        "status": "error",
                        "assetId": asset_id,
                        "error": str(exc)[:350],
                    }
                )
        return None

    def _close_board(self) -> None:
        if self._board is not None:
            self._board.close()
            self._board = None

    def _end(self, *, in_poll: bool = False) -> None:
        import bpy

        active, self._active = self._active, None
        self._marker = None
        self.observer = None
        try:
            if active and active.get("dragId"):
                plugin = self._get_plugin()
                if plugin is not None and not plugin.disposed:
                    plugin.cancel_drag(active["dragId"])
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._close_board()
            if self._handler is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(self._handler, "WINDOW")
                except Exception:  # noqa: BLE001
                    pass
                self._handler = None
            if not in_poll and bpy.app.timers.is_registered(self._poll_timer):
                bpy.app.timers.unregister(self._poll_timer)
            self._tag_all_view3d()

    def cancel(self) -> None:
        """Cancel any active click-to-place session cleanly."""
        self._end(in_poll=False)

    def close(self) -> None:
        """Tear down active session and release cached 3D preview geometry/workers."""
        self._end(in_poll=False)
        self._preview.clear()
