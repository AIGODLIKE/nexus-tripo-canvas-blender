# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for Nexus UI Web wire limits and Bridge action/runtime host guards."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from helpers import MockTripoProvider, make_minimal_glb, make_minimal_png

from nexus_tripo_canvas import credentials
from nexus_tripo_canvas.blender_bridge.actions import (
    BRIDGE_ACTIONS,
    act_convert_and_export,
    act_delete_project,
    wrap_action,
)
from nexus_tripo_canvas.blender_bridge.runtime_host import CanvasHost
from nexus_tripo_canvas.core.graph import catalog_payload, validate_graph
from nexus_tripo_canvas.core.runner import WorkflowRunner
from nexus_tripo_canvas.core.storage import CanvasStorage
from nexus_tripo_canvas.core.templates import export_workflow_json, get_template, list_templates
from nexus_tripo_canvas.core.wire import (
    RESOURCE_REQUEST_ACTIONS,
    decode_action_payload,
    encode_action_response,
    fits_wire_limits,
    json_wire_stats,
    sanitize_event_payload,
)
from nexus_tripo_canvas.nexus_web.runtime.webui.protocol_base import (
    WEBUI_MAX_JSON_BYTES,
    WEBUI_MAX_JSON_DEPTH,
    WEBUI_MAX_JSON_ITEMS,
    WebUIProtocolError,
    encode_base64_json,
    validate_json_value,
)


