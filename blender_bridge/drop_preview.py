# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Prepare evaluated 3D preview triangles in an isolated Blender subprocess and draw at landing pose."""

from __future__ import annotations

import atexit
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import BadZipFile


def _import_preview_file(path: Path) -> None:
    import bpy

    ext = path.suffix.lower()
    if ext in {".glb", ".gltf"}:
        result = bpy.ops.import_scene.gltf(
            filepath=str(path),
            import_pack_images=False,
            disable_bone_shape=True,
            import_scene_extras=False,
            import_scene_as_collection=False,
        )
    elif ext == ".fbx":
        result = bpy.ops.import_scene.fbx(filepath=str(path), use_image_search=False, anim_offset=1.0)
    elif ext == ".obj":
        result = bpy.ops.wm.obj_import(filepath=str(path))
    elif ext == ".stl":
        result = bpy.ops.wm.stl_import(filepath=str(path))
    else:
        raise ValueError(f"不支持预览该模型格式：{ext}")
    if "FINISHED" not in result:
        raise ValueError("无法导入预览模型。")


def write_geometry(source: str, folder: str, settings: dict[str, Any]) -> None:
    """Subprocess entry: import source model and write triangulated preview + bounds to mesh.npz."""
    import bpy
    from mathutils import Matrix, Vector
    import numpy as np

    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = settings["fps"]
    scene.unit_settings.system, scene.unit_settings.scale_length = settings["unit"]
    scene.frame_set(settings["frame"], subframe=settings["subframe"])

    before = set(bpy.data.objects)
    _import_preview_file(Path(source))
    added = [obj for obj in bpy.data.objects if obj not in before]
    bpy.context.view_layer.update()

    correction = Matrix.Identity(4)
    norm = settings.get("normalize")
    if isinstance(norm, dict):
        scale = float(norm.get("scale") or 0.0)
        trans = norm.get("translation")
        if scale > 0.0 and isinstance(trans, list) and len(trans) == 3:
            tx, ty, tz = (float(v) for v in trans)
            correction = Matrix.Scale(1.0 / scale, 4) @ Matrix.Translation(Vector((-tx, tz, -ty)))

    graph = bpy.context.evaluated_depsgraph_get()
    vertices, faces, colors, corners = [], [], [], []
    offset = 0
    for obj in added:
        if obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.data
        world = correction @ evaluated.matrix_world
        corners.extend(world @ Vector(c) for c in evaluated.bound_box)
        mesh.calc_loop_triangles()
        if not mesh.loop_triangles:
            continue
        pos = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        normal = np.empty_like(pos)
        tri = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        mesh.vertices.foreach_get("co", pos.ravel())
        mesh.vertices.foreach_get("normal", normal.ravel())
        mesh.loop_triangles.foreach_get("vertices", tri.ravel())
        linear = np.asarray(world.to_3x3(), dtype=np.float32)
        vertices.append(pos @ linear.T + np.asarray(world.translation, dtype=np.float32))
        inv_lin = np.asarray(world.to_3x3().inverted_safe(), dtype=np.float32)
        normal = normal @ inv_lin
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-8)
        light = np.clip(normal @ np.array((-0.36, -0.48, 0.80), dtype=np.float32), 0.0, 1.0)
        tint = np.empty((len(pos), 4), dtype=np.float32)
        tint[:, :3] = 0.24 + light[:, None] * 0.58
        tint[:, 3] = 1.0
        colors.append(tint)
        faces.append(tri + offset)
        offset += len(pos)
    if not faces:
        raise ValueError("模型没有可预览的三角面。")
    np.savez(
        Path(folder) / "mesh.npz",
        pos=np.concatenate(vertices),
        color=np.concatenate(colors),
        faces=np.concatenate(faces),
        bounds=np.asarray([[c.x, c.y, c.z] for c in corners], dtype=np.float32),
    )


