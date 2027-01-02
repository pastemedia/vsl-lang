"""End-to-end regression & parity tests covering all v0.3.0 re-audit remediations."""

from __future__ import annotations

import importlib.util
import io
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from benchmarks.benchmark_vsl import run_benchmark
from vsl import __version__
from vsl.adapters import export_vir_to_kine_ir, load_kine_tracks, verify_kine_build_hash
from vsl.cli import main as cli_main
from vsl.diagnostics import DiagnosticBag
from vsl.formatter import format_source
from vsl.lsp import VslLanguageServer
from vsl.package import pack_vpack, verify_and_unpack_vpack
from vsl.patch import apply_patch_text, sha256_text
from vsl.semantics import compile_file, compile_source
from vsl.studio_server import validate_studio_request_headers
from vsl.timeline import evaluate_frame_state

_HAS_RENDER_DEPS = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("PIL") is not None
)
_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
ROOT = Path(__file__).resolve().parent.parent


class TestCoreAuditRemediations(unittest.TestCase):
    def test_zero_dep_cli_commands_succeed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vsl_file = tmp / "sample.vsl"
            self.assertEqual(cli_main(["init", "--template", "title-card", "--out", str(vsl_file)]), 0)
            self.assertTrue(vsl_file.exists())
            self.assertEqual(cli_main(["check", str(vsl_file), "--json"]), 0)
            self.assertEqual(cli_main(["fmt", str(vsl_file), "--write"]), 0)
            self.assertEqual(cli_main(["compile", str(vsl_file), "--out", str(tmp / "sample.vir")]), 0)
            self.assertEqual(cli_main(["export-kine", str(vsl_file), "--out", str(tmp / "sample.kine.json")]), 0)
            self.assertEqual(cli_main(["doctor", "--json"]), 0)

    def test_symlink_escape_rejected_and_import_bundled_in_vpack(self) -> None:
        with tempfile.TemporaryDirectory() as outer_td, tempfile.TemporaryDirectory() as proj_td:
            secret = Path(outer_td) / "secret.gsl"
            secret.write_text("palette { ink: #123456; }", encoding="utf-8")

            proj = Path(proj_td)
            (proj / "escape.gsl").symlink_to(secret)

            bad_import_src = '@version 0.2;\n@import "escape.gsl" as esc;\nvideo v { size: 320px 180px; fps: 30; duration: 1s; scene s { start: 0s; duration: 1s; } }\n'
            _, diags = compile_source(bad_import_src, base_dir=proj)
            self.assertTrue(any(d.code == "VSL-SEC-003" for d in diags.items))

            bad_asset_src = '@version 0.2;\nvideo v { size: 320px 180px; fps: 30; duration: 1s; scene s { start: 0s; duration: 1s; image i { src: asset("escape.gsl"); at: 0px 0px; size: 100px 100px; } } }\n'
            _, diags2 = compile_source(bad_asset_src, base_dir=proj)
            self.assertTrue(any(d.code == "VSL-SEC-004" for d in diags2.items))

            # Legitimate @import must be locked into VIR assets (without host "resolved" path leak) and packed into .vpack
            (proj / "brand.gsl").write_text("palette { gold: #FFC860; }", encoding="utf-8")
            good_vsl = proj / "film.vsl"
            good_vsl.write_text(
                '@version 0.2;\n@import "brand.gsl" as brand;\nvideo v {\n  size: 320px 180px;\n  fps: 24;\n  duration: 1s;\n  working-color: srgb;\n  scene s {\n    start: 0s;\n    duration: 1s;\n    text t { content: "Hi"; at: 10px 10px; size: 200px 60px; font-family: "Noto Sans"; fill: brand.palette.gold; }\n  }\n  output master { format: webm; codec: vp9; color: srgb; }\n}\n',
                encoding="utf-8",
            )
            vir, g_diags = compile_file(good_vsl)
            self.assertFalse(g_diags.has_errors, g_diags.to_list())
            self.assertIn("brand.gsl", vir["assets"])
            self.assertNotIn("resolved", vir["assets"]["brand.gsl"])

            vpack_p = proj / "bundle.vpack"
            packed = pack_vpack(good_vsl, vpack_p)
            self.assertEqual(packed["manifest"]["colorProfile"], {"working": "srgb", "delivery": "srgb"})
            self.assertIn("Noto Sans", packed["manifest"]["fonts"])

            unpacked_dir = Path(outer_td) / "unpacked_clean"
            verify_and_unpack_vpack(vpack_p, unpacked_dir)
            vir2, u_diags = compile_file(unpacked_dir / "film.vsl")
            self.assertFalse(u_diags.has_errors, u_diags.to_list())
            self.assertEqual(vir2["scenes"][0]["nodes"][0]["properties"]["fill"]["hex"], "#FFC860")

    def test_studio_csrf_and_dns_rebinding_guards(self) -> None:
        ok, code, _ = validate_studio_request_headers(
            {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Origin": "http://127.0.0.1:8765"},
            method="POST",
        )
        self.assertTrue(ok)
        self.assertEqual(code, 200)

        # DNS rebinding Host rejected
        ok_dns, code_dns, _ = validate_studio_request_headers(
            {"Host": "rebind.attacker.example:8765", "Content-Type": "application/json"},
            method="POST",
        )
        self.assertFalse(ok_dns)
        self.assertEqual(code_dns, 403)

        # Simple form / text/plain preflight-bypass POST rejected
        ok_ct, code_ct, _ = validate_studio_request_headers(
            {"Host": "127.0.0.1:8765", "Content-Type": "text/plain"},
            method="POST",
        )
        self.assertFalse(ok_ct)
        self.assertEqual(code_ct, 415)

        # Cross-origin POST rejected
        ok_orig, code_orig, _ = validate_studio_request_headers(
            {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        self.assertFalse(ok_orig)
        self.assertEqual(code_orig, 403)

    def test_native_cubic_bezier_percent_units_scoped_tracks_and_additive_policy(self) -> None:
        src = """@version 0.2;

video demo {
  size: 1000px 500px;
  fps: 20;
  duration: 2s;
  policy: additive;

  scene main {
    start: 0s;
    duration: 2s;

    group left_col {
      at: 10% 20%;
      size: 40% 60%;
      rect card { at: 0% 0%; size: 50% 50%; fill: #FFC860; }
    }

    group right_col {
      at: 50% 20%;
      size: 40% 60%;
      rect card { at: 0% 0%; size: 100% 100%; fill: #388BFD; }
    }

    track left_col.card.opacity {
      key 0s: 0.2;
      key 1s: 0.4 ease(cubic-bezier(0.16, 1.0, 0.3, 1.0));
    }

    track left_col.card.opacity {
      key 0s: 0.1;
      key 1s: 0.35 ease(out-cubic);
    }

    track right_col.card.opacity {
      key 0s: 1.0;
      key 1s: 0.25;
    }
  }
}
"""
        formatted = format_source(src)
        self.assertIn("ease(cubic-bezier(0.16, 1.0, 0.3, 1.0))", formatted)
        self.assertEqual(formatted, format_source(formatted))

        vir, diags = compile_source(formatted, strict=True)
        self.assertFalse(diags.has_errors, diags.to_list())

        left_grp = vir["scenes"][0]["nodes"][0]
        self.assertEqual(left_grp["properties"]["at"], [100.0, 100.0])
        self.assertEqual(left_grp["properties"]["size"], [400.0, 300.0])
        # Child 50% x 50% inside 400x300 group -> 200x150
        self.assertEqual(left_grp["children"][0]["properties"]["size"], [200.0, 150.0])

        # At t=1s (frame 20), additive opacity on left_col/card = 0.4 + 0.35 = 0.75, while right_col/card = 0.25
        st = evaluate_frame_state(vir, 20)
        l_op = st["activeScenes"][0]["nodes"][0]["children"][0]["properties"]["opacity"]
        r_op = st["activeScenes"][0]["nodes"][1]["children"][0]["properties"]["opacity"]
        self.assertAlmostEqual(l_op, 0.75, places=5)
        self.assertAlmostEqual(r_op, 0.25, places=5)

        # Ambiguous unqualified track target must emit VSL-ANIM-008
        ambig = src.replace("track right_col.card.opacity", "track card.opacity")
        _, a_diags = compile_source(ambig, strict=True)
        self.assertTrue(any(d.code == "VSL-ANIM-008" for d in a_diags.items))

        # Percentage size on root video must be rejected
        _, pct_diags = compile_source("@version 0.1; video bad { size: 100% 100%; fps: 30; duration: 1s; scene s { start: 0s; duration: 1s; } }")
        self.assertTrue(any(d.code == "VSL-TYPE-007" for d in pct_diags.items))

    def test_kine_ir_build_hash_warning_and_multisegment_roundtrip(self) -> None:
        src = """@version 0.2;
video k_multi {
  size: 1080px 1920px;
  fps: 30;
  duration: 3s;
  scene s {
    start: 0s;
    duration: 3s;
    rect box { at: 0px 0px; size: 200px 200px; fill: #112233; }
    track box.opacity {
      key 0s: 0;
      key 1s: 0.8 ease(in-quad);
      key 3s: 0.2 ease(out-expo);
    }
    track box.fill {
      key 0s: #112233;
      key 2s: #FFC860 ease(out-cubic);
    }
  }
}
"""
        vir, diags = compile_source(src, strict=True)
        self.assertFalse(diags.has_errors, diags.to_list())
        kine_ir = export_vir_to_kine_ir(vir)
        self.assertTrue(verify_kine_build_hash(kine_ir))
        # 2 segment effects for opacity + 1 effect for fill = 3 effects
        self.assertEqual(len(kine_ir["scenes"][0]["effects"]), 3)

        with tempfile.TemporaryDirectory() as td:
            kp = Path(td) / "multi.kine.ir.json"
            kp.write_text(json.dumps(kine_ir), encoding="utf-8")
            d_ok = DiagnosticBag()
            chans = load_kine_tracks(kp, "box", d_ok)
            self.assertEqual(len(d_ok.items), 0)
            op_ch = next(c for c in chans if c["property"] == "opacity")
            fill_ch = next(c for c in chans if c["property"] == "fill")
            self.assertEqual(len(op_ch["keys"]), 3)
            self.assertTrue(op_ch["keys"][1]["easing"].startswith("cubic-bezier("))
            self.assertTrue(op_ch["keys"][2]["easing"].startswith("cubic-bezier("))
            self.assertEqual(fill_ch["keys"][1]["value"]["kind"], "color")
            self.assertEqual(fill_ch["keys"][1]["value"]["hex"], "#FFC860")

            # Tamper buildHash -> must emit VSL-ADAPT-005 warning
            kine_ir["buildHash"] = "f" * 64
            kp.write_text(json.dumps(kine_ir), encoding="utf-8")
            d_bad = DiagnosticBag()
            load_kine_tracks(kp, "box", d_bad)
            self.assertTrue(any(d.code == "VSL-ADAPT-005" for d in d_bad.items))

    def test_patch_frame_unit_matching_and_lsp_hover(self) -> None:
        src = """@version 0.1;
video v {
  size: 640px 360px;
  fps: 24;
  duration: 2s;
  scene s {
    start: 0s;
    duration: 2s;
    group g {
      rect r { at: 0px 0px; size: 100px 100px; fill: white; }
    }
    track g.r.opacity {
      key 0s: 0;
      key 12f: 1 ease(out-cubic);
    }
  }
}
"""
        # 12f at 24fps == 0.5s == 500ms
        patch = {
            "expectedRevision": sha256_text(src),
            "operations": [
                {"op": "set-key", "target": "v/s/g.r.opacity", "time": "0.5s", "value": 0.65},
            ],
        }
        res = apply_patch_text(src, patch, dry_run=True)
        self.assertTrue(res["ok"], res)
        self.assertIn("key 12f: 0.65", res["source"])

        lsp = VslLanguageServer()
        init = lsp.handle_request({"id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["version"], __version__)
        lsp.documents["file:///demo.vsl"] = src
        hover = lsp.handle_request({
            "id": 2,
            "method": "textDocument/hover",
            "params": {"textDocument": {"uri": "file:///demo.vsl"}, "position": {"line": 1, "character": 2}},
        })
        self.assertIn("`video`", hover["result"]["contents"]["value"])

    def test_benchmark_four_scenarios_and_rust_parity(self) -> None:
        bench = run_benchmark()
        self.assertEqual(len(bench["scenarios"]), 4)
        self.assertTrue(all(s["compileOk"] for s in bench["scenarios"]))

        cargo = shutil.which("cargo")
        if not cargo:
            return
        sample = ROOT / "examples" / "ecosystem_golden" / "film.vsl"
        py_vir, diags = compile_file(sample, strict=True)
        self.assertFalse(diags.has_errors)
        proc = subprocess.run(
            [cargo, "run", "-q", "-p", "vsl-cli", "--", "compile", str(sample)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rs_vir = json.loads(proc.stdout)
        self.assertEqual(rs_vir["project"]["id"], py_vir["project"]["id"])
        self.assertEqual(rs_vir["project"]["width"], py_vir["project"]["width"])
        self.assertEqual(rs_vir["project"]["height"], py_vir["project"]["height"])
        self.assertEqual(rs_vir["project"]["fps"], py_vir["project"]["fps"])
        self.assertEqual(rs_vir["project"]["duration"]["num"], py_vir["project"]["duration"]["num"])
        self.assertEqual(rs_vir["project"]["duration"]["den"], py_vir["project"]["duration"]["den"])
        self.assertEqual(rs_vir["project"]["frameCount"], py_vir["project"]["frameCount"])
        self.assertEqual(len(rs_vir["scenes"]), len(py_vir["scenes"]))


@unittest.skipUnless(_HAS_RENDER_DEPS, "Pillow and numpy required for pixel/audio rendering tests")
class TestRenderAndAudioAuditRemediations(unittest.TestCase):
    def test_2d_rotation_scale_clip_bounds_and_targeted_scoped_masks(self) -> None:
        from vsl.render_cpu import CpuReferenceRenderer

        src = """@version 0.2;
video r2d {
  size: 200px 200px;
  fps: 30;
  duration: 1s;
  background: #000000;
  scene s {
    start: 0s;
    duration: 1s;
    background: #002000;

    group clipped_box {
      at: 20px 20px;
      size: 60px 60px;
      clip-content: bounds;
      rect overflow_rect { at: 0px 0px; size: 140px 140px; fill: #FF0000; }
    }

    rect target_a { at: 100px 20px; size: 80px 80px; fill: #0088FF; }
    rect untouched_b { at: 100px 110px; size: 80px 80px; fill: #FFAA00; rotation: 45deg; scale: 1.1; }
    mask only_a { target: target_a; at: 120px 40px; size: 40px 40px; }
  }
}
"""
        vir, diags = compile_source(src, strict=True)
        self.assertFalse(diags.has_errors, diags.to_list())
        img = CpuReferenceRenderer(vir).render_frame(0)

        # Inside clipped_box (40, 40) is red; outside clipped_box (90, 40) was clipped so shows scene dark-green background!
        self.assertGreater(img.getpixel((40, 40))[0], 200)
        self.assertEqual(img.getpixel((90, 40))[0], 0)
        self.assertGreater(img.getpixel((90, 40))[1], 20)

        # target_a is masked to [120..160, 40..80]: (140, 60) is blue, (105, 25) is masked out to scene green!
        self.assertGreater(img.getpixel((140, 60))[2], 200)
        self.assertEqual(img.getpixel((105, 25))[2], 0)
        self.assertGreater(img.getpixel((105, 25))[1], 20)

        # untouched_b at center (140, 150) is NOT affected by target_a's mask!
        self.assertGreater(img.getpixel((140, 150))[0], 200)

    def test_malformed_glb_oob_indices_rejected_safely_and_3d_transforms(self) -> None:
        import numpy as np
        from vsl.adapter_3d import load_glb_mesh
        from vsl.render_cpu import CpuReferenceRenderer

        with tempfile.TemporaryDirectory() as td:
            bad_glb = Path(td) / "oob.glb"
            verts = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32).tobytes()
            # Out-of-bounds vertex index 9999!
            indices = np.array([0, 1, 9999], dtype=np.uint16).tobytes() + b"\x00\x00"
            bin_raw = verts + indices
            gltf = {
                "asset": {"version": "2.0"},
                "buffers": [{"byteLength": len(bin_raw)}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": 0, "byteLength": len(verts)},
                    {"buffer": 0, "byteOffset": len(verts), "byteLength": 6},
                ],
                "accessors": [
                    {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                    {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
                ],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
            }
            jb = json.dumps(gltf).encode("utf-8")
            jb += b" " * ((4 - len(jb) % 4) % 4)
            hdr = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb) + 8 + len(bin_raw))
            bad_glb.write_bytes(hdr + struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bin_raw), 0x004E4942) + bin_raw)

            self.assertIsNone(load_glb_mesh(bad_glb))

            # Scene referencing bad_glb must degrade gracefully to proxy cube with VSL-3D-001 diagnostic + material color + rotation
            src3d = """@version 0.3;
video v3 {
  size: 160px 120px;
  fps: 24;
  duration: 1s;
  scene s {
    start: 0s;
    duration: 1s;
    space: world-3d;
    material gold_mat { color: #FFC860; opacity: 0.9; }
    model box { src: asset("oob.glb"); position: vec3(0m, 0m, 0m); rotation: vec3(0deg, 35deg, 0deg); scale: 1.2; material: gold_mat; }
    light fill_amb { kind: ambient; intensity: 0.3; color: #FFFFFF; }
    light key_pt { kind: point; position: vec3(2m, 3m, 4m); intensity: 1.5; color: #FFFFFF; }
  }
}
"""
            vir, diags = compile_source(src3d, base_dir=Path(td), strict=True)
            self.assertFalse(diags.has_errors, diags.to_list())
            r_diags = DiagnosticBag()
            img = CpuReferenceRenderer(vir, base_dir=Path(td), diags=r_diags).render_frame(0)
            self.assertEqual(img.size, (160, 120))
            self.assertTrue(any(d.code == "VSL-3D-001" for d in r_diags.items))

    def test_bs1770_k_weighted_lufs_and_normalization(self) -> None:
        import numpy as np
        import wave
        from vsl.audio import analyze_loudness_samples, mix_audio_tracks

        sr = 48000
        t = np.linspace(0.0, 1.0, sr, endpoint=False)
        # Same amplitude (0.2): 2.5 kHz gets boosted by BS.1770 Stage-1 +4dB shelf vs 60 Hz attenuated by RLB high-pass!
        low_60 = np.stack([0.2 * np.sin(2 * math.pi * 60.0 * t)] * 2, axis=-1).astype(np.float32)
        high_2500 = np.stack([0.2 * np.sin(2 * math.pi * 2500.0 * t)] * 2, axis=-1).astype(np.float32)
        rep_low = analyze_loudness_samples(low_60, sample_rate=sr)
        rep_high = analyze_loudness_samples(high_2500, sample_rate=sr)
        self.assertGreater(rep_high["integratedLufs"], rep_low["integratedLufs"] + 3.0)

        # Normalization to target-lufs: -16 LUFS via output block property
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "tone.wav"
            pcm = (high_2500 * 32767.0).astype(np.int16)
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

            src = """@version 0.2;
video aud {
  size: 160px 90px;
  fps: 30;
  duration: 1s;
  scene s { start: 0s; duration: 1s; }
  audio a1 { src: asset("tone.wav"); start: 0s; duration: 1s; gain: 0.5; }
  output master { format: mp4; codec: h264; audio-rate: 48000Hz; target-lufs: -16; }
}
"""
            vir, diags = compile_source(src, base_dir=Path(td), strict=True)
            self.assertFalse(diags.has_errors, diags.to_list())
            info = mix_audio_tracks(vir, Path(td), Path(td) / "out.wav")
            self.assertIsNotNone(info)
            self.assertTrue(info["normalized"])
            self.assertAlmostEqual(info["integratedLufs"], -16.0, delta=0.35)

    @unittest.skipUnless(_HAS_FFMPEG, "ffmpeg and ffprobe required for persistent streaming footage test")
    def test_persistent_footage_streaming_and_post_encode_av_sync(self) -> None:
        from PIL import Image
        from vsl.encode import encode_sequence
        from vsl.footage import FootageDecoder

        with tempfile.TemporaryDirectory() as td:
            fdir = Path(td) / "frames"
            fdir.mkdir()
            for i in range(12):
                Image.new("RGBA", (64, 64), (i * 20, 100, 180, 255)).save(fdir / f"frame_{i:06d}.png")
            mp4 = Path(td) / "clip.mp4"
            enc = encode_sequence(fdir, mp4, fps_num=12, fps_den=1, fmt="mp4", expected_duration_s=1.0)
            self.assertIn("avSync", enc)
            self.assertTrue(enc["avSync"]["ok"])

            dec = FootageDecoder()
            try:
                from fractions import Fraction

                f0 = dec.decode_frame(mp4, Fraction(0, 12))
                self.assertIsNotNone(f0)
                # Stream pipe must remain open for sequential frame reads
                self.assertEqual(len(dec._streams), 1)
                f1 = dec.decode_frame(mp4, Fraction(1, 12))
                f2 = dec.decode_frame(mp4, Fraction(2, 12))
                self.assertIsNotNone(f1)
                self.assertIsNotNone(f2)
                self.assertEqual(len(dec._streams), 1)
            finally:
                dec.close()
                self.assertEqual(len(dec._streams), 0)


if __name__ == "__main__":
    unittest.main()
