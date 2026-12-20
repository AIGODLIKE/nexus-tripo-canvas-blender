# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python media inspection (PNG/JPEG/WebP dimensions, GLB/glTF/OBJ/STL face stats, fallback thumbnails)."""

from __future__ import annotations

import json
import math
import mmap
from pathlib import Path
import struct
import zlib

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MODEL_EXTENSIONS = frozenset({".glb", ".gltf", ".fbx", ".obj", ".stl", ".usdz", ".3mf"})
UPLOAD_MODEL_EXTENSIONS = frozenset({".glb", ".gltf", ".fbx", ".obj", ".stl"})
BLENDER_IMPORTABLE_MODEL_EXTENSIONS = frozenset({".glb", ".gltf", ".fbx", ".obj", ".stl"})
MIME_BY_EXTENSION = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".fbx": "application/octet-stream",
    ".obj": "text/plain",
    ".stl": "application/octet-stream",
    ".usdz": "model/vnd.usdz+zip",
    ".3mf": "application/vnd.ms-package.3dmanufacturing-3dmodel+xml",
    ".zip": "application/zip",
}


def equivalent_triangles(tri_count: int = 0, quad_count: int = 0) -> int:
    """Compute equivalent triangle count (each quad counts as 2 triangles per Tripo Smart UV)."""
    return max(0, int(tri_count)) + 2 * max(0, int(quad_count))


def mime_for_extension(path: Path | str) -> str:
    ext = Path(path).suffix.lower()
    return MIME_BY_EXTENSION.get(ext, "application/octet-stream")


def sniff_file_extension(path: Path | str, fallback: str = "") -> str:
    """Identify file extension from binary magic bytes with fallback."""
    file_path = Path(path)
    with file_path.open("rb") as stream:
        magic = stream.read(16)
    if magic.startswith(b"glTF"):
        return ".glb"
    if magic.startswith(b"Kaydara FBX") or magic.startswith(b"; FBX"):
        return ".fbx"
    if magic.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if magic.startswith(b"\xff\xd8"):
        return ".jpg"
    if len(magic) >= 12 and magic[:4] == b"RIFF" and magic[8:12] == b"WEBP":
        return ".webp"
    if magic.startswith(b"PK\x03\x04"):
        if fallback in {".3mf", ".usdz", ".zip"}:
            return fallback
        return ".zip"
    if fallback:
        return fallback
    return file_path.suffix.lower()


def inspect_image_dimensions(path: Path | str) -> tuple[int, int]:
    """Read PNG, JPEG, or WebP dimensions using pure Python stdlib."""
    with Path(path).open("rb") as stream:
        header = stream.read(32)
        if header.startswith(b"\x89PNG\r\n\x1a\n") and len(header) >= 24 and header[12:16] == b"IHDR":
            width, height = struct.unpack(">II", header[16:24])
            if width > 0 and height > 0:
                return int(width), int(height)
        if len(header) >= 30 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
            chunk = header[12:16]
            if chunk == b"VP8X":
                w = 1 + int.from_bytes(header[24:27], "little")
                h = 1 + int.from_bytes(header[27:30], "little")
                return w, h
            if chunk == b"VP8 " and len(header) >= 30:
                w = struct.unpack("<H", header[26:28])[0] & 0x3FFF
                h = struct.unpack("<H", header[28:30])[0] & 0x3FFF
                if w > 0 and h > 0:
                    return w, h
            if chunk == b"VP8L" and len(header) >= 25:
                bits = struct.unpack("<I", header[21:25])[0]
                w = (bits & 0x3FFF) + 1
                h = ((bits >> 14) & 0x3FFF) + 1
                return w, h
        if header.startswith(b"\xff\xd8"):
            stream.seek(2)
            while stream.read(1) == b"\xff":
                marker = stream.read(1)
                while marker == b"\xff":
                    marker = stream.read(1)
                if not marker or marker in (b"\xda", b"\xd9"):
                    break
                # Standalone markers without a 2-byte length field (TEM / RST0..RST7)
                if marker[0] == 0x01 or (0xD0 <= marker[0] <= 0xD7):
                    continue
                raw = stream.read(2)
                if len(raw) != 2:
                    break
                length = int.from_bytes(raw, "big")
                if length < 2:
                    break
                if marker[0] in {
                    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                }:
                    data = stream.read(5)
                    if len(data) == 5:
                        h, w = struct.unpack(">HH", data[1:])
                        if w > 0 and h > 0:
                            return int(w), int(h)
                    break
                stream.seek(length - 2, 1)
    raise ValueError("无法读取图片尺寸，请提供完整的 PNG、JPEG 或 WebP 图片。")


