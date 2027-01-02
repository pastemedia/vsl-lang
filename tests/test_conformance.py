"""Comprehensive VSL conformance & acceptance test suite (Master Plan Section 13)."""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest
import wave
import zipfile

import numpy as np
from PIL import Image

from vsl.audio import mix_audio_tracks
from vsl.encode import encode_sequence, inspect_media
from vsl.formatter import format_source
from vsl.lsp import VslLanguageServer
from vsl.package import pack_vpack, verify_and_unpack_vpack
from vsl.patch import apply_patch_text, sha256_text
from vsl.registry import export_registry_schema
from vsl.render_cpu import CpuReferenceRenderer, composite_rgba
from vsl.semantics import compile_file, compile_source
from vsl.timeline import evaluate_frame_state


ROOT = Path(__file__).resolve().parent.parent


class VslConformanceTests(unittest.TestCase):
    # 1. Frame count: 10s at 30fps = 300 frames (0..299)
    def test_01_frame_count_exact(self) -> None:
        src = """@version 0.1;
video v { size: 320px 180px; fps: 30; duration: 10s;
  scene s { start: 0s; duration: 10s; }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors)
        self.assertEqual(vir["project"]["frameCount"], 300)

    # 2. Fractional rate: Rational 30000/1001 without accumulated floating drift
    def test_02_rational_ntsc_no_drift(self) -> None:
        src = """@version 0.1;
video ntsc { size: 320px 180px; fps: ratio(30000, 1001); duration: 10s;
  scene s { start: 0s; duration: 10s; }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors)
        st = evaluate_frame_state(vir, 1000)
        self.assertEqual(Fraction(st["time"]["num"], st["time"]["den"]), Fraction(1001, 30))

    # 3. Seek independence: identical pixel SHA-256 hash in sequential vs shuffled order
    def test_03_seek_independence(self) -> None:
        src = """@version 0.1;
video det { size: 240px 160px; fps: 30; duration: 2s; background: #102030;
  scene s { start: 0s; duration: 2s;
    rect box { at: 20px 20px; size: 100px 80px; fill: #FFC860; opacity: 0.5; }
    track box.opacity { key 0s: 0; key 2s: 1 ease(out-cubic); }
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors)
        r1 = CpuReferenceRenderer(vir)
        seq = {f: r1.frame_hash(r1.render_frame(f)) for f in [0, 15, 30, 45, 59]}
        r2 = CpuReferenceRenderer(vir)
        shuf = {f: r2.frame_hash(r2.render_frame(f)) for f in [59, 15, 45, 0, 30]}
        self.assertEqual(seq, shuf)

    # 4. Scene cut: half-open [start, end) -> exactly one primary scene active at boundary
    def test_04_half_open_scene_cut_and_overlap_rejection(self) -> None:
        src = """@version 0.1;
