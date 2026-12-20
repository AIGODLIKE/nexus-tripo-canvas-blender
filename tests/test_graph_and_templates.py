# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for node catalog, DAG validation, templates, media inspection, and normalize math."""

from __future__ import annotations

import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from helpers import make_minimal_glb  # noqa: F401 - ensures package stub loaded

from nexus_tripo_canvas.blender_bridge.scene_io import apply_normalize_restore_point
from nexus_tripo_canvas.core.graph import (
    GROUP_MIN_GAP,
    GROUP_PAD_BOTTOM,
    GROUP_PAD_LEFT,
    GROUP_PAD_RIGHT,
    GROUP_PAD_TOP,
    NODE_CARD_HEIGHT,
    NODE_CARD_WIDTH,
    NODE_CATALOG,
    catalog_payload,
    compatible_next_nodes,
    compose_normalize_meta,
    fit_groups_to_members,
    validate_graph,
)
from nexus_tripo_canvas.core.media import (
    inspect_glb,
    inspect_gltf,
    inspect_obj_faces,
    inspect_stl_faces,
)
from nexus_tripo_canvas.core.templates import (
    BUILTIN_TEMPLATES,
    export_workflow_json,
    get_template,
    import_workflow_json,
    list_templates,
)


class TestGraphTemplatesAndMath(unittest.TestCase):
    def test_catalog_and_port_rules(self):
        self.assertEqual(len(NODE_CATALOG), 13)
        cat = catalog_payload()
        self.assertEqual(len(cat["nodes"]), 13)
        rigged_targets = [x["type"] for x in compatible_next_nodes("rigged_model")]
        self.assertEqual(rigged_targets, ["output"])
        parts_targets = [x["type"] for x in compatible_next_nodes("parts_model")]
        self.assertIn("complete", parts_targets)

        bad_graph = {
            "nodes": [
                {"id": "n1", "type": "hd_model", "params": {"prompt": "hero"}},
                {"id": "n2", "type": "rig", "params": {"rig_type": "biped"}},
                {"id": "n3", "type": "retopo", "params": {"model": "v3.0", "face_limit": 5000}},
            ],
            "edges": [
                {"id": "e1", "srcNode": "n1", "srcPort": "model", "dstNode": "n2", "dstPort": "model"},
                {"id": "e2", "srcNode": "n2", "srcPort": "rigged_model", "dstNode": "n3", "dstPort": "model"},
            ],
        }
        report = validate_graph(bad_graph, for_quote=True)
        self.assertFalse(report["ok"])
        self.assertTrue(any(e["code"] == "port_mismatch" for e in report["errors"]))

        bad_complete = {
            "nodes": [
                {"id": "n1", "type": "hd_model", "params": {"prompt": "hero"}},
                {"id": "n2", "type": "complete", "params": {}},
            ],
            "edges": [
                {"id": "e1", "srcNode": "n1", "srcPort": "model", "dstNode": "n2", "dstPort": "parts_model"},
            ],
        }
        self.assertFalse(validate_graph(bad_complete, for_quote=True)["ok"])

    def test_cycle_detection(self):
        cyclic = {
            "nodes": [
                {"id": "a", "type": "retopo", "params": {"face_limit": 5000}},
                {"id": "b", "type": "texture", "params": {"prompt": "rust"}},
            ],
            "edges": [
                {"id": "e1", "srcNode": "a", "srcPort": "model", "dstNode": "b", "dstPort": "model"},
                {"id": "e2", "srcNode": "b", "srcPort": "model", "dstNode": "a", "dstPort": "model"},
            ],
        }
        report = validate_graph(cyclic, for_quote=True)
        self.assertFalse(report["ok"])
        self.assertTrue(any(e["code"] == "cycle_detected" for e in report["errors"]))

    def test_stale_propagation_without_auto_run(self):
        graph = {
            "nodes": [
                {"id": "n1", "type": "generate_image", "params": {"prompt": "dragon", "model": "seedream_v5"}},
                {"id": "n2", "type": "hd_model", "params": {"model": "v3.1-20260211"}},
                {"id": "n3", "type": "output", "params": {"output_mode": "blender_import"}},
            ],
            "edges": [
                {"id": "e1", "srcNode": "n1", "srcPort": "image", "dstNode": "n2", "dstPort": "image"},
                {"id": "e2", "srcNode": "n2", "srcPort": "model", "dstNode": "n3", "dstPort": "in"},
            ],
        }
        states: dict[str, dict] = {}
        for nid in ("n1", "n2", "n3"):
            step_hashes = validate_graph(graph, node_states=states, for_quote=True)["inputHashes"]
            states[nid] = {
                "status": "succeeded",
                "inputHash": step_hashes[nid],
                "localAssetId": f"a_{nid}",
                "selectedCandidateId": "cand_1",
            }
        clean = validate_graph(graph, node_states=states, for_quote=True)
        self.assertFalse(any(clean["staleNodes"].values()))
        self.assertEqual(clean["totalCredits"], 0)

        states["n1"]["selectedCandidateId"] = "cand_2"
        states["n1"]["localAssetId"] = "a_n1_alt"
        cand_after = validate_graph(graph, node_states=states, for_quote=True)
        self.assertFalse(cand_after["staleNodes"]["n1"])
        self.assertTrue(cand_after["staleNodes"]["n2"])
        self.assertTrue(cand_after["staleNodes"]["n3"])

        graph["nodes"][0]["params"]["prompt"] = "golden dragon"
        after = validate_graph(graph, node_states=states, for_quote=True)
        self.assertTrue(after["staleNodes"]["n1"])
        self.assertTrue(after["staleNodes"]["n2"])
        self.assertTrue(after["staleNodes"]["n3"])
        self.assertGreater(after["totalCredits"], 0)

    def test_normalize_compose_and_blender_restore_roundtrip(self):
        orig_bl = (2.5, -1.75, 4.2)
        gltf = (orig_bl[0], orig_bl[2], -orig_bl[1])
        s1, t1 = 0.4, [0.3, -0.5, 0.2]
        p1 = tuple(gltf[i] * s1 + t1[i] for i in range(3))
        s2, t2 = 0.8, [-0.1, 0.25, -0.4]
        p2 = tuple(p1[i] * s2 + t2[i] for i in range(3))

        meta1 = compose_normalize_meta(None, s1, t1)
        meta_carry = compose_normalize_meta(meta1, None, None)
        self.assertEqual(meta_carry, meta1)
        meta2 = compose_normalize_meta(meta_carry, s2, t2)

        imp_bl = (p2[0], -p2[2], p2[1])
        restored_bl = apply_normalize_restore_point(imp_bl, meta2)
        for a, b in zip(orig_bl, restored_bl):
            self.assertAlmostEqual(a, b, places=6)

    def test_all_4_templates_and_json_export_import(self):
        self.assertEqual(len(BUILTIN_TEMPLATES), 4)
        summaries = list_templates()
        self.assertEqual(len(summaries), 4)
        for tid in BUILTIN_TEMPLATES:
            tmpl = get_template(tid)
            report = validate_graph(tmpl["graph"], for_quote=True)
            self.assertTrue(report["ok"], f"Template {tid} failed validation: {report['errors']}")

        tmpl = get_template("game_character")
        tmpl["graph"]["nodes"][0]["params"]["assetId"] = "secret-local-asset-id"
        exported = export_workflow_json({"name": "My Hero", "mode": "control", "graph": tmpl["graph"]})
        self.assertNotIn("assetId", exported["nodes"][0]["params"])
        reimported = import_workflow_json(json.dumps(exported))
        self.assertEqual(reimported["name"], "My Hero")
        self.assertEqual(len(reimported["graph"]["nodes"]), len(tmpl["graph"]["nodes"]))

    def test_import_workflow_json_rejects_non_dict_root_and_malformed_types(self):
        # Non-dict JSON root must raise ValueError (not AttributeError)
        for bad_raw in ("[1, 2, 3]", '"just a string"', "42", "null"):
            with self.assertRaises(ValueError):
                import_workflow_json(bad_raw)

        # Non-list nodes / edges / groups must raise ValueError (not TypeError)
        for bad_doc in (
            {"schema_version": "1.0", "nodes": "oops", "edges": [], "groups": []},
            {"schema_version": "1.0", "nodes": [], "edges": 123, "groups": []},
            {"schema_version": "1.0", "nodes": [], "edges": [], "groups": {"id": "g1"}},
        ):
            with self.assertRaises(ValueError):
                import_workflow_json(bad_doc)

        # Malformed pos/size sanitize safely to finite numeric defaults
        doc = {
            "schema_version": "1.0",
            "name": "Sanitized",
            "nodes": [{"id": "n1", "type": "upload", "pos": {"x": "bad", "y": None}, "params": {}}],
            "edges": [],
            "groups": [{"id": "g1", "label": "Grp", "pos": {"x": True, "y": "nan"}, "size": {"w": -5, "h": "bad"}}],
        }
        parsed = import_workflow_json(doc)
        self.assertEqual(parsed["graph"]["nodes"][0]["pos"], {"x": 0.0, "y": 0.0})
        self.assertEqual(parsed["graph"]["groups"][0]["size"], {"w": 420.0, "h": 300.0})

    def test_builtin_templates_enclose_all_member_cards_with_zero_group_overlap(self):
        for tid in BUILTIN_TEMPLATES:
            tmpl = get_template(tid)
            graph = tmpl["graph"]
            groups = {g["id"]: g for g in graph["groups"]}

            # Every member node must fit comfortably inside its group with full top pill & bottom dock clearance
            for node in graph["nodes"]:
                gid = node.get("groupId")
                if not gid:
                    continue
                grp = groups[gid]
                gx0, gy0 = grp["pos"]["x"], grp["pos"]["y"]
                gx1, gy1 = gx0 + grp["size"]["w"], gy0 + grp["size"]["h"]
                nx, ny = node["pos"]["x"], node["pos"]["y"]
                self.assertLessEqual(gx0, nx - GROUP_PAD_LEFT, f"{tid}:{node['id']} left pad clipped")
                self.assertGreaterEqual(gx1, nx + NODE_CARD_WIDTH + GROUP_PAD_RIGHT, f"{tid}:{node['id']} right pad clipped")
                self.assertLessEqual(gy0, ny - GROUP_PAD_TOP, f"{tid}:{node['id']} top pill/banner clipped")
                self.assertGreaterEqual(gy1, ny + NODE_CARD_HEIGHT + GROUP_PAD_BOTTOM, f"{tid}:{node['id']} bottom dock clipped")

            # No two groups may overlap
            glist = graph["groups"]
            for i in range(len(glist)):
                a = glist[i]
                ax0, ay0 = a["pos"]["x"], a["pos"]["y"]
                ax1, ay1 = ax0 + a["size"]["w"], ay0 + a["size"]["h"]
                for j in range(i + 1, len(glist)):
                    b = glist[j]
                    bx0, by0 = b["pos"]["x"], b["pos"]["y"]
                    bx1, by1 = bx0 + b["size"]["w"], by0 + b["size"]["h"]
                    overlaps = ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1
                    self.assertFalse(overlaps, f"{tid} groups {a['id']} and {b['id']} overlap")

            # Built-in templates already satisfy enclosure margins so fit_groups_to_members is a no-op
            self.assertEqual(fit_groups_to_members(graph), graph)

    def test_fit_groups_legacy_v1_layout_import_no_overlap_and_no_shrink(self):
        legacy_doc = {
            "schema_version": "1.0",
            "name": "Legacy V1 Hero",
            "mode": "control",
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
            "edges": [
                {"id": "e1", "srcNode": "n_upload", "srcPort": "out", "dstNode": "n_views", "dstPort": "image"},
                {"id": "e2", "srcNode": "n_views", "srcPort": "multiview", "dstNode": "n_p2", "dstPort": "multiview"},
                {"id": "e3", "srcNode": "n_p2", "srcPort": "model", "dstNode": "n_uv", "dstPort": "model"},
                {"id": "e4", "srcNode": "n_uv", "srcPort": "model", "dstNode": "n_tex", "dstPort": "model"},
                {"id": "e5", "srcNode": "n_tex", "srcPort": "model", "dstNode": "n_rig", "dstPort": "model"},
                {"id": "e6", "srcNode": "n_rig", "srcPort": "rigged_model", "dstNode": "n_out", "dstPort": "in"},
            ],
        }
        imported = import_workflow_json(legacy_doc)
        fitted = imported["graph"]
        groups = {g["id"]: g for g in fitted["groups"]}

        # Every card + floating pill (-32px clearing 40px banner) + hover dock (+44px) is enclosed
        for node in fitted["nodes"]:
            grp = groups[node["groupId"]]
            gx0, gy0 = grp["pos"]["x"], grp["pos"]["y"]
            gx1, gy1 = gx0 + grp["size"]["w"], gy0 + grp["size"]["h"]
            nx, ny = node["pos"]["x"], node["pos"]["y"]
            self.assertLessEqual(gx0, nx)
            self.assertGreaterEqual(gx1, nx + NODE_CARD_WIDTH)
            self.assertLessEqual(gy0 + 40, ny - 32)
            self.assertGreaterEqual(gy1, ny + NODE_CARD_HEIGHT + 44)

        # Adjacent groups remain strictly non-overlapping with >= GROUP_MIN_GAP horizontal clearance
        c_right = groups["grp_concept"]["pos"]["x"] + groups["grp_concept"]["size"]["w"]
        m_left = groups["grp_mesh"]["pos"]["x"]
        m_right = m_left + groups["grp_mesh"]["size"]["w"]
        r_left = groups["grp_rig"]["pos"]["x"]
        self.assertGreaterEqual(m_left - c_right, GROUP_MIN_GAP)
        self.assertGreaterEqual(r_left - m_right, GROUP_MIN_GAP)

        # Idempotent on repeated calls
        self.assertEqual(fit_groups_to_members(fitted), fitted)

        # Tight-corridor case: even when a legacy node sits very close to the neighbor border, no overlap occurs
        tight_graph = {
            "groups": [
                {"id": "g1", "label": "A", "pos": {"x": 40, "y": 40}, "size": {"w": 640, "h": 280}},
                {"id": "g2", "label": "B", "pos": {"x": 720, "y": 40}, "size": {"w": 400, "h": 280}},
            ],
            "nodes": [
                {"id": "n1", "type": "upload", "pos": {"x": 440, "y": 120}, "params": {}, "groupId": "g1"},
                {"id": "n2", "type": "output", "pos": {"x": 760, "y": 120}, "params": {}, "groupId": "g2"},
            ],
            "edges": [],
        }
        tight_fit = fit_groups_to_members(tight_graph)
        g1, g2 = tight_fit["groups"][0], tight_fit["groups"][1]
        g1_right = g1["pos"]["x"] + g1["size"]["w"]
        self.assertGreaterEqual(g1_right, 440 + NODE_CARD_WIDTH)
        self.assertLessEqual(g1_right + GROUP_MIN_GAP, g2["pos"]["x"])

        # Never shrinks user-enlarged boxes
        large_graph = {
            "groups": [{"id": "g_big", "label": "Big", "pos": {"x": 0, "y": 0}, "size": {"w": 1200, "h": 700}}],
            "nodes": [{"id": "n1", "type": "upload", "pos": {"x": 200, "y": 200}, "params": {}, "groupId": "g_big"}],
            "edges": [],
        }
        big_fit = fit_groups_to_members(large_graph)
        self.assertEqual(big_fit["groups"][0]["pos"], {"x": 0, "y": 0})
        self.assertEqual(big_fit["groups"][0]["size"], {"w": 1200, "h": 700})

    def test_fit_groups_ignores_orphaned_and_dragged_away_nodes(self):
        graph = {
            "groups": [
                {"id": "grp_concept", "label": "概念", "pos": {"x": 40, "y": 40}, "size": {"w": 640, "h": 280}},
                {"id": "grp_mesh", "label": "网格", "pos": {"x": 720, "y": 40}, "size": {"w": 640, "h": 280}},
            ],
            "nodes": [
                # Legitimate member inside grp_concept
                {"id": "n_stay", "type": "upload", "pos": {"x": 80, "y": 120}, "params": {}, "groupId": "grp_concept"},
                # Orphaned groupId dragged far across the canvas
                {"id": "n_far", "type": "multiview", "pos": {"x": 2400, "y": 950}, "params": {}, "groupId": "grp_concept"},
                # Stale groupId dragged into adjacent grp_mesh
                {"id": "n_moved", "type": "hd_model", "pos": {"x": 780, "y": 120}, "params": {}, "groupId": "grp_concept"},
            ],
            "edges": [],
        }
        fitted = fit_groups_to_members(graph)
        g_concept = fitted["groups"][0]
        # grp_concept expands vertically for n_stay, but does NOT stretch horizontally to n_moved or n_far
        self.assertEqual(g_concept["pos"]["x"], 40)
        self.assertEqual(g_concept["size"]["w"], 640)
        self.assertLessEqual(g_concept["pos"]["y"], 24)
        self.assertGreaterEqual(g_concept["pos"]["y"] + g_concept["size"]["h"], 120 + NODE_CARD_HEIGHT + GROUP_PAD_BOTTOM)
        # Adjacent grp_mesh stays untouched and non-overlapping
        self.assertEqual(fitted["groups"][1]["pos"]["x"], 720)

    def test_media_face_counters_and_malformed_gltf_bounds(self):
        with TemporaryDirectory() as tmp:
            obj_small = Path(tmp) / "small.obj"
            obj_small.write_text("v 0 0 0\nf 1 2 3\nf 1 2 3 4\nf 1/1 2/2 3/3 4/4 5/5\n", encoding="utf-8")
            obj_info = inspect_obj_faces(obj_small)
            self.assertEqual((obj_info["tri_count"], obj_info["quad_count"], obj_info["equivalent_triangles"]), (4, 1, 6))

            stl_bin = Path(tmp) / "bin.stl"
            stl_bin.write_bytes(b"hdr".ljust(80, b"\x00") + struct.pack("<I", 500) + (b"\x00" * (50 * 500)))
            bin_info = inspect_stl_faces(stl_bin)
            self.assertEqual((bin_info["tri_count"], bin_info["quad_count"]), (500, 0))

            stl_ascii = Path(tmp) / "ascii.stl"
            stl_ascii.write_text(
                "solid s\nfacet normal 0 0 1\nendfacet\nfacet normal 0 0 1\nendfacet\nendsolid s\n",
                encoding="utf-8",
            )
            asc_info = inspect_stl_faces(stl_ascii)
            self.assertEqual((asc_info["tri_count"], asc_info["quad_count"]), (2, 0))

            # Malformed glTF with out-of-bounds node.mesh must not raise IndexError
            bad_mesh_idx = Path(tmp) / "bad_mesh.gltf"
            bad_mesh_idx.write_text(
                json.dumps(
                    {
                        "asset": {"version": "2.0"},
                        "nodes": [{"name": "ghost", "mesh": 99}],
                        "meshes": [{"name": "ok", "primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
                        "accessors": [{"count": 6, "type": "VEC3", "componentType": 5126}],
                        "buffers": [{"uri": "data:application/octet-stream;base64,AAAA", "byteLength": 3}],
                    }
                ),
                encoding="utf-8",
            )
            info = inspect_gltf(bad_mesh_idx)
            self.assertEqual(info["tri_count"], 2)

            # Malformed GLB with out-of-bounds bufferView.buffer must raise ValueError (not IndexError/KeyError)
            bad_doc = {
                "asset": {"version": "2.0"},
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
                "accessors": [{"count": 3, "type": "VEC3", "componentType": 5126}],
                "bufferViews": [{"buffer": 5, "byteOffset": 0, "byteLength": 12}],
                "buffers": [{"byteLength": 12}],
            }
            json_bytes = json.dumps(bad_doc).encode("utf-8")
            while len(json_bytes) % 4:
                json_bytes += b" "
            bin_bytes = b"\x00" * 12
            total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
            bad_glb = Path(tmp) / "bad_view.glb"
            bad_glb.write_bytes(
                struct.pack("<4sII", b"glTF", 2, total_len)
                + struct.pack("<I4s", len(json_bytes), b"JSON")
                + json_bytes
                + struct.pack("<I4s", len(bin_bytes), b"BIN\0")
                + bin_bytes
            )
            with self.assertRaises(ValueError):
                inspect_glb(bad_glb)