def _inspect_gltf_doc(doc: dict) -> tuple[int, list[str]]:
    if not isinstance(doc, dict):
        raise ValueError("无效的 glTF 文档结构。")
    for src in (doc.get("images") or []) + (doc.get("buffers") or []):
        if not isinstance(src, dict):
            continue
        uri = src.get("uri", "")
        if isinstance(uri, str) and uri.strip() and not uri.strip().startswith("data:"):
            raise ValueError(
                "glTF 文件包含外部缓冲或贴图引用（非自包含），单文件上传将丢失数据；请改为导出自包含的 .glb 或内嵌 data URI 的 .gltf。"
            )
    mesh_counts: list[int] = []
    accessors = doc.get("accessors") or []
    for mesh in doc.get("meshes") or []:
        total = 0
        for primitive in mesh.get("primitives") or []:
            mode = primitive.get("mode", 4)
            accessor_idx = primitive.get("indices", primitive.get("attributes", {}).get("POSITION"))
            if accessor_idx is None or not (0 <= accessor_idx < len(accessors)):
                continue
            n = int(accessors[accessor_idx].get("count", 0))
            total += n // 3 if mode == 4 else max(0, n - 2) if mode in (5, 6) else 0
        mesh_counts.append(total)
    part_names: list[str] = []
    triangles = 0
    meshes = doc.get("meshes") or []
    for node in doc.get("nodes") or []:
        if not isinstance(node, dict) or "mesh" not in node:
            continue
        mesh_idx = node["mesh"]
        if type(mesh_idx) is int and 0 <= mesh_idx < len(mesh_counts):
            triangles += mesh_counts[mesh_idx]
            mesh_entry = meshes[mesh_idx] if mesh_idx < len(meshes) and isinstance(meshes[mesh_idx], dict) else {}
            name = node.get("name") or mesh_entry.get("name") or ""
            if isinstance(name, str) and name.strip() and name.strip() not in part_names:
                part_names.append(name.strip())
    if triangles <= 0 and mesh_counts:
        triangles = sum(mesh_counts)
    if triangles <= 0:
        raise ValueError("模型中没有可处理的网格面。")
    return triangles, part_names


def _read_glb_header(stream) -> tuple[dict, int, int, list[str]]:
    header = stream.read(20)
    if len(header) != 20:
        raise ValueError("GLB 文件不完整。")
    magic, version, length, count, tag = struct.unpack("<4sIII4s", header)
    if magic != b"glTF" or version != 2 or tag != b"JSON" or count > length - 20:
        raise ValueError("无效的 GLB 模型文件。")
    raw_json = stream.read(count)
    if len(raw_json) != count:
        raise ValueError("GLB 文件不完整。")
    doc = json.loads(raw_json)
    triangles, part_names = _inspect_gltf_doc(doc)
    return doc, triangles, length, part_names


def inspect_glb(path: Path | str) -> dict[str, object]:
    """Validate a GLB file and return triangle count and discovered part names."""
    file_path = Path(path)
    actual_size = file_path.stat().st_size
    with file_path.open("rb") as stream:
        doc, triangles, declared_size, part_names = _read_glb_header(stream)
        if declared_size != actual_size:
            raise ValueError("GLB 文件长度不符，文件可能已损坏。")
        buffers = doc.get("buffers", [])
        if buffers and "uri" not in buffers[0]:
            chunk = stream.read(8)
            if len(chunk) != 8:
                raise ValueError("GLB 缺少二进制几何数据块。")
            chunk_len, tag = struct.unpack("<I4s", chunk)
            if tag != b"BIN\0" or not buffers[0]["byteLength"] <= chunk_len <= declared_size - stream.tell():
                raise ValueError("GLB 几何数据不完整。")
        for view in doc.get("bufferViews", []):
            if not isinstance(view, dict):
                raise ValueError("GLB 引用的几何或贴图数据越界。")
            buf_idx = view.get("buffer")
            offset = view.get("byteOffset", 0)
            byte_len = view.get("byteLength")
            if (
                type(buf_idx) is not int
                or not (0 <= buf_idx < len(buffers))
                or type(offset) is not int
                or type(byte_len) is not int
                or min(offset, byte_len) < 0
                or offset + byte_len > int(buffers[buf_idx].get("byteLength", -1))
            ):
                raise ValueError("GLB 引用的几何或贴图数据越界。")
    return {
        "tri_count": triangles,
        "quad_count": 0,
        "equivalent_triangles": triangles,
        "part_names": part_names,
        "known": True,
    }


def inspect_gltf(path: Path | str) -> dict[str, object]:
    """Validate a JSON .gltf file (rejecting external non-data URIs) and count triangles."""
    file_path = Path(path)
    try:
        doc = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("glTF 文件格式无法解析，请确认是有效的 glTF 2.0 JSON 文件。") from exc
    triangles, part_names = _inspect_gltf_doc(doc)
    return {
        "tri_count": triangles,
        "quad_count": 0,
        "equivalent_triangles": triangles,
        "part_names": part_names,
        "known": True,
    }


