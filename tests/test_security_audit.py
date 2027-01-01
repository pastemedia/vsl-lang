"""Security & regression tests added from the v0.3.0 audit review."""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from vsl.adapters import load_kine_tracks
from vsl.diagnostics import DiagnosticBag
from vsl.package import pack_vpack, verify_and_unpack_vpack
from vsl.parser import parse_source
from vsl.patch import apply_patch_text, sha256_text
from vsl.security import MAX_SOURCE_BYTES, normalize_rel_path, resolve_under_root


SAMPLE_VSL = """@version 0.1;

video promo {
  size: 1080px 1920px;
  fps: 30;
  duration: 2s;
  background: #11151A;

  scene opening {
    start: 0s;
    duration: 2s;

    text title {
      content: "Hello";
      at: 80px 100px;
      size: 500px 100px;
      font-family: "Inter";
      font-size: 48px;
      fill: white;
    }

    track title.opacity {
      key 0s: 0;
      key 1s: 1 ease(out-cubic);
    }
  }
}
"""


class TestSecurityAndAuditFixes(unittest.TestCase):
    def test_resolve_under_root_rejects_traversal_and_absolute(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(resolve_under_root(root, "assets/img.png"), (root / "assets/img.png").resolve())
            for bad in ("../etc/passwd", "a/../../b", "/etc/passwd", "C:\\Windows\\System32", "foo\x00bar"):
                with self.assertRaises(ValueError):
                    resolve_under_root(root, bad)

    def test_normalize_rel_path_collapses_dot_and_backslash(self) -> None:
        self.assertEqual(normalize_rel_path("./assets\\clip.mp4"), "assets/clip.mp4")

    def test_parser_rejects_oversized_source(self) -> None:
        oversized = " " * (MAX_SOURCE_BYTES + 1)
        _, diags = parse_source(oversized)
        self.assertTrue(diags.has_errors)
        self.assertTrue(any(d.code == "VSL-SEC-003" for d in diags.items))

    def test_patch_requires_expected_revision_by_default(self) -> None:
        res = apply_patch_text(SAMPLE_VSL, {"operations": []})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "MISSING_REVISION")

    def test_patch_rejects_injection_in_value_and_time(self) -> None:
        rev = sha256_text(SAMPLE_VSL)
        bad_val = {
            "expectedRevision": rev,
            "operations": [
                {"op": "set", "target": "promo/opening/title", "property": "fill", "value": "white; } video evil { }"},
            ],
        }
        res = apply_patch_text(SAMPLE_VSL, bad_val)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "INVALID_OPERATION")

        bad_time = {
            "expectedRevision": rev,
            "operations": [
                {"op": "set-key", "target": "promo/opening/title.opacity", "time": "1s; } video evil {", "value": 0.5},
            ],
        }
        res2 = apply_patch_text(SAMPLE_VSL, bad_time)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error"], "INVALID_OPERATION")

    def test_patch_matches_equivalent_key_times_and_supports_insert_edit_track(self) -> None:
        rev = sha256_text(SAMPLE_VSL)
        patch = {
            "expectedRevision": rev,
            "operations": [
                {"op": "set-key", "target": "promo/opening/title.opacity", "time": "1000ms", "value": 0.8},
                {
                    "op": "insert",
                    "target": "promo/opening",
                    "kind": "rect",
                    "name": "bar",
                    "properties": {"at": "0px 0px", "size": "100px 20px", "fill": "#FFC860"},
                },
                {
                    "op": "edit-track",
                    "target": "promo/opening/bar.opacity",
                    "keys": [
                        {"time": "0s", "value": 0},
                        {"time": "1s", "value": 1, "easing": "out-cubic"},
                    ],
                },
            ],
        }
        res = apply_patch_text(SAMPLE_VSL, patch, dry_run=True)
        self.assertTrue(res["ok"], msg=str(res))
        self.assertIn("rect bar", res["source"])
        self.assertIn("track bar.opacity", res["source"])

    def test_kine_frame_unit_uses_rational_fps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kpath = Path(td) / "move.kine"
            kpath.write_text("animate opacity { 0f: 0; 15f: 1 ease(out-cubic); }", encoding="utf-8")
            diags = DiagnosticBag()
            channels = load_kine_tracks(kpath, "title", diags, fps=Fraction(30, 1))
            self.assertFalse(diags.has_errors)
            keys = channels[0]["keys"]
            self.assertEqual(keys[1]["time"]["num"], 1)
            self.assertEqual(keys[1]["time"]["den"], 2)

    def test_vpack_rejects_tampered_asset_and_normalized_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vsl_path = root / "film.vsl"
            assets_dir = root / "assets"
            assets_dir.mkdir()
            asset_file = assets_dir / "note.txt"
            asset_file.write_text("hello", encoding="utf-8")
            vsl_path.write_text(SAMPLE_VSL, encoding="utf-8")

            vpack = root / "film.vpack"
            pack_vpack(vsl_path, vpack)

            # Tamper entry .vsl without updating manifest sourceHash
            tampered = root / "tampered.vpack"
            with zipfile.ZipFile(vpack, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "film.vsl":
                        data = data + b"\n"
                    zout.writestr(item, data)

            with self.assertRaises(ValueError):
                verify_and_unpack_vpack(tampered, root / "out_tampered")

            # Duplicate entry differing only by "./" prefix
            dup = root / "dup.vpack"
            with zipfile.ZipFile(vpack, "r") as zin, zipfile.ZipFile(dup, "w") as zout:
                for item in zin.infolist():
                    zout.writestr(item, zin.read(item.filename))
                zout.writestr("./film.vsl", vsl_path.read_bytes())

            with self.assertRaises(ValueError):
                verify_and_unpack_vpack(dup, root / "out_dup")


if __name__ == "__main__":
    unittest.main()
