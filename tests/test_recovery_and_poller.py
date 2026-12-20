# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for crash recovery (all stages) and BatchPoller resilience."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from helpers import MockTripoProvider, make_minimal_glb, make_minimal_png

from nexus_tripo_canvas.core.poller import BatchPoller
from nexus_tripo_canvas.core.runner import WorkflowRunner, _BatchPoller
from nexus_tripo_canvas.core.storage import CanvasStorage
from nexus_tripo_canvas.providers.base import ServiceError


class TestCrashRecoveryAndPoller(unittest.TestCase):
    def test_crash_recovery_resumes_without_duplicate_submission(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project(
                "CrashRecovery",
                {"nodes": [{"id": "n1", "type": "hd_model", "params": {"prompt": "chair"}}], "edges": []},
            )
            run = store.create_run(proj["id"], status="running")
            existing_tid = "11111111-2222-4333-8444-555555555555"
            nr = store.create_node_run(
                run_id=run["id"],
                project_id=proj["id"],
                node_id="n1",
                node_type="hd_model",
                status="running",
                account_id="acct_recover",
            )
            store.update_node_run(nr["id"], taskId=existing_tid)

            provider = MockTripoProvider(account_id="acct_recover")
            provider.seed_existing_task(existing_tid, status="running")

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                resumed = runner.resume_pending(provider)
                self.assertEqual(resumed, [nr["id"]])
                self.assertEqual(runner.resume_pending(provider), [])

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if store.get_node_run(nr["id"])["status"] == "succeeded":
                        break
                    time.sleep(0.02)

                final_nr = store.get_node_run(nr["id"])
                self.assertEqual(final_nr["status"], "succeeded")
                self.assertTrue(store.resolve_asset_path(final_nr["localAssetId"]).is_file())
                self.assertEqual(len(provider.submitted), 0)
            finally:
                runner.close()

    def test_h6_crash_recovery_parent_reconcile_unsubmitted_candidates_and_rig_resume(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            acct = "acct_h6"

            p_empty = store.create_project("H6Orphan", {"nodes": [], "edges": []})
            orphan_run = store.create_run(p_empty["id"], status="running")

            p_cand = store.create_project(
                "H6Cand",
                {"nodes": [{"id": "m1", "type": "smart_mesh", "params": {"prompt": "axe", "variants": 2}}], "edges": []},
            )
            r_cand = store.create_run(p_cand["id"], status="running")
            tid_cand = "22222222-2222-4222-8222-222222222222"
            nr_cand = store.create_node_run(
                run_id=r_cand["id"],
                project_id=p_cand["id"],
                node_id="m1",
                node_type="smart_mesh",
                status="running",
                account_id=acct,
            )
            store.update_node_run(
                nr_cand["id"],
                candidates=[
                    {"candidateId": "cand_1", "taskId": tid_cand, "status": "running", "progress": 40, "assetId": None, "error": ""},
                    {"candidateId": "cand_2", "taskId": None, "status": "queued", "progress": 0, "assetId": None, "error": ""},
                ],
            )

            p_rig = store.create_project(
                "H6Rig",
                {"nodes": [{"id": "rg", "type": "rig", "params": {"rig_type": "biped", "animation": "preset:walk"}}], "edges": []},
            )
            r_rig = store.create_run(p_rig["id"], status="running")
            tid_rig = "33333333-3333-4333-8333-333333333333"
            nr_rig = store.create_node_run(
                run_id=r_rig["id"],
                project_id=p_rig["id"],
                node_id="rg",
                node_type="rig",
                status="running",
                account_id=acct,
            )
            store.update_node_run(
                nr_rig["id"],
                taskId=tid_rig,
                stage="rig",
                normalizeMeta={"scale": 0.5, "translation": [1.0, 2.0, 3.0]},
                outputMeta={
                    "rigType": "biped",
                    "retargetBody": {"animation": "preset:walk", "out_format": "glb"},
                },
            )

            prov = MockTripoProvider(account_id=acct, task_delay=0.01)
            prov.seed_existing_task(tid_cand, status="running", credits=50.0)
            prov.seed_existing_task(tid_rig, status="running", credits=25.0)

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                resumed = runner.resume_pending(prov)
                self.assertEqual(set(resumed), {nr_cand["id"], nr_rig["id"]})
                self.assertEqual(store.get_run(orphan_run["id"])["status"], "stopped")

                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    rc = store.get_run(r_cand["id"])
                    rr = store.get_run(r_rig["id"])
                    if rc["status"] == "succeeded" and rr["status"] == "succeeded":
                        break
                    time.sleep(0.02)

                self.assertEqual(store.get_run(r_cand["id"])["status"], "succeeded")
                cand_after = store.get_node_run(nr_cand["id"])
                self.assertEqual(cand_after["status"], "succeeded")
                by_cid = {c["candidateId"]: c for c in cand_after["candidates"]}
                self.assertEqual(by_cid["cand_1"]["status"], "succeeded")
                self.assertEqual(by_cid["cand_2"]["status"], "cancelled")

                self.assertEqual(store.get_run(r_rig["id"])["status"], "succeeded")
                rig_after = store.get_node_run(nr_rig["id"])
                self.assertEqual(rig_after["status"], "succeeded")
                self.assertEqual(rig_after["normalizeMeta"], {"scale": 0.5, "translation": [1.0, 2.0, 3.0]})
                self.assertEqual(rig_after["actualCredits"], 35.0)
                self.assertEqual([ep for ep, _ in prov.submitted], ["/animations/retarget"])
                self.assertNotIn("retargetBody", rig_after["outputMeta"])
            finally:
                runner.close()

    def test_crash_recovery_import_stage_updates_asset_without_downloading_model(self):
        """P0 regression: resuming /models/import must update existing asset normalizeMeta instead of expecting model_url."""
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            acct = "acct_import_rec"
            glb_path = Path(tmp) / "mesh.glb"
            glb_path.write_bytes(make_minimal_glb(6))
            proj = store.create_project("ImportRec", {"nodes": [], "edges": []})
            mesh_asset = store.store_asset_file(glb_path, project_id=proj["id"], kind="model", name="SceneMesh")
            run = store.create_run(proj["id"], status="running")
            import_tid = "44444444-4444-4444-8444-444444444444"
            nr = store.create_node_run(
                run_id=run["id"],
                project_id=proj["id"],
                node_id="sc",
                node_type="blender_scene",
                status="running",
                account_id=acct,
            )
            store.update_node_run(nr["id"], taskId=import_tid, stage="import", localAssetId=mesh_asset["id"])

            prov = MockTripoProvider(account_id=acct)
            # Tripo /models/import output has normalize_scale / normalize_translation and NO model_url
            prov.seed_existing_task(
                import_tid,
                status="running",
                output={"normalize_scale": 0.25, "normalize_translation": [0.5, -1.0, 2.0]},
                credits=0.0,
            )

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                resumed = runner.resume_pending(prov)
                self.assertEqual(resumed, [nr["id"]])
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if store.get_run(run["id"])["status"] == "succeeded":
                        break
                    time.sleep(0.02)

                self.assertEqual(store.get_run(run["id"])["status"], "succeeded")
                final_nr = store.get_node_run(nr["id"])
                self.assertEqual(final_nr["status"], "succeeded")
                self.assertEqual(final_nr["localAssetId"], mesh_asset["id"])
                self.assertEqual(final_nr["normalizeMeta"], {"scale": 0.25, "translation": [0.5, -1.0, 2.0]})

                updated_asset = store.get_asset(mesh_asset["id"])
                self.assertEqual(updated_asset["sourceTaskId"], import_tid)
                self.assertEqual(updated_asset["sourceAccountId"], acct)
                self.assertEqual(updated_asset["normalizeMeta"], {"scale": 0.25, "translation": [0.5, -1.0, 2.0]})
                self.assertEqual(len(prov.downloads), 0)
            finally:
                runner.close()

    def test_crash_recovery_edit_multiview_preserves_unedited_views(self):
        """P0 regression: resuming edit_multiview must pass is_edit=True and fallback_asset to preserve unedited views."""
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            acct = "acct_edit_mv_rec"
            proj = store.create_project("EditMVRec", {"nodes": [], "edges": []})
            view_files: dict[str, Path] = {}
            for view in ("front", "left", "back", "right"):
                p = Path(tmp) / f"{view}.png"
                p.write_bytes(make_minimal_png(32, 32))
                view_files[view] = p
            base_tid = "55555555-5555-4555-8555-555555555555"
            source_mv = store.store_multiview_asset(
                view_files,
                project_id=proj["id"],
                source_task_id=base_tid,
                source_account_id=acct,
                base_multiview_task_id=base_tid,
            )

            run = store.create_run(proj["id"], status="running")
            edit_tid = "66666666-6666-4666-8666-666666666666"
            nr = store.create_node_run(
                run_id=run["id"],
                project_id=proj["id"],
                node_id="mv",
                node_type="multiview",
                status="running",
                account_id=acct,
            )
            store.update_node_run(
                nr["id"],
                taskId=edit_tid,
                stage="edit_multiview",
                outputMeta={
                    "baseMultiviewTaskId": base_tid,
                    "sourceAssetId": source_mv["id"],
                    "edited": True,
                },
            )

            prov = MockTripoProvider(account_id=acct)
            prov.seed_existing_task(
                edit_tid,
                status="running",
                output={"edit_multiview_image": {"front_view_url": "https://cdn.tripo3d.ai/edited_front.png"}},
                credits=5.0,
            )

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                resumed = runner.resume_pending(prov)
                self.assertEqual(resumed, [nr["id"]])
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if store.get_run(run["id"])["status"] == "succeeded":
                        break
                    time.sleep(0.02)

                self.assertEqual(store.get_run(run["id"])["status"], "succeeded")
                final_nr = store.get_node_run(nr["id"])
                self.assertEqual(final_nr["status"], "succeeded")
                new_asset = store.get_asset(final_nr["localAssetId"])
                self.assertEqual(set(new_asset["extraFiles"].keys()), {"front", "left", "back", "right"})
                self.assertEqual(new_asset["baseMultiviewTaskId"], base_tid)
            finally:
                runner.close()

    def test_multi_candidate_resume_concurrent_download_and_consistent_selection(self):
        """P1 regression: fast candidate downloads immediately behind slow gated sibling, and selected fields stay aligned."""
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            acct = "acct_cand_conc"
            proj = store.create_project("CandConcRec", {"nodes": [], "edges": []})
            run = store.create_run(proj["id"], status="running")
            tid1 = "77777777-7777-4777-8777-777777777771"
            tid2 = "77777777-7777-4777-8777-777777777772"
            nr = store.create_node_run(
                run_id=run["id"],
                project_id=proj["id"],
                node_id="p2",
                node_type="smart_mesh",
                status="running",
                account_id=acct,
            )
            store.update_node_run(
                nr["id"],
                selectedCandidateId="cand_2",
                candidates=[
                    {"candidateId": "cand_1", "taskId": tid1, "status": "running", "progress": 10, "assetId": None, "error": ""},
                    {"candidateId": "cand_2", "taskId": tid2, "status": "running", "progress": 10, "assetId": None, "error": ""},
                ],
            )

            slow_gate = threading.Event()
            prov = MockTripoProvider(account_id=acct)
            prov.seed_existing_task(
                tid1,
                status="running",
                gate=slow_gate,
                polls_before_done=0,
                output={"model_url": f"https://cdn.tripo3d.ai/{tid1}.glb", "normalize_scale": 0.5, "normalize_translation": [1.0, 0.0, 0.0]},
                credits=100.0,
            )
            prov.seed_existing_task(
                tid2,
                status="running",
                polls_before_done=0,
                output={"model_url": f"https://cdn.tripo3d.ai/{tid2}.glb", "normalize_scale": 0.25, "normalize_translation": [0.0, 2.0, 0.0]},
                credits=100.0,
            )

            runner = WorkflowRunner(store, poll_interval=0.01)
            try:
                runner.resume_pending(prov)
                # cand_2 MUST download & persist while cand_1 is STILL blocked on slow_gate!
                deadline = time.monotonic() + 4.0
                cand2_done_early = False
                while time.monotonic() < deadline:
                    cur = store.get_node_run(nr["id"])
                    by_id = {c["candidateId"]: c for c in cur["candidates"]}
                    if by_id["cand_2"]["status"] == "succeeded" and by_id["cand_2"]["assetId"]:
                        cand2_done_early = True
                        break
                    time.sleep(0.02)
                self.assertTrue(cand2_done_early, "cand_2 should download immediately without waiting on slow cand_1")

                slow_gate.set()
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    if store.get_run(run["id"])["status"] == "succeeded":
                        break
                    time.sleep(0.02)

                final_nr = store.get_node_run(nr["id"])
                by_id = {c["candidateId"]: c for c in final_nr["candidates"]}
                # selectedCandidateId was cand_2 -> localAssetId, taskId, normalizeMeta MUST all match cand_2!
                self.assertEqual(final_nr["selectedCandidateId"], "cand_2")
                self.assertEqual(final_nr["localAssetId"], by_id["cand_2"]["assetId"])
                self.assertEqual(final_nr["taskId"], tid2)
                self.assertEqual(final_nr["normalizeMeta"], {"scale": 0.25, "translation": [0.0, 2.0, 0.0]})
            finally:
                runner.close()

    def test_m9_batch_poller_passes_zero_retries_and_caps_unknown_status(self):
        self.assertIs(_BatchPoller, BatchPoller)
        prov = MockTripoProvider()
        prov.unknown_forever_tasks.add("unk-task-1")
        poller = BatchPoller(poll_interval=0.005, max_unknown_polls=3)
        try:
            with self.assertRaises(ServiceError) as ctx:
                poller.wait_for(prov, "unk-task-1")
            self.assertIn("未知状态", str(ctx.exception))
            self.assertGreaterEqual(len(prov.list_tasks_kwargs), 3)
            for kw in prov.list_tasks_kwargs:
                self.assertEqual(kw["max_retries"], 0)
                self.assertIsNotNone(kw["stop_event"])
        finally:
            poller.close()

    def test_poller_duplicate_watch_and_absent_task_cap(self):
        prov = MockTripoProvider()
        tid = "88888888-8888-4888-8888-888888888888"
        prov.seed_existing_task(tid, status="running", polls_before_done=1)
        prov.absent_forever_tasks.add("absent-task-1")
        poller = BatchPoller(poll_interval=0.005, max_unknown_polls=3)
        try:
            # Two waiters watching the exact same task_id must BOTH wake up with the result
            w1 = poller.watch(prov, tid)
            w2 = poller.watch(prov, tid)
            self.assertTrue(w1.done_event.wait(timeout=3.0))
            self.assertTrue(w2.done_event.wait(timeout=3.0))
            self.assertEqual(w1.result["status"], "success")
            self.assertEqual(w2.result["status"], "success")

            # Task absent from both tasks and missed must fail cleanly instead of hanging forever
            with self.assertRaises(ServiceError) as ctx:
                poller.wait_for(prov, "absent-task-1")
            self.assertIn("未在轮询结果中返回", str(ctx.exception))
        finally:
            poller.close()
