"""Tests verifying real KineIR v1 interoperability with pastemedia/kine-lang."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import unittest

from vsl.adapters import export_vir_to_kine_ir, load_kine_tracks
from vsl.diagnostics import DiagnosticBag
from vsl.semantics import compile_source


# Representative KineIR v1 snippet modeled on pastemedia/kine-lang/examples/omega-promo/dist/kine.ir.json
KINE_IR_V1_SAMPLE = {
    "irVersion": 1,
    "project": {
        "name": "OmegaPromo",
        "version": 1,
        "canvas": [1080, 1920],
        "fps": [30, 1],
        "seed": 2027,
        "safeZone": "vertical-safe",
    },
    "scenes": [
        {
            "id": "intro",
            "bind": ".intro",
            "trigger": {"kind": "view", "threshold": 0.2},
            "start": {"n": "0", "d": "1"},
            "end": {"n": "4", "d": "1"},
            "duration": {"n": "4", "d": "1"},
            "effects": [
                {
                    "id": "intro.intro.h1.1",
                    "selector": ".intro h1",
                    "start": {"n": "1", "d": "4"},
                    "duration": {"n": "3", "d": "5"},
                    "iterations": 1,
                    "easing": {"kind": "bezier", "css": "ease-out", "points": [0, 0, 0.58, 1]},
                    "keyframes": [
                        {"offset": 0, "style": {"opacity": "0", "translate": "0 30px"}},
                        {"offset": 1, "style": {"opacity": "1", "translate": "0 0"}},
                    ],
                    "fill": "both",
                    "direction": "normal",
                    "reducedMotion": "instant",
                }
            ],
        }
    ],
    "timelines": [],
    "buildHash": "0" * 64,
}


class TestKineIrV1Interop(unittest.TestCase):
    def test_imports_kine_ir_v1_with_exact_rationals_and_easing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "kine.ir.json"
            p.write_text(json.dumps(KINE_IR_V1_SAMPLE), encoding="utf-8")
            diags = DiagnosticBag()
            channels = load_kine_tracks(p, "headline", diags)
            self.assertFalse(diags.has_errors)

            opacity = next(c for c in channels if c["property"] == "opacity")
            self.assertEqual(opacity["target"], "headline.opacity")
            self.assertEqual(opacity["kineIrVersion"], 1)
            self.assertEqual(opacity["kineEffectId"], "intro.intro.h1.1")
            self.assertEqual(len(opacity["keys"]), 2)
            # start = 1/4, duration = 3/5 -> end = 1/4 + 3/5 = 17/20
            self.assertEqual(opacity["keys"][0]["time"]["num"], 1)
            self.assertEqual(opacity["keys"][0]["time"]["den"], 4)
            self.assertEqual(opacity["keys"][1]["time"]["num"], 17)
            self.assertEqual(opacity["keys"][1]["time"]["den"], 20)
            self.assertEqual(opacity["keys"][1]["easing"], "out-cubic")

    def test_exports_vsl_vir_to_valid_kine_ir_v1_and_roundtrips(self) -> None:
        src = """@version 0.1;
video promo {
  size: 1080px 1920px;
  fps: 30;
  duration: 4s;
  seed: 2027;
  scene opening {
    start: 0s;
    duration: 4s;
    text headline {
      content: "Hello Kine";
      at: 80px 200px;
      size: 600px 100px;
      font-family: "Inter";
      font-size: 64px;
      fill: white;
    }
    track headline.opacity {
      key 0s: 0;
      key 1s: 1 ease(out-cubic);
    }
  }
}
"""
        vir, diags = compile_source(src, strict=True)
        self.assertFalse(diags.has_errors)

        kine_ir = export_vir_to_kine_ir(vir)
        self.assertEqual(kine_ir["irVersion"], 1)
        self.assertEqual(kine_ir["project"]["fps"], [30, 1])
        self.assertEqual(kine_ir["project"]["canvas"], [1080, 1920])
        self.assertRegex(kine_ir["buildHash"], r"^[a-f0-9]{64}$")
        self.assertEqual(len(kine_ir["scenes"]), 1)
        self.assertEqual(len(kine_ir["scenes"][0]["effects"]), 1)
        eff = kine_ir["scenes"][0]["effects"][0]
        self.assertEqual(eff["easing"]["css"], "ease-out")

        # Round-trip back into VSL channels
        with tempfile.TemporaryDirectory() as td:
            out_p = Path(td) / "exported.kine.ir.json"
            out_p.write_text(json.dumps(kine_ir), encoding="utf-8")
            diags2 = DiagnosticBag()
            channels = load_kine_tracks(out_p, "headline", diags2)
            self.assertFalse(diags2.has_errors)
            self.assertEqual(channels[0]["property"], "opacity")
            self.assertEqual(channels[0]["keys"][1]["value"], 1.0)


if __name__ == "__main__":
    unittest.main()
