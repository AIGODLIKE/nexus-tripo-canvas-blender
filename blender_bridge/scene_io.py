# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Blender main-thread scene capture (mesh & viewport) and asset import with normalize restore."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..core.graph import valid_normalize_meta
from ..core.media import inspect_glb
from ..core.storage import CanvasStorage


def mesh_corners(mesh, world) -> list:
    _, _, _, Vector = _import_bpy()
    return [world @ Vector(corner) for corner in mesh.bound_box]


def bounds(points):
    _, _, _, Vector = _import_bpy()
    return tuple(
        Vector(op(p[i] for p in points) for i in range(3)) for op in (min, max)
    )


def bounds_center(points, *, bottom: bool = False):
    low, high = bounds(points)
    center = (low + high) * 0.5
    if bottom:
        center.z = low.z
    return center


def landing_matrix(points, dest: dict[str, Any]):
    _, Matrix, Quaternion, Vector = _import_bpy()
    rotation = Quaternion(dest["rotation"])
    anchor = rotation @ bounds_center(points, bottom=True)
    offset = Vector(dest["position"]) - anchor
    if dest.get("push") or dest.get("ground"):
        turned = [rotation @ p for p in points]
        if dest.get("push"):
            push = Vector(dest["push"])
            back = min(p.dot(push) for p in turned)
            offset += push * (anchor.dot(push) - back + float(dest.get("clearance", 0.0)))
        if dest.get("ground"):
            offset.z += max(0.0, -min(p.z for p in turned) - offset.z)
    return Matrix.Translation(offset) @ rotation.to_matrix().to_4x4()


def normalize_restore_params(normalize_meta: dict[str, Any] | None) -> tuple[float, tuple[float, float, float]] | None:
    """Return (inv_scale, blender_translation_offset) for restoring Tripo-normalized glTF geometry.

    Tripo /models/import normalizes in glTF Y-up space:
        p_norm = p_orig * s + (tx, ty, tz)
    Blender imports glTF Y-up (x, y, z) as Blender Z-up (x, -z, y), so:
        p_imp = p_orig_bl * s + (tx, -tz, ty)
        p_orig_bl = (p_imp + (-tx, tz, -ty)) / s
    """
    if not valid_normalize_meta(normalize_meta):
        return None
    scale = float(normalize_meta["scale"])
    tx, ty, tz = (float(v) for v in normalize_meta["translation"])
    return (1.0 / scale, (-tx, tz, -ty))


def apply_normalize_restore_point(
    point_bl: tuple[float, float, float],
    normalize_meta: dict[str, Any] | None,
) -> tuple[float, float, float]:
    """Pure-Python point inverse transform matching Blender's Matrix.Scale @ Matrix.Translation."""
    params = normalize_restore_params(normalize_meta)
    if params is None:
        return point_bl
    inv_scale, (ox, oy, oz) = params
    return (
        (point_bl[0] + ox) * inv_scale,
        (point_bl[1] + oy) * inv_scale,
        (point_bl[2] + oz) * inv_scale,
    )


def _import_bpy():
    import bpy
    from mathutils import Matrix, Quaternion, Vector

    return bpy, Matrix, Quaternion, Vector


@contextmanager
def _preserve_selection(context):
    bpy, _, _, _ = _import_bpy()
    layer = context.view_layer
    original = list(context.selected_objects)
    active = layer.objects.active
    mode = active.mode if active else "OBJECT"
    if mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    try:
        yield
    finally:
        for obj in list(context.selected_objects):
            try:
                obj.select_set(False)
            except ReferenceError:
                pass
        for obj in original:
            try:
                obj.select_set(True)
            except ReferenceError:
                pass
        try:
            layer.objects.active = active
        except ReferenceError:
            pass
        if mode != "OBJECT" and active is not None:
            try:
                bpy.ops.object.mode_set(mode=mode)
            except RuntimeError:
                pass


def _is_view_selectable(obj, layer, layer_objects, viewport) -> bool:
    return obj in layer_objects and obj.visible_get(view_layer=layer, viewport=viewport)