def inspect_obj_faces(path: Path | str) -> dict[str, object]:
    """Count triangles, quads, and object/group names in a Wavefront .obj file."""
    tri_count = 0
    quad_count = 0
    part_names: list[str] = []
    with Path(path).open("r", encoding="utf-8", errors="ignore") as stream:
        for raw_line in stream:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("f ") or line.startswith("f\t"):
                verts = len(line.split()) - 1
                if verts == 3:
                    tri_count += 1
                elif verts == 4:
                    quad_count += 1
                elif verts > 4:
                    tri_count += verts - 2
            elif (line.startswith("o ") or line.startswith("g ")) and len(part_names) < 256:
                name = line[2:].strip()
                if name and name not in part_names:
                    part_names.append(name)
    eq = equivalent_triangles(tri_count, quad_count)
    return {
        "tri_count": tri_count,
        "quad_count": quad_count,
        "equivalent_triangles": eq,
        "part_names": part_names,
        "known": eq > 0,
    }


def inspect_stl_faces(path: Path | str) -> dict[str, object]:
    """Count triangles in a binary or ASCII .stl file using pure Python stdlib."""
    file_path = Path(path)
    size = file_path.stat().st_size
    if size <= 0:
        return {
            "tri_count": 0,
            "quad_count": 0,
            "equivalent_triangles": 0,
            "part_names": [],
            "known": False,
        }
    with file_path.open("rb") as stream:
        head = stream.read(84)
    if size >= 84 and len(head) == 84:
        declared = struct.unpack("<I", head[80:84])[0]
        # Binary STL exact size invariant: 84 + 50 * facet_count
        if 84 + 50 * declared == size and declared > 0:
            return {
                "tri_count": int(declared),
                "quad_count": 0,
                "equivalent_triangles": int(declared),
                "part_names": [],
                "known": True,
            }
    # Fall back to ASCII STL scan for any size when header begins with 'solid'
    if head.lstrip().startswith(b"solid"):
        tri_count = 0
        with file_path.open("r", encoding="utf-8", errors="ignore") as txt:
            for line in txt:
                if line.lstrip().startswith("endfacet"):
                    tri_count += 1
        if tri_count > 0:
            return {
                "tri_count": tri_count,
                "quad_count": 0,
                "equivalent_triangles": tri_count,
                "part_names": [],
                "known": True,
            }
    return {
        "tri_count": 0,
        "quad_count": 0,
        "equivalent_triangles": 0,
        "part_names": [],
        "known": False,
    }


def inspect_model_faces(path: Path | str) -> dict[str, object]:
    """Inspect supported 3D formats (GLB/glTF/OBJ/STL) and return face stats; rejects non-self-contained glTF."""
    file_path = Path(path)
    ext = file_path.suffix.lower()
    if ext == ".glb":
        return inspect_glb(file_path)
    if ext == ".gltf":
        return inspect_gltf(file_path)
    if ext == ".obj":
        return inspect_obj_faces(file_path)
    if ext == ".stl":
        return inspect_stl_faces(file_path)
    return {
        "tri_count": 0,
        "quad_count": 0,
        "equivalent_triangles": 0,
        "part_names": [],
        "known": False,
    }


def _node_matrix(node: dict) -> list[float]:
    if "matrix" in node:
        return list(node["matrix"])
    x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    a, b, c = node.get("scale", (1.0, 1.0, 1.0))
    return [
        a * (1 - 2 * y * y - 2 * z * z),
        a * (2 * x * y + 2 * z * w),
        a * (2 * x * z - 2 * y * w),
        0.0,
        b * (2 * x * y - 2 * z * w),
        b * (1 - 2 * x * x - 2 * z * z),
        b * (2 * y * z + 2 * x * w),
        0.0,
        c * (2 * x * z + 2 * y * w),
        c * (2 * y * z - 2 * x * w),
        c * (1 - 2 * x * x - 2 * y * y),
        0.0,
        *node.get("translation", (0.0, 0.0, 0.0)),
        1.0,
    ]


def _iter_primitives(doc: dict):
    nodes = doc.get("nodes", [])
    scenes = doc.get("scenes", [])
    if not scenes:
        return
    root_indices = scenes[doc.get("scene", 0)].get("nodes", [])
    stack = [(i, _node_matrix({})) for i in root_indices]
    seen: set[int] = set()
    while stack:
        idx, parent = stack.pop()
        if idx in seen or not 0 <= idx < len(nodes):
            continue
        seen.add(idx)
        node = nodes[idx]
        local = _node_matrix(node)
        world = [
            sum(parent[k * 4 + r] * local[c * 4 + k] for k in range(4))
            for c in range(4)
            for r in range(4)
        ]
        stack.extend((child, world) for child in node.get("children", []))
        if "mesh" in node:
            for primitive in doc["meshes"][node["mesh"]].get("primitives", []):
                if primitive.get("mode", 4) == 4:
                    yield primitive, world


