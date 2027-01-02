"""Cross-repo ecosystem golden fixture tests (GSL GIR v0.2 + KineIR v1 + VSL)."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from vsl.adapters import export_vir_to_kine_ir, load_kine_tracks, verify_kine_build_hash
from vsl.diagnostics import DiagnosticBag
from vsl.semantics import compile_file, compile_source


GOLDEN_DIR = Path(__file__).resolve().parent.parent / "examples" / "ecosystem_golden"


class TestEcosystemGolden(unittest.TestCase):
    def test_golden_kine_ir_build_hash_and_bezier(self) -> None:
        kpath = GOLDEN_DIR / "intro.kine.ir.json"
        data = json.loads(kpath.read_text(encoding="utf-8"))
        self.assertTrue(verify_kine_build_hash(data), "Golden KineIR buildHash must be valid")

        diags = DiagnosticBag()
        channels = load_kine_tracks(kpath, "poster", diags)
        self.assertFalse(diags.has_errors)
        self.assertEqual(len(channels), 1)
        self.assertTrue(channels[0]["kineBuildHashValid"])
        self.assertEqual(channels[0]["keys"][1]["easing"], "cubic-bezier(0.16, 1.0, 0.3, 1.0)")

    def test_golden_gsl_gir_v02_shape(self) -> None:
        gpath = GOLDEN_DIR / "poster.gir"
        data = json.loads(gpath.read_text(encoding="utf-8"))
        self.assertEqual(data["gir_version"], "0.2")
        self.assertEqual(data["document"]["size_mm"], [210.0, 297.0])
        self.assertEqual(len(data["document"]["pages"]), 1)
        self.assertEqual(data["document"]["pages"][0]["nodes"][0]["fill"]["space"], "cmyk")

    def test_golden_vsl_compiles_with_both_adapters(self) -> None:
        vsl_path = GOLDEN_DIR / "film.vsl"
        vir, diags = compile_file(vsl_path, strict=True)
        self.assertFalse(diags.has_errors, msg=str(diags.to_list()))
        self.assertEqual(vir["project"]["frameCount"], 120)

    def test_lossless_cubic_bezier_export_roundtrip(self) -> None:
        src = """@version 0.1;
video bez_demo {
  size: 1080px 1920px;
  fps: 30;
  duration: 2s;
  scene s1 {
    start: 0s;
    duration: 2s;
    rect box { at: 0px 0px; size: 100px 100px; fill: #FFFFFF; }
    track box.opacity {
      key 0s: 0;
      key 1s: 1 ease(out-cubic);
    }
  }
}
"""
        vir, diags = compile_source(src, strict=True)
        self.assertFalse(diags.has_errors)
        # Inject custom cubic-bezier easing on destination key
        vir["scenes"][0]["tracks"][0]["keys"][1]["easing"] = "cubic-bezier(0.16, 1.0, 0.3, 1.0)"
        exported = export_vir_to_kine_ir(vir)
        eff = exported["scenes"][0]["effects"][0]
        self.assertEqual(eff["easing"]["kind"], "bezier")
        self.assertEqual(eff["easing"]["points"], [0.16, 1.0, 0.3, 1.0])
        self.assertTrue(verify_kine_build_hash(exported))


if __name__ == "__main__":
    unittest.main()
