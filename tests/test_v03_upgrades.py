"""Comprehensive tests for v0.3.0+ upgrades (timeline easing, scoping, Kine/GSL, presets, audit, encode QC)."""

from __future__ import annotations

import json
import unittest

from vsl.adapters import _map_kine_easing, verify_kine_build_hash
from vsl.audit import select_audit_frames
from vsl.encode import verify_av_sync
from vsl.presets import get_template, list_templates
from vsl.semantics import compile_source
from vsl.timeline import _apply_override_tree, apply_easing, interpolate_angle_shortest


class TestV03Upgrades(unittest.TestCase):
    def test_cubic_bezier_easing_endpoints_and_monotonicity(self) -> None:
        self.assertAlmostEqual(apply_easing(0.0, "cubic-bezier(0.25, 0.1, 0.25, 1.0)"), 0.0, places=5)
        self.assertAlmostEqual(apply_easing(1.0, "cubic-bezier(0.25, 0.1, 0.25, 1.0)"), 1.0, places=5)
        mid = apply_easing(0.5, "cubic-bezier(0.42, 0.0, 0.58, 1.0)")
        self.assertAlmostEqual(mid, 0.5, places=2)
        dict_val = apply_easing(0.25, {"kind": "bezier", "css": "custom", "points": [0.0, 0.0, 0.58, 1.0]})
        self.assertGreater(dict_val, 0.25)

    def test_kine_custom_bezier_preserved_losslessly(self) -> None:
        res = _map_kine_easing({"kind": "bezier", "css": "custom", "points": [0.16, 1.0, 0.3, 1.0]})
        self.assertEqual(res, "cubic-bezier(0.16, 1.0, 0.3, 1.0)")

    def test_kine_build_hash_verification(self) -> None:
        import hashlib

        body = {"irVersion": 1, "scenes": [], "timelines": []}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        body["buildHash"] = hashlib.sha256(canonical).hexdigest()
        self.assertTrue(verify_kine_build_hash(body))
        body["scenes"] = [{"id": "tampered"}]
        self.assertFalse(verify_kine_build_hash(body))

    def test_shortest_path_angle_interpolation(self) -> None:
        self.assertAlmostEqual(interpolate_angle_shortest(350.0, 10.0, 0.5), 360.0, places=4)
        self.assertAlmostEqual(interpolate_angle_shortest(10.0, 350.0, 0.5), 0.0, places=4)

    def test_scoped_track_override_avoids_sibling_collision(self) -> None:
        nodes = [
            {
                "id": "g1", "name": "g1", "properties": {},
                "children": [{"id": "g1/lbl", "name": "lbl", "properties": {"opacity": 1.0}, "children": []}],
            },
            {
                "id": "g2", "name": "g2", "properties": {},
                "children": [{"id": "g2/lbl", "name": "lbl", "properties": {"opacity": 1.0}, "children": []}],
            },
        ]
        self.assertTrue(_apply_override_tree(nodes, "g2/lbl", "opacity", 0.25))
        self.assertEqual(nodes[0]["children"][0]["properties"]["opacity"], 1.0)
        self.assertEqual(nodes[1]["children"][0]["properties"]["opacity"], 0.25)

    def test_all_builtin_templates_compile_strictly(self) -> None:
        names = list_templates()
        self.assertGreaterEqual(len(names), 4)
        for name in names:
            src = get_template(name)
            vir, diags = compile_source(src, strict=True)
            self.assertFalse(diags.has_errors, msg=f"Template {name} failed: {diags.to_list()}")
            self.assertGreater(vir["project"]["frameCount"], 0)

    def test_select_audit_frames_includes_boundaries(self) -> None:
        src = get_template("vertical-promo")
        vir, diags = compile_source(src, strict=True)
        self.assertFalse(diags.has_errors)
        frames = select_audit_frames(vir)
        self.assertIn(0, frames)
        self.assertIn(149, frames)
        self.assertIn(150, frames)
        self.assertIn(299, frames)

    def test_verify_av_sync_detects_drift(self) -> None:
        ok_rep = verify_av_sync({"durationSeconds": 10.0, "audio": {"durationSeconds": 9.99}}, expected_duration_s=10.0)
        self.assertTrue(ok_rep["ok"])
        bad_rep = verify_av_sync({"durationSeconds": 10.0, "audio": {"durationSeconds": 9.5}}, expected_duration_s=10.0)
        self.assertFalse(bad_rep["ok"])
        self.assertTrue(bad_rep["issues"])


if __name__ == "__main__":
    unittest.main()
