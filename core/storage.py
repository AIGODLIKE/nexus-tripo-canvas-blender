# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""SQLite project, run-history, and local asset storage facade for Nexus Tripo Canvas."""

from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import shutil
import sqlite3
import time
from typing import Any, Iterator
from uuid import uuid4

from .graph import fit_groups_to_members
from .storage_assets import AssetStoreMixin
from .storage_db import (
    ACTIVE_NODE_RUN_STATUSES,
    acquire_node_run_lock,
    connect_db,
    init_database,
    json_dumps,
    json_loads,
    prune_stale_lock_files,
)


class CanvasStorage(AssetStoreMixin):
    """Thread-safe SQLite + local asset store rooted in extension user data."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.assets_dir = self.root / "assets"
        self.locks_dir = self.root / "locks"
        self.root.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "canvas.sqlite3"
        init_database(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        return connect_db(self.db_path)

    @contextmanager
    def node_run_lock(self, node_run_id: str, *, blocking: bool = False) -> Iterator[bool]:
        """Acquire a per-node-run cross-process file lock to prevent duplicate polling/submission."""
        with acquire_node_run_lock(self.locks_dir, node_run_id, blocking=blocking) as acquired:
            yield acquired

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
        graph = json_loads(row["graph_json"], {"schema_version": "1.0", "groups": [], "nodes": [], "edges": []})
        graph = fit_groups_to_members(graph)
        return {
            "id": row["id"],
            "name": row["name"],
            "mode": row["mode"],
            "graph": graph,
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_projects(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id, name, mode, graph_json, created_at, updated_at "
                "FROM projects ORDER BY updated_at DESC, rowid DESC"
            ).fetchall()
        summaries: list[dict[str, Any]] = []
        for row in rows:
            graph = json_loads(row["graph_json"], {})
            summaries.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "mode": row["mode"],
                    "nodeCount": len(graph.get("nodes", [])) if isinstance(graph, dict) else 0,
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
        return summaries

    def get_project(self, project_id: str) -> dict[str, Any]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise ValueError("项目不存在。")
        return self._row_to_project(row)

    def create_project(
        self,
        name: str,
        graph: dict[str, Any],
        *,
        mode: str = "control",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        cleaned_name = str(name or "").strip()[:120] or "未命名工作流"
        if mode not in {"control", "auto"}:
            mode = "control"
        pid = project_id or str(uuid4())
        now = time.time()
        payload = dict(graph or {})
        payload.setdefault("schema_version", "1.0")
        payload.setdefault("groups", [])
        payload.setdefault("nodes", [])
        payload.setdefault("edges", [])
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO projects(id, name, mode, graph_json, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (pid, cleaned_name, mode, json_dumps(payload), now, now),
            )
        return self.get_project(pid)

    def save_project_graph(
        self,
        project_id: str,
        graph: dict[str, Any],
        *,
        mode: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        existing = self.get_project(project_id)
        now = time.time()
        new_mode = mode if mode in {"control", "auto"} else existing["mode"]
        new_name = str(name).strip()[:120] if isinstance(name, str) and name.strip() else existing["name"]
        payload = dict(graph or {})
        payload.setdefault("schema_version", "1.0")
        payload.setdefault("groups", [])
        payload.setdefault("nodes", [])
        payload.setdefault("edges", [])
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE projects SET name = ?, mode = ?, graph_json = ?, updated_at = ? WHERE id = ?",
                (new_name, new_mode, json_dumps(payload), now, project_id),
            )
        return self.get_project(project_id)

    def rename_project(self, project_id: str, name: str) -> dict[str, Any]:
        cleaned = str(name or "").strip()[:120]
        if not cleaned:
            raise ValueError("项目名称不能为空。")
        self.get_project(project_id)
        now = time.time()
        with closing(self._connect()) as db, db:
            db.execute("UPDATE projects SET name = ?, updated_at = ? WHERE id = ?", (cleaned, now, project_id))
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> dict[str, int]:
        """Delete a project, its runs/node_runs, orphaned locks, and unreferenced assets."""
        self.get_project(project_id)
        active_nrid_set: set[str] = set()
        with closing(self._connect()) as db, db:
            asset_rows = db.execute("SELECT id, size_bytes FROM assets WHERE project_id = ?", (project_id,)).fetchall()
            db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            other_refs = self._collect_all_referenced_asset_ids(db)
            reclaimed_count = 0
            reclaimed_bytes = 0
            for row in asset_rows:
                aid = row["id"]
                if aid in other_refs:
                    continue
                reclaimed_bytes += int(row["size_bytes"] or 0)
                reclaimed_count += 1
                db.execute("DELETE FROM assets WHERE id = ?", (aid,))
                shutil.rmtree(self.assets_dir / aid, ignore_errors=True)
            active_placeholders = ",".join("?" for _ in ACTIVE_NODE_RUN_STATUSES)
            active_rows = db.execute(
                f"SELECT id FROM node_runs WHERE status IN ({active_placeholders})",
                list(ACTIVE_NODE_RUN_STATUSES),
            ).fetchall()
            active_nrid_set = {row["id"] for row in active_rows}
        prune_stale_lock_files(self.locks_dir, active_nrid_set)
        return {"deletedAssets": reclaimed_count, "freedBytes": reclaimed_bytes}

    # ------------------------------------------------------------------
    # Runs & Node Runs
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "projectId": row["project_id"],
            "mode": row["mode"],
            "status": row["status"],
            "targetNodeIds": json_loads(row["target_nodes_json"], []),
            "estimatedCredits": float(row["estimated_credits"] or 0),
            "actualCredits": float(row["actual_credits"] or 0),
            "pausedNodeId": row["paused_node_id"],
            "notice": row["notice"] or "",
            "error": row["error"] or "",
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    @staticmethod
    def _row_to_node_run(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "runId": row["run_id"],
            "projectId": row["project_id"],
            "nodeId": row["node_id"],
            "nodeType": row["node_type"],
            "inputHash": row["input_hash"] or "",
            "status": row["status"],
            "stage": row["stage"] or "",
            "taskId": row["task_id"],
            "precheckTaskId": row["precheck_task_id"],
            "retargetTaskId": row["retarget_task_id"],
            "progress": int(row["progress"] or 0),
            "candidates": json_loads(row["candidates_json"], []),
            "selectedCandidateId": row["selected_candidate_id"],
            "estimatedCredits": float(row["estimated_credits"] or 0),
            "actualCredits": float(row["actual_credits"] or 0),
            "localAssetId": row["local_asset_id"],
            "normalizeMeta": json_loads(row["normalize_json"], None),
            "outputMeta": json_loads(row["output_meta_json"], {}),
            "error": row["error"] or "",
            "accountId": row["account_id"] or "",
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def create_run(
        self,
        project_id: str,
        *,
        mode: str = "control",
        status: str = "running",
        target_node_ids: list[str] | None = None,
        estimated_credits: float = 0.0,
    ) -> dict[str, Any]:
        rid = str(uuid4())
        now = time.time()
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO runs(id, project_id, mode, status, target_nodes_json, estimated_credits, "
                "actual_credits, paused_node_id, notice, error, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?, 0, NULL, '', '', ?, ?)",
                (rid, project_id, mode, status, json_dumps(target_node_ids or []), float(estimated_credits), now, now),
            )
        return self.get_run(rid)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("运行记录不存在。")
        return self._row_to_run(row)

    def get_latest_run(self, project_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM runs WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        return self._row_to_run(row) if row else None

    def update_run(self, run_id: str, **changes: Any) -> dict[str, Any]:
        field_map = {
            "status": "status",
            "actualCredits": "actual_credits",
            "estimatedCredits": "estimated_credits",
            "pausedNodeId": "paused_node_id",
            "notice": "notice",
            "error": "error",
            "mode": "mode",
        }
        cols: list[str] = ["updated_at = ?"]
        vals: list[Any] = [time.time()]
        for key, value in changes.items():
            col = field_map.get(key)
            if col is None:
                continue
            cols.append(f"{col} = ?")
            vals.append(value)
        vals.append(run_id)
        with closing(self._connect()) as db, db:
            db.execute(f"UPDATE runs SET {', '.join(cols)} WHERE id = ?", vals)
        return self.get_run(run_id)

    def create_node_run(
        self,
        *,
        run_id: str,
        project_id: str,
        node_id: str,
        node_type: str,
        input_hash: str = "",
        status: str = "queued",
        estimated_credits: float = 0.0,
        account_id: str = "",
    ) -> dict[str, Any]:
        nrid = str(uuid4())
        now = time.time()
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO node_runs("
                "id, run_id, project_id, node_id, node_type, input_hash, status, stage, "
                "task_id, precheck_task_id, retarget_task_id, progress, candidates_json, "
                "selected_candidate_id, estimated_credits, actual_credits, local_asset_id, "
                "normalize_json, output_meta_json, error, account_id, created_at, updated_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, '', NULL, NULL, NULL, 0, '[]', NULL, ?, 0, NULL, NULL, '{}', '', ?, ?, ?)",
                (nrid, run_id, project_id, node_id, node_type, input_hash, status, float(estimated_credits), account_id, now, now),
            )
        return self.get_node_run(nrid)

    def get_node_run(self, node_run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM node_runs WHERE id = ?", (node_run_id,)).fetchone()
        if row is None:
            raise ValueError("节点运行记录不存在。")
        return self._row_to_node_run(row)

    def update_node_run(self, node_run_id: str, **changes: Any) -> dict[str, Any]:
        json_fields = {
            "candidates": "candidates_json",
            "normalizeMeta": "normalize_json",
            "outputMeta": "output_meta_json",
        }
        plain_fields = {
            "inputHash": "input_hash",
            "status": "status",
            "stage": "stage",
            "taskId": "task_id",
            "precheckTaskId": "precheck_task_id",
            "retargetTaskId": "retarget_task_id",
            "progress": "progress",
            "selectedCandidateId": "selected_candidate_id",
            "estimatedCredits": "estimated_credits",
            "actualCredits": "actual_credits",
            "localAssetId": "local_asset_id",
            "error": "error",
            "accountId": "account_id",
        }
        cols: list[str] = ["updated_at = ?"]
        vals: list[Any] = [time.time()]
        for key, value in changes.items():
            if key in json_fields:
                cols.append(f"{json_fields[key]} = ?")
                vals.append(None if value is None else json_dumps(value))
            elif key in plain_fields:
                cols.append(f"{plain_fields[key]} = ?")
                vals.append(value)
        vals.append(node_run_id)
        with closing(self._connect()) as db, db:
            db.execute(f"UPDATE node_runs SET {', '.join(cols)} WHERE id = ?", vals)
        return self.get_node_run(node_run_id)

    def get_node_runs_for_run(self, run_id: str) -> dict[str, dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM node_runs WHERE run_id = ? ORDER BY created_at ASC, rowid ASC",
                (run_id,),
            ).fetchall()
        return {row["node_id"]: self._row_to_node_run(row) for row in rows}

    def get_latest_node_states(self, project_id: str) -> dict[str, dict[str, Any]]:
        """Return the latest node_run snapshot per node_id for a project."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM node_runs WHERE project_id = ? ORDER BY updated_at DESC, created_at DESC, rowid DESC",
                (project_id,),
            ).fetchall()
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            nid = row["node_id"]
            if nid not in latest:
                latest[nid] = self._row_to_node_run(row)
        return latest

    def list_active_node_runs(self, account_id: str | None = None) -> list[dict[str, Any]]:
        """Return persisted in-flight node_runs that have cloud task IDs (including multi-candidate tasks)."""
        active_statuses = tuple(ACTIVE_NODE_RUN_STATUSES)
        placeholders = ",".join("?" for _ in active_statuses)
        query = (
            f"SELECT * FROM node_runs WHERE status IN ({placeholders}) "
            "AND (task_id IS NOT NULL OR precheck_task_id IS NOT NULL "
            "OR retarget_task_id IS NOT NULL OR candidates_json != '[]')"
        )
        params: list[Any] = list(active_statuses)
        if account_id:
            query += " AND (account_id = ? OR account_id = '')"
            params.append(account_id)
        query += " ORDER BY created_at ASC, rowid ASC"
        with closing(self._connect()) as db:
            rows = db.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            nr = self._row_to_node_run(row)
            has_direct_task = bool(
                nr.get("taskId") or nr.get("precheckTaskId") or nr.get("retargetTaskId")
            )
            has_cand_task = any(
                isinstance(c, dict) and bool(c.get("taskId"))
                for c in (nr.get("candidates") or [])
            )
            if has_direct_task or has_cand_task:
                results.append(nr)
        return results

    def list_non_terminal_runs(self) -> list[dict[str, Any]]:
        """Return runs currently marked running, paused, or stopping (for startup reconciliation)."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM runs WHERE status IN ('running', 'paused', 'stopping') ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
        return [self._row_to_run(row) for row in rows]

    def select_node_candidate(self, project_id: str, node_id: str, candidate_id: str) -> dict[str, Any]:
        """Switch the selected candidate on the latest node_run of a node."""
        latest = self.get_latest_node_states(project_id).get(node_id)
        if latest is None:
            raise ValueError("该节点尚无运行结果。")
        candidates = latest.get("candidates") or []
        chosen = next((c for c in candidates if c.get("candidateId") == candidate_id), None)
        if chosen is None:
            raise ValueError("指定的候选版本不存在。")
        if chosen.get("status") != "succeeded" or not chosen.get("assetId"):
            raise ValueError("该候选版本尚未生成完成，无法选为输出。")
        output_meta = dict(latest.get("outputMeta") or {})
        if chosen.get("taskId"):
            output_meta["taskId"] = chosen["taskId"]
        return self.update_node_run(
            latest["id"],
            selectedCandidateId=candidate_id,
            localAssetId=chosen["assetId"],
            taskId=chosen.get("taskId") or latest.get("taskId"),
            normalizeMeta=chosen.get("normalizeMeta", latest.get("normalizeMeta")),
            outputMeta=output_meta,
        )
