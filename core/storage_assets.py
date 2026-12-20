# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Managed local asset storage, reference tracking, disk stats, and safe candidate cleanup."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import time
from typing import Any
from uuid import uuid4

from .media import (
    IMAGE_EXTENSIONS,
    equivalent_triangles,
    generate_glb_thumbnail,
    inspect_image_dimensions,
    inspect_model_faces,
    mime_for_extension,
)
from .storage_db import (
    ACTIVE_NODE_RUN_STATUSES,
    json_dumps,
    json_loads,
    prune_stale_lock_files,
)


class AssetStoreMixin:
    """Asset persistence, path containment, disk stats, and candidate garbage collection."""

    assets_dir: Path
    locks_dir: Path

    def _connect(self) -> sqlite3.Connection:  # pragma: no cover - provided by CanvasStorage
        raise NotImplementedError

    @staticmethod
    def _row_to_asset(row: sqlite3.Row) -> dict[str, Any]:
        tri_count = int(row["tri_count"] or 0)
        quad_count = int(row["quad_count"] or 0)
        return {
            "id": row["id"],
            "projectId": row["project_id"],
            "kind": row["kind"],
            "name": row["name"],
            "filePath": row["file_path"],
            "previewPath": row["preview_path"],
            "extraFiles": json_loads(row["extra_files_json"], {}),
            "mime": row["mime"],
            "sizeBytes": int(row["size_bytes"] or 0),
            "triCount": tri_count,
            "quadCount": quad_count,
            "equivalentTriangles": equivalent_triangles(tri_count, quad_count),
            "width": int(row["width"] or 0),
            "height": int(row["height"] or 0),
            "sourceTaskId": row["source_task_id"],
            "sourceAccountId": row["source_account_id"],
            "baseMultiviewTaskId": row["base_multiview_task_id"],
            "segmentTaskId": row["segment_task_id"],
            "rigType": row["rig_type"],
            "rigModel": row["rig_model"],
            "partNames": json_loads(row["part_names_json"], []),
            "normalizeMeta": json_loads(row["normalize_json"], None),
            "createdAt": row["created_at"],
        }

    def store_asset_file(
        self,
        src_path: Path | str,
        *,
        project_id: str | None,
        kind: str,
        name: str | None = None,
        extension: str | None = None,
        preview_src_path: Path | str | None = None,
        extra_files: dict[str, Path | str] | None = None,
        source_task_id: str | None = None,
        source_account_id: str | None = None,
        base_multiview_task_id: str | None = None,
        segment_task_id: str | None = None,
        rig_type: str | None = None,
        rig_model: str | None = None,
        part_names: list[str] | None = None,
        normalize_meta: dict[str, Any] | None = None,
        tri_count: int | None = None,
        quad_count: int | None = None,
        move_source: bool = False,
    ) -> dict[str, Any]:
        """Copy/move a local asset file into managed storage and record metadata in SQLite."""
        source = Path(src_path)
        if not source.is_file():
            raise ValueError("待保存的素材文件不存在。")
        suffix = extension.lower() if extension else source.suffix.lower()
        if suffix and not suffix.startswith("."):
            suffix = "." + suffix
        asset_id = str(uuid4())
        asset_dir = self.assets_dir / asset_id
        asset_dir.mkdir(parents=True, exist_ok=True)
        try:
            dest_main = asset_dir / f"main{suffix}"
            if move_source:
                shutil.move(str(source), str(dest_main))
            else:
                shutil.copyfile(source, dest_main)

            total_bytes = dest_main.stat().st_size
            detected_tri = int(tri_count) if isinstance(tri_count, int) else 0
            detected_quad = int(quad_count) if isinstance(quad_count, int) else 0
            detected_parts = list(part_names or [])
            width = 0
            height = 0

            if suffix in IMAGE_EXTENSIONS:
                try:
                    width, height = inspect_image_dimensions(dest_main)
                except ValueError:
                    pass
            elif suffix == ".gltf":
                # Strictly validate self-contained glTF on ingest (rejects external non-data URIs)
                info = inspect_model_faces(dest_main)
                if detected_tri <= 0:
                    detected_tri = int(info["tri_count"])
                if not detected_parts and info["part_names"]:
                    detected_parts = list(info["part_names"])
            elif suffix in {".glb", ".obj", ".stl"}:
                try:
                    info = inspect_model_faces(dest_main)
                    if detected_tri <= 0 and detected_quad <= 0:
                        detected_tri = int(info["tri_count"])
                        detected_quad = int(info["quad_count"])
                    if not detected_parts and info["part_names"]:
                        detected_parts = list(info["part_names"])
                except ValueError:
                    pass

            rel_preview: str | None = None
            if preview_src_path is not None and Path(preview_src_path).is_file():
                p_src = Path(preview_src_path)
                p_dest = asset_dir / f"preview{p_src.suffix.lower() or '.png'}"
                shutil.copyfile(p_src, p_dest)
                rel_preview = f"{asset_id}/{p_dest.name}"
                total_bytes += p_dest.stat().st_size
            elif suffix in IMAGE_EXTENSIONS:
                rel_preview = f"{asset_id}/{dest_main.name}"
            elif suffix == ".glb":
                fallback_thumb = asset_dir / "preview.png"
                if generate_glb_thumbnail(dest_main, fallback_thumb):
                    rel_preview = f"{asset_id}/preview.png"
                    total_bytes += fallback_thumb.stat().st_size

            stored_extras: dict[str, str] = {}
            for slot, e_path in (extra_files or {}).items():
                ep = Path(e_path)
                if not ep.is_file():
                    continue
                safe_slot = "".join(ch for ch in str(slot) if ch.isalnum() or ch in ("_", "-"))
                if not safe_slot:
                    continue
                e_dest = asset_dir / f"{safe_slot}{ep.suffix.lower()}"
                shutil.copyfile(ep, e_dest)
                stored_extras[safe_slot] = f"{asset_id}/{e_dest.name}"
                total_bytes += e_dest.stat().st_size

            now = time.time()
            rel_main = f"{asset_id}/{dest_main.name}"
            asset_name = str(name or source.stem).strip()[:120] or "未命名资产"
            mime = mime_for_extension(dest_main)
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT INTO assets("
                    "id, project_id, kind, name, file_path, preview_path, extra_files_json, "
                    "mime, size_bytes, tri_count, quad_count, width, height, source_task_id, "
                    "source_account_id, base_multiview_task_id, segment_task_id, rig_type, "
                    "rig_model, part_names_json, normalize_json, created_at"
                    ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        asset_id,
                        project_id,
                        kind,
                        asset_name,
                        rel_main,
                        rel_preview,
                        json_dumps(stored_extras),
                        mime,
                        total_bytes,
                        detected_tri,
                        detected_quad,
                        width,
                        height,
                        source_task_id,
                        source_account_id,
                        base_multiview_task_id,
                        segment_task_id,
                        rig_type,
                        rig_model,
                        json_dumps(detected_parts),
                        None if normalize_meta is None else json_dumps(normalize_meta),
                        now,
                    ),
                )
            return self.get_asset(asset_id)
        except Exception:
            shutil.rmtree(asset_dir, ignore_errors=True)
            raise

    def store_multiview_asset(
        self,
        view_files: dict[str, Path | str],
        *,
        project_id: str | None,
        name: str = "多视图",
        source_task_id: str | None = None,
        source_account_id: str | None = None,
        base_multiview_task_id: str | None = None,
    ) -> dict[str, Any]:
        """Store a 4-view multiview asset (using front view as primary + all views in extraFiles)."""
        if "front" not in view_files:
            raise ValueError("多视图资产缺少正面视图（front）。")
        front_path = Path(view_files["front"])
        return self.store_asset_file(
            front_path,
            project_id=project_id,
            kind="multiview",
            name=name,
            preview_src_path=front_path,
            extra_files=view_files,
            source_task_id=source_task_id,
            source_account_id=source_account_id,
            base_multiview_task_id=base_multiview_task_id or source_task_id,
        )

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            raise ValueError("本地资产不存在。")
        return self._row_to_asset(row)

    def find_asset(self, asset_id: str | None) -> dict[str, Any] | None:
        if not asset_id:
            return None
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return self._row_to_asset(row) if row else None

    def list_project_assets(self, project_id: str) -> dict[str, dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM assets WHERE project_id = ?", (project_id,)).fetchall()
        return {row["id"]: self._row_to_asset(row) for row in rows}

    def update_asset(self, asset_id: str, **changes: Any) -> dict[str, Any]:
        plain = {
            "triCount": "tri_count",
            "quadCount": "quad_count",
            "sourceTaskId": "source_task_id",
            "sourceAccountId": "source_account_id",
            "baseMultiviewTaskId": "base_multiview_task_id",
            "segmentTaskId": "segment_task_id",
            "rigType": "rig_type",
            "rigModel": "rig_model",
            "name": "name",
        }
        json_cols = {
            "partNames": "part_names_json",
            "normalizeMeta": "normalize_json",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for key, value in changes.items():
            if key in plain:
                cols.append(f"{plain[key]} = ?")
                vals.append(value)
            elif key in json_cols:
                cols.append(f"{json_cols[key]} = ?")
                vals.append(None if value is None else json_dumps(value))
        if cols:
            vals.append(asset_id)
            with closing(self._connect()) as db, db:
                db.execute(f"UPDATE assets SET {', '.join(cols)} WHERE id = ?", vals)
        return self.get_asset(asset_id)

    def resolve_asset_path(self, asset_id: str, slot: str = "main") -> Path:
        """Resolve an absolute on-disk path for an asset's main, preview, or extra slot."""
        asset = self.get_asset(asset_id)
        if slot == "main":
            rel = asset["filePath"]
        elif slot == "preview":
            rel = asset["previewPath"] or (asset["filePath"] if asset["kind"] == "image" else None)
        else:
            rel = (asset.get("extraFiles") or {}).get(slot)
        if not rel:
            raise ValueError(f"资产缺少「{slot}」文件。")
        candidate = (self.assets_dir / rel).resolve()
        root_resolved = self.assets_dir.resolve()
        if root_resolved not in candidate.parents or not candidate.is_file():
            raise ValueError("本机资产文件已丢失或路径非法。")
        return candidate

    @staticmethod
    def _graph_asset_ids(graph: dict[str, Any]) -> set[str]:
        refs: set[str] = set()
        for node in graph.get("nodes", []):
            params = node.get("params") if isinstance(node, dict) else None
            if not isinstance(params, dict):
                continue
            for key in ("assetId", "previewAssetId"):
                val = params.get(key)
                if isinstance(val, str) and val:
                    refs.add(val)
        return refs

    def _collect_all_referenced_asset_ids(self, db: sqlite3.Connection) -> set[str]:
        """Collect assets referenced by saved graphs, latest outputs, or active in-flight candidates."""
        refs: set[str] = set()
        for row in db.execute("SELECT graph_json FROM projects").fetchall():
            refs.update(self._graph_asset_ids(json_loads(row["graph_json"], {})))

        seen_nodes: set[tuple[str, str]] = set()
        for row in db.execute(
            "SELECT project_id, node_id, local_asset_id, status, candidates_json FROM node_runs "
            "ORDER BY updated_at DESC, created_at DESC, rowid DESC"
        ).fetchall():
            key = (row["project_id"], row["node_id"])
            is_active = row["status"] in ACTIVE_NODE_RUN_STATUSES
            if key not in seen_nodes:
                seen_nodes.add(key)
                if row["local_asset_id"]:
                    refs.add(row["local_asset_id"])
            elif is_active and row["local_asset_id"]:
                refs.add(row["local_asset_id"])

            # Protect already-downloaded candidates of an in-flight multi-candidate node
            if is_active:
                for cand in json_loads(row["candidates_json"], []):
                    if isinstance(cand, dict) and isinstance(cand.get("assetId"), str) and cand["assetId"]:
                        refs.add(cand["assetId"])
        return refs

    def _collect_unused_candidate_asset_ids(
        self,
        db: sqlite3.Connection,
        *,
        project_id: str | None = None,
    ) -> set[str]:
        protected = self._collect_all_referenced_asset_ids(db)
        query = "SELECT id, project_id, size_bytes FROM assets"
        params: list[Any] = []
        if project_id:
            query += " WHERE project_id = ?"
            params.append(project_id)
        rows = db.execute(query, params).fetchall()
        return {row["id"] for row in rows if row["id"] not in protected}

    def storage_stats(self, project_id: str | None = None) -> dict[str, Any]:
        """Return total disk footprint and reclaimable unused-candidate space."""
        with closing(self._connect()) as db:
            all_rows = db.execute("SELECT id, project_id, size_bytes FROM assets").fetchall()
            unused_all = self._collect_unused_candidate_asset_ids(db, project_id=project_id)
        total_bytes = sum(int(r["size_bytes"] or 0) for r in all_rows)
        project_bytes = (
            sum(int(r["size_bytes"] or 0) for r in all_rows if r["project_id"] == project_id)
            if project_id
            else total_bytes
        )
        unused_bytes = sum(int(r["size_bytes"] or 0) for r in all_rows if r["id"] in unused_all)
        return {
            "totalBytes": total_bytes,
            "assetCount": len(all_rows),
            "projectBytes": project_bytes,
            "unusedCandidateBytes": unused_bytes,
            "unusedCandidateCount": len(unused_all),
        }

    def cleanup_storage(
        self,
        *,
        project_id: str | None = None,
        unused_candidates_only: bool = True,
    ) -> dict[str, Any]:
        """Safely reclaim unselected candidate assets and orphaned files without touching active outputs."""
        del unused_candidates_only  # Always protects active graph inputs, latest outputs, and in-flight candidates.
        freed_bytes = 0
        deleted_assets: set[str] = set()
        active_nrid_set: set[str] = set()
        with closing(self._connect()) as db, db:
            reclaimable = self._collect_unused_candidate_asset_ids(db, project_id=project_id)
            if reclaimable:
                placeholders = ",".join("?" for _ in reclaimable)
                rows = db.execute(
                    f"SELECT id, size_bytes FROM assets WHERE id IN ({placeholders})",
                    list(reclaimable),
                ).fetchall()
                for row in rows:
                    aid = row["id"]
                    freed_bytes += int(row["size_bytes"] or 0)
                    deleted_assets.add(aid)
                    db.execute("DELETE FROM assets WHERE id = ?", (aid,))
                    shutil.rmtree(self.assets_dir / aid, ignore_errors=True)

                # Prune deleted candidate entries from node_runs.candidates_json
                nr_rows = db.execute("SELECT id, candidates_json FROM node_runs").fetchall()
                for nr in nr_rows:
                    candidates = json_loads(nr["candidates_json"], [])
                    if not candidates:
                        continue
                    filtered = [c for c in candidates if c.get("assetId") not in deleted_assets]
                    if len(filtered) != len(candidates):
                        db.execute(
                            "UPDATE node_runs SET candidates_json = ? WHERE id = ?",
                            (json_dumps(filtered), nr["id"]),
                        )

            active_placeholders = ",".join("?" for _ in ACTIVE_NODE_RUN_STATUSES)
            active_rows = db.execute(
                f"SELECT id FROM node_runs WHERE status IN ({active_placeholders})",
                list(ACTIVE_NODE_RUN_STATUSES),
            ).fetchall()
            active_nrid_set = {row["id"] for row in active_rows}

        prune_stale_lock_files(self.locks_dir, active_nrid_set)
        return {
            "deletedCount": len(deleted_assets),
            "freedBytes": freed_bytes,
            "stats": self.storage_stats(project_id=project_id),
        }
