# SPDX-FileCopyrightText: 2026 Tripo
# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
# Modified 2026 by ACGGIT, sunkanwei: adapted from Tripo InfHeartOS 1.0.10 / Nexus Tripo for Nexus Tripo Canvas.
"""GPU drawing helpers for purple 3D bounding-box handles at constant screen size."""

from __future__ import annotations

from collections.abc import Sequence
import math

import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from .handle_layout import arrow_hit, raise_arrow

RIM_PX = 8.0
FACE_PX = 5.0
RIM_ALPHA = 0.85
FACE = (0.97, 0.97, 0.98, 1.0)
HANDLE_COLOR = (0.48, 0.40, 1.0)

_MIN_ARROW_SHARE = 0.2
_WORLD_UP = Vector((0.0, 0.0, 1.0))

BOX_ALPHA = 0.9
HIDDEN_ALPHA = 0.3
FACE_DOT_PX = 6.5
FACE_DOT_CORE_PX = 2.8
EDGE_BAR_HALF_PX = 9.0
EDGE_BAR_WIDTH_PX = 7.0
_CIRCLE_STEPS = 20


def world_per_pixel(context: bpy.types.Context, depth: Vector) -> float:
    origin = location_3d_to_region_2d(context.region, context.region_data, depth)
    if origin is None:
        return 0.0
    near = region_2d_to_location_3d(
        context.region, context.region_data, (origin.x, origin.y), depth
    )
    far = region_2d_to_location_3d(
        context.region, context.region_data, (origin.x + 1.0, origin.y), depth
    )
    return (far - near).length


def draw_corner_square(
    center: Vector, right: Vector, up: Vector, unit: float, *, highlight: bool
) -> None:
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.bind()
    blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    rim = (*HANDLE_COLOR, 1.0 if highlight else RIM_ALPHA)
    try:
        for half, color in ((RIM_PX, rim), (FACE_PX, FACE)):
            size = half * unit
            corners = [
                center + right * (dx * size) + up * (dy * size)
                for dx, dy in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0))
            ]
            shader.uniform_float("color", color)
            batch_for_shader(
                shader, "TRIS", {"pos": [corners[i] for i in (0, 1, 2, 0, 2, 3)]}
            ).draw(shader)
    finally:
        gpu.state.blend_set(blend)


