# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for credentials, Tripo OpenAPI v3 transport, and node contracts."""

from __future__ import annotations

from email.message import Message
import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from helpers import make_minimal_glb  # noqa: F401 - ensures package stub loaded

from nexus_tripo_canvas import credentials
from nexus_tripo_canvas.core.media import equivalent_triangles
from nexus_tripo_canvas.providers.base import ServiceError
from nexus_tripo_canvas.providers.openapi_v3 import (
    OpenAPIv3Provider,
    build_multiview_inputs_payload,
    require_https,
    rig_model_for_type,
    validate_and_build_node,
)


class _FakeResponse:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestCredentials(unittest.TestCase):
    def test_connection_validation_and_secret_masking(self):
        conn = credentials.Connection("global", "tsk_secret_abc123")
        self.assertNotIn("tsk_secret_abc123", repr(conn))
        self.assertEqual(credentials.mask_secret("Error with tsk_secret_abc123!", conn.secret), "Error with •••!")
        fp = credentials.account_fingerprint(conn)
        self.assertEqual(len(fp), 64)
        self.assertNotIn("tsk_secret_abc123", fp)

        with self.assertRaises(ValueError):
            credentials.Connection("eu", "tsk_valid")
        with self.assertRaises(ValueError):
            credentials.Connection("global", "has space")

    def test_env_fallback(self):
        with patch.object(credentials, "load_saved", return_value=None):
            with patch.dict(os.environ, {"TRIPO_API_KEY": "tsk_env_key_99", "TRIPO_API_REGION": "cn"}, clear=False):
                conn = credentials.load()
                self.assertIsNotNone(conn)
                self.assertEqual(conn.region, "cn")
                self.assertEqual(conn.secret, "tsk_env_key_99")


