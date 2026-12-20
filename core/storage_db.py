# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""SQLite WAL schema, migrations, JSON helpers, and cross-process file locks."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator

ACTIVE_NODE_RUN_STATUSES = frozenset({"queued", "running", "checking", "downloading", "retargeting"})

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'control',
    graph_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'control',
    status TEXT NOT NULL DEFAULT 'idle',
    target_nodes_json TEXT NOT NULL DEFAULT '[]',
    estimated_credits REAL NOT NULL DEFAULT 0,
    actual_credits REAL NOT NULL DEFAULT 0,
    paused_node_id TEXT,
    notice TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS node_runs (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    input_hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'idle',
    stage TEXT NOT NULL DEFAULT '',
    task_id TEXT,
    precheck_task_id TEXT,
    retarget_task_id TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    selected_candidate_id TEXT,
    estimated_credits REAL NOT NULL DEFAULT 0,
    actual_credits REAL NOT NULL DEFAULT 0,
    local_asset_id TEXT,
    normalize_json TEXT,
    output_meta_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    account_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_node_runs_run ON node_runs(run_id, node_id);
CREATE INDEX IF NOT EXISTS idx_node_runs_project_node ON node_runs(project_id, node_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_node_runs_status ON node_runs(status);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    preview_path TEXT,
    extra_files_json TEXT NOT NULL DEFAULT '{}',
    mime TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    tri_count INTEGER NOT NULL DEFAULT 0,
    quad_count INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    source_task_id TEXT,
    source_account_id TEXT,
    base_multiview_task_id TEXT,
    segment_task_id TEXT,
    rig_type TEXT,
    rig_model TEXT,
    part_names_json TEXT NOT NULL DEFAULT '[]',
    normalize_json TEXT,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id, created_at DESC);
"""


def json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def connect_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_database(db_path: Path) -> None:
    """Create schema tables/indexes and apply additive column migrations."""
    with closing(connect_db(db_path)) as db, db:
        db.executescript(SCHEMA_SQL)
        existing_cols = {row["name"] for row in db.execute("PRAGMA table_info(assets)").fetchall()}
        if "source_account_id" not in existing_cols:
            db.execute("ALTER TABLE assets ADD COLUMN source_account_id TEXT")
        if "base_multiview_task_id" not in existing_cols:
            db.execute("ALTER TABLE assets ADD COLUMN base_multiview_task_id TEXT")


def lock_filename_for(node_run_id: str) -> str:
    safe_name = "".join(ch for ch in str(node_run_id) if ch.isalnum() or ch in ("-", "_")) or "lock"
    return f"{safe_name}.lock"


@contextmanager
def acquire_node_run_lock(locks_dir: Path, node_run_id: str, *, blocking: bool = False) -> Iterator[bool]:
    """Acquire a per-node-run cross-process file lock to prevent duplicate polling/submission."""
    lock_file = locks_dir / lock_filename_for(node_run_id)
    with lock_file.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            if stream.tell() == 0:
                stream.write(b"\x00")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(
                    stream.fileno(),
                    msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK,
                    1,
                )
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            try:
                fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    fcntl.flock(stream, fcntl.LOCK_UN)
                except OSError:
                    pass


def prune_stale_lock_files(locks_dir: Path, active_node_run_ids: set[str]) -> None:
    """Best-effort removal of orphaned .lock files whose node_runs are no longer active."""
    keep_names = {lock_filename_for(nrid) for nrid in active_node_run_ids}
    if not locks_dir.is_dir():
        return
    for entry in locks_dir.iterdir():
        if entry.suffix != ".lock" or entry.name in keep_names:
            continue
        try:
            entry.unlink(missing_ok=True)
        except OSError:
            pass