video cut { size: 200px 200px; fps: 30; duration: 4s;
  scene a { start: 0s; duration: 2s; }
  scene b { start: 2s; duration: 2s; }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors)
        s_before = evaluate_frame_state(vir, 59)  # 59/30s < 2s
        s_at = evaluate_frame_state(vir, 60)      # 60/30s == 2s
        self.assertEqual([s["name"] for s in s_before["activeScenes"]], ["a"])
        self.assertEqual([s["name"] for s in s_at["activeScenes"]], ["b"])

        # Overlapping scenes without transition must fail
        bad = """@version 0.1;
video bad { size: 200px 200px; fps: 30; duration: 4s;
  scene a { start: 0s; duration: 3s; }
  scene b { start: 2s; duration: 2s; }
}"""
        _, b_diags = compile_source(bad)
        self.assertTrue(any(d.code == "VSL-TIME-002" for d in b_diags.items))

    # 5. Animation conflict: two writers rejected under default policy
    def test_05_animation_conflict_rejected(self) -> None:
        src = """@version 0.1;
video conf { size: 200px 200px; fps: 30; duration: 2s;
  scene a { start: 0s; duration: 2s;
    rect r { at: 0px 0px; size: 50px 50px; fill: white; }
    track r.opacity { key 0s: 0; key 1s: 1; }
    track r.opacity { key 0s: 1; key 1s: 0; }
  }
}"""
        _, diags = compile_source(src)
        self.assertTrue(any(d.code == "VSL-ANIM-001" for d in diags.items))

    # 6. Typography: Meitei Mayek, Latin, Bengali, Devanagari shaping + missing font diagnostic
    def test_06_typography_multilingual_and_missing_font(self) -> None:
        src = """@version 0.1;
video typo { size: 640px 240px; fps: 30; duration: 1s; background: #111111;
  scene s { start: 0s; duration: 1s;
    text t1 { content: "ꯃৈতৈ ময়েক • नमस्ते • বাংলা • Hello"; at: 20px 40px; size: 600px 100px; font-family: "NonExistentFontXYZ"; font-size: 36px; fill: white; }
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors)
        r = CpuReferenceRenderer(vir, diags=diags)
        img = r.render_frame(0)
        self.assertEqual(img.size, (640, 240))
        self.assertTrue(any(d.code == "VSL-FONT-001" for d in diags.items))

    # 7. Linear-sRGB alpha compositing fixture
    def test_07_linear_srgb_alpha_compositing(self) -> None:
        dst = Image.new("RGBA", (4, 4), (0, 0, 0, 255))
        src = Image.new("RGBA", (4, 4), (255, 255, 255, 255))
        # In linear-sRGB, 50% white over black is linear 0.5 -> sRGB ~0.735 -> ~188
        lin = composite_rgba(dst, src, opacity=0.5, working_color="linear-srgb")
        srgb = composite_rgba(dst, src, opacity=0.5, working_color="srgb")
        self.assertGreater(lin.getpixel((0, 0))[0], 180)
        self.assertLess(srgb.getpixel((0, 0))[0], 135)

    # 8. GSL + Kine v0.2 bridge without external runtime dependency
    def test_08_gsl_kine_bridge(self) -> None:
        film_path = ROOT / "examples" / "gsl_kine_bridge" / "film.vsl"
        vir, diags = compile_file(film_path)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        scene = vir["scenes"][0]
        self.assertEqual(scene["nodes"][0]["properties"]["fill"]["hex"], "#FFC860")
        self.assertEqual(len(scene["tracks"]), 1)
        self.assertEqual(scene["tracks"][0]["target"], "title.opacity")

    # 9. v0.3 3D adapter capability report
    def test_09_3d_capability_report(self) -> None:
        p = ROOT / "examples" / "cinematic_3d.vsl"
        vir, diags = compile_file(p)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        cap = vir["capabilities"]
        self.assertFalse(cap["fullySupported"])
        self.assertIn("world-3d", cap["usedFeatures"])
        self.assertTrue(any(u["requiredBackend"] == "adapter-3d" for u in cap["unsupported"]))

    # 10. Source round-trip formatting & transactional patch expectedRevision
    def test_10_formatter_roundtrip_and_patch(self) -> None:
        src = """@version 0.1;
video p { size: 320px 180px; fps: 30; duration: 2s;
  scene opening { start: 0s; duration: 2s;
    text headline { content: "Hi"; at: 10px 10px; size: 200px 60px; fill: white; }
    track headline.opacity { key 0s: 0; key 1s: 1 ease(out-cubic); }
  }
}"""
        fmt1 = format_source(src)
        fmt2 = format_source(fmt1)
        self.assertEqual(fmt1, fmt2)

        # Wrong revision must be rejected
        bad_patch = {"expectedRevision": "sha256:deadbeef", "operations": []}
        res_bad = apply_patch_text(fmt1, bad_patch)
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["error"], "REVISION_MISMATCH")

        # Valid patch matching Section 8 example
        good_patch = {
            "expectedRevision": sha256_text(fmt1),
            "operations": [
                {"op": "set", "target": "p/opening/headline", "property": "fill", "value": "#FFC860"},
                {"op": "set-key", "target": "p/opening/headline.opacity", "time": "1s", "value": 0.9},
            ],
        }
        res_ok = apply_patch_text(fmt1, good_patch, dry_run=True)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertIn("#FFC860", res_ok["source"])
        self.assertIn("key 1s: 0.9", res_ok["source"])

    # 11. Security: path traversal, deep nesting, and zip-bomb/traversal in .vpack
    def test_11_security_traversal_and_vpack(self) -> None:
        bad_src = """@version 0.1;