class TestNexusWireProtocol(unittest.TestCase):
    """Verify all RPC responses, large requests, and events strictly respect Nexus UI Web wire limits."""

    def _make_publisher(self):
        published: dict[str, bytes] = {}

        def _publish(key: str, raw_bytes: bytes) -> dict:
            published[key] = raw_bytes
            return {
                "resourceId": key,
                "kind": "text",
                "mime": "application/json",
                "byteLength": len(raw_bytes),
                "revision": 1,
            }

        return published, _publish

    def _assert_nexus_response_frame_ok(self, envelope: dict) -> None:
        frame = {
            "type": "response",
            "requestId": "req_test_001",
            "ok": True,
            "result": envelope,
        }
        validate_json_value(frame)
        encoded = encode_base64_json(frame)
        self.assertTrue(len(encoded) > 0)

    def _assert_nexus_event_frame_ok(self, event_name: str, payload: dict) -> None:
        frame = {
            "type": "event",
            "name": event_name,
            "subscriptionId": "sub_test_001",
            "dropped": False,
            "payload": payload,
        }
        validate_json_value(frame)
        encoded = encode_base64_json(frame)
        self.assertTrue(len(encoded) > 0)

    def test_bootstrap_and_project_bundles_stay_within_nexus_wire_limits(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            published, publish = self._make_publisher()

            bootstrap_data = {
                "catalog": catalog_payload(),
                "templates": list_templates(),
                "projects": store.list_projects(),
                "connection": {
                    "connected": True,
                    "region": "global",
                    "source": "keychain",
                    "online": True,
                    "balance": 7985.0,
                    "frozen": 0.0,
                    "error": "",
                },
                "storageStats": store.storage_stats(),
                "selectedObjects": [],
                "resumedNodeRunIds": [],
            }
            with self.assertRaises(WebUIProtocolError):
                encode_base64_json({"type": "response", "requestId": "r", "ok": True, "result": {"ok": True, "data": bootstrap_data}})

            env_boot = encode_action_response(bootstrap_data, publish)
            self.assertTrue(env_boot["ok"])
            self.assertIn("dataRef", env_boot)
            self._assert_nexus_response_frame_ok(env_boot)
            rid = env_boot["dataRef"]["resourceId"]
            self.assertEqual(json.loads(published[rid].decode("utf-8")), bootstrap_data)

            small_env = encode_action_response({"connected": False}, publish)
            self.assertEqual(small_env, {"ok": True, "data": {"connected": False}})
            self._assert_nexus_response_frame_ok(small_env)

            tmpl = get_template("game_character")
            proj = store.create_project(tmpl["name"], tmpl["graph"], mode=tmpl.get("mode", "control"))
            bundle = {
                "project": proj,
                "nodeStates": store.get_latest_node_states(proj["id"]),
                "latestRun": store.get_latest_run(proj["id"]),
                "assets": store.list_project_assets(proj["id"]),
                "validation": validate_graph(proj["graph"], for_quote=True),
                "storageStats": store.storage_stats(proj["id"]),
            }
            env_bundle = encode_action_response(bundle, publish)
            self._assert_nexus_response_frame_ok(env_bundle)
            if "dataRef" in env_bundle:
                self.assertEqual(json.loads(published[env_bundle["dataRef"]["resourceId"]].decode("utf-8")), bundle)

            wf_dict = export_workflow_json(proj)
            export_res = {"workflow": wf_dict, "jsonText": json.dumps(wf_dict, ensure_ascii=False, indent=2)}
            env_export = encode_action_response(export_res, publish)
            self._assert_nexus_response_frame_ok(env_export)

    def test_large_30_node_save_graph_via_payload_from_resource(self):
        self.assertTrue({"save_graph", "validate_and_quote", "import_workflow_json"}.issubset(RESOURCE_REQUEST_ACTIONS))
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            published, publish = self._make_publisher()

            nodes = [
                {
                    "id": f"n_{i}",
                    "type": "generate_image" if i == 0 else ("hd_model" if i == 1 else "retopo"),
                    "pos": {"x": i * 320, "y": (i % 4) * 240},
                    "params": (
                        {"prompt": f"detailed fantasy character part {i}", "model": "seedream_v5", "variants": 2}
                        if i == 0
                        else {"model": "v3.1-20260211", "texture": True, "pbr": True}
                        if i == 1
                        else {"model": "v3.0", "face_limit": 5000, "quad": True, "part_names": "head, torso, arms"}
                    ),
                }
                for i in range(30)
            ]
            edges = [
                {
                    "id": f"e_{i}",
                    "srcNode": f"n_{i - 1}",
                    "srcPort": "image" if i == 1 else "model",
                    "dstNode": f"n_{i}",
                    "dstPort": "image" if i == 1 else "model",
                }
                for i in range(1, 30)
            ]
            big_graph = {"nodes": nodes, "edges": edges, "groups": []}
            proj = store.create_project("Big30", {"nodes": [], "edges": []})
            big_req = {"projectId": proj["id"], "graph": big_graph, "mode": "control"}

            items, _depth, _nbytes = json_wire_stats(big_req)
            self.assertGreater(items, 500)
            self.assertLessEqual(WEBUI_MAX_JSON_DEPTH, 10)
            self.assertEqual(WEBUI_MAX_JSON_ITEMS, 1024)
            self.assertEqual(WEBUI_MAX_JSON_BYTES, 32 * 1024)

            staged = Path(tmp) / "req_payload.json"
            staged.write_text(json.dumps(big_req, ensure_ascii=False), encoding="utf-8")

            class _FakeTaken:
                path = staged
                mime = "application/json"
                byte_length = staged.stat().st_size

            class _FakeResCtx:
                def take(self, rid: str):
                    assert rid == "res_big_graph_1"
                    return _FakeTaken()

            class _FakeCtx:
                resource = _FakeResCtx()

            unpacked = decode_action_payload(
                {"__payloadFromResource": True, "resourceId": "res_big_graph_1"},
                _FakeCtx(),
            )
            self.assertEqual(unpacked, big_req)

            saved_proj = store.save_project_graph(unpacked["projectId"], unpacked["graph"], mode=unpacked["mode"])
            save_resp = {
                "project": saved_proj,
                "validation": validate_graph(saved_proj["graph"], for_quote=True),
            }
            env_save = encode_action_response(save_resp, publish)
            self._assert_nexus_response_frame_ok(env_save)
            self.assertIn("dataRef", env_save)
            restored = json.loads(published[env_save["dataRef"]["resourceId"]].decode("utf-8"))
            self.assertEqual(len(restored["project"]["graph"]["nodes"]), 30)

    def test_run_update_and_file_picked_events_stay_within_nexus_wire_limits(self):
        huge_run_update = {
            "projectId": "proj_1",
            "run": {
                "id": "run_1",
                "projectId": "proj_1",
                "status": "running",
                "mode": "auto",
                "targetNodeIds": [f"node_{i}" for i in range(120)],
                "estimatedCredits": 400,
                "actualCredits": 120.0,
                "pausedNodeId": None,
                "error": "x" * 2000,
            },
            "nodeRun": {
                "id": "nr_1",
                "runId": "run_1",
                "projectId": "proj_1",
                "nodeId": "seg_1",
                "nodeType": "segment",
                "status": "succeeded",
                "progress": 100,
                "candidates": [
                    {
                        "candidateId": f"cand_{k}",
                        "taskId": f"tid_{k}",
                        "status": "succeeded",
                        "progress": 100,
                        "assetId": f"asset_{k}",
                        "error": "e" * 500,
                        "credits": 50.0,
                        "normalizeMeta": {"scale": 0.5, "translation": [1.0, 2.0, 3.0]},
                    }
                    for k in range(4)
                ],
                "outputMeta": {
                    "taskId": "tid_main",
                    "partNames": [f"mesh_part_{i}" for i in range(256)],
                    "preparedRigBody": {"huge": ["a"] * 400},
                },
            },
        }
        safe_run = sanitize_event_payload("plugin.nexus_tripo_canvas.run_update", huge_run_update)
        self.assertTrue(fits_wire_limits(safe_run, max_items=500, max_depth=7, max_bytes=20_000))
        self._assert_nexus_event_frame_ok("plugin.nexus_tripo_canvas.run_update", safe_run)

        huge_pick = {
            "requestId": "pick_1",
            "ok": True,
            "cancelled": False,
            "asset": {
                "id": "asset_1",
                "name": "mega_scene",
                "kind": "model",
                "partNames": [f"part_{i}" for i in range(256)],
            },
        }
        safe_pick = sanitize_event_payload("plugin.nexus_tripo_canvas.file_picked", huge_pick)
        self._assert_nexus_event_frame_ok("plugin.nexus_tripo_canvas.file_picked", safe_pick)


class TestBridgeActionsAndRuntimeHost(unittest.TestCase):
    def test_all_29_bridge_actions_registered_including_upload_resource(self):
        self.assertEqual(len(BRIDGE_ACTIONS), 29)
        self.assertIn("upload_resource", BRIDGE_ACTIONS)
        self.assertTrue(RESOURCE_REQUEST_ACTIONS.issubset(BRIDGE_ACTIONS.keys()))

    def test_delete_project_blocked_during_active_run(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            proj = store.create_project(
                "ActiveDel",
                {"nodes": [{"id": "g", "type": "generate_image", "params": {"prompt": "ship", "model": "seedream_v5"}}], "edges": []},
                mode="auto",
            )
            host = CanvasHost(package="nexus_tripo_canvas", root=Path(tmp), register_actions=lambda _b, _h: None)
            host.storage = store
            runner = WorkflowRunner(store, poll_interval=0.01)
            host.runner = runner
            gate = threading.Event()
            prov = MockTripoProvider(task_delay=0.0)
            prov.set_task_gate("/generation/text-to-image", gate)
            try:
                res = runner.start_run(proj["id"], prov, mode="auto", confirmed=True)
                with self.assertRaises(ValueError) as ctx:
                    act_delete_project(host, {"projectId": proj["id"]}, None)
                self.assertIn("正在运行", str(ctx.exception))

                gate.set()
                runner.wait_for_run(res["run"]["id"], timeout=5.0)
                deleted = act_delete_project(host, {"projectId": proj["id"]}, None)
                self.assertEqual(deleted["deletedProjectId"], proj["id"])
            finally:
                gate.set()
                runner.close()

    def test_wrap_action_catches_type_error_and_convert_handles_null_floats(self):
        with TemporaryDirectory() as tmp:
            store = CanvasStorage(tmp)
            glb_path = Path(tmp) / "m.glb"
            glb_path.write_bytes(make_minimal_glb(4))
            proj = store.create_project("ConvNull", {"nodes": [], "edges": []}, mode="auto")
            asset = store.store_asset_file(glb_path, project_id=proj["id"], kind="model", name="M")
            host = CanvasHost(package="nexus_tripo_canvas", root=Path(tmp), register_actions=lambda _b, _h: None)
            host.storage = store
            runner = WorkflowRunner(store, poll_interval=0.01)
            host.runner = runner
            prov = MockTripoProvider(task_delay=0.01)
            try:
                def _boom(_h, _d, _c):
                    raise TypeError("unexpected null field")

                wrapped_boom = wrap_action(host, _boom)
                resp = wrapped_boom({}, None)
                self.assertFalse(resp["ok"])
                self.assertIn("unexpected null field", resp["error"])

                with patch.object(host, "build_provider", return_value=prov):
                    conv_resp = act_convert_and_export(
                        host,
                        {
                            "projectId": proj["id"],
                            "assetId": asset["id"],
                            "format": "GLTF",
                            "flattenBottomThreshold": None,
                            "scaleFactor": None,
                        },
                        None,
                    )
                    done = runner.wait_for_run(conv_resp["run"]["id"], timeout=5.0)
                    self.assertEqual(done["status"], "succeeded")
            finally:
                runner.close()

    def test_host_corrupt_keychain_and_main_thread_event_pump(self):
        with TemporaryDirectory() as tmp:
            host = CanvasHost(package="nexus_tripo_canvas", root=Path(tmp), register_actions=lambda _b, _h: None)
            with patch.object(credentials, "load_saved", side_effect=ValueError("invalid chars")):
                conn, src, err = host.resolve_connection()
                self.assertIsNone(conn)
                self.assertIsNone(src)
                self.assertIn("格式无效", err)

            # enqueue_event must NEVER touch online_access_enabled or resolve_connection on caller threads;
            # balance refresh is deferred strictly to drain_events() on Blender's main thread.
            refreshes: list[credentials.Connection] = []
            emitted: list[tuple[str, dict]] = []

            class _FakeEventApi:
                def emit(self, name, payload):
                    emitted.append((name, payload))

            class _FakeBridge:
                event = _FakeEventApi()

            class _FakePlugin:
                disposed = False

                def bridge(self):
                    return _FakeBridge()

            host.plugin = _FakePlugin()
            fake_conn = credentials.Connection("global", "tsk_pump_test")

            with (
                patch.object(host, "online_access_enabled", side_effect=AssertionError("called off main thread")) as _,
                patch.object(host, "resolve_connection", side_effect=AssertionError("called off main thread")) as _,
            ):
                # Must not invoke either method inside enqueue_event!
                host.enqueue_event(
                    "plugin.nexus_tripo_canvas.run_update",
                    {"projectId": "p1", "nodeRun": {"status": "succeeded", "actualCredits": 20.0}},
                )

            with (
                patch.object(host, "online_access_enabled", return_value=True),
                patch.object(host, "resolve_connection", return_value=(fake_conn, "env", "")),
                patch.object(host, "schedule_balance_refresh", side_effect=lambda c, **kw: refreshes.append(c)),
            ):
                host.drain_events()

            self.assertEqual(len(refreshes), 1)
            self.assertEqual(refreshes[0], fake_conn)
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0][0], "plugin.nexus_tripo_canvas.run_update")

    def test_open_page_uses_centered_floating_resizable_window(self):
        with TemporaryDirectory() as tmp:
            host = CanvasHost(package="nexus_tripo_canvas", root=Path(tmp), register_actions=lambda _b, _h: None)
            captured: dict[str, object] = {}

            class _FakePlugin:
                def open_window(self, window_key, spec):
                    captured["window_key"] = window_key
                    captured["spec"] = spec
                    return {"ok": True}

            res = host.open_page(_FakePlugin())
            self.assertEqual(res, {"ok": True})
            self.assertEqual(captured["window_key"], "main")
            spec = captured["spec"]
            self.assertFalse(spec.size.fill_area)
            self.assertEqual(spec.size.initial, (1600, 980))
            self.assertEqual(spec.size.minimum, (760, 500))
            self.assertTrue(spec.size.resizable)
            self.assertTrue(spec.size.auto_fit)
            self.assertIsNotNone(spec.placement)
            self.assertIs(spec.transparent, True)
            self.assertEqual(host.window_mode, "floating")

    def test_open_editor_page_uses_area_fill_and_custom_node_tree_target(self):
        with TemporaryDirectory() as tmp:
            host = CanvasHost(package="nexus_tripo_canvas", root=Path(tmp), register_actions=lambda _b, _h: None)
            captured: dict[str, object] = {}

            class _FakePlugin:
                def open_window(self, window_key, spec, *, target=None):
                    captured["window_key"] = window_key
                    captured["spec"] = spec
                    captured["target"] = target
                    return {"ok": True}

            res = host.open_editor_page(_FakePlugin())
            self.assertEqual(res, {"ok": True})
            self.assertEqual(host.window_mode, "editor")
            self.assertEqual(captured["window_key"], "main")
            spec = captured["spec"]
            self.assertTrue(spec.size.fill_area)
            self.assertFalse(spec.size.avoid_side_panels)
            self.assertIsNone(spec.size.minimum)
            self.assertFalse(spec.size.resizable)
            self.assertFalse(spec.size.auto_fit)
            self.assertIsNone(spec.placement)
            self.assertIs(spec.transparent, False)
            target = captured["target"]
            self.assertEqual(target.scope, "current")
            self.assertEqual(target.area_type, "NODE_EDITOR")
            self.assertEqual(target.tree_type, "NexusTripoCanvasTree")

            # Returning ok=False resets window_mode back to floating
            class _FailResultPlugin:
                def open_window(self, window_key, spec, *, target=None):
                    return SimpleNamespace(ok=False, message="runtime missing", hint="")

            fail_res = host.open_editor_page(_FailResultPlugin())
            self.assertFalse(fail_res.ok)
            self.assertEqual(host.window_mode, "floating")

            # Raising an exception also resets window_mode back to floating
            class _BoomPlugin:
                def open_window(self, window_key, spec, *, target=None):
                    raise RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                host.open_editor_page(_BoomPlugin())
            self.assertEqual(host.window_mode, "floating")

    def test_node_editor_area_lifecycle_classification(self):
        from nexus_tripo_canvas.blender_bridge.node_editor import (
            NODE_TREE_ID,
            is_bound_editor_alive,
            iter_canvas_editor_areas,
        )

        class _PtrObj:
            def __init__(self, ptr: int, **attrs):
                self._ptr = ptr
                for k, v in attrs.items():
                    setattr(self, k, v)

            def as_pointer(self) -> int:
                return self._ptr

        win_region = SimpleNamespace(type="WINDOW")
        space_canvas = _PtrObj(301, tree_type=NODE_TREE_ID)
        space_shader = _PtrObj(302, tree_type="ShaderNodeTree")
        area_canvas = _PtrObj(
            201,
            type="NODE_EDITOR",
            spaces=SimpleNamespace(active=space_canvas),
            regions=[win_region],
        )
        area_view3d = _PtrObj(202, type="VIEW_3D", spaces=SimpleNamespace(active=_PtrObj(303)), regions=[win_region])

        wm = SimpleNamespace(
            windows=[_PtrObj(101, screen=SimpleNamespace(show_fullscreen=False, areas=[area_canvas, area_view3d]))]
        )
        found = iter_canvas_editor_areas(wm)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][1].as_pointer(), 201)

        # Alive in normal layout
        status, updated = is_bound_editor_alive((101, 201, 301), wm)
        self.assertEqual(status, "alive")
        self.assertEqual(updated, (101, 201, 301))

        # Alive when fullscreen wraps the same space pointer in a new temporary area pointer
        area_canvas_fs = _PtrObj(
            999,
            type="NODE_EDITOR",
            spaces=SimpleNamespace(active=space_canvas),
            regions=[win_region],
        )
        wm_canvas_fs = SimpleNamespace(
            windows=[_PtrObj(101, screen=SimpleNamespace(show_fullscreen=True, areas=[area_canvas_fs]))]
        )
        status, updated = is_bound_editor_alive((101, 201, 301), wm_canvas_fs)
        self.assertEqual(status, "alive")
        self.assertEqual(updated, (101, 999, 301))

        # Suspended when another area (e.g. 3D View) is fullscreen maximized
        wm_other_fs = SimpleNamespace(
            windows=[_PtrObj(101, screen=SimpleNamespace(show_fullscreen=True, areas=[area_view3d]))]
        )
        status, _ = is_bound_editor_alive((101, 201, 301), wm_other_fs)
        self.assertEqual(status, "suspended")

        # Gone when the Node Editor switches from NexusTripoCanvasTree to ShaderNodeTree
        area_switched_tree = _PtrObj(
            201,
            type="NODE_EDITOR",
            spaces=SimpleNamespace(active=space_shader),
            regions=[win_region],
        )
        wm_switched = SimpleNamespace(
            windows=[_PtrObj(101, screen=SimpleNamespace(show_fullscreen=False, areas=[area_switched_tree]))]
        )
        status, updated = is_bound_editor_alive((101, 201, 301), wm_switched)
        self.assertEqual(status, "gone")
        self.assertIsNone(updated)

    def test_node_editor_chrome_suppress_and_restore(self):
        from nexus_tripo_canvas.blender_bridge.node_editor import (
            NodeEditorCarrier,
            _space_has_unwanted_chrome,
        )

        class _FakeSpace:
            def __init__(self, ptr: int):
                self._ptr = ptr
                self.type = "NODE_EDITOR"
                self.show_region_ui = True
                self.show_region_toolbar = True
                self.overlay = SimpleNamespace(show_overlays=True)

            def as_pointer(self) -> int:
                return self._ptr

        redraws: list[int] = []
        space = _FakeSpace(501)
        area = SimpleNamespace(spaces=[space], tag_redraw=lambda: redraws.append(1))
        wm = SimpleNamespace(windows=[SimpleNamespace(screen=SimpleNamespace(areas=[area]))])
        carrier = NodeEditorCarrier()

        self.assertTrue(_space_has_unwanted_chrome(space))
        carrier._suppress_native_chrome(area, space)
        self.assertFalse(space.show_region_ui)
        self.assertFalse(space.show_region_toolbar)
        self.assertFalse(space.overlay.show_overlays)
        self.assertFalse(_space_has_unwanted_chrome(space))
        self.assertEqual(len(redraws), 1)

        # If reopened accidentally, guard detects and suppresses again without losing original saved state
        space.show_region_ui = True
        self.assertTrue(_space_has_unwanted_chrome(space))
        carrier._suppress_native_chrome(area, space)
        self.assertFalse(space.show_region_ui)

        # Restoring brings back the original user preferences when leaving NexusTripoCanvasTree
        carrier._restore_chrome_for_spaces({501}, wm)
        self.assertTrue(space.show_region_ui)
        self.assertTrue(space.show_region_toolbar)
        self.assertTrue(space.overlay.show_overlays)
        self.assertEqual(carrier._saved_chrome, {})
