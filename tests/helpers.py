# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Shared offline fixtures, bpy-free package bootstrap, and MockTripoProvider for unit tests."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import threading
import time
import types
import zlib

# Allow importing nexus_tripo_canvas submodules without Blender (bpy)
_ADDON_DIR = Path(__file__).resolve().parent.parent
_PARENT_DIR = _ADDON_DIR.parent
if str(_PARENT_DIR) not in sys.path:
    sys.path.insert(0, str(_PARENT_DIR))

if "nexus_tripo_canvas" not in sys.modules:
    _pkg = types.ModuleType("nexus_tripo_canvas")
    _pkg.__path__ = [str(_ADDON_DIR)]
    _pkg.__package__ = "nexus_tripo_canvas"
    sys.modules["nexus_tripo_canvas"] = _pkg

from nexus_tripo_canvas.providers.base import ServiceError, TripoProvider


def make_minimal_png(width: int = 32, height: int = 32) -> bytes:
    """Create a valid minimal RGBA PNG byte buffer."""
    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body) & 0xFFFFFFFF)
        )

    row = b"\x00" + (b"\x44\x88\xcc\xff" * width)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def make_minimal_glb(num_triangles: int = 2, part_name: str = "tripo_part_0") -> bytes:
    """Create a valid binary glTF 2.0 (GLB) file with `num_triangles` triangles."""
    vertices = b""
    for i in range(num_triangles):
        base = float(i) * 0.01
        vertices += struct.pack("<fff", base, 0.0, 0.0)
        vertices += struct.pack("<fff", base + 1.0, 0.0, 0.0)
        vertices += struct.pack("<fff", base, 1.0, 0.0)
    while len(vertices) % 4:
        vertices += b"\x00"

    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": part_name, "mesh": 0}],
        "meshes": [{"name": part_name, "primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": num_triangles * 3,
                "type": "VEC3",
            }
        ],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(vertices)}],
        "buffers": [{"byteLength": len(vertices)}],
    }
    json_bytes = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    total_length = 12 + 8 + len(json_bytes) + 8 + len(vertices)
    return (
        struct.pack("<4sII", b"glTF", 2, total_length)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(vertices), b"BIN\0")
        + vertices
    )