class TestOpenAPIv3TransportAndContracts(unittest.TestCase):
    def test_https_enforcement(self):
        self.assertEqual(
            require_https("https://openapi.tripo3d.ai/v3/tasks/1"),
            "https://openapi.tripo3d.ai/v3/tasks/1",
        )
        for bad in ("http://openapi.tripo3d.ai/v3", "https://user:pass@openapi.tripo3d.ai/v3", "ftp://host/file", ""):
            with self.assertRaises(ServiceError):
                require_https(bad)

    def test_429_retry_after_and_x_ratelimit_reset_backoff(self):
        sleeps: list[float] = []
        calls = {"n": 0}

        class _FakeOpener:
            def open(self, req, timeout=35):
                calls["n"] += 1
                if calls["n"] == 1:
                    hdrs = Message()
                    hdrs["Retry-After"] = "7"
                    raise HTTPError(
                        req.full_url,
                        429,
                        "Too Many Requests",
                        hdrs,
                        io.BytesIO(json.dumps({"code": 2000, "message": "concurrency full"}).encode()),
                    )
                if calls["n"] == 2:
                    hdrs = Message()
                    hdrs["X-RateLimit-Reset"] = "1012"
                    raise HTTPError(
                        req.full_url,
                        429,
                        "Too Many Requests",
                        hdrs,
                        io.BytesIO(json.dumps({"code": 1007, "message": "rate limit"}).encode()),
                    )
                return _FakeResponse({"code": 0, "data": {"balance": 7985.0, "frozen": 0.0}})

        provider = OpenAPIv3Provider(
            credentials.Connection("global", "tsk_top_secret"),
            api_opener=_FakeOpener(),
            sleep_fn=sleeps.append,
            now_fn=lambda: 1000.0,
            default_retries=3,
        )
        bal = provider.get_balance()
        self.assertEqual(bal["balance"], 7985.0)
        self.assertEqual(sleeps, [7.0, 12.0])

    def test_retry_after_http_date_and_network_error_wrapping_masks_secret(self):
        sleeps: list[float] = []
        calls = {"n": 0}

        class _DateOpener:
            def open(self, req, timeout=35):
                calls["n"] += 1
                if calls["n"] == 1:
                    hdrs = Message()
                    # 1970-01-01 00:16:55 GMT = 1015.0 epoch seconds -> 15s after now_fn=1000.0
                    hdrs["Retry-After"] = "Thu, 01 Jan 1970 00:16:55 GMT"
                    raise HTTPError(
                        req.full_url,
                        429,
                        "Too Many Requests",
                        hdrs,
                        io.BytesIO(json.dumps({"code": "NON_INT", "message": "slow down"}).encode()),
                    )
                return _FakeResponse({"code": 0, "data": {"balance": 100.0, "frozen": 0.0}})

        prov = OpenAPIv3Provider(
            credentials.Connection("global", "tsk_secret_xyz"),
            api_opener=_DateOpener(),
            sleep_fn=sleeps.append,
            now_fn=lambda: 1000.0,
            default_retries=2,
        )
        bal = prov.get_balance()
        self.assertEqual(bal["balance"], 100.0)
        self.assertEqual(sleeps, [15.0])

        class _NetworkFailOpener:
            def open(self, req, timeout=35):
                raise URLError("DNS fail for tsk_secret_xyz")

        prov_err = OpenAPIv3Provider(
            credentials.Connection("global", "tsk_secret_xyz"),
            api_opener=_NetworkFailOpener(),
        )
        with self.assertRaises(ServiceError) as ctx:
            prov_err.get_balance()
        self.assertNotIn("tsk_secret_xyz", str(ctx.exception))
        self.assertIn("•••", str(ctx.exception))

    def test_batch_list_tasks_chunks_over_100(self):
        chunk_sizes: list[int] = []

        class _FakeOpener:
            def open(self, req, timeout=35):
                body = json.loads(req.data.decode("utf-8"))
                ids = body["task_ids"]
                chunk_sizes.append(len(ids))
                return _FakeResponse({"code": 0, "data": {"tasks": {i: {"status": "running"} for i in ids}, "missed": []}})

        provider = OpenAPIv3Provider(credentials.Connection("global", "tsk_chunk"), api_opener=_FakeOpener())
        res = provider.list_tasks([f"t-{i}" for i in range(125)])
        self.assertEqual(chunk_sizes, [100, 25])
        self.assertEqual(len(res["tasks"]), 125)

    def test_retired_models_rejected(self):
        with self.assertRaises(ValueError):
            validate_and_build_node("hd_model", {"model": "v2.5-20250123", "prompt": "cat"})
        with self.assertRaises(ValueError):
            validate_and_build_node("segment", {"mode": "semantic", "model": "v1.0-20250506"})
        with self.assertRaises(ValueError):
            validate_and_build_node("generate_image", {"model": "chat_image_1", "prompt": "a"})
        with self.assertRaises(ValueError):
            validate_and_build_node("generate_image", {"model": "chat_image_1.5", "prompt": "a"})
        with self.assertRaises(ValueError):
            validate_and_build_node("texture", {"model": "v2.5-20250123", "prompt": "gold"})

    def test_generate_image_rules_and_templates(self):
        ok = validate_and_build_node(
            "generate_image",
            {"model": "seedream_v4", "prompt": "robot", "template": "asset_extraction", "variants": 2},
        )
        self.assertEqual(ok["endpoint"], "/generation/text-to-image")
        self.assertEqual(ok["estimated_credits"], 10)

        with self.assertRaises(ValueError):
            validate_and_build_node(
                "generate_image",
                {"model": "seedream_v5", "prompt": "edit", "template": "asset_extraction"},
                connected_inputs={"image": [{"srcNode": "u1"}]},
            )
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "generate_image",
                {"model": "seedream_v4", "prompt": "edit"},
                connected_inputs={"image": [{"srcNode": "u1"}]},
            )
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "generate_image",
                {"model": "seedream_v5", "prompt": "merge"},
                connected_inputs={"image": [{"srcNode": f"u{i}"} for i in range(5)]},
            )

    def test_smart_mesh_p1_vs_p2_and_multiview_wrapper(self):
        with self.assertRaises(ValueError):
            validate_and_build_node("smart_mesh", {"model": "P1-20260311", "quad": True, "prompt": "sword"})
        res = validate_and_build_node(
            "smart_mesh",
            {"model": "P2-20260801", "quad": True, "face_limit": 25000, "prompt": "sword", "variants": 2},
        )
        self.assertEqual(res["estimated_credits"], 220)
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "smart_mesh",
                {"model": "P2-20260801", "quad": True, "face_limit": 26000, "prompt": "sword"},
            )
        self.assertEqual(
            build_multiview_inputs_payload(multiview_task_id="mv-123"),
            [{"task_id": "mv-123"}],
        )

    def test_smart_uv_80k_guard_quads_count_as_two(self):
        self.assertEqual(equivalent_triangles(20000, 35000), 90000)
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "smart_uv",
                {"bake": True},
                connected_inputs={"model": [{"equivalent_triangles": 90000}]},
            )
        ok = validate_and_build_node(
            "smart_uv",
            {"bake": True},
            connected_inputs={"model": [{"equivalent_triangles": 80000}]},
        )
        self.assertEqual(ok["estimated_credits"], 20)
        self.assertNotIn("compress", ok["body"])

    def test_texture_mutual_exclusivity_and_no_meshopt_compress(self):
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "texture",
                {"prompt": "bronze"},
                connected_inputs={"model": [{}], "multiview": [{}]},
            )
        with self.assertRaises(ValueError):
            validate_and_build_node(
                "texture",
                {},
                connected_inputs={"model": [{}], "image": [{}], "multiview": [{}]},
            )
        res = validate_and_build_node("texture", {"pbr_preset": True, "prompt": "steel"}, connected_inputs={"model": [{}]})
        self.assertEqual(res["body"]["model"], "v3.5-20260815")
        self.assertTrue(res["body"]["pbr"])
        self.assertTrue(res["body"]["delight"])
        self.assertNotIn("compress", res["body"])

    def test_l3_texture_pbr_preset_forces_detailed_delight_pbr(self):
        res = validate_and_build_node(
            "texture",
            {
                "pbr_preset": True,
                "texture_quality": "standard",
                "pbr": False,
                "delight": False,
                "model": "v3.0-20250812",
                "prompt": "iron armor",
            },
            connected_inputs={"model": [{}]},
        )
        self.assertEqual(res["body"]["texture_quality"], "detailed")
        self.assertTrue(res["body"]["pbr"])
        self.assertTrue(res["body"]["delight"])
        self.assertEqual(res["body"]["model"], "v3.5-20260815")

    def test_m11_negative_prompt_255_char_limit(self):
        ok_neg = "a" * 255
        bad_neg = "a" * 256
        validate_and_build_node("hd_model", {"prompt": "knight", "negative_prompt": ok_neg})
        validate_and_build_node("smart_mesh", {"prompt": "knight", "negative_prompt": ok_neg})
        with self.assertRaises(ValueError):
            validate_and_build_node("hd_model", {"prompt": "knight", "negative_prompt": bad_neg})
        with self.assertRaises(ValueError):
            validate_and_build_node("smart_mesh", {"prompt": "knight", "negative_prompt": bad_neg})

    def test_rig_version_lock_and_preset_compatibility(self):
        self.assertEqual(rig_model_for_type("biped"), "v3.0-20260909")
        self.assertEqual(rig_model_for_type("others"), "v3.0-20260909")
        for animal in ("quadruped", "avian", "hexapod", "octopod", "serpentine", "aquatic"):
            self.assertEqual(rig_model_for_type(animal), "v2.5-20260210")

        with self.assertRaises(ValueError):
            validate_and_build_node("rig", {"rig_type": "quadruped", "animation": "preset:walk"})
        ok = validate_and_build_node("rig", {"rig_type": "quadruped", "animation": "preset:quadruped:walk"})
        self.assertEqual(ok["body"]["model"], "v2.5-20260210")
        self.assertNotIn("spec", ok["body"])
        self.assertEqual(ok["estimated_credits"], 35)
        self.assertNotIn("bake_animation", ok["meta"]["retarget_body"])

    def test_output_convert_quad_forces_fbx_with_warning(self):
        res = validate_and_build_node(
            "output",
            {"output_mode": "convert_export", "format": "STL", "quad": True, "flatten_bottom": True},
        )
        self.assertEqual(res["body"]["format"], "FBX")
        self.assertEqual(res["meta"]["effective_format"], "FBX")
        self.assertTrue(any("FBX" in w for w in res["warnings"]))

    def test_output_convert_rejects_image_input_and_guards_none_nan_floats(self):
        # Image input into convert_export must be rejected
        with self.assertRaises(ValueError) as ctx:
            validate_and_build_node(
                "output",
                {"output_mode": "convert_export", "format": "GLTF"},
                connected_inputs={"in": [{"srcNode": "img1", "srcType": "image"}]},
            )
        self.assertIn("三维模型", str(ctx.exception))

        # None defaults cleanly without TypeError; texture_size never serialized as None
        ok = validate_and_build_node(
            "output",
            {
                "output_mode": "convert_export",
                "format": "GLTF",
                "flatten_bottom_threshold": None,
                "scale_factor": None,
                "texture_size": None,
            },
        )
        self.assertEqual(ok["body"]["scale_factor"], 1.0)
        self.assertEqual(ok["body"]["texture_size"], 4096)

        # NaN, Inf, and bool must raise ValueError (not bypass bounds or raise TypeError)
        for bad in (float("nan"), float("inf"), float("-inf"), True, "not-a-number"):
            with self.assertRaises(ValueError):
                validate_and_build_node(
                    "output",
                    {"output_mode": "convert_export", "format": "GLTF", "scale_factor": bad},
                )
            with self.assertRaises(ValueError):
                validate_and_build_node(
                    "output",
                    {"output_mode": "convert_export", "format": "GLTF", "flatten_bottom_threshold": bad},
                )
