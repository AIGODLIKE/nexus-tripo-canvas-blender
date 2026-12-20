# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for DAG execution, concurrency pools, Control/Auto modes, and runtime guards."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from helpers import MockTripoProvider, make_minimal_glb, make_minimal_png

from nexus_tripo_canvas.core.graph import validate_graph
from nexus_tripo_canvas.core.runner import POOL_LIMITS, WorkflowRunner
from nexus_tripo_canvas.core.storage import CanvasStorage


class TestWorkflowRunner(unittest.TestCase):
    def test_concurrency_pools_image_limit_1_and_batch_polling(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            provider = MockTripoProvider(task_delay=0.06)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                graph = {
                    "nodes": [
                        {"id": "img", "type": "generate_image", "params": {"prompt": "hero", "model": "seedream_v5", "variants": 4}},
                        {"id": "p1", "type": "smart_mesh", "params": {"prompt": "sword", "model": "P2-20260801", "variants": 2}},
                        {"id": "p2", "type": "smart_mesh", "params": {"prompt": "shield", "model": "P2-20260801", "variants": 2}},
                    ],
                    "edges": [],
                }
                proj = store.create_project("Pools", graph, mode="auto")
                res = runner.start_run(proj["id"], provider, mode="auto", confirmed=True)
                self.assertTrue(res["started"])
                final_run = runner.wait_for_run(res["run"]["id"], timeout=10.0)
                self.assertEqual(final_run["status"], "succeeded")

                self.assertEqual(provider.max_active_by_pool.get("image"), 1)
                self.assertGreaterEqual(provider.max_active_by_pool.get("p_series", 0), 2)
                self.assertLessEqual(provider.max_active_by_pool.get("p_series", 0), POOL_LIMITS["p_series"])
                self.assertEqual(len(provider.get_task_calls), 0)
                self.assertTrue(any(len(batch) >= 2 for batch in provider.list_tasks_calls))
            finally:
                runner.close()

    def test_control_mode_pause_candidate_switch_and_continue(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            provider = MockTripoProvider(task_delay=0.02)
            events: list[dict] = []
            runner = WorkflowRunner(store, on_event=lambda name, p: events.append({"name": name, **p}), poll_interval=0.01)
            try:
                graph = {
                    "nodes": [
                        {"id": "n_img", "type": "generate_image", "params": {"prompt": "cat", "model": "seedream_v5", "variants": 2}},
                        {"id": "n_hd", "type": "hd_model", "params": {"model": "v3.1-20260211"}},
                        {"id": "n_out", "type": "output", "params": {"output_mode": "blender_import"}},
                    ],
                    "edges": [
                        {"id": "e1", "srcNode": "n_img", "srcPort": "image", "dstNode": "n_hd", "dstPort": "image"},
                        {"id": "e2", "srcNode": "n_hd", "srcPort": "model", "dstNode": "n_out", "dstPort": "in"},
                    ],
                }
                proj = store.create_project("Control", graph, mode="control")
                res = runner.start_run(proj["id"], provider, mode="control")
                run_id = res["run"]["id"]

                paused = runner.wait_for_pause(run_id, timeout=5.0)
                self.assertEqual(paused["status"], "paused")
                self.assertEqual(paused["pausedNodeId"], "n_img")
                states = store.get_latest_node_states(proj["id"])
                self.assertEqual(len(states["n_img"]["candidates"]), 2)
                cand2 = states["n_img"]["candidates"][1]
                self.assertTrue(store.resolve_asset_path(cand2["assetId"]).is_file())
                self.assertNotIn("n_hd", states)

                store.select_node_candidate(proj["id"], "n_img", "cand_2")
                runner.continue_run(run_id)

                paused2 = runner.wait_for_pause(run_id, timeout=5.0)
                self.assertEqual(paused2["status"], "paused")
                self.assertEqual(paused2["pausedNodeId"], "n_hd")
                runner.continue_run(run_id)

                final_run = runner.wait_for_run(run_id, timeout=5.0)
                self.assertEqual(final_run["status"], "succeeded")
                final_states = store.get_latest_node_states(proj["id"])
                self.assertEqual(final_states["n_out"]["status"], "succeeded")
                self.assertTrue(len(events) > 0)

                post_val = validate_graph(
                    graph,
                    assets_by_id=store.list_project_assets(proj["id"]),
                    node_states=final_states,
                    for_quote=True,
                )
                self.assertFalse(any(post_val["staleNodes"].values()))
                self.assertEqual(post_val["totalCredits"], 0)

                store.select_node_candidate(proj["id"], "n_img", "cand_1")
                after_switch = validate_graph(
                    graph,
                    assets_by_id=store.list_project_assets(proj["id"]),
                    node_states=store.get_latest_node_states(proj["id"]),
                    for_quote=True,
                )
                self.assertFalse(after_switch["staleNodes"]["n_img"])
                self.assertTrue(after_switch["staleNodes"]["n_hd"])
                self.assertTrue(after_switch["staleNodes"]["n_out"])
            finally:
                runner.close()

    def test_control_mode_no_deadlock_when_sibling_fails_and_blocks_downstream(self):
        """Regression: checkpoint node A pauses while sibling B is in-flight; B fails blocking shared child C."""
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            # Use two different model pools so A (hd_model: h_series) and B (smart_mesh: p_series) run concurrently.
            # Actually C (texture) needs model (from A) + image (from B: generate_image)!
            graph = {
                "nodes": [
                    {"id": "a_hd", "type": "hd_model", "params": {"prompt": "knight", "model": "v3.1-20260211"}},
                    {"id": "b_img", "type": "generate_image", "params": {"prompt": "armor texture", "model": "seedream_v5"}},
                    {"id": "c_tex", "type": "texture", "params": {"prompt": "steel"}},
                ],
                "edges": [
                    {"id": "e1", "srcNode": "a_hd", "srcPort": "model", "dstNode": "c_tex", "dstPort": "model"},
                    {"id": "e2", "srcNode": "b_img", "srcPort": "image", "dstNode": "c_tex", "dstPort": "image"},
                ],
            }
            proj = store.create_project("ControlSiblingFail", graph, mode="control")
            prov = MockTripoProvider(task_delay=0.0)
            img_gate = threading.Event()
            prov.set_task_gate("/generation/text-to-image", img_gate)
            # a_hd succeeds fast; b_img is gated and deterministically fails regardless of thread scheduling order
            prov.fail_on_task_endpoints.add("/generation/text-to-image")

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="control")
                run_id = res["run"]["id"]

                # Wait for a_hd checkpoint to succeed & pause while b_img is still in-flight
                paused = runner.wait_for_pause(run_id, timeout=3.0)
                self.assertEqual(paused["status"], "paused")
                self.assertEqual(paused["pausedNodeId"], "a_hd")

                # Now let b_img fail -> c_tex is blocked -> run MUST exit pause and terminate as failed!
                img_gate.set()
                final_run = runner.wait_for_run(run_id, timeout=3.0)
                self.assertEqual(final_run["status"], "failed")
                self.assertIsNone(final_run["pausedNodeId"])
                self.assertFalse(runner.has_active_run(proj["id"]))
            finally:
                img_gate.set()
                runner.close()

    def test_auto_mode_balance_and_threshold_guards(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                graph = {
                    "nodes": [
                        {"id": "p2", "type": "smart_mesh", "params": {"prompt": "knight", "model": "P2-20260801", "variants": 2}},
                    ],
                    "edges": [],
                }
                proj = store.create_project("AutoGuard", graph, mode="auto")

                poor_provider = MockTripoProvider(balance=50.0)
                with self.assertRaises(ValueError) as ctx:
                    runner.start_run(proj["id"], poor_provider, mode="auto", confirmed=True)
                self.assertIn("余额", str(ctx.exception))
                self.assertEqual(len(poor_provider.submitted), 0)

                rich_provider = MockTripoProvider(balance=1000.0)
                resp = runner.start_run(proj["id"], rich_provider, mode="auto", confirmed=False)
                self.assertFalse(resp["started"])
                self.assertTrue(resp["needsConfirmation"])
                self.assertEqual(resp["estimatedCredits"], 220)
                self.assertEqual(len(rich_provider.submitted), 0)

                resp2 = runner.start_run(proj["id"], rich_provider, mode="auto", confirmed=True)
                self.assertTrue(resp2["started"])
                done = runner.wait_for_run(resp2["run"]["id"], timeout=5.0)
                self.assertEqual(done["status"], "succeeded")
            finally:
                runner.close()

    def test_graceful_stop_finishes_in_flight_and_blocks_downstream(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            provider = MockTripoProvider(task_delay=0.0)
            gate = threading.Event()
            provider.set_task_gate("/generation/text-to-image", gate)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                graph = {
                    "nodes": [
                        {"id": "n1", "type": "generate_image", "params": {"prompt": "castle", "model": "seedream_v5"}},
                        {"id": "n2", "type": "hd_model", "params": {"model": "v3.1-20260211"}},
                    ],
                    "edges": [
                        {"id": "e1", "srcNode": "n1", "srcPort": "image", "dstNode": "n2", "dstPort": "image"},
                    ],
                }
                proj = store.create_project("StopTest", graph, mode="auto")
                res = runner.start_run(proj["id"], provider, mode="auto", confirmed=True)
                run_id = res["run"]["id"]

                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not provider.submitted:
                    time.sleep(0.01)
                self.assertEqual(len(provider.submitted), 1)

                runner.stop_run(run_id)
                gate.set()

                final_run = runner.wait_for_run(run_id, timeout=5.0)
                self.assertEqual(final_run["status"], "stopped")

                states = store.get_latest_node_states(proj["id"])
                self.assertEqual(states["n1"]["status"], "succeeded")
                self.assertTrue(store.resolve_asset_path(states["n1"]["localAssetId"]).is_file())
                self.assertNotIn("n2", states)
                self.assertEqual(len(provider.submitted), 1)
            finally:
                gate.set()
                runner.close()

    def test_rig_precheck_abort_and_full_rig_retarget_chain(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "char.glb"
            glb_path.write_bytes(make_minimal_glb(8))
            proj = store.create_project("RigTest", {"nodes": [], "edges": []}, mode="auto")
            model_asset = store.store_asset_file(glb_path, project_id=proj["id"], kind="model", name="Char")

            graph = {
                "nodes": [
                    {"id": "u1", "type": "upload", "params": {"media_kind": "model", "assetId": model_asset["id"]}},
                    {"id": "r1", "type": "rig", "params": {"rig_type": "biped", "spec": "mixamo", "animation": "preset:walk"}},
                ],
                "edges": [
                    {"id": "e1", "srcNode": "u1", "srcPort": "out", "dstNode": "r1", "dstPort": "model"},
                ],
            }
            store.save_project_graph(proj["id"], graph)

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                bad_prov = MockTripoProvider(task_delay=0.01, riggable=False)
                res = runner.start_run(proj["id"], bad_prov, mode="auto", confirmed=True)
                done = runner.wait_for_run(res["run"]["id"], timeout=5.0)
                self.assertEqual(done["status"], "failed")
                self.assertEqual([ep for ep, _ in bad_prov.submitted], ["/animations/rig-check"])

                good_prov = MockTripoProvider(task_delay=0.01, riggable=True)
                res2 = runner.start_run(proj["id"], good_prov, mode="auto", confirmed=True)
                done2 = runner.wait_for_run(res2["run"]["id"], timeout=5.0)
                self.assertEqual(done2["status"], "succeeded")
                self.assertEqual(
                    [ep for ep, _ in good_prov.submitted],
                    ["/animations/rig-check", "/animations/rig", "/animations/retarget"],
                )
                rig_body = good_prov.submitted[1][1]
                self.assertEqual(rig_body["model"], "v3.0-20260909")
                self.assertEqual(rig_body["spec"], "mixamo")
                self.assertEqual(done2["actualCredits"], 35.0)

                # Internal recovery-only fields must be pruned once rig reaches succeeded
                rig_nr = store.get_latest_node_states(proj["id"])["r1"]
                self.assertNotIn("preparedRigBody", rig_nr["outputMeta"])
                self.assertNotIn("retargetBody", rig_nr["outputMeta"])
            finally:
                runner.close()

    def test_multiview_to_model_task_id_wrap_and_normalize_carry_forward(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "ref.png"
            png_path.write_bytes(make_minimal_png(64, 64))
            glb_path = Path(tmp) / "mesh.glb"
            glb_path.write_bytes(make_minimal_glb(6))

            proj1 = store.create_project("MVChain", {"nodes": [], "edges": []}, mode="auto")
            img_asset = store.store_asset_file(png_path, project_id=proj1["id"], kind="image", name="Ref")
            store.save_project_graph(
                proj1["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": img_asset["id"]}},
                        {"id": "mv", "type": "multiview", "params": {}},
                        {"id": "hd", "type": "hd_model", "params": {"model": "v3.1-20260211"}},
                    ],
                    "edges": [
                        {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "mv", "dstPort": "image"},
                        {"id": "e2", "srcNode": "mv", "srcPort": "multiview", "dstNode": "hd", "dstPort": "multiview"},
                    ],
                },
            )
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                r1 = runner.start_run(proj1["id"], prov, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r1["run"]["id"], timeout=5.0)["status"], "succeeded")
                mv_calls = [b for ep, b in prov.submitted if ep == "/generation/multiview-to-model"]
                self.assertEqual(len(mv_calls), 1)
                self.assertEqual(list(mv_calls[0]["inputs"][0].keys()), ["task_id"])

                proj2 = store.create_project("NormChain", {"nodes": [], "edges": []}, mode="auto")
                mesh_asset = store.store_asset_file(glb_path, project_id=proj2["id"], kind="model", name="Whitebox")
                store.save_project_graph(
                    proj2["id"],
                    {
                        "nodes": [
                            {"id": "sc", "type": "blender_scene", "params": {"capture_mode": "mesh", "normalize_import": True, "assetId": mesh_asset["id"]}},
                            {"id": "rt", "type": "retopo", "params": {"model": "v3.0", "face_limit": 4000}},
                            {"id": "tx", "type": "texture", "params": {"prompt": "stone"}},
                            {"id": "out", "type": "output", "params": {"output_mode": "blender_import", "restore_transform": True}},
                        ],
                        "edges": [
                            {"id": "e1", "srcNode": "sc", "srcPort": "out", "dstNode": "rt", "dstPort": "model"},
                            {"id": "e2", "srcNode": "rt", "srcPort": "model", "dstNode": "tx", "dstPort": "model"},
                            {"id": "e3", "srcNode": "tx", "srcPort": "model", "dstNode": "out", "dstPort": "in"},
                        ],
                    },
                )
                r2 = runner.start_run(proj2["id"], prov, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r2["run"]["id"], timeout=5.0)["status"], "succeeded")
                st2 = store.get_latest_node_states(proj2["id"])
                self.assertEqual(st2["out"]["normalizeMeta"], {"scale": 0.5, "translation": [1.0, -2.0, 0.5]})
            finally:
                runner.close()

    def test_smart_uv_runtime_guard_blocks_over_80k(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "dense.glb"
            glb_path.write_bytes(make_minimal_glb(4))
            proj = store.create_project("HighPolyUV", {"nodes": [], "edges": []}, mode="auto")
            dense_asset = store.store_asset_file(
                glb_path, project_id=proj["id"], kind="model", name="Dense", tri_count=0, quad_count=45000
            )
            store.save_project_graph(
                proj["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": dense_asset["id"]}},
                        {"id": "uv", "type": "smart_uv", "params": {"bake": True}},
                    ],
                    "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "uv", "dstPort": "model"}],
                },
            )
            prov = MockTripoProvider()
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                with self.assertRaises(ValueError) as ctx:
                    runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                self.assertIn("80,000", str(ctx.exception))
                self.assertEqual(len(prov.submitted), 0)
            finally:
                runner.close()

    def test_segment_complete_and_edit_multiview_end_to_end(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "concept.png"
            png_path.write_bytes(make_minimal_png(64, 64))
            proj = store.create_project("SegAndEditMV", {"nodes": [], "edges": []}, mode="auto")
            img_asset = store.store_asset_file(png_path, project_id=proj["id"], kind="image", name="Concept")

            graph = {
                "nodes": [
                    {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": img_asset["id"]}},
                    {"id": "mv", "type": "multiview", "params": {}},
                    {"id": "seg", "type": "segment", "params": {"mode": "smart_image", "granularity": "medium"}},
                    {"id": "comp", "type": "complete", "params": {"completion_mode": "ai_completion", "part_names": "head, sword"}},
                    {"id": "out", "type": "output", "params": {"output_mode": "convert_export", "format": "STL", "quad": True, "flatten_bottom": True}},
                ],
                "edges": [
                    {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "mv", "dstPort": "image"},
                    {"id": "e2", "srcNode": "u", "srcPort": "out", "dstNode": "seg", "dstPort": "image"},
                    {"id": "e3", "srcNode": "seg", "srcPort": "parts_model", "dstNode": "comp", "dstPort": "parts_model"},
                    {"id": "e4", "srcNode": "comp", "srcPort": "model", "dstNode": "out", "dstPort": "in"},
                ],
            }
            store.save_project_graph(proj["id"], graph)
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                done = runner.wait_for_run(res["run"]["id"], timeout=5.0)
                self.assertEqual(done["status"], "succeeded")

                comp_calls = [b for ep, b in prov.submitted if ep == "/mesh/complete"]
                self.assertEqual(len(comp_calls), 1)
                self.assertTrue(comp_calls[0]["input"].startswith("seg-"))
                self.assertEqual(comp_calls[0]["part_names"], ["head", "sword"])

                conv_calls = [b for ep, b in prov.submitted if ep == "/models/convert"]
                self.assertEqual(len(conv_calls), 1)
                self.assertEqual(conv_calls[0]["format"], "FBX")
                self.assertTrue(conv_calls[0]["flatten_bottom"])

                edit_res = runner.edit_multiview_node(
                    proj["id"],
                    "mv",
                    [{"view": "front", "prompt": "change cape to blue"}],
                    prov,
                )
                done_edit = runner.wait_for_run(edit_res["run"]["id"], timeout=5.0)
                self.assertEqual(done_edit["status"], "succeeded")
                mv_state = store.get_latest_node_states(proj["id"])["mv"]
                mv_asset = store.get_asset(mv_state["localAssetId"])
                self.assertEqual(set(mv_asset["extraFiles"].keys()), {"front", "left", "back", "right"})
            finally:
                runner.close()

    def test_h4_control_mode_resume_reloads_live_graph_edits(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "concept.png"
            png_path.write_bytes(make_minimal_png(64, 64))
            proj = store.create_project("H4LiveEdit", {"nodes": [], "edges": []}, mode="control")
            img_asset = store.store_asset_file(png_path, project_id=proj["id"], kind="image", name="Concept")
            graph = {
                "nodes": [
                    {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": img_asset["id"]}},
                    {"id": "seg", "type": "segment", "params": {"mode": "smart_image", "granularity": "medium"}},
                    {"id": "comp", "type": "complete", "params": {"completion_mode": "ai_completion", "part_names": "old_part"}},
                ],
                "edges": [
                    {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "seg", "dstPort": "image"},
                    {"id": "e2", "srcNode": "seg", "srcPort": "parts_model", "dstNode": "comp", "dstPort": "parts_model"},
                ],
            }
            store.save_project_graph(proj["id"], graph)
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="control")
                run_id = res["run"]["id"]
                paused = runner.wait_for_pause(run_id, timeout=5.0)
                self.assertEqual(paused["pausedNodeId"], "seg")

                edited_graph = json.loads(json.dumps(graph))
                edited_graph["nodes"][2]["params"]["part_names"] = "head, sword"
                store.save_project_graph(proj["id"], edited_graph)

                runner.continue_run(run_id)
                final_run = runner.wait_for_run(run_id, timeout=5.0)
                self.assertEqual(final_run["status"], "succeeded")

                comp_calls = [b for ep, b in prov.submitted if ep == "/mesh/complete"]
                self.assertEqual(len(comp_calls), 1)
                self.assertEqual(comp_calls[0]["part_names"], ["head", "sword"])

                val = validate_graph(
                    edited_graph,
                    assets_by_id=store.list_project_assets(proj["id"]),
                    node_states=store.get_latest_node_states(proj["id"]),
                    for_quote=True,
                )
                self.assertFalse(any(val["staleNodes"].values()))
            finally:
                runner.close()

    def test_h5_multi_candidate_sibling_failure_preserves_paid_candidates_no_deadlock(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            prov = MockTripoProvider(task_delay=0.02)
            prov.fail_on_submit_calls.add(1)
            prov.fail_on_task_submit_calls.add(2)

            graph = {
                "nodes": [
                    {"id": "p2", "type": "smart_mesh", "params": {"prompt": "shield", "model": "P2-20260801", "variants": 4}},
                ],
                "edges": [],
            }
            proj = store.create_project("H5Candidates", graph, mode="auto")
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                done = runner.wait_for_run(res["run"]["id"], timeout=8.0)
                self.assertEqual(done["status"], "succeeded")

                nr = store.get_latest_node_states(proj["id"])["p2"]
                self.assertEqual(nr["status"], "succeeded")
                cands = nr["candidates"]
                self.assertEqual(len(cands), 4)
                succeeded = [c for c in cands if c["status"] == "succeeded"]
                failed = [c for c in cands if c["status"] == "failed"]
                self.assertEqual(len(succeeded), 2)
                self.assertEqual(len(failed), 2)
                self.assertTrue(all(c.get("error") for c in failed))
                self.assertIn(nr["selectedCandidateId"], {c["candidateId"] for c in succeeded})
                for c in succeeded:
                    self.assertTrue(store.resolve_asset_path(c["assetId"]).is_file())
            finally:
                runner.close()

    def test_h9_per_project_concurrent_run_guard(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "m.glb"
            glb_path.write_bytes(make_minimal_glb(6))
            png_path = Path(tmp) / "p.png"
            png_path.write_bytes(make_minimal_png(32, 32))

            p1 = store.create_project("H9Proj1", {"nodes": [], "edges": []}, mode="auto")
            p2 = store.create_project("H9Proj2", {"nodes": [], "edges": []}, mode="auto")
            a_glb = store.store_asset_file(glb_path, project_id=p1["id"], kind="model", name="M")
            a_png = store.store_asset_file(png_path, project_id=p1["id"], kind="image", name="P")
            store.save_project_graph(
                p1["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": a_png["id"]}},
                        {"id": "g", "type": "generate_image", "params": {"prompt": "ship", "model": "seedream_v5"}},
                        {"id": "out", "type": "output", "params": {"output_mode": "convert_export", "format": "FBX"}},
                    ],
                    "edges": [],
                },
            )
            store.save_project_graph(
                p2["id"],
                {"nodes": [{"id": "g2", "type": "generate_image", "params": {"prompt": "moon", "model": "seedream_v5"}}], "edges": []},
            )

            gate = threading.Event()
            prov = MockTripoProvider(task_delay=0.0)
            prov.set_task_gate("/generation/text-to-image", gate)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                r1 = runner.start_run(p1["id"], prov, mode="auto", target_node_ids=["g"], confirmed=True)
                with self.assertRaises(ValueError):
                    runner.start_run(p1["id"], prov, mode="auto", target_node_ids=["g"], confirmed=True)
                with self.assertRaises(ValueError):
                    runner.convert_and_export_node(p1["id"], "out", a_glb["id"], {"output_mode": "convert_export", "format": "FBX"}, prov)
                with self.assertRaises(ValueError):
                    runner.edit_multiview_node(p1["id"], "u", [{"view": "front", "prompt": "red"}], prov)

                r2 = runner.start_run(p2["id"], prov, mode="auto", confirmed=True)
                self.assertTrue(r2["started"])

                gate.set()
                self.assertEqual(runner.wait_for_run(r1["run"]["id"], timeout=5.0)["status"], "succeeded")
                self.assertEqual(runner.wait_for_run(r2["run"]["id"], timeout=5.0)["status"], "succeeded")
            finally:
                gate.set()
                runner.close()

    def test_m2_m3_account_switch_forces_reupload_and_convert_export_hash(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "hero.glb"
            glb_path.write_bytes(make_minimal_glb(10))
            proj = store.create_project("M2M3Account", {"nodes": [], "edges": []}, mode="auto")
            asset_a = store.store_asset_file(
                glb_path,
                project_id=proj["id"],
                kind="model",
                name="HeroFromAcctA",
                source_task_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                source_account_id="acct_A",
            )
            graph = {
                "nodes": [
                    {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": asset_a["id"]}},
                    {"id": "rt", "type": "retopo", "params": {"model": "v3.0", "face_limit": 2000}},
                    {"id": "out", "type": "output", "params": {"output_mode": "convert_export", "format": "FBX"}},
                ],
                "edges": [
                    {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "rt", "dstPort": "model"},
                    {"id": "e2", "srcNode": "rt", "srcPort": "model", "dstNode": "out", "dstPort": "in"},
                ],
            }
            store.save_project_graph(proj["id"], graph)

            prov_b = MockTripoProvider(account_id="acct_B", task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                r1 = runner.start_run(proj["id"], prov_b, mode="auto", target_node_ids=["rt"], confirmed=True)
                self.assertEqual(runner.wait_for_run(r1["run"]["id"], timeout=5.0)["status"], "succeeded")

                self.assertGreaterEqual(len(prov_b.uploaded_files), 1)
                dec_calls = [b for ep, b in prov_b.submitted if ep == "/mesh/decimate"]
                self.assertEqual(len(dec_calls), 1)
                self.assertNotEqual(dec_calls[0]["input"], "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")

                rt_asset_id = store.get_latest_node_states(proj["id"])["rt"]["localAssetId"]
                rt_source_tid = store.get_asset(rt_asset_id)["sourceTaskId"]
                prov_c = MockTripoProvider(account_id="acct_C", task_delay=0.01)
                conv_res = runner.convert_and_export_node(
                    proj["id"],
                    "out",
                    rt_asset_id,
                    {"output_mode": "convert_export", "format": "FBX"},
                    prov_c,
                )
                done_conv = runner.wait_for_run(conv_res["run"]["id"], timeout=5.0)
                self.assertEqual(done_conv["status"], "succeeded")
                self.assertEqual(len(prov_c.uploaded_files), 1)
                self.assertEqual([ep for ep, _ in prov_c.submitted], ["/models/convert"])
                self.assertNotEqual(prov_c.submitted[0][1]["input"], rt_source_tid)
                self.assertTrue(str(prov_c.submitted[0][1]["input"]).startswith("file_mock_"))

                val = validate_graph(
                    graph,
                    assets_by_id=store.list_project_assets(proj["id"]),
                    node_states=store.get_latest_node_states(proj["id"]),
                    for_quote=True,
                )
                self.assertFalse(val["staleNodes"]["out"])
            finally:
                runner.close()

    def test_m4_second_consecutive_edit_multiview_uses_base_task_id(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "ref.png"
            png_path.write_bytes(make_minimal_png(64, 64))
            proj = store.create_project("M4DoubleEditMV", {"nodes": [], "edges": []}, mode="auto")
            img_asset = store.store_asset_file(png_path, project_id=proj["id"], kind="image", name="Ref")
            store.save_project_graph(
                proj["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": img_asset["id"]}},
                        {"id": "mv", "type": "multiview", "params": {}},
                    ],
                    "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "mv", "dstPort": "image"}],
                },
            )
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                r0 = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r0["run"]["id"], timeout=5.0)["status"], "succeeded")
                base_tid = store.get_latest_node_states(proj["id"])["mv"]["taskId"]

                e1 = runner.edit_multiview_node(proj["id"], "mv", [{"view": "front", "prompt": "blue cape"}], prov)
                self.assertEqual(runner.wait_for_run(e1["run"]["id"], timeout=5.0)["status"], "succeeded")

                e2 = runner.edit_multiview_node(proj["id"], "mv", [{"view": "back", "prompt": "gold emblem"}], prov)
                self.assertEqual(runner.wait_for_run(e2["run"]["id"], timeout=5.0)["status"], "succeeded")

                edit_calls = [b for ep, b in prov.submitted if ep == "/generation/edit-multiview"]
                self.assertEqual(len(edit_calls), 2)
                self.assertEqual(edit_calls[0]["input"], base_tid)
                self.assertEqual(edit_calls[1]["input"], base_tid)
            finally:
                runner.close()

    def test_m5_dense_obj_smart_uv_guard_and_retopo_fbx_fallback(self):
        with TemporaryDirectory() as tmp:
            obj_dense = Path(tmp) / "dense.obj"
            obj_dense.write_text("v 0 0 0\n" + ("f 1 2 3 4\n" * 45000), encoding="utf-8")
            store = CanvasStorage(tmp)
            proj = store.create_project("M5DenseObj", {"nodes": [], "edges": []}, mode="auto")
            dense_asset = store.store_asset_file(obj_dense, project_id=proj["id"], kind="model", name="DenseObj")
            self.assertEqual(dense_asset["quadCount"], 45000)
            store.save_project_graph(
                proj["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": dense_asset["id"]}},
                        {"id": "uv", "type": "smart_uv", "params": {"bake": True}},
                    ],
                    "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "uv", "dstPort": "model"}],
                },
            )
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                with self.assertRaises(ValueError) as ctx:
                    runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                self.assertIn("80,000", str(ctx.exception))

                glb_ok = Path(tmp) / "ok.glb"
                glb_ok.write_bytes(make_minimal_glb(8))
                p_rt = store.create_project("M5RetopoFBX", {"nodes": [], "edges": []}, mode="auto")
                ok_asset = store.store_asset_file(glb_ok, project_id=p_rt["id"], kind="model", name="Ok")
                store.save_project_graph(
                    p_rt["id"],
                    {
                        "nodes": [
                            {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": ok_asset["id"]}},
                            {"id": "rt", "type": "retopo", "params": {"model": "v3.0", "quad": True, "face_limit": 2000}},
                        ],
                        "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "rt", "dstPort": "model"}],
                    },
                )
                prov.strip_model_url_ext_endpoints.add("/mesh/decimate")
                r_rt = runner.start_run(p_rt["id"], prov, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r_rt["run"]["id"], timeout=5.0)["status"], "succeeded")
                rt_asset = store.get_asset(store.get_latest_node_states(p_rt["id"])["rt"]["localAssetId"])
                self.assertTrue(rt_asset["filePath"].endswith(".fbx"))
            finally:
                runner.close()

    def test_l2_external_gltf_rejected_and_rig_rejects_gltf(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project("L2Gltf", {"nodes": [], "edges": []}, mode="auto")

            ext_gltf = Path(tmp) / "external.gltf"
            ext_gltf.write_text(
                json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": "scene.bin", "byteLength": 12}]}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                store.store_asset_file(ext_gltf, project_id=proj["id"], kind="model", name="Ext")
            self.assertIn("外部", str(ctx.exception))

            emb_gltf = Path(tmp) / "embedded.gltf"
            emb_gltf.write_text(
                json.dumps({
                    "asset": {"version": "2.0"},
                    "meshes": [{"name": "m", "primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
                    "accessors": [{"count": 12, "type": "VEC3", "componentType": 5126}],
                    "buffers": [{"uri": "data:application/octet-stream;base64,AAAA", "byteLength": 3}],
                }),
                encoding="utf-8",
            )
            emb_asset = store.store_asset_file(emb_gltf, project_id=proj["id"], kind="model", name="Emb")
            self.assertEqual(emb_asset["triCount"], 4)

            store.save_project_graph(
                proj["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": emb_asset["id"]}},
                        {"id": "rg", "type": "rig", "params": {"rig_type": "biped"}},
                    ],
                    "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "rg", "dstPort": "model"}],
                },
            )
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                done = runner.wait_for_run(res["run"]["id"], timeout=5.0)
                self.assertEqual(done["status"], "failed")
                self.assertEqual(len(prov.uploaded_files), 0)
                self.assertIn(".gltf", store.get_latest_node_states(proj["id"])["rg"]["error"])
            finally:
                runner.close()

    def test_texture_external_imported_model_requires_prompt_or_guide(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "whitebox.glb"
            glb_path.write_bytes(make_minimal_glb(8))

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                # 1. Direct upload -> texture(prompt="") fails before submitting
                p1 = store.create_project("ExtTexDirect", {"nodes": [], "edges": []}, mode="auto")
                a1 = store.store_asset_file(glb_path, project_id=p1["id"], kind="model", name="Whitebox")
                store.save_project_graph(
                    p1["id"],
                    {
                        "nodes": [
                            {"id": "u", "type": "upload", "params": {"media_kind": "model", "assetId": a1["id"]}},
                            {"id": "tx", "type": "texture", "params": {"prompt": ""}},
                        ],
                        "edges": [{"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "tx", "dstPort": "model"}],
                    },
                )
                prov1 = MockTripoProvider(task_delay=0.01)
                r1 = runner.start_run(p1["id"], prov1, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r1["run"]["id"], timeout=5.0)["status"], "failed")
                self.assertEqual(len(prov1.submitted), 0)
                self.assertIn("贴图描述", store.get_latest_node_states(p1["id"])["tx"]["error"])

                # 2. blender_scene(normalize_import=True) -> retopo -> texture(prompt="") fails before /models/texture
                p2 = store.create_project("ExtTexNormalized", {"nodes": [], "edges": []}, mode="auto")
                a2 = store.store_asset_file(glb_path, project_id=p2["id"], kind="model", name="SceneMesh")
                store.save_project_graph(
                    p2["id"],
                    {
                        "nodes": [
                            {"id": "sc", "type": "blender_scene", "params": {"capture_mode": "mesh", "normalize_import": True, "assetId": a2["id"]}},
                            {"id": "rt", "type": "retopo", "params": {"model": "v3.0", "face_limit": 2000}},
                            {"id": "tx", "type": "texture", "params": {"prompt": ""}},
                        ],
                        "edges": [
                            {"id": "e1", "srcNode": "sc", "srcPort": "out", "dstNode": "rt", "dstPort": "model"},
                            {"id": "e2", "srcNode": "rt", "srcPort": "model", "dstNode": "tx", "dstPort": "model"},
                        ],
                    },
                )
                prov2 = MockTripoProvider(task_delay=0.01)
                r2 = runner.start_run(p2["id"], prov2, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r2["run"]["id"], timeout=5.0)["status"], "failed")
                self.assertNotIn("/models/texture", [ep for ep, _ in prov2.submitted])
                self.assertIn("贴图描述", store.get_latest_node_states(p2["id"])["tx"]["error"])

                # 3. upload(auto_import=False) -> retopo -> texture(prompt="") ALSO caught via lineage!
                p2b = store.create_project("ExtTexUnnormalizedRetopo", {"nodes": [], "edges": []}, mode="auto")
                a2b = store.store_asset_file(glb_path, project_id=p2b["id"], kind="model", name="LocalMesh")
                store.save_project_graph(
                    p2b["id"],
                    {
                        "nodes": [
                            {"id": "u", "type": "upload", "params": {"media_kind": "model", "auto_import": False, "assetId": a2b["id"]}},
                            {"id": "rt", "type": "retopo", "params": {"model": "v3.0", "face_limit": 2000}},
                            {"id": "tx", "type": "texture", "params": {"prompt": ""}},
                        ],
                        "edges": [
                            {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "rt", "dstPort": "model"},
                            {"id": "e2", "srcNode": "rt", "srcPort": "model", "dstNode": "tx", "dstPort": "model"},
                        ],
                    },
                )
                prov2b = MockTripoProvider(task_delay=0.01)
                r2b = runner.start_run(p2b["id"], prov2b, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r2b["run"]["id"], timeout=5.0)["status"], "failed")
                self.assertNotIn("/models/texture", [ep for ep, _ in prov2b.submitted])

                # 4. Native Tripo hd_model -> texture(prompt="") MUST still succeed!
                p3 = store.create_project("NativeTexOk", {"nodes": [], "edges": []}, mode="auto")
                store.save_project_graph(
                    p3["id"],
                    {
                        "nodes": [
                            {"id": "hd", "type": "hd_model", "params": {"prompt": "knight", "model": "v3.1-20260211"}},
                            {"id": "tx", "type": "texture", "params": {"prompt": ""}},
                        ],
                        "edges": [{"id": "e1", "srcNode": "hd", "srcPort": "model", "dstNode": "tx", "dstPort": "model"}],
                    },
                )
                prov3 = MockTripoProvider(task_delay=0.01)
                r3 = runner.start_run(p3["id"], prov3, mode="auto", confirmed=True)
                self.assertEqual(runner.wait_for_run(r3["run"]["id"], timeout=5.0)["status"], "succeeded")
                self.assertIn("/models/texture", [ep for ep, _ in prov3.submitted])
            finally:
                runner.close()

    def test_convert_and_export_rejects_image_asset_at_runtime(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "pic.png"
            png_path.write_bytes(make_minimal_png(32, 32))
            proj = store.create_project("ImgConvertGuard", {"nodes": [], "edges": []}, mode="auto")
            img_asset = store.store_asset_file(png_path, project_id=proj["id"], kind="image", name="Pic")
            prov = MockTripoProvider(task_delay=0.01)
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                with self.assertRaises(ValueError) as ctx:
                    runner.convert_and_export_node(
                        proj["id"],
                        "out",
                        img_asset["id"],
                        {"output_mode": "convert_export", "format": "GLTF"},
                        prov,
                    )
                self.assertIn("三维模型", str(ctx.exception))
                self.assertEqual(len(prov.submitted), 0)
            finally:
                runner.close()

    def test_smartsegment_without_seg_task_id_does_not_fallback_to_parent_task_id(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            png_path = Path(tmp) / "concept.png"
            png_path.write_bytes(make_minimal_png(64, 64))
            proj = store.create_project("SmartSegStrict", {"nodes": [], "edges": []}, mode="auto")
            img_asset = store.store_asset_file(png_path, project_id=proj["id"], kind="image", name="Concept")
            store.save_project_graph(
                proj["id"],
                {
                    "nodes": [
                        {"id": "u", "type": "upload", "params": {"media_kind": "image", "assetId": img_asset["id"]}},
                        {"id": "seg", "type": "segment", "params": {"mode": "smart_image", "granularity": "medium"}},
                        {"id": "comp", "type": "complete", "params": {"completion_mode": "ai_completion"}},
                    ],
                    "edges": [
                        {"id": "e1", "srcNode": "u", "srcPort": "out", "dstNode": "seg", "dstPort": "image"},
                        {"id": "e2", "srcNode": "seg", "srcPort": "parts_model", "dstNode": "comp", "dstPort": "parts_model"},
                    ],
                },
            )
            prov = MockTripoProvider(task_delay=0.01)
            prov.omit_smartsegment_seg_task_id = True
            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                res = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                done = runner.wait_for_run(res["run"]["id"], timeout=5.0)
                self.assertEqual(done["status"], "failed")
                seg_asset = store.get_asset(store.get_latest_node_states(proj["id"])["seg"]["localAssetId"])
                self.assertIsNone(seg_asset["segmentTaskId"])
                # /mesh/complete must NOT be submitted with parent smartsegment task_id!
                self.assertEqual([ep for ep, _ in prov.submitted], ["/mesh/smartsegment"])
            finally:
                runner.close()
