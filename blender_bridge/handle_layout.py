# SPDX-FileCopyrightText: 2026 Tripo
# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
# Modified 2026 by ACGGIT, sunkanwei: adapted from Tripo InfHeartOS 1.0.10 / Nexus Tripo for Nexus Tripo Canvas.
"""Bounding-box handle screen geometry, visibility filtering, hit tests, and stretch math.

Pure geometry in region pixels (y up, matching Blender's region coordinates):
raise arrow shape, box handle visibility and de-duplication, hit tests, and
per-axis stretch factors (uniform, free, or centered).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

Point = tuple[float, float]

ARROW_GAP = 16.0
ARROW_LENGTH = 38.0
ARROW_SHAFT = 5.0
ARROW_HEAD_WIDTH = 16.0
ARROW_HEAD_LENGTH = 13.0
HIT_SLACK = 3.0


def segment_distance(point: Point, start: Point, end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy
    t = (
        0.0
        if length <= 1e-12
        else max(
            0.0,
            min(
                1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length
            ),
        )
    )
    return math.hypot(point[0] - (start[0] + dx * t), point[1] - (start[1] + dy * t))


def clearance(
    point: Point, top: Point, ring: Sequence[Point], arrow: tuple[Point, Point] | None
) -> float:
    """Distance from ``point`` to the nearest main handle (turn arc, raise arrow, or top centre)."""
    nearest = math.hypot(point[0] - top[0], point[1] - top[1])
    for start, end in zip(ring, ring[1:]):
        nearest = min(nearest, segment_distance(point, start, end))
    if arrow is not None:
        nearest = min(nearest, segment_distance(point, *arrow))
    return nearest


def raise_arrow(
    top: Point, up: Point, scale: float = 1.0
) -> tuple[Point, Point, tuple[Point, ...], tuple[Point, ...]]:
    """Raise arrow base, tip, shaft quad, and head triangle in region pixels."""
    length = math.hypot(*up)
    ux, uy = (up[0] / length, up[1] / length) if length > 1e-9 else (0.0, 1.0)
    nx, ny = -uy, ux

    def at(along: float, side: float) -> Point:
        return (
            top[0] + (ux * along + nx * side) * scale,
            top[1] + (uy * along + ny * side) * scale,
        )

    start, end = ARROW_GAP, ARROW_GAP + ARROW_LENGTH
    neck = end - ARROW_HEAD_LENGTH
    half_shaft, half_head = ARROW_SHAFT * 0.5, ARROW_HEAD_WIDTH * 0.5
    shaft = (
        at(start, half_shaft),
        at(neck, half_shaft),
        at(neck, -half_shaft),
        at(start, -half_shaft),
    )
    head = (at(end, 0.0), at(neck, half_head), at(neck, -half_head))
    return at(start, 0.0), at(end, 0.0), shaft, head


def arrow_hit(point: Point, top: Point, up: Point, scale: float = 1.0) -> bool:
    """Whether ``point`` hits the raise arrow within ``HIT_SLACK``."""
    base, tip, _shaft, _head = raise_arrow(top, up, scale)
    dx, dy = tip[0] - base[0], tip[1] - base[1]
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return False
    along = ((point[0] - base[0]) * dx + (point[1] - base[1]) * dy) / length
    across = abs((point[0] - base[0]) * dy - (point[1] - base[1]) * dx) / length
    slack = HIT_SLACK * scale
    if along < -slack or along > length + slack:
        return False
    neck = length - ARROW_HEAD_LENGTH * scale
    if along <= neck:
        return across <= ARROW_SHAFT * 0.5 * scale + slack
    share = max(0.0, min(1.0, (length - along) / (ARROW_HEAD_LENGTH * scale)))
    return across <= ARROW_HEAD_WIDTH * 0.5 * scale * share + slack


STRETCH_DEDUPE = 16.0
STRETCH_CORNERS_ONLY = 90.0
STRETCH_NONE = 45.0
STRETCH_REACH = 9.0
EDGE_REACH = 6.0
EDGE_HALF = 9.0
EDGE_ON_SHARE = 0.2
MIN_FACTOR = 0.01
_KIND_ORDER = {"corner": 0, "face": 1, "edge": 2}


@dataclass(frozen=True)
class StretchHandle:
    """``sides`` is -1, 0, or +1 per box axis; 0 for axes this handle does not stretch."""

    kind: str
    sides: tuple[int, int, int]

    @property
    def axes(self) -> tuple[int, ...]:
        return tuple(axis for axis in range(3) if self.sides[axis])

    def share(self, axis: int) -> float:
        return 0.5 if not self.sides[axis] else (1.0 if self.sides[axis] > 0 else 0.0)


def stretch_handles() -> tuple[StretchHandle, ...]:
    """All 26 handles of a bounding box: 8 corners, 6 faces, and 12 edges."""
    corners = tuple(
        StretchHandle("corner", (sx, sy, sz))
        for sx in (-1, 1)
        for sy in (-1, 1)
        for sz in (-1, 1)
    )
    faces = tuple(
        StretchHandle("face", tuple(side if axis == face else 0 for axis in range(3)))
        for face in range(3)
        for side in (-1, 1)
    )
    edges = []
    for along in range(3):
        first, second = (axis for axis in range(3) if axis != along)
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                sides = [0, 0, 0]
                sides[first], sides[second] = s1, s2
                edges.append(StretchHandle("edge", tuple(sides)))
    return corners + faces + tuple(edges)


def handle_visible(
    handle: StretchHandle,
    faces_seen: dict[tuple[int, int], bool],
    flat: Sequence[bool] = (False, False, False),
) -> bool:
    if handle.kind == "face":
        axis = handle.axes[0]
        return not flat[axis] and faces_seen.get((axis, handle.sides[axis]), False)
    return any(
        faces_seen.get((axis, handle.sides[axis]), False) for axis in handle.axes
    )


def stretched_sides(
    handle: StretchHandle, flat: Sequence[bool]
) -> tuple[int, int, int]:
    return tuple(0 if flat[axis] else side for axis, side in enumerate(handle.sides))


def keep_stretch_handles(
    candidates: Sequence[tuple[int, str, Point]], span: float, *, scale: float = 1.0
) -> list[int]:
    if span < STRETCH_NONE * scale:
        return []
    ordered = sorted(candidates, key=lambda item: _KIND_ORDER[item[1]])
    if span < STRETCH_CORNERS_ONLY * scale:
        ordered = [item for item in ordered if item[1] == "corner"]
    kept: list[tuple[int, Point]] = []
    for index, _kind, point in ordered:
        if all(
            math.hypot(point[0] - other[0], point[1] - other[1])
            >= STRETCH_DEDUPE * scale
            for _i, other in kept
        ):
            kept.append((index, point))
    return [index for index, _point in kept]


STRETCH_CLEAR = 18.0
UP_DOT = 1.5


def beside_main_handles(
    candidates: Sequence[tuple[int, str, Point]],
    top: Point,
    ring: Sequence[Point],
    arrow: tuple[Point, Point] | None,
    *,
    scale: float = 1.0,
) -> list[tuple[int, str, Point]]:
    kept = []
    for item in candidates:
        point = item[2]
        up_dot = item[1] in {"face", "edge"} and math.dist(point, top) <= UP_DOT * scale
        clear = clearance(point, top, ring, arrow) >= STRETCH_CLEAR * scale
        if up_dot or clear:
            kept.append(item)
    return kept


def stretch_hit(
    kind: str, centre: Point, direction: Point, location: Point, scale: float = 1.0
) -> bool:
    if kind == "edge":
        length = math.hypot(*direction) or 1.0
        ux, uy = direction[0] / length, direction[1] / length
        half = EDGE_HALF * scale
        start = (centre[0] - ux * half, centre[1] - uy * half)
        end = (centre[0] + ux * half, centre[1] + uy * half)
        return segment_distance(location, start, end) <= EDGE_REACH * scale
    reach = STRETCH_REACH * scale
    if kind == "corner":
        return (
            abs(location[0] - centre[0]) <= reach
            and abs(location[1] - centre[1]) <= reach
        )
    return math.hypot(location[0] - centre[0], location[1] - centre[1]) <= reach


def _solve(matrix: list[list[float]], values: list[float]) -> list[float]:
    size = len(values)
    rows = [row[:] + [value] for row, value in zip(matrix, values)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        rows[column], rows[pivot] = rows[pivot], rows[column]
        if abs(rows[column][column]) < 1e-12:
            return [0.0] * size
        for row in range(size):
            if row != column:
                ratio = rows[row][column] / rows[column][column]
                rows[row] = [a - ratio * b for a, b in zip(rows[row], rows[column])]
    return [rows[row][size] / rows[row][row] for row in range(size)]


def keeps_ratio(
    sides: Sequence[int],
    shift: bool,
    *,
    flat: Sequence[bool] | None = None,
) -> bool:
    if is_corner(sides, flat):
        return not shift
    return bool(shift)


def is_corner(sides: Sequence[int], flat: Sequence[bool] | None = None) -> bool:
    axes = [axis for axis in range(len(sides)) if not (flat and flat[axis])]
    return len(axes) >= 2 and all(sides[axis] for axis in axes)


def even_factors(
    factors: Sequence[float], sides: Sequence[int], flat: Sequence[bool]
) -> tuple[float, ...]:
    moving = [factors[axis] for axis in range(len(factors)) if sides[axis]]
    if not moving:
        return tuple(factors)
    factor = max(moving, key=lambda value: abs(value - 1.0))
    return tuple(1.0 if flat[axis] else factor for axis in range(len(factors)))


def stretch_factors(
    screen_axes: Sequence[Point | None],
    extents: Sequence[float],
    sides: Sequence[int],
    drag: Point,
    *,
    snap: bool = False,
    centred: bool = False,
) -> tuple[float, float, float]:
    stretched = [
        axis
        for axis in range(3)
        if sides[axis] and extents[axis] > 1e-9 and screen_axes[axis]
    ]
    lengths = {axis: math.hypot(*screen_axes[axis]) for axis in stretched}
    longest = max(lengths.values(), default=0.0)
    used = [
        axis
        for axis in stretched
        if longest > 1e-9 and lengths[axis] >= longest * EDGE_ON_SHARE
    ]
    rate = 2.0 if centred else 1.0
    dx, dy = drag[0] * rate, drag[1] * rate
    moves = [0.0, 0.0, 0.0]
    if used:
        damping = longest * longest * 1e-3
        jac = [screen_axes[axis] for axis in used]
        normal = [
            [
                a[0] * b[0] + a[1] * b[1] + (damping if i == j else 0.0)
                for j, b in enumerate(jac)
            ]
            for i, a in enumerate(jac)
        ]
        solved = _solve(normal, [a[0] * dx + a[1] * dy for a in jac])
        for axis, move in zip(used, solved):
            moves[axis] = move
    factors = []
    for axis in range(3):
        if axis not in stretched:
            factors.append(1.0)
            continue
        factor = (extents[axis] + sides[axis] * moves[axis]) / extents[axis]
        factor = max(0.1, round(factor * 10.0) / 10.0) if snap else factor
        factors.append(max(MIN_FACTOR, factor))
    return factors[0], factors[1], factors[2]