class MockTripoProvider(TripoProvider):
    """Thread-safe mock provider recording concurrency, batch polling, and exact submitted payloads."""

    def __init__(
        self,
        *,
        balance: float = 5000.0,
        task_delay: float = 0.03,
        riggable: bool = True,
        model_triangles: int = 12,
        account_id: str = "acct_test_1",
    ) -> None:
        self.region = "global"
        self.account_id = account_id
        self.balance = balance
        self.task_delay = task_delay
        self.riggable = riggable
        self.model_triangles = model_triangles

        self.lock = threading.Lock()
        self.submitted: list[tuple[str, dict]] = []
        self.list_tasks_calls: list[list[str]] = []
        self.list_tasks_kwargs: list[dict] = []
        self.get_task_calls: list[str] = []
        self.uploaded_files: list[str] = []
        self.downloads: list[str] = []
        self.fail_on_submit_calls: set[int] = set()
        self.fail_on_task_submit_calls: set[int] = set()
        self.fail_on_task_endpoints: set[str] = set()
        self.unknown_forever_tasks: set[str] = set()
        self.absent_forever_tasks: set[str] = set()
        self.strip_model_url_ext_endpoints: set[str] = set()
        self.omit_smartsegment_seg_task_id: bool = False

        self._tasks: dict[str, dict] = {}
        self._task_gates: dict[str, threading.Event] = {}
        self._active_by_pool: dict[str, int] = {}
        self.max_active_by_pool: dict[str, int] = {}
        self._counter = 0
        self._submit_seq = 0

    def _pool_for_endpoint(self, endpoint: str, body: dict) -> str:
        if endpoint in {
            "/generation/text-to-image",
            "/generation/image-to-image",
            "/generation/image-to-multiview",
            "/generation/edit-multiview",
        }:
            return "image"
        if endpoint in {"/generation/text-to-model", "/generation/image-to-model", "/generation/multiview-to-model"}:
            return "p_series" if str(body.get("model", "")).startswith("P") else "h_series"
        if endpoint in {"/models/texture", "/models/convert", "/models/import"}:
            return "postprocess"
        if endpoint in {"/animations/rig-check", "/animations/rig", "/animations/retarget"}:
            return "animation"
        return "mesh_ops"

    def set_task_gate(self, endpoint: str, gate: threading.Event) -> None:
        self._task_gates[endpoint] = gate

    def seed_existing_task(
        self,
        task_id: str,
        *,
        status: str = "running",
        output: dict | None = None,
        credits: float = 20.0,
        gate: threading.Event | None = None,
        polls_before_done: int = 1,
    ) -> None:
        with self.lock:
            self._tasks[task_id] = {
                "task_id": task_id,
                "status": status,
                "progress": 50 if status == "running" else 100,
                "output": (
                    output
                    if output is not None
                    else {
                        "model_url": f"https://cdn.tripo3d.ai/{task_id}.glb",
                        "rendered_image_url": f"https://cdn.tripo3d.ai/{task_id}_prev.png",
                    }
                ),
                "credits_consumed": credits,
                "polls_before_done": polls_before_done,
                "gate": gate,
                "pool": "h_series",
                "counted": False,
            }

    def get_balance(self) -> dict[str, float]:
        return {"balance": self.balance, "frozen": 0.0}

    def upload_file(self, path: Path | str) -> str:
        with self.lock:
            self._counter += 1
            token = f"file_mock_{self._counter}"
            self.uploaded_files.append(str(path))
            return token

    def import_model(self, file_token_or_url: str) -> str:
        return self.submit_task("/models/import", {"input": file_token_or_url})

    def submit_task(self, endpoint: str, body: dict) -> str:
        pool = self._pool_for_endpoint(endpoint, body)
        with self.lock:
            self._submit_seq += 1
            seq = self._submit_seq
            if seq in self.fail_on_submit_calls:
                raise ServiceError(f"模拟提交失败 #{seq}", status=500)
            self._counter += 1
            tid = f"00000000-0000-4000-8000-{self._counter:012d}"
            self.submitted.append((endpoint, dict(body)))
            cur = self._active_by_pool.get(pool, 0) + 1
            self._active_by_pool[pool] = cur
            self.max_active_by_pool[pool] = max(self.max_active_by_pool.get(pool, 0), cur)

            output = self._make_output(endpoint, tid)
            if endpoint in self.strip_model_url_ext_endpoints and "model_url" in output:
                output["model_url"] = f"https://cdn.tripo3d.ai/blob/{tid}"
            should_fail = seq in self.fail_on_task_submit_calls or endpoint in self.fail_on_task_endpoints
            self._tasks[tid] = {
                "task_id": tid,
                "endpoint": endpoint,
                "pool": pool,
                "status": "running",
                "terminal_status": "failed" if should_fail else "success",
                "error_message": f"模拟任务失败 #{seq}" if should_fail else "",
                "progress": 10,
                "output": output,
                "credits_consumed": self._credits_for(endpoint),
                "ready_at": time.monotonic() + self.task_delay,
                "gate": self._task_gates.get(endpoint),
                "counted": True,
            }
            return tid

    def _credits_for(self, endpoint: str) -> float:
        return {
            "/models/import": 0.0,
            "/animations/rig-check": 0.0,
            "/generation/text-to-image": 5.0,
            "/generation/image-to-image": 5.0,
            "/generation/image-to-multiview": 10.0,
            "/generation/edit-multiview": 5.0,
            "/generation/text-to-model": 30.0,
            "/generation/image-to-model": 30.0,
            "/generation/multiview-to-model": 30.0,
            "/mesh/segment": 40.0,
            "/mesh/smartsegment": 55.0,
            "/mesh/complete": 50.0,
            "/mesh/decimate": 35.0,
            "/mesh/uv": 20.0,
            "/models/texture": 20.0,
            "/animations/rig": 25.0,
            "/animations/retarget": 10.0,
            "/models/convert": 10.0,
        }.get(endpoint, 10.0)

    def _make_output(self, endpoint: str, tid: str) -> dict:
        if endpoint == "/models/import":
            return {
                "normalize_scale": 0.5,
                "normalize_translation": [1.0, -2.0, 0.5],
            }
        if endpoint in {"/generation/text-to-image", "/generation/image-to-image"}:
            return {"generated_image_url": f"https://cdn.tripo3d.ai/{tid}.png"}
        if endpoint == "/generation/image-to-multiview":
            return {
                "generate_multiview_image": {
                    "front_view_url": f"https://cdn.tripo3d.ai/{tid}_front.png",
                    "left_view_url": f"https://cdn.tripo3d.ai/{tid}_left.png",
                    "back_view_url": f"https://cdn.tripo3d.ai/{tid}_back.png",
                    "right_view_url": f"https://cdn.tripo3d.ai/{tid}_right.png",
                }
            }
        if endpoint == "/generation/edit-multiview":
            return {
                "edit_multiview_image": {
                    "front_view_url": f"https://cdn.tripo3d.ai/{tid}_front_edited.png",
                }
            }
        if endpoint == "/animations/rig-check":
            return {"riggable": self.riggable, "rig_type": "biped"}
        if endpoint == "/mesh/smartsegment":
            out = {
                "seg_model_url": f"https://cdn.tripo3d.ai/{tid}_seg.glb",
                "mask_url": f"https://cdn.tripo3d.ai/{tid}_mask.png",
                "prompt": "head, torso, sword",
            }
            if not self.omit_smartsegment_seg_task_id:
                out["seg_task_id"] = f"seg-{tid}"
            return out
        if endpoint == "/mesh/uv":
            return {
                "model_url": f"https://cdn.tripo3d.ai/{tid}.glb",
                "uv_render_url": f"https://cdn.tripo3d.ai/{tid}_uv.png",
            }
        return {
            "model_url": f"https://cdn.tripo3d.ai/{tid}.glb",
            "rendered_image_url": f"https://cdn.tripo3d.ai/{tid}_prev.png",
        }

    def get_task(self, task_id: str) -> dict:
        with self.lock:
            self.get_task_calls.append(task_id)
        res = self.list_tasks([task_id])
        return res["tasks"][task_id]

    def list_tasks(self, task_ids, *, max_retries=None, stop_event=None) -> dict:
        ids = list(task_ids)
        now = time.monotonic()
        tasks_out: dict[str, dict] = {}
        missed: list[str] = []
        with self.lock:
            self.list_tasks_calls.append(ids)
            self.list_tasks_kwargs.append({"max_retries": max_retries, "stop_event": stop_event})
            for tid in ids:
                if tid in self.absent_forever_tasks:
                    # Neither in tasks nor in missed (malformed response edge case)
                    continue
                if tid in self.unknown_forever_tasks:
                    tasks_out[tid] = {
                        "task_id": tid,
                        "status": "unknown",
                        "progress": 0,
                        "output": {},
                        "credits_consumed": 0.0,
                    }
                    continue
                rec = self._tasks.get(tid)
                if rec is None:
                    missed.append(tid)
                    continue
                if rec["status"] not in {"success", "failed"}:
                    gate = rec.get("gate")
                    gate_open = gate is None or gate.is_set()
                    ready = now >= rec.get("ready_at", 0)
                    polls_left = rec.get("polls_before_done", 0)
                    if polls_left > 0:
                        rec["polls_before_done"] = polls_left - 1
                        rec["progress"] = 75
                    elif gate_open and ready:
                        rec["status"] = rec.get("terminal_status", "success")
                        rec["progress"] = 100
                        if rec.get("counted"):
                            pool = rec["pool"]
                            self._active_by_pool[pool] = max(0, self._active_by_pool.get(pool, 1) - 1)
                            rec["counted"] = False
                    else:
                        rec["progress"] = min(90, rec["progress"] + 25)
                tasks_out[tid] = {
                    "task_id": tid,
                    "status": rec["status"],
                    "progress": rec["progress"],
                    "output": rec["output"] if rec["status"] == "success" else {},
                    "error_message": rec.get("error_message", ""),
                    "credits_consumed": rec["credits_consumed"],
                }
        return {"tasks": tasks_out, "missed": missed}

    def download_file(self, url: str, dest_path: Path | str) -> Path:
        with self.lock:
            self.downloads.append(url)
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith(".glb"):
            target.write_bytes(make_minimal_glb(self.model_triangles))
        elif "/blob/" in url:
            target.write_bytes(b"OPAQUE_MODEL_PAYLOAD_NO_MAGIC")
        else:
            target.write_bytes(make_minimal_png(32, 32))
        return target