def _collect_selected_parts(context) -> set:
    bpy, _, _, _ = _import_bpy()
    layer = context.view_layer
    layer_objects = set(layer.objects)
    viewport = (
        context.space_data
        if isinstance(context.space_data, bpy.types.SpaceView3D)
        else None
    )
    parts = {
        obj
        for obj in context.selected_objects
        if _is_view_selectable(obj, layer, layer_objects, viewport)
    }
    for obj in list(parts):
        if obj.type in {"EMPTY", "ARMATURE"}:
            parts.update(
                child
                for child in obj.children_recursive
                if child.type in {"MESH", "ARMATURE", "EMPTY"}
                and _is_view_selectable(child, layer, layer_objects, viewport)
            )
    meshes = [part for part in parts if part.type == "MESH"]
    if not meshes:
        raise ValueError("请在三维视图中选中至少一个可见网格模型。")
    has_any_shape_keys = any(mesh.data.shape_keys for mesh in meshes)
    has_any_non_arm_mod = any(
        m.show_viewport and m.type != "ARMATURE"
        for mesh in meshes
        for m in mesh.modifiers
    )
    if has_any_shape_keys and has_any_non_arm_mod:
        raise ValueError(
            "所选网格中同时存在形态键与可见修改器（含跨对象组合），无法一起无损导出；请先在副本上应用修改器或分开抓取。"
        )
    for mesh in meshes:
        arm = mesh.find_armature()
        if arm and _is_view_selectable(arm, layer, layer_objects, viewport):
            parts.add(arm)
        if mesh.instance_type != "NONE":
            raise ValueError("含对象实例的模型请先在副本上将实例转换为真实网格。")
    return {part for part in parts if part.type in {"MESH", "ARMATURE", "EMPTY"}}


def _count_mesh_faces(context, mesh_objects: list) -> tuple[int, int]:
    """Count pure triangles and quads on evaluated meshes without modifying the scene."""
    depsgraph = context.evaluated_depsgraph_get()
    tri_count = 0
    quad_count = 0
    for obj in mesh_objects:
        eval_obj = obj.evaluated_get(depsgraph)
        temp_mesh = eval_obj.to_mesh()
        try:
            for poly in temp_mesh.polygons:
                verts = len(poly.vertices)
                if verts == 4:
                    quad_count += 1
                elif verts >= 3:
                    tri_count += verts - 2
        finally:
            eval_obj.to_mesh_clear()
    return tri_count, quad_count


def _selected_world_bounds(context, mesh_objects: list) -> dict[str, Any]:
    _, _, _, Vector = _import_bpy()
    depsgraph = context.evaluated_depsgraph_get()
    corners: list = []
    for obj in mesh_objects:
        eval_obj = obj.evaluated_get(depsgraph)
        corners.extend(eval_obj.matrix_world @ Vector(c) for c in eval_obj.bound_box)
    if not corners:
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "center": [0.0, 0.0, 0.0], "size": [0.0, 0.0, 0.0]}
    lo = [min(p[i] for p in corners) for i in range(3)]
    hi = [max(p[i] for p in corners) for i in range(3)]
    center = [(lo[i] + hi[i]) * 0.5 for i in range(3)]
    size = [hi[i] - lo[i] for i in range(3)]
    return {"min": lo, "max": hi, "center": center, "size": size}


def capture_selected_mesh(
    context,
    storage: CanvasStorage,
    project_id: str | None,
) -> dict[str, Any]:
    """Export currently selected visible Blender mesh(es) to GLB inside managed storage."""
    bpy, _, _, _ = _import_bpy()
    parts = _collect_selected_parts(context)
    mesh_objects = [obj for obj in parts if obj.type == "MESH"]
    active = context.view_layer.objects.active
    label = (
        active.name
        if active in parts
        else mesh_objects[0].name
    )
    tri_count, quad_count = _count_mesh_faces(context, mesh_objects)
    bounds_info = _selected_world_bounds(context, mesh_objects)

    with TemporaryDirectory(prefix="canvas-scene-glb-") as tmp:
        out_path = Path(tmp) / "scene_capture.glb"
        with _preserve_selection(context):
            for obj in list(context.selected_objects):
                obj.select_set(False)
            for obj in parts:
                obj.select_set(True)
            context.view_layer.objects.active = active if active in parts else mesh_objects[0]
            has_shapes = any(obj.data.shape_keys for obj in mesh_objects)
            result = bpy.ops.export_scene.gltf(
                filepath=str(out_path),
                export_format="GLB",
                use_selection=True,
                export_apply=not has_shapes,
                export_yup=True,
                use_active_scene=True,
                export_gn_mesh=True,
                export_animations=any(obj.animation_data for obj in parts),
            )
            if "FINISHED" not in result or not out_path.is_file():
                raise ValueError("导出当前选中模型失败。")

        if out_path.stat().st_size > 150 * 1024 * 1024:
            raise ValueError("导出的模型超过 Tripo 150 MB 上限，请先精简模型或贴图。")

        glb_meta = inspect_glb(out_path)
        asset = storage.store_asset_file(
            out_path,
            project_id=project_id,
            kind="model",
            name=label,
            tri_count=tri_count if (tri_count + quad_count) > 0 else int(glb_meta["tri_count"]),
            quad_count=quad_count,
            part_names=list(glb_meta.get("part_names") or []),
        )
    return {
        "asset": asset,
        "objectNames": sorted(obj.name for obj in mesh_objects),
        "worldBounds": bounds_info,
    }


