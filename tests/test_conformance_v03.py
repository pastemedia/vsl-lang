"""VSL v0.3.0 conformance tests: GSL .gir rendering, actor continuity auditing, and AI benchmark harness."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from benchmarks.benchmark_vsl import run_benchmark
from vsl.continuity import analyze_continuity
from vsl.render_cpu import CpuReferenceRenderer
from vsl.semantics import compile_file, compile_source


class VslV03ConformanceTests(unittest.TestCase):
    def test_01_gir_graphic_node_renders_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            gir_data = {
                "document": {
                    "width": 400,
                    "height": 200,
                    "background": "#102030",
                    "elements": [
                        {"kind": "rect", "x": 20, "y": 20, "width": 360, "height": 160, "radius": 16, "fill": "#FFC860"},
                        {"kind": "text", "x": 50, "y": 80, "content": "GIR LIVE", "font-size": 36, "fill": "#11151A"},
                    ],
                }
            }
            (td / "title.gir").write_text(json.dumps(gir_data), encoding="utf-8")
            vsl_p = td / "film.vsl"
            vsl_p.write_text("""@version 0.2;
video gir_test {
  size: 400px 200px;
  fps: 30;
  duration: 1s;
  background: #000000;
  scene s {
    start: 0s;
    duration: 1s;
    graphic title {
      src: asset("title.gir");
      at: 0px 0px;
      size: 400px 200px;
      fit: contain;
    }
  }
}""", encoding="utf-8")
            vir, diags = compile_file(vsl_p)
            self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
            img = CpuReferenceRenderer(vir, base_dir=td).render_frame(0)
            # Inside the gold rect at (40, 40)
            r, g, b, _ = img.getpixel((40, 40))
            self.assertGreater(r, 220)
            self.assertGreater(g, 180)
            self.assertLess(b, 130)

    def test_02_actor_continuity_report_flags_contradictions(self) -> None:
        src = """@version 0.3;
video story {
  size: 320px 180px;
  fps: 24;
  duration: 4s;
  scene s1 {
    start: 0s;
    duration: 2s;
    actor hero {
      identity: "tomba";
      wardrobe: "blue-jacket";
      rig-revision: "rig-v1";
      voice: "voice-a";
      pose: "standing";
    }
  }
  scene s2 {
    start: 2s;
    duration: 2s;
    actor hero {
      identity: "tomba";
      wardrobe: "red-coat";
      rig-revision: "rig-v2";
      voice: "voice-a";
    }
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        report = analyze_continuity(vir)
        self.assertFalse(report["ok"])
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("VSL-CONT-001", codes)  # missing pose/continuity in s2
        self.assertIn("VSL-CONT-002", codes)  # unannounced wardrobe change
        self.assertIn("VSL-CONT-003", codes)  # rig revision mismatch

    def test_03_measured_ai_authoring_benchmark(self) -> None:
        res = run_benchmark()
        self.assertTrue(res["vslCompileOk"])
        self.assertTrue(res["vslPatchOk"])
        self.assertEqual(res["vslFrameCount"], 450)
        self.assertLess(res["vslVsHtmlTokenRatio"], 1.0)
        self.assertLess(res["vslVsJsonTokenRatio"], 1.0)


if __name__ == "__main__":
    unittest.main()
