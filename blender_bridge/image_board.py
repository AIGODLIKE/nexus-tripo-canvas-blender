# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Textured, renderable 3D image board shared by live placement preview and scene import."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import bpy
from mathutils import Matrix, Quaternion, Vector

UVS = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))


def quad(size) -> list[tuple[float, float, float]]:
    w, h = size
    if min(w, h) <= 0:
        raise ValueError("无法读取图片尺寸。")
    unit = 2.0 / max(w, h)
    return [((u - 0.5) * w * unit, v * h * unit, 0.0) for u, v in UVS]


def pose(dest: dict[str, Any]) -> Matrix:
    return (
        Matrix.Translation(Vector(dest["position"]))
        @ Quaternion(dest["rotation"]).to_matrix().to_4x4()
    )


def destination(context, ray, spin: float) -> dict[str, Any]:
    hit, point, normal, _, fallback = ray
    rotation = context.region_data.view_rotation.copy()
    position = (point if hit else fallback).copy()
    if hit and abs(normal.z) < 0.7:
        facing = rotation @ Vector((0.0, 0.0, 1.0))
        if normal.dot(facing) < 0.0:
            normal = -normal
        rotation = normal.to_track_quat("Z", "Y")
        position += normal * 0.002
    rotation @= Quaternion((0.0, 0.0, 1.0), spin)
    return {"position": list(position), "rotation": list(rotation)}


def default_destination(context) -> dict[str, Any]:
    cursor = context.scene.cursor.location.copy() if context.scene else Vector((0.0, 0.0, 0.0))
    rv3d = getattr(context, "region_data", None)
    if rv3d is not None:
        rotation = rv3d.view_rotation.copy()
    else:
        rotation = Quaternion((1.0, 0.0, 0.0), 1.5707963267948966)
    return {"position": list(cursor), "rotation": list(rotation)}


def load(path: Path | str):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        quad(image.size)
    except Exception:
        bpy.data.images.remove(image)
        raise
    return image


def place(
    context,
    collection,
    path: Path | str,
    asset: dict[str, Any],
    dest: dict[str, Any] | None = None,
) -> list:
    image = load(path)
    image.pack()
    name = asset.get("name") or "Tripo 图片板"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(quad(image.size), [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new()
    for loop in mesh.loops:
        uv.uv[loop.index].vector = UVS[loop.vertex_index]

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "CLIP"
    emission = nodes.new("ShaderNodeEmission")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader")
    output = nodes.new("ShaderNodeOutputMaterial")
    links.new(texture.outputs["Color"], emission.inputs["Color"])
    links.new(texture.outputs["Alpha"], mix.inputs[0])
    links.new(transparent.outputs[0], mix.inputs[1])
    links.new(emission.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], output.inputs["Surface"])
    nodes.active = texture
    mesh.materials.append(mat)

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.matrix_world = pose(dest if dest is not None else default_destination(context))
    obj["nexus_tripo_canvas_asset_id"] = asset["id"]
    obj["nexus_tripo_canvas_instance_root"] = True
    obj["nexus_tripo_canvas_image_board"] = True

    view = context.space_data
    if isinstance(view, bpy.types.SpaceView3D) and view.local_view:
        obj.local_view_set(view, True)
    for other in tuple(context.selected_objects):
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    if isinstance(view, bpy.types.SpaceView3D) and view.shading.type == "SOLID":
        view.shading.color_type = "TEXTURE"
    context.view_layer.update()
    return [obj]


class BoardPreview:
    """Live GPU preview of an image board in SpaceView3D POST_VIEW during click-to-place."""

    def __init__(self, path: Path | str) -> None:
        self.image = load(path)
        self.vertices = quad(self.image.size)
        self.texture = None
        self.batch = None
        self.shader = None

    def draw(self, dest: dict[str, Any]) -> None:
        import gpu
        from gpu_extras.batch import batch_for_shader

        if self.batch is None:
            self.shader = gpu.shader.from_builtin("IMAGE_SCENE_LINEAR_TO_REC709_SRGB")
            self.texture = gpu.texture.from_image(self.image)
            self.batch = batch_for_shader(
                self.shader,
                "TRIS",
                {"pos": self.vertices, "texCoord": UVS},
                indices=((0, 1, 2), (0, 2, 3)),
            )
        blend, depth, mask = (
            gpu.state.blend_get(),
            gpu.state.depth_test_get(),
            gpu.state.depth_mask_get(),
        )
        try:
            gpu.state.blend_set(
                "ALPHA_PREMULT" if self.image.alpha_mode == "PREMUL" else "ALPHA"
            )
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.depth_mask_set(False)
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(pose(dest))
                self.shader.bind()
                self.shader.uniform_sampler("image", self.texture)
                self.batch.draw(self.shader)
        finally:
            gpu.state.blend_set(blend)
            gpu.state.depth_test_set(depth)
            gpu.state.depth_mask_set(mask)

    def close(self) -> None:
        self.batch = self.texture = self.shader = None
        image, self.image = self.image, None
        if image is not None:
            try:
                bpy.data.images.remove(image)
            except ReferenceError:
                pass