def _find_view3d_override(context):
    if context.area is not None and context.area.type == "VIEW_3D":
        region = next((r for r in context.area.regions if r.type == "WINDOW"), context.region)
        if region is not None:
            return context.window, context.area, region
    wm = context.window_manager
    windows = [context.window] + [w for w in wm.windows if w != context.window] if context.window else list(wm.windows)
    for win in windows:
        if win is None or win.screen is None:
            continue
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    return win, area, region
    return None


def capture_viewport_image(
    context,
    storage: CanvasStorage,
    project_id: str | None,
    *,
    width: int = 1024,
    height: int = 1024,
) -> dict[str, Any]:
    """Capture active VIEW_3D viewport to PNG without permanently altering scene render settings."""
    bpy, _, _, _ = _import_bpy()
    target = _find_view3d_override(context)
    if target is None:
        raise ValueError("未找到可用的三维视图窗口，请先打开一个 3D 视口。")
    win, area, region = target
    scene = context.scene
    render = scene.render
    img_settings = render.image_settings

    # Save every render setting we touch (including Blender 5.1 media_type) and restore in finally
    has_media_type = hasattr(img_settings, "media_type")
    saved = {
        "filepath": render.filepath,
        "use_file_extension": render.use_file_extension,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "resolution_percentage": render.resolution_percentage,
        "film_transparent": render.film_transparent,
        "media_type": img_settings.media_type if has_media_type else None,
        "file_format": img_settings.file_format,
        "color_mode": img_settings.color_mode,
        "color_depth": img_settings.color_depth,
    }

    with TemporaryDirectory(prefix="canvas-viewport-") as tmp:
        out_path = Path(tmp) / "viewport_snapshot.png"
        try:
            render.filepath = str(out_path)
            render.use_file_extension = True
            render.resolution_x = max(256, min(2048, int(width)))
            render.resolution_y = max(256, min(2048, int(height)))
            render.resolution_percentage = 100
            if has_media_type:
                img_settings.media_type = "IMAGE"
            img_settings.file_format = "PNG"
            img_settings.color_mode = "RGBA"
            img_settings.color_depth = "8"
            with bpy.context.temp_override(window=win, area=area, region=region):
                result = bpy.ops.render.opengl(write_still=True)
            if "FINISHED" not in result or not out_path.is_file():
                raise ValueError("3D 视口截图失败，请确认当前三维视图正常显示。")
        finally:
            render.filepath = saved["filepath"]
            render.use_file_extension = saved["use_file_extension"]
            render.resolution_x = saved["resolution_x"]
            render.resolution_y = saved["resolution_y"]
            render.resolution_percentage = saved["resolution_percentage"]
            render.film_transparent = saved["film_transparent"]
            if has_media_type and saved["media_type"] is not None:
                if img_settings.media_type != saved["media_type"]:
                    img_settings.media_type = saved["media_type"]
            if img_settings.file_format != saved["file_format"]:
                img_settings.file_format = saved["file_format"]
            if img_settings.color_mode != saved["color_mode"]:
                img_settings.color_mode = saved["color_mode"]
            if img_settings.color_depth != saved["color_depth"]:
                img_settings.color_depth = saved["color_depth"]

        asset = storage.store_asset_file(
            out_path,
            project_id=project_id,
            kind="image",
            name="Blender 视口截图",
        )
    return {"asset": asset}


def _import_fbx_preserving_fps(path: Path):
    import numpy as np

    bpy, _, _, _ = _import_bpy()
    scene = bpy.context.scene
    render = scene.render
    fps, base = render.fps, render.fps_base
    actions_before = set(bpy.data.actions)
    offset = 1.0
    try:
        result = bpy.ops.import_scene.fbx(filepath=str(path), use_image_search=False, anim_offset=offset)
        imported_fps = render.fps / render.fps_base if render.fps > 0 and render.fps_base > 0 else 0.0
        orig_fps = fps / base if fps > 0 and base > 0 else 0.0
        ratio = (orig_fps / imported_fps) if imported_fps > 0 and orig_fps > 0 else 1.0
    finally:
        render.fps, render.fps_base = fps, base
    if abs(ratio - 1.0) > 1e-7:
        for action in set(bpy.data.actions) - actions_before:
            for layer in getattr(action, "layers", ()):
                for strip in getattr(layer, "strips", ()):
                    for bag in getattr(strip, "channelbags", ()):
                        for curve in getattr(bag, "fcurves", ()):
                            points = curve.keyframe_points
                            coords = np.empty(2 * len(points), dtype=np.float32)
                            points.foreach_get("co", coords)
                            coords[::2] = (coords[::2] - offset) * ratio + offset
                            points.foreach_set("co", coords)
                            curve.update()
        scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
    return result