video sec { size: 100px 100px; fps: 30; duration: 1s;
  scene s { start: 0s; duration: 1s;
    image img { src: asset("../../etc/passwd"); at: 0px 0px; size: 100px 100px; }
  }
}"""
        _, diags = compile_source(bad_src)
        self.assertTrue(any(d.code == "VSL-SEC-004" for d in diags.items))

        # Deep nesting > 64 rejected
        nested = "@version 0.1; video v { " + "group g { " * 70 + "}" * 70 + " }"
        _, n_diags = compile_source(nested)
        self.assertTrue(any(d.code == "VSL-SEC-001" for d in n_diags.items))

        # Malicious .vpack with ../ traversal rejected
        with tempfile.TemporaryDirectory() as tmp:
            bad_zip = Path(tmp) / "evil.vpack"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            with self.assertRaises(ValueError):
                verify_and_unpack_vpack(bad_zip, Path(tmp) / "out")

    # 12. Full pipeline: audio mix + MP4 encode + independent ffprobe QC + .vpack round-trip
    def test_12_encode_qc_and_vpack_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # Synthesize 1s 48kHz stereo tone WAV
            wav_p = td / "tone.wav"
            sr = 48000
            t = np.linspace(0, 1.0, sr, endpoint=False)
            sig = (np.sin(2 * np.pi * 440.0 * t) * 0.25 * 32767).astype(np.int16)
            stereo = np.stack([sig, sig], axis=-1)
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(stereo.tobytes())

            vsl_p = td / "mini.vsl"
            vsl_p.write_text("""@version 0.1;
video mini {
  size: 320px 180px;
  fps: 30;
  duration: 1s;
  background: #11151A;
  scene s {
    start: 0s;
    duration: 1s;
    rect bar { at: 40px 70px; size: 240px 40px; fill: #FFC860; radius: 8px; }
  }
  audio bgm { src: asset("tone.wav"); start: 0s; duration: 1s; gain: 0.8; }
}
""", encoding="utf-8")

            vir, diags = compile_file(vsl_p)
            self.assertFalse(diags.has_errors)
            frames_dir = td / "frames"
            r = CpuReferenceRenderer(vir, base_dir=td)
            job = r.render_sequence(frames_dir)
            self.assertEqual(job["frameCount"], 30)

            mix_p = td / "mix.wav"
            mix_info = mix_audio_tracks(vir, td, mix_p)
            self.assertIsNotNone(mix_info)
            self.assertFalse(mix_info["clipped"])

            mp4_p = td / "mini.mp4"
            enc = encode_sequence(frames_dir, mp4_p, fps_num=30, fps_den=1, fmt="mp4", audio_wav=mix_p)
            qc = enc["qc"]
            self.assertEqual(qc["video"]["width"], 320)
            self.assertEqual(qc["video"]["height"], 180)
            self.assertEqual(qc["video"]["nbReadFrames"], 30)
            self.assertEqual(qc["video"]["colorSpace"], "bt709")
            self.assertEqual(qc["audio"]["sampleRate"], 48000)

            vpack_p = td / "mini.vpack"
            pack_vpack(vsl_p, vpack_p)
            unpacked = verify_and_unpack_vpack(vpack_p, td / "unpacked")
            self.assertEqual(unpacked["manifest"]["entry"], "mini.vsl")

    # 13. Registry schema & LSP server smoke test
    def test_13_schema_and_lsp(self) -> None:
        schema = export_registry_schema()
        self.assertIn("video", schema["nodes"])
        self.assertIn("opacity", schema["properties"])
        lsp = VslLanguageServer()
        init = lsp.handle_request({"id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init)
        self.assertTrue(init["result"]["capabilities"]["documentFormattingProvider"])
        self.assertGreater(len(lsp.completion_items()), 40)


if __name__ == "__main__":
    unittest.main()