class DropPreview:
    """Manages an isolated preview worker and draws shaded 3D geometry + purple footprint ring."""

    def __init__(self) -> None:
        self.key: tuple[Any, ...] | None = None
        self.worker: subprocess.Popen[bytes] | None = None
        self.folder: TemporaryDirectory[str] | None = None
        self.batch: Any = None
        self.shader: Any = None
        self.data: tuple[Any, Any, Any] | None = None
        self.bounds: tuple[Any, ...] = ()
        self.marker_batches: tuple[Any, ...] | None = None
        self.error: str = ""

    def prepare(self, path: Path, scene: Any, *, normalize_meta: dict[str, Any] | None = None) -> None:
        import bpy

        stat = path.stat()
        settings = {
            "normalize": normalize_meta,
            "fps": [scene.render.fps, scene.render.fps_base],
            "unit": [scene.unit_settings.system, scene.unit_settings.scale_length],
            "frame": scene.frame_current,
            "subframe": scene.frame_subframe,
        }
        args = json.dumps(settings, sort_keys=True)
        key = (str(path), stat.st_mtime_ns, stat.st_size, args)
        if key == self.key and not self.error:
            return
        self.clear()
        self.key = key
        try:
            self.folder = TemporaryDirectory(prefix="nexus-canvas-preview-")
            self.worker = subprocess.Popen(
                [
                    bpy.app.binary_path,
                    "-b",
                    "--factory-startup",
                    "--offline-mode",
                    "--disable-autoexec",
                    "-t",
                    "1",
                    "--python-exit-code",
                    "1",
                    "-P",
                    __file__,
                    "--",
                    str(path),
                    self.folder.name,
                    args,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            atexit.register(self._stop_worker)
        except OSError:
            self.error = "无法准备模型轮廓，仍可点击放置。"
            self._stop_worker()

    def load(self) -> None:
        from mathutils import Vector
        import numpy as np

        if self.worker is None or self.worker.poll() is None:
            return
        try:
            if self.worker.returncode:
                raise ValueError("preview import failed")
            if self.folder is None:
                raise ValueError("preview folder missing")
            with np.load(Path(self.folder.name) / "mesh.npz", allow_pickle=False) as mesh:
                self.bounds = tuple(Vector(row) for row in mesh["bounds"])
                self.data = (mesh["pos"], mesh["color"], mesh["faces"])
        except (OSError, ValueError, BadZipFile, KeyError, EOFError, MemoryError):
            self.error = "无法读取模型轮廓，仍可点击放置。"
        finally:
            self._stop_worker()

    def _stop_worker(self) -> None:
        atexit.unregister(self._stop_worker)
        if self.worker is not None:
            if self.worker.poll() is None:
                self.worker.kill()
            self.worker.wait()
            self.worker = None
        if self.folder is not None:
            self.folder.cleanup()
            self.folder = None

    def clear(self) -> None:
        self._stop_worker()
        self.key = None
        self.batch = None
        self.shader = None
        self.data = None
        self.bounds = ()
        self.marker_batches = None
        self.error = ""

    def draw(self, context: Any, dest: dict[str, Any]) -> None:
        import gpu
        from bpy_extras import view3d_utils
        from gpu_extras.batch import batch_for_shader
        from mathutils import Matrix, Quaternion, Vector
        from .scene_io import bounds_center, landing_matrix

        if self.data is not None:
            pos, color, faces = self.data
            try:
                self.shader = gpu.shader.from_builtin("SMOOTH_COLOR")
                self.batch = batch_for_shader(
                    self.shader, "TRIS", {"pos": pos, "color": color}, indices=faces
                )
            except (MemoryError, RuntimeError):
                self.error = "无法显示模型轮廓，仍可点击放置。"
            finally:
                self.data = None

        blend, depth, mask = (
            gpu.state.blend_get(),
            gpu.state.depth_test_get(),
            gpu.state.depth_mask_get(),
        )
        try:
            center = Vector(dest["position"])
            footprint = 0.0
            if self.batch is not None and self.bounds:
                matrix = landing_matrix(self.bounds, dest)
                anchor = bounds_center(self.bounds, bottom=True)
                center = matrix @ anchor
                footprint = max((p - anchor).xy.length for p in self.bounds) * 1.04
                gpu.state.depth_test_set("LESS_EQUAL")
                gpu.state.depth_mask_set(True)
                gpu.state.blend_set("ALPHA")
                with gpu.matrix.push_pop():
                    gpu.matrix.multiply_matrix(matrix)
                    self.batch.draw(self.shader)

            gpu.state.depth_mask_set(False)
            gpu.state.depth_test_set("NONE")
            gpu.state.blend_set("ALPHA")
            xy = view3d_utils.location_3d_to_region_2d(
                context.region, context.region_data, center
            )
            if xy is None:
                return
            edge = view3d_utils.region_2d_to_location_3d(
                context.region,
                context.region_data,
                (xy.x + 26.0 * context.preferences.system.ui_scale, xy.y),
                center,
            )
            radius = max(footprint, (edge - center).length)
            rotation = Quaternion(dest["rotation"])
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            if self.marker_batches is None:
                ring = [
                    (math.cos(t), math.sin(t), 0.0)
                    for t in (i * math.tau / 64 for i in range(65))
                ]
                tip = [(-0.16, -0.88, 0.0), (0.0, -1.32, 0.0), (0.16, -0.88, 0.0)]
                self.marker_batches = tuple(
                    batch_for_shader(shader, "LINE_STRIP", {"pos": points})
                    for points in (ring, tip)
                )
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(
                    Matrix.LocRotScale(center, rotation, Vector((radius,) * 3))
                )
                shader.bind()
                shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
                for width, color in (
                    (4.0, (0.16, 0.07, 0.30, 0.92)),
                    (2.0, (0.75, 0.51, 1.0, 1.0)),
                ):
                    shader.uniform_float(
                        "lineWidth", width * context.preferences.system.ui_scale
                    )
                    shader.uniform_float("color", color)
                    for batch in self.marker_batches:
                        batch.draw(shader)
        finally:
            gpu.state.depth_mask_set(mask)
            gpu.state.depth_test_set(depth)
            gpu.state.blend_set(blend)


if __name__ == "__main__":
    _source, _folder, _options = sys.argv[sys.argv.index("--") + 1 :]
    write_geometry(_source, _folder, json.loads(_options))