def _import_file_raw(path: Path, *, for_drop: bool = False) -> None:
    bpy, _, _, _ = _import_bpy()
    ext = path.suffix.lower()
    if ext == ".glb":
        inspect_glb(path)
    if ext in {".glb", ".gltf"}:
        options = {"import_scene_as_collection": False} if for_drop else {}
        result = bpy.ops.import_scene.gltf(
            filepath=str(path),
            import_pack_images=True,
            disable_bone_shape=True,
            import_scene_extras=False,
            **options,
        )
    elif ext == ".fbx":
        result = _import_fbx_preserving_fps(path)
    elif ext == ".obj":
        result = bpy.ops.wm.obj_import(filepath=str(path))
    elif ext == ".stl":
        result = bpy.ops.wm.stl_import(filepath=str(path))
    else:
        raise ValueError(f"Blender 暂不支持直接导入该格式（{ext}），请使用对应导出文件。")
    if "FINISHED" not in result:
        raise ValueError("Blender 未能成功导入该模型文件。")


def _turn_root_motion(obj, linear, other_clips) -> None:
    _, _, _, Vector = _import_bpy()
    anim = obj.animation_data
    clips = {(anim.action, anim.action_slot), *other_clips}
    clips.update(
        (strip.action, strip.action_slot)
        for track in anim.nla_tracks
        for strip in track.strips
    )
    for action, slot in clips:
        if action is None or slot is None:
            continue
        for layer in action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(slot)
                if not bag:
                    continue
                curves = [bag.fcurves.find("location", index=i) for i in range(3)]
                if not any(curves):
                    continue
                if not all(curves) or len({len(c.keyframe_points) for c in curves}) != 1:
                    raise ValueError("模型根动画的位置曲线不完整，无法按落点方向放置。")
                for keys in zip(*(curve.keyframe_points for curve in curves)):
                    coords = [
                        linear @ Vector([getattr(k, attr).y for k in keys])
                        for attr in ("co", "handle_left", "handle_right")
                    ]
                    for axis, key in enumerate(keys):
                        key.co.y = coords[0][axis]
                        key.handle_left.y = coords[1][axis]
                        key.handle_right.y = coords[2][axis]
                for curve in curves:
                    curve.update()


def _fbx_takes(added, before) -> dict:
    bpy, _, _, _ = _import_bpy()
    clips: dict = {}
    by_name = {obj.name: obj for obj in added}
    for action in bpy.data.actions:
        if action in before or not action.use_fake_user or action.users != 1:
            continue
        owner_name = action.name
        while "|" in owner_name:
            owner_name = owner_name.rsplit("|", 1)[0]
            if owner_name in by_name:
                if action.slots:
                    clips.setdefault(by_name[owner_name], []).append((action, action.slots[0]))
                break
    return clips


def _apply_matrix_to_root(obj, matrix, rotation, scale_factor: float, other_clips=()) -> None:
    if not obj.animation_data:
        obj.matrix_world = matrix @ obj.matrix_world
        return
    linear = matrix.to_3x3()
    if abs(rotation.angle) > 1e-7 or abs(scale_factor - 1.0) > 1e-7:
        _turn_root_motion(obj, linear, other_clips)
        obj.location = linear @ obj.location
        if obj.rotation_mode == "QUATERNION":
            obj.delta_rotation_quaternion = rotation @ obj.delta_rotation_quaternion
        else:
            obj.delta_rotation_euler = (rotation @ obj.delta_rotation_euler.to_quaternion()).to_euler()
        obj.delta_scale *= scale_factor
    obj.delta_location = linear @ obj.delta_location + matrix.translation


