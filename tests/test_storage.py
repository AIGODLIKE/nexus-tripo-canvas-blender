# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for SQLite storage, cross-process locks, tiebreakers, and candidate cleanup."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from helpers import make_minimal_glb, make_minimal_png

from nexus_tripo_canvas.core.graph import GROUP_MIN_GAP, NODE_CARD_HEIGHT, NODE_CARD_WIDTH
from nexus_tripo_canvas.core.storage import CanvasStorage


class TestStorageAndCleanup(unittest.TestCase):
    def test_storage_crud_locks_and_candidate_cleanup(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project("Test Proj", {"nodes": [], "edges": []})
            self.assertEqual(len(store.list_projects()), 1)

            glb_src = Path(tmp) / "cube.glb"
            glb_src.write_bytes(make_minimal_glb(4, "hero_body"))
            asset_a = store.store_asset_file(glb_src, project_id=proj["id"], kind="model", name="CubeA")
            self.assertEqual(asset_a["triCount"], 4)
            self.assertEqual(asset_a["partNames"], ["hero_body"])
            self.assertIsNotNone(asset_a["previewPath"])

            asset_b = store.store_asset_file(glb_src, project_id=proj["id"], kind="model", name="CubeB")

            run = store.create_run(proj["id"])
            nr = store.create_node_run(run_id=run["id"], project_id=proj["id"], node_id="n1", node_type="smart_mesh")
            store.update_node_run(
                nr["id"],
                status="succeeded",
                localAssetId=asset_a["id"],
                selectedCandidateId="cand_1",
                candidates=[
                    {"candidateId": "cand_1", "status": "succeeded", "assetId": asset_a["id"]},
                    {"candidateId": "cand_2", "status": "succeeded", "assetId": asset_b["id"]},
                ],
            )

            with store.node_run_lock(nr["id"], blocking=False) as first:
                self.assertTrue(first)
                with store.node_run_lock(nr["id"], blocking=False) as second:
                    self.assertFalse(second)

            stats = store.storage_stats(proj["id"])
            self.assertEqual(stats["unusedCandidateCount"], 1)
            self.assertGreater(stats["unusedCandidateBytes"], 0)

            cleaned = store.cleanup_storage(project_id=proj["id"], unused_candidates_only=True)
            self.assertEqual(cleaned["deletedCount"], 1)
            self.assertIsNotNone(store.find_asset(asset_a["id"]))
            self.assertIsNone(store.find_asset(asset_b["id"]))

            deleted = store.delete_project(proj["id"])
            self.assertEqual(deleted["deletedAssets"], 1)
            self.assertEqual(len(store.list_projects()), 0)

    def test_h7_store_asset_file_with_extension_does_not_rename_source(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project("H7Ext", {"nodes": [], "edges": []})
            staged = Path(tmp) / "nexus_temp_no_suffix"
            staged.write_bytes(make_minimal_png(16, 16))

            asset = store.store_asset_file(
                staged,
                project_id=proj["id"],
                kind="image",
                name="Pasted",
                extension=".png",
            )
            self.assertTrue(staged.is_file())
            stored_path = store.resolve_asset_path(asset["id"])
            self.assertEqual(stored_path.suffix, ".png")
            self.assertTrue(stored_path.is_file())

    def test_cleanup_protects_in_flight_candidates_and_reclaims_stale_locks(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project("InFlightProtect", {"nodes": [], "edges": []})
            glb_src = Path(tmp) / "mesh.glb"
            glb_src.write_bytes(make_minimal_glb(4))
            cand1_asset = store.store_asset_file(glb_src, project_id=proj["id"], kind="model", name="C1")
            cand2_asset = store.store_asset_file(glb_src, project_id=proj["id"], kind="model", name="C2")

            run = store.create_run(proj["id"], status="running")
            nr = store.create_node_run(
                run_id=run["id"],
                project_id=proj["id"],
                node_id="p2",
                node_type="smart_mesh",
                status="running",
            )
            # In-flight node: localAssetId is still None while cand_1 has already downloaded!
            store.update_node_run(
                nr["id"],
                candidates=[
                    {"candidateId": "cand_1", "status": "succeeded", "assetId": cand1_asset["id"]},
                    {"candidateId": "cand_2", "status": "running", "assetId": None},
                ],
            )
            # Also drop an orphan .lock file from a long-dead node run
            stale_lock = store.locks_dir / "dead_node_run.lock"
            stale_lock.write_bytes(b"")

            # Mid-run cleanup MUST protect cand1_asset (in-flight candidate) while reclaiming orphan cand2_asset & stale lock
            res = store.cleanup_storage(project_id=proj["id"], unused_candidates_only=True)
            self.assertEqual(res["deletedCount"], 1)
            self.assertIsNotNone(store.find_asset(cand1_asset["id"]))
            self.assertIsNone(store.find_asset(cand2_asset["id"]))
            self.assertFalse(stale_lock.exists())

    def test_latest_run_and_node_state_deterministic_tiebreaker_same_timestamp(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project("Tiebreak", {"nodes": [], "edges": []})
            # Freeze time.time() to simulate coarse Windows 15.6ms timer ticks
            with patch("nexus_tripo_canvas.core.storage.time.time", return_value=1700000000.0):
                r1 = store.create_run(proj["id"], status="succeeded")
                r2 = store.create_run(proj["id"], status="failed")
                nr1 = store.create_node_run(run_id=r1["id"], project_id=proj["id"], node_id="n1", node_type="hd_model", status="succeeded")
                nr2 = store.create_node_run(run_id=r2["id"], project_id=proj["id"], node_id="n1", node_type="hd_model", status="failed")

            latest_run = store.get_latest_run(proj["id"])
            self.assertIsNotNone(latest_run)
            self.assertEqual(latest_run["id"], r2["id"])
            latest_states = store.get_latest_node_states(proj["id"])
            self.assertEqual(latest_states["n1"]["id"], nr2["id"])
            self.assertNotEqual(latest_states["n1"]["id"], nr1["id"])

    def test_legacy_v1_saved_project_auto_fits_undersized_groups_on_load(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            legacy_graph = {
                "schema_version": "1.0",
                "groups": [
                    {"id": "grp_concept", "label": "概念与多视角", "pos": {"x": 40, "y": 40}, "size": {"w": 640, "h": 280}},
                    {"id": "grp_mesh", "label": "拓扑、UV 与 PBR", "pos": {"x": 720, "y": 40}, "size": {"w": 960, "h": 280}},
                    {"id": "grp_rig", "label": "绑定与交付", "pos": {"x": 1720, "y": 40}, "size": {"w": 640, "h": 280}},
                ],
                "nodes": [
                    {"id": "n_upload", "type": "upload", "pos": {"x": 80, "y": 120}, "params": {"media_kind": "image"}, "groupId": "grp_concept"},
                    {"id": "n_views", "type": "multiview", "pos": {"x": 380, "y": 120}, "params": {}, "groupId": "grp_concept"},
                    {"id": "n_p2", "type": "smart_mesh", "pos": {"x": 760, "y": 120}, "params": {"model": "P2-20260801"}, "groupId": "grp_mesh"},
                    {"id": "n_uv", "type": "smart_uv", "pos": {"x": 1080, "y": 120}, "params": {}, "groupId": "grp_mesh"},
                    {"id": "n_tex", "type": "texture", "pos": {"x": 1400, "y": 120}, "params": {"prompt": "metal"}, "groupId": "grp_mesh"},
                    {"id": "n_rig", "type": "rig", "pos": {"x": 1760, "y": 120}, "params": {"rig_type": "biped"}, "groupId": "grp_rig"},
                    {"id": "n_out", "type": "output", "pos": {"x": 2060, "y": 120}, "params": {"output_mode": "viewport_place"}, "groupId": "grp_rig"},
                ],
                "edges": [],
            }
            # Insert directly into SQLite to simulate a previously saved legacy v1 canvas.sqlite3 row
            now = time.time()
            with closing(sqlite3.connect(store.db_path)) as db, db:
                db.execute(
                    "INSERT INTO projects(id, name, mode, graph_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                    ("legacy_p1", "游戏角色全流程", "control", json.dumps(legacy_graph, ensure_ascii=False), now, now),
                )

            loaded = store.get_project("legacy_p1")
            groups = {g["id"]: g for g in loaded["graph"]["groups"]}
            for node in loaded["graph"]["nodes"]:
                grp = groups[node["groupId"]]
                gx0, gy0 = grp["pos"]["x"], grp["pos"]["y"]
                gx1, gy1 = gx0 + grp["size"]["w"], gy0 + grp["size"]["h"]
                nx, ny = node["pos"]["x"], node["pos"]["y"]
                self.assertLessEqual(gx0, nx)
                self.assertGreaterEqual(gx1, nx + NODE_CARD_WIDTH)
                self.assertLessEqual(gy0 + 40, ny - 32)
                self.assertGreaterEqual(gy1, ny + NODE_CARD_HEIGHT + 44)

            c_right = groups["grp_concept"]["pos"]["x"] + groups["grp_concept"]["size"]["w"]
            m_left = groups["grp_mesh"]["pos"]["x"]
            m_right = m_left + groups["grp_mesh"]["size"]["w"]
            r_left = groups["grp_rig"]["pos"]["x"]
            self.assertGreaterEqual(m_left - c_right, GROUP_MIN_GAP)
            self.assertGreaterEqual(r_left - m_right, GROUP_MIN_GAP)
