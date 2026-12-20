# SPDX-FileCopyrightText: 2026 Tripo
# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
# Modified 2026 by ACGGIT, sunkanwei: adapted from Tripo InfHeartOS 1.0.10 / Nexus Tripo for Nexus Tripo Canvas.
"""Direct 3D Viewport manipulation of a Canvas-placed model or image board via purple bounding-box gizmos."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Any

import bpy
import gpu
from bpy.props import EnumProperty, FloatVectorProperty, IntVectorProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from . import handle_layout as layout
from . import handle_paint as paint
from .scene_io import mesh_corners
from .studio_drop import studio_controls_visible

TURN_ARC = tuple(
    (36.0 * math.cos(i * math.pi / 30.0), 14.0 * math.sin(i * math.pi / 30.0))
    for i in range(31)
)

ASSET_ID_KEY = "nexus_tripo_canvas_asset_id"
INSTANCE_ROOT_KEY = "nexus_tripo_canvas_instance_root"
INSTANCE_OWNER_KEY = "nexus_tripo_canvas_instance_owner"
IMAGE_BOARD_KEY = "nexus_tripo_canvas_image_board"

_active_stretch: Any = None


def cancel_active_stretch(context=None) -> None:
    global _active_stretch
    op = _active_stretch
    if op is not None:
        op.cancel(context or bpy.context)


def instance_root(obj):
    if obj is None or not obj.get(ASSET_ID_KEY):
        return None
    asset = obj[ASSET_ID_KEY]
    while obj:
        owner = obj.get(INSTANCE_OWNER_KEY)
        if isinstance(owner, bpy.types.Object):
            return owner
        if (
            obj.get(INSTANCE_ROOT_KEY)
            or not obj.parent
            or obj.parent.get(ASSET_ID_KEY) != asset
        ):
            return obj
        obj = obj.parent
    return None


def members(context, root):
    return [
        o
        for o in context.view_layer.objects
        if instance_root(o) == root
        and o.visible_get(view_layer=context.view_layer, viewport=context.space_data)
    ]


def select_instance(context) -> None:
    root = instance_root(context.active_object)
    if root is None:
        return
    selectable = set(context.selectable_objects)
    for obj in members(context, root):
        if obj in selectable:
            obj.select_set(True)
    if (
        root.name in context.view_layer.objects
        and root.select_get()
        and context.view_layer.objects.active != root
    ):
        context.view_layer.objects.active = root


@dataclass(frozen=True)
class SelectionBox:
    """``origin`` is the (-,-,-) corner, ``axes`` unit directions, ``extents`` lengths along them."""

    origin: Vector
    axes: tuple[Vector, Vector, Vector]
    extents: tuple[float, float, float]

    def point(self, shares: tuple[float, float, float]) -> Vector:
        return self.origin + sum(
            (
                axis * (extent * share)
                for axis, extent, share in zip(self.axes, self.extents, shares)
            ),
            Vector(),
        )

    def corners(self) -> list[Vector]:
        return [
            self.point(
                ((index & 1) * 1.0, (index >> 1 & 1) * 1.0, (index >> 2 & 1) * 1.0)
            )
            for index in range(8)
        ]

    def handle_point(self, handle: layout.StretchHandle) -> Vector:
        return self.point(tuple(handle.share(axis) for axis in range(3)))

    def anchor(self, handle: layout.StretchHandle) -> Vector:
        return self.point(
            tuple(
                0.5 if not side else (0.0 if side > 0 else 1.0) for side in handle.sides
            )
        )

    @property
    def flat(self) -> tuple[bool, bool, bool]:
        return tuple(extent <= 1e-6 for extent in self.extents)

    def faces_seen(self, rv3d: bpy.types.RegionView3D) -> dict[tuple[int, int], bool]:
        seen: dict[tuple[int, int], bool] = {}
        view = rv3d.view_matrix.inverted()
        eye = view.translation
        forward = (view.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        for axis in range(3):
            for side in (-1, 1):
                normal = self.axes[axis] * side
                centre = self.point(
                    tuple(
                        0.5 if other != axis else (1.0 if side > 0 else 0.0)
                        for other in range(3)
                    )
                )
                seen[(axis, side)] = (
                    normal.dot(eye - centre) > 0.0
                    if rv3d.is_perspective
                    else normal.dot(-forward) > 0.0
                )
        return seen


def stretch_matrix(
    box: SelectionBox, anchor: Vector, factors: tuple[float, float, float]
) -> Matrix:
    frame = Matrix.Identity(4)
    for axis in range(3):
        frame.col[axis][:3] = box.axes[axis]
    frame.translation = anchor
    return frame @ Matrix.Diagonal((*factors, 1.0)) @ frame.inverted()


class StretchTarget:
    """Stretch from press-time channels without decomposing rotations or overwriting keyframes."""

    def __init__(self, obj) -> None:
        self.obj = obj
        world = obj.matrix_world.copy()
        self.origin = world.translation
        self.axes = [axis.normalized() for axis in world.to_3x3().col]
        self.to_parent = (
            obj.matrix_basis.to_3x3() @ world.to_3x3().inverted_safe()
            if obj.parent
            else Matrix.Identity(3)
        )
        self.loc_attr, self.scale_attr = (
            ("delta_location", "delta_scale")
            if obj.animation_data
            else ("location", "scale")
        )
        self.location = getattr(obj, self.loc_attr).copy()
        self.scale = getattr(obj, self.scale_attr).copy()

    def apply(self, matrix: Matrix) -> None:
        obj = self.obj
        delta = self.to_parent @ (matrix @ self.origin - self.origin)
        linear = matrix.to_3x3()
        location, scale = self.location.copy(), self.scale.copy()
        for i, axis in enumerate(self.axes):
            if not obj.lock_location[i]:
                location[i] += delta[i]
            if not obj.lock_scale[i] and axis.length_squared:
                scale[i] *= (linear @ axis).length
        setattr(obj, self.loc_attr, location)
        setattr(obj, self.scale_attr, scale)

    def restore(self) -> None:
        setattr(self.obj, self.loc_attr, self.location)
        setattr(self.obj, self.scale_attr, self.scale)


def control_available(context) -> bool:
    from .operators import get_host

    host = get_host()
    if host is None:
        return False
    if host.placer is not None and host.placer.is_active:
        return False
    obj = context.active_object
    if not (context.mode == "OBJECT" and obj is not None and obj.select_get()):
        return False
    root = instance_root(obj)
    if (
        root is None
        or not root.is_editable
        or any(instance_root(o) != root for o in context.selected_objects)
    ):
        return False
    return not studio_controls_visible(context)


def roots(parts) -> list:
    group = set(parts)
    result = []
    for obj in parts:
        parent = obj.parent
        while parent is not None and parent not in group:
            parent = parent.parent
        if parent is None:
            result.append(obj)
    return result


def selection_box(context, meshes, rotation: Matrix) -> SelectionBox | None:
    graph = context.evaluated_depsgraph_get()
    inverse = rotation.transposed()
    points: list[Vector] = []
    for obj in meshes:
        if obj and obj.type == "MESH":
            mesh = obj.evaluated_get(graph)
            points.extend(mesh_corners(mesh, inverse.to_4x4() @ mesh.matrix_world))
    if not points:
        return None
    low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return SelectionBox(
        rotation @ low, tuple(c.copy() for c in rotation.col), tuple(high - low)
    )


def basis(root, count: int) -> Matrix:
    return (
        root.matrix_world.to_quaternion().to_matrix()
        if count == 1
        else Matrix.Identity(3)
    )


class NEXUS_TRIPO_CANVAS_OT_stretch(bpy.types.Operator):
    bl_idname = "nexus_tripo_canvas.stretch"
    bl_label = "拉伸画布资产"
    bl_options = {"UNDO", "BLOCKING"}
    sides: IntVectorProperty(size=3, min=-1, max=1, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        global _active_stretch

        if not control_available(context):
            return {"CANCELLED"}
        root = instance_root(context.active_object)
        if root is None:
            return {"CANCELLED"}
        parts = members(context, root)
        objects = roots(parts)
        box = selection_box(context, parts, basis(root, len(objects)))
        if not box:
            return {"CANCELLED"}
        self.sides_used = tuple(
            0 if flat else n for flat, n in zip(box.flat, self.sides)
        )
        if not any(self.sides_used):
            return {"CANCELLED"}
        selectable = set(context.selectable_objects)
        if any(obj not in selectable or not obj.is_editable for obj in objects):
            return {"CANCELLED"}
        self.box = box
        handle = layout.StretchHandle("", self.sides_used)
        self.anchor, self.center = box.anchor(handle), box.point((0.5, 0.5, 0.5))
        grab = box.handle_point(handle)

        def project(p):
            return location_3d_to_region_2d(context.region, context.region_data, p)

        here = project(grab)
        if here is None:
            return {"CANCELLED"}
        self.screen_axes = []
        step = max(paint.world_per_pixel(context, grab) * 8.0, 0.000001)
        for axis in box.axes:
            nxt = project(grab + axis * step)
            self.screen_axes.append((nxt - here) / step if nxt is not None else None)
        self.press = (event.mouse_region_x, event.mouse_region_y)
        self.start = [StretchTarget(obj) for obj in objects]
        context.window_manager.modal_handler_add(self)
        _active_stretch = self
        return {"RUNNING_MODAL"}

    def apply_drag(self, context, event) -> None:
        drag = (
            event.mouse_region_x - self.press[0],
            event.mouse_region_y - self.press[1],
        )
        factors = layout.stretch_factors(
            self.screen_axes,
            self.box.extents,
            self.sides_used,
            drag,
            snap=event.ctrl,
            centred=event.alt,
        )
        if layout.keeps_ratio(self.sides_used, event.shift, flat=self.box.flat):
            factors = layout.even_factors(factors, self.sides_used, self.box.flat)
        matrix = stretch_matrix(
            self.box, self.center if event.alt else self.anchor, factors
        )
        for target in self.start:
            target.apply(matrix)
        context.view_layer.update()
        if context.area:
            context.area.tag_redraw()

    def modal(self, context, event):
        global _active_stretch
        from .operators import get_host

        if _active_stretch is not self:
            return {"CANCELLED"}
        host = get_host()
        if (
            host is None
            or (host.placer is not None and host.placer.is_active)
            or event.type in {"WINDOW_DEACTIVATE", "ESC", "RIGHTMOUSE"}
        ):
            self.cancel(context)
            return {"CANCELLED"}
        release = event.type == "LEFTMOUSE" and event.value == "RELEASE"
        if release or event.type in {
            "MOUSEMOVE",
            "INBETWEEN_MOUSEMOVE",
            "LEFT_SHIFT",
            "RIGHT_SHIFT",
            "LEFT_CTRL",
            "RIGHT_CTRL",
            "LEFT_ALT",
            "RIGHT_ALT",
        }:
            try:
                self.apply_drag(context, event)
            except ReferenceError:
                self.cancel(context)
                return {"CANCELLED"}
        if release:
            _active_stretch = None
            return {"FINISHED"}
        return {"RUNNING_MODAL"}

    def cancel(self, context) -> None:
        global _active_stretch

        if _active_stretch is not self:
            return
        _active_stretch = None
        for target in self.start:
            try:
                target.restore()
            except ReferenceError:
                continue
        if context is not None:
            try:
                context.view_layer.update()
            except Exception:  # noqa: BLE001
                pass
            if getattr(context, "area", None):
                context.area.tag_redraw()


class NEXUS_TRIPO_CANVAS_OT_box_action(bpy.types.Operator):
    bl_idname = "nexus_tripo_canvas.box_action"
    bl_label = "调整画布资产"
    bl_options = {"INTERNAL"}
    action: EnumProperty(
        items=[("LIFT", "升降", "沿上方向移动"), ("TURN", "旋转", "绕轴旋转")]
    )
    center: FloatVectorProperty(size=3)
    direction: FloatVectorProperty(size=3)

    def invoke(self, context, event):
        del event
        if not control_available(context):
            return {"CANCELLED"}
        select_instance(context)
        axis = Vector(self.direction).to_track_quat("Z", "Y").to_matrix()
        options = {
            "orient_matrix": axis,
            "orient_matrix_type": "GLOBAL",
            "constraint_axis": (False, False, True),
            "release_confirm": True,
        }
        if self.action == "TURN":
            result = bpy.ops.transform.rotate(
                "INVOKE_DEFAULT", True, center_override=tuple(self.center), **options
            )
        else:
            result = bpy.ops.transform.translate("INVOKE_DEFAULT", True, **options)
        return {"FINISHED"} if result & {"RUNNING_MODAL", "FINISHED"} else {"CANCELLED"}


class NEXUS_TRIPO_CANVAS_GT_raise_arrow(bpy.types.Gizmo):
    """Raise the selection along its up axis from the top of its bounding box."""

    bl_idname = "NEXUS_TRIPO_CANVAS_GT_raise_arrow"

    def _up(self) -> Vector:
        return self.matrix_basis.to_3x3() @ Vector((0.0, 0.0, 1.0))

    def draw(self, context) -> None:
        paint.draw_raise_arrow(
            context,
            self.matrix_basis.translation,
            up=self._up(),
            highlight=self.is_highlight,
            alpha=self.alpha,
        )

    def test_select(self, context: bpy.types.Context, location: Sequence[int]) -> int:
        return (
            0
            if paint.raise_arrow_hit(
                context, self.matrix_basis.translation, location, self._up()
            )
            else -1
        )


class NEXUS_TRIPO_CANVAS_GT_stretch_handle(bpy.types.Gizmo):
    """Stretch handle on the bounding box: corner square, edge bar, or face dot."""

    bl_idname = "NEXUS_TRIPO_CANVAS_GT_stretch_handle"
    kind = "corner"
    along = None

    def draw(self, context) -> None:
        center = self.matrix_basis.translation
        unit = (
            paint.world_per_pixel(context, center) * context.preferences.system.ui_scale
        )
        if unit <= 0.0 or context.region_data is None:
            return
        rotation = context.region_data.view_rotation
        right, up = (
            rotation @ Vector((1.0, 0.0, 0.0)),
            rotation @ Vector((0.0, 1.0, 0.0)),
        )
        if self.kind == "edge" and self.along is not None:
            paint.draw_edge_bar(
                context, center, self.along, highlight=self.is_highlight
            )
        elif self.kind == "face":
            paint.draw_face_dot(center, right, up, unit, highlight=self.is_highlight)
        else:
            paint.draw_corner_square(
                center, right, up, unit * 7.0 / 8.0, highlight=self.is_highlight
            )

    def test_select(self, context: bpy.types.Context, location: Sequence[int]) -> int:
        region, rv3d = context.region, context.region_data
        center = (
            location_3d_to_region_2d(region, rv3d, self.matrix_basis.translation)
            if rv3d is not None
            else None
        )
        if center is None:
            return -1
        direction = (1.0, 0.0)
        if self.kind == "edge" and self.along is not None:
            ahead = location_3d_to_region_2d(
                region,
                rv3d,
                self.matrix_basis.translation
                + self.along.normalized()
                * paint.world_per_pixel(context, self.matrix_basis.translation)
                * 10.0,
            )
            if ahead is not None:
                direction = (ahead.x - center.x, ahead.y - center.y)
        hit = layout.stretch_hit(
            self.kind,
            (center.x, center.y),
            direction,
            (float(location[0]), float(location[1])),
            context.preferences.system.ui_scale,
        )
        return 0 if hit else -1


class NEXUS_TRIPO_CANVAS_GT_box_outline(bpy.types.Gizmo):
    """Non-selectable purple bounding-box outline with dashed occluded back edges."""

    bl_idname = "NEXUS_TRIPO_CANVAS_GT_box_outline"
    corners = ()
    faces_seen = {}

    def draw(self, context) -> None:
        paint.draw_box_outline(context, self.corners, self.faces_seen)

    def test_select(self, context: bpy.types.Context, location: Sequence[int]) -> int:
        del context, location
        return -1


class NEXUS_TRIPO_CANVAS_GT_turn_arc(bpy.types.Gizmo):
    """Top horizontal rotation arc below the raise arrow."""

    bl_idname = "NEXUS_TRIPO_CANVAS_GT_turn_arc"
    points = ()
    screen_points = ()

    def draw(self, context) -> None:
        if not self.points:
            return
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.bind()
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float(
            "lineWidth",
            (5.0 if self.is_highlight else 4.0) * context.preferences.system.ui_scale,
        )
        shader.uniform_float("color", (*paint.HANDLE_COLOR, 1.0))
        batch_for_shader(shader, "LINE_STRIP", {"pos": self.points}).draw(shader)

    def test_select(self, context, location) -> int:
        reach = 6.0 * context.preferences.system.ui_scale
        return (
            0
            if any(
                layout.segment_distance(location, a, b) <= reach
                for a, b in zip(self.screen_points, self.screen_points[1:])
            )
            else -1
        )


class NEXUS_TRIPO_CANVAS_GGT_bounds(bpy.types.GizmoGroup):
    bl_idname = "NEXUS_TRIPO_CANVAS_GGT_bounds"
    bl_label = "Tripo 画布资产边框手柄"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"3D", "PERSISTENT"}

    @classmethod
    def poll(cls, context) -> bool:
        return control_available(context)

    def setup(self, context) -> None:
        self.outline = self.gizmos.new(NEXUS_TRIPO_CANVAS_GT_box_outline.bl_idname)
        self.outline.use_draw_modal = True
        self.outline.hide_select = True
        self.grips = []
        for handle in layout.stretch_handles():
            gizmo = self.gizmos.new(NEXUS_TRIPO_CANVAS_GT_stretch_handle.bl_idname)
            gizmo.kind = handle.kind
            gizmo.use_draw_modal = True
            gizmo.target_set_operator("nexus_tripo_canvas.stretch").sides = handle.sides
            self.grips.append((handle, gizmo))
        self.arrow = self.gizmos.new(NEXUS_TRIPO_CANVAS_GT_raise_arrow.bl_idname)
        self.arrow.alpha = 0.95
        self.arc = self.gizmos.new(NEXUS_TRIPO_CANVAS_GT_turn_arc.bl_idname)
        self.lift = self.arrow.target_set_operator("nexus_tripo_canvas.box_action")
        self.lift.action = "LIFT"
        self.turn = self.arc.target_set_operator("nexus_tripo_canvas.box_action")
        self.turn.action = "TURN"
        self.refresh(context)

    def refresh(self, context) -> None:
        root = instance_root(context.active_object)
        parts = members(context, root) if root else []
        self.root_id = root.session_uid if root else None
        self.mesh_ids = {o.name: o.session_uid for o in parts if o.type == "MESH"}
        self.root_count = len(roots(parts))

    def draw_prepare(self, context) -> None:
        root = instance_root(context.active_object)
        if not root:
            return
        if self.root_id != root.session_uid:
            self.refresh(context)
        meshes = [context.view_layer.objects.get(name) for name in self.mesh_ids]
        if any(
            o is None or o.session_uid != uid
            for o, uid in zip(meshes, self.mesh_ids.values())
        ):
            self.refresh(context)
            meshes = [context.view_layer.objects[name] for name in self.mesh_ids]
        meshes = (
            o
            for o in meshes
            if o.visible_get(view_layer=context.view_layer, viewport=context.space_data)
        )
        box = selection_box(context, meshes, basis(root, self.root_count))

        def project(p):
            return location_3d_to_region_2d(context.region, context.region_data, p)

        corners = box.corners() if box else []
        projected = [q for p in corners if (q := project(p)) is not None]
        visible = bool(projected)
        for g in (self.outline, self.arrow, self.arc):
            g.hide = not visible
        if not visible or box is None:
            for _, g in self.grips:
                g.hide = True
            return
        scale = context.preferences.system.ui_scale
        seen = box.faces_seen(context.region_data)
        self.outline.corners, self.outline.faces_seen = corners, seen
        board = bool(root.get(IMAGE_BOARD_KEY))
        up_index = 1 if board else 2
        up = box.axes[up_index]
        top = box.point(tuple(1 if i == up_index else 0.5 for i in range(3)))
        self.arrow.matrix_basis = (
            Matrix.Translation(top) @ up.to_track_quat("Z", "Y").to_matrix().to_4x4()
        )
        self.lift.direction = up
        self.turn.direction = box.axes[2]
        self.turn.center = box.point((0.5, 0.5, 0.5))
        frame = paint.arrow_frame(context, top, up)
        self.arrow.hide = frame is None
        view = context.region_data.view_rotation
        pixel = paint.world_per_pixel(context, top) * scale
        right, vertical = view @ Vector((1.0, 0.0, 0.0)), view @ Vector((0.0, 1.0, 0.0))
        self.arc.points = [
            top + pixel * (right * x + vertical * y) for x, y in TURN_ARC
        ]
        self.arc.screen_points = [
            q for p in self.arc.points if (q := project(p)) is not None
        ]
        self.arc.hide = len(self.arc.screen_points) < 2
        candidates = []
        for i, (handle, gizmo) in enumerate(self.grips):
            if not any(
                layout.stretched_sides(handle, box.flat)
            ) or not layout.handle_visible(handle, seen, box.flat):
                continue
            point = box.handle_point(handle)
            xy = project(point)
            if xy is None:
                continue
            gizmo.matrix_basis = Matrix.Translation(point)
            if handle.kind == "edge":
                gizmo.along = box.axes[handle.sides.index(0)]
            candidates.append((i, handle.kind, xy))
        if (top_xy := project(top)) is not None:
            arrow = layout.raise_arrow(*frame, scale)[:2] if frame else None
            candidates = layout.beside_main_handles(
                candidates, top_xy, self.arc.screen_points, arrow, scale=scale
            )
        span = math.hypot(
            max(q.x for q in projected) - min(q.x for q in projected),
            max(q.y for q in projected) - min(q.y for q in projected),
        )
        kept = set(layout.keep_stretch_handles(candidates, span, scale=scale))
        for i, (_, gizmo) in enumerate(self.grips):
            gizmo.hide = i not in kept


CONTROL_CLASSES = (
    NEXUS_TRIPO_CANVAS_OT_stretch,
    NEXUS_TRIPO_CANVAS_OT_box_action,
    NEXUS_TRIPO_CANVAS_GT_raise_arrow,
    NEXUS_TRIPO_CANVAS_GT_turn_arc,
    NEXUS_TRIPO_CANVAS_GT_stretch_handle,
    NEXUS_TRIPO_CANVAS_GT_box_outline,
    NEXUS_TRIPO_CANVAS_GGT_bounds,
)