def arrow_frame(
    context: bpy.types.Context, top: Vector, up: Vector = _WORLD_UP
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    region, rv3d = context.region, context.region_data
    base = (
        location_3d_to_region_2d(region, rv3d, top)
        if region is not None and rv3d is not None
        else None
    )
    if base is None:
        return None
    step = max(world_per_pixel(context, top), 1e-6) * 20.0
    direction = up.normalized() if up.length > 1e-9 else _WORLD_UP
    ahead = location_3d_to_region_2d(region, rv3d, top + direction * step)
    if ahead is None:
        return None
    screen_up = (ahead.x - base.x, ahead.y - base.y)
    if (screen_up[0] ** 2 + screen_up[1] ** 2) ** 0.5 < 20.0 * _MIN_ARROW_SHARE:
        return None
    return (base.x, base.y), screen_up


def draw_raise_arrow(
    context: bpy.types.Context,
    top: Vector,
    *,
    up: Vector = _WORLD_UP,
    highlight: bool,
    alpha: float,
) -> None:
    frame = arrow_frame(context, top, up)
    if frame is None:
        return
    region, rv3d = context.region, context.region_data
    _base, _tip, shaft, head = raise_arrow(*frame, context.preferences.system.ui_scale)
    world = [
        region_2d_to_location_3d(region, rv3d, point, top) for point in (*shaft, *head)
    ]
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("color", (*HANDLE_COLOR, 1.0 if highlight else alpha))
    blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    try:
        batch_for_shader(
            shader, "TRIS", {"pos": [world[i] for i in (0, 1, 2, 0, 2, 3, 4, 5, 6)]}
        ).draw(shader)
    finally:
        gpu.state.blend_set(blend)


def raise_arrow_hit(
    context: bpy.types.Context,
    top: Vector,
    location: Sequence[int],
    up: Vector = _WORLD_UP,
) -> bool:
    frame = arrow_frame(context, top, up)
    return frame is not None and arrow_hit(
        (float(location[0]), float(location[1])),
        *frame,
        context.preferences.system.ui_scale,
    )


def draw_box_outline(
    context: bpy.types.Context,
    corners: Sequence[Vector],
    faces_seen: dict[tuple[int, int], bool],
) -> None:
    region = context.region
    if region is None or len(corners) != 8:
        return
    ui_scale = context.preferences.system.ui_scale
    solid, hidden = [], []
    for axis in range(3):
        first, second = (other for other in range(3) if other != axis)
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                ends = []
                for side in (-1, 1):
                    sides = [0, 0, 0]
                    sides[axis], sides[first], sides[second] = side, s1, s2
                    ends.append(
                        corners[
                            (sides[0] > 0) | (sides[1] > 0) << 1 | (sides[2] > 0) << 2
                        ]
                    )
                seen = faces_seen.get((first, s1), False) or faces_seen.get(
                    (second, s2), False
                )
                if seen:
                    solid += ends
                else:
                    unit = world_per_pixel(context, ends[0]) or world_per_pixel(
                        context, ends[1]
                    )
                    hidden += _dashes(ends[0], ends[1], 3.0 * unit * ui_scale)
    color = HANDLE_COLOR
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("viewportSize", (region.width, region.height))
    blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    try:
        for points, alpha, width in (
            (solid, BOX_ALPHA, 1.5),
            (hidden, HIDDEN_ALPHA, 1.0),
        ):
            if points:
                shader.uniform_float("lineWidth", width * ui_scale)
                shader.uniform_float("color", (*color, alpha))
                batch_for_shader(shader, "LINES", {"pos": points}).draw(shader)
    finally:
        gpu.state.blend_set(blend)


def _dashes(start: Vector, end: Vector, dash: float) -> list[Vector]:
    length = (end - start).length
    if dash <= 0.0 or length <= dash:
        return [start, end]
    points = []
    dash = max(dash, length / 1024)
    position = 0.0
    while position < length:
        points += [
            start.lerp(end, position / length),
            start.lerp(end, min(length, position + dash) / length),
        ]
        position += dash * 2.0
    return points


def draw_face_dot(
    center: Vector, right: Vector, up: Vector, unit: float, *, highlight: bool
) -> None:
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.bind()
    blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    try:
        for radius, color in (
            (
                FACE_DOT_PX + (1.0 if highlight else 0.0),
                (*HANDLE_COLOR, 1.0 if highlight else RIM_ALPHA),
            ),
            (FACE_DOT_CORE_PX, FACE),
        ):
            rim = [
                center
                + (
                    right * math.cos(step / _CIRCLE_STEPS * math.tau)
                    + up * math.sin(step / _CIRCLE_STEPS * math.tau)
                )
                * radius
                * unit
                for step in range(_CIRCLE_STEPS)
            ]
            tris = [
                point
                for index in range(_CIRCLE_STEPS)
                for point in (center, rim[index], rim[index - 1])
            ]
            shader.uniform_float("color", color)
            batch_for_shader(shader, "TRIS", {"pos": tris}).draw(shader)
    finally:
        gpu.state.blend_set(blend)


def draw_edge_bar(
    context: bpy.types.Context, center: Vector, along: Vector, *, highlight: bool
) -> None:
    region = context.region
    unit = world_per_pixel(context, center)
    if region is None or unit <= 0.0:
        return
    ui_scale = context.preferences.system.ui_scale
    direction = along.normalized() if along.length > 1e-9 else Vector((1.0, 0.0, 0.0))
    half = (EDGE_BAR_HALF_PX + (1.5 if highlight else 0.0)) * unit * ui_scale
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float(
        "lineWidth", (EDGE_BAR_WIDTH_PX + (1.0 if highlight else 0.0)) * ui_scale
    )
    shader.uniform_float("color", (*HANDLE_COLOR, 1.0 if highlight else RIM_ALPHA))
    blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    try:
        batch_for_shader(
            shader,
            "LINES",
            {"pos": [center - direction * half, center + direction * half]},
        ).draw(shader)
    finally:
        gpu.state.blend_set(blend)