def _accessor_reader(doc: dict, data, start: int, index: int, fmt: str):
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    if view["buffer"] != 0 or "sparse" in acc or view.get("extensions"):
        raise ValueError("compressed buffer")
    base = start + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    unpack = struct.Struct("<" + fmt)
    stride = view.get("byteStride", unpack.size)

    def read(n: int):
        if not 0 <= n < acc["count"]:
            raise ValueError("invalid vertex index")
        return unpack.unpack_from(data, base + n * stride)

    return acc["count"], read


def _project_triangles(doc: dict, data, start: int) -> list:
    triangles = []
    for prim, mat in _iter_primitives(doc):
        pos = prim.get("attributes", {}).get("POSITION")
        if pos is None or doc["accessors"][pos]["componentType"] != 5126:
            continue
        n, point = _accessor_reader(doc, data, start, pos, "fff")
        indices = None
        if "indices" in prim:
            idx = prim["indices"]
            fmt = {5121: "B", 5123: "H", 5125: "I"}[doc["accessors"][idx]["componentType"]]
            n, indices = _accessor_reader(doc, data, start, idx, fmt)
        step = max(1, (n // 3) // 1200)
        for tri in range(0, n // 3, step):
            face = []
            for j in range(3 * tri, 3 * tri + 3):
                x, y, z = point(indices(j)[0] if indices else j)
                a, b, c = [
                    mat[r] * x + mat[r + 4] * y + mat[r + 8] * z + mat[r + 12]
                    for r in range(3)
                ]
                face.append(
                    (
                        0.82 * a - 0.57 * c,
                        -0.28 * a + 0.87 * b - 0.40 * c,
                        0.50 * a + 0.49 * b + 0.71 * c,
                    )
                )
            triangles.append(face)
        if len(triangles) > 4500:
            break
    return triangles


def _write_shaded_png(faces: list, target: Path) -> None:
    size = 144
    x0 = min(pt[0] for f in faces for pt in f)
    y0 = min(pt[1] for f in faces for pt in f)
    width = max(pt[0] for f in faces for pt in f) - x0
    height = max(pt[1] for f in faces for pt in f) - y0
    scale = (size - 14) / max(width, height, 1e-8)
    pixels = [bytearray(size * 4) for _ in range(size)]
    for face in sorted(faces, key=lambda f: sum(p[2] for p in f)):
        a, b, c = face
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length < 1e-15:
            continue
        light = round(118 + 95 * abs((-0.32 * nx + 0.62 * ny + 0.71 * nz) / length))
        color = bytes((light, min(light + 3, 255), min(light + 9, 255), 255))
        pts = [
            (
                (p[0] - x0 - width / 2) * scale + size / 2,
                size / 2 - (p[1] - y0 - height / 2) * scale,
            )
            for p in face
        ]
        for y in range(
            max(0, math.ceil(min(p[1] for p in pts))),
            min(size, math.ceil(max(p[1] for p in pts))),
        ):
            hits = []
            for j, (px, py) in enumerate(pts):
                px2, py2 = pts[j - 1]
                if min(py, py2) <= y < max(py, py2):
                    hits.append(px + (px2 - px) * (y - py) / (py2 - py))
            if len(hits) >= 2:
                left = max(0, math.ceil(min(hits)))
                right = min(size, math.ceil(max(hits)))
                if right > left:
                    pixels[y][left * 4 : right * 4] = color * (right - left)

    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body) & 0xFFFFFFFF)
        )

    content = b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    )
    target.write_bytes(
        content
        + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in pixels)))
        + chunk(b"IEND", b"")
    )


def generate_glb_thumbnail(path: Path | str, target_png: Path | str) -> bool:
    """Render a lightweight fallback isometric PNG thumbnail from an uncompressed GLB."""
    file_path = Path(path)
    out_path = Path(target_png)
    try:
        with file_path.open("rb") as f:
            doc, _, _, _ = _read_glb_header(f)
            block = f.read(8)
            if len(block) != 8 or block[4:] != b"BIN\0":
                return False
            start = f.tell()
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                faces = _project_triangles(doc, data, start)
        if faces:
            _write_shaded_png(faces, out_path)
            return True
    except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError, struct.error):
        pass
    return False


def write_placeholder_png(
    target_png: Path | str,
    *,
    size: int = 64,
    rgba: tuple[int, int, int, int] = (99, 102, 241, 220),
) -> Path:
    """Create a tiny solid PNG (used as a safe drag-preview fallback when an asset lacks a preview)."""
    out = Path(target_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    row = b"\x00" + bytes(rgba) * size

    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body) & 0xFFFFFFFF)
        )

    out.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )
    return out