def import_asset_to_scene(
    context,
    storage: CanvasStorage,
    asset_id: str,
    *,
    restore_transform: bool = False,
    destination: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Import a managed asset into the active Blender collection with optional normalize restore or placement."""
    bpy, Matrix, Quaternion, Vector = _import_bpy()
    if context.mode != "OBJECT":
        raise ValueError("请先切换回物体模式（Object Mode）后再导入模型。")

    asset = storage.get_asset(asset_id)
    path = storage.resolve_asset_path(asset_id, slot="main")
    scene = context.scene
    layer = context.view_layer
    collection = context.collection or scene.collection
    if destination is not None and "collection" in destination and "scene" in destination:
        resolved_col = next(
            (
                c
                for c in (scene.collection, *scene.collection.children_recursive)
                if c.session_uid == destination["collection"]
            ),
            None,
        )
        if scene.session_uid != destination["scene"] or resolved_col is None:
            raise ValueError("原放置场景或集合已失效。")
        collection = resolved_col
    if not scene.is_editable or not collection.is_editable:
        raise ValueError("当前场景或目标集合不可编辑。")

    before_ids = set(bpy.data.user_map())
    selected_before = tuple(context.selected_objects)
    active_before = layer.objects.active

    try:
        # Image asset -> create real textured, renderable 3D image board with bounding-box handle tags
        if asset["kind"] == "image":
            from . import image_board

            placed = image_board.place(context, collection, path, asset, destination)
            return {"objectNames": [obj.name for obj in placed], "restoredTransform": False}

        _import_file_raw(path, for_drop=destination is not None)
        added = [obj for obj in bpy.data.objects if obj not in before_ids]
        if not any(obj.type == "MESH" for obj in added):
            raise ValueError("导入的文件不包含网格对象。")

        if context.window and context.window.scene != scene:
            context.window.scene = scene
            context.window.view_layer = layer

        view = context.space_data
        for obj in added:
            if collection not in obj.users_collection:
                collection.objects.link(obj)
            for other in tuple(obj.users_collection):
                if other != collection:
                    other.objects.unlink(obj)
            if isinstance(view, bpy.types.SpaceView3D) and view.local_view:
                obj.local_view_set(view, True)

        # Clean up empty scenes/collections created by glTF importer
        extra = {s for s in bpy.data.scenes if s not in before_ids and not s.objects}
        extra.update(c for c in bpy.data.collections if c not in before_ids and not c.all_objects)
        if extra:
            bpy.data.batch_remove(extra)
        layer.update()

        members = set(added)
        roots = [o for o in added if o.parent not in members]
        leader = min(roots, key=lambda o: o.type not in {"MESH", "ARMATURE"}) if roots else added[0]
        leader["nexus_tripo_canvas_instance_root"] = True
        for obj in added:
            obj["nexus_tripo_canvas_asset_id"] = asset_id
            if obj != leader:
                obj["nexus_tripo_canvas_instance_owner"] = leader

        restored = False
        correction = Matrix.Identity(4)
        inv_scale = 1.0
        if restore_transform:
            norm_params = normalize_restore_params(asset.get("normalizeMeta"))
            if norm_params is not None:
                inv_scale, offset = norm_params
                correction = Matrix.Scale(inv_scale, 4) @ Matrix.Translation(Vector(offset))
                restored = True

        final_matrix = correction
        rotation = Quaternion()
        if destination is not None and "position" in destination:
            depsgraph = context.evaluated_depsgraph_get()
            corners: list = []
            for obj in added:
                if obj.type == "MESH":
                    ev = obj.evaluated_get(depsgraph)
                    corners.extend(mesh_corners(ev, correction @ ev.matrix_world))
            rotation = Quaternion(destination.get("rotation") or (1.0, 0.0, 0.0, 0.0))
            if corners:
                final_matrix = landing_matrix(corners, {**destination, "rotation": list(rotation)}) @ correction
            else:
                final_matrix = (
                    Matrix.Translation(Vector(destination["position"]))
                    @ rotation.to_matrix().to_4x4()
                    @ correction
                )

        if restored or destination is not None:
            other_clips = _fbx_takes(added, before_ids) if path.suffix.lower() == ".fbx" else {}
            for root_obj in roots:
                _apply_matrix_to_root(root_obj, final_matrix, rotation, inv_scale, other_clips.get(root_obj, ()))
            layer.update()

        for obj in tuple(context.selected_objects):
            obj.select_set(False)
        for obj in added:
            obj.select_set(True)
        layer.objects.active = leader
        return {"objectNames": [obj.name for obj in added], "restoredTransform": restored}
    except Exception:
        if context.window:
            if context.window.scene != scene:
                context.window.scene = scene
            if context.window.view_layer != layer:
                context.window.view_layer = layer
        created = set(bpy.data.user_map()) - before_ids
        if created:
            bpy.data.batch_remove(created)
        for obj in tuple(context.selected_objects):
            try:
                obj.select_set(False)
            except ReferenceError:
                pass
        for obj in selected_before:
            try:
                obj.select_set(True)
            except ReferenceError:
                pass
        try:
            layer.objects.active = active_before
        except ReferenceError:
            pass
        raise
