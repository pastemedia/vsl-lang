"""VSL v0.2.0 & v0.3 conformance tests: footage clip, Cairo paths, masks, grades, transitions, 2.5D parallax, and 3D glTF."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
from PIL import Image

from vsl.adapter_3d import load_glb_mesh
from vsl.encode import encode_sequence
from vsl.render_cpu import CpuReferenceRenderer
from vsl.semantics import compile_file, compile_source


def _write_minimal_glb(path: Path) -> None:
    """Create a valid minimal binary glTF 2.0 (.glb) single-triangle file."""
    verts = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32).tobytes()
    indices = np.array([0, 1, 2], dtype=np.uint16).tobytes()
    # Pad BIN to 4-byte boundary
    bin_raw = verts + indices
    while len(bin_raw) % 4 != 0:
        bin_raw += b"\x00"

    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_raw)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(verts)},
            {"buffer": 0, "byteOffset": len(verts), "byteLength": len(indices)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
    }
    json_bytes = json.dumps(gltf).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_raw)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    j_chunk = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    b_chunk = struct.pack("<II", len(bin_raw), 0x004E4942) + bin_raw
    path.write_bytes(header + j_chunk + b_chunk)


class VslV02ConformanceTests(unittest.TestCase):
    def test_01_cairo_vector_path_and_mask(self) -> None:
        src = """@version 0.2;
video vec_test {
  size: 200px 200px;
  fps: 30;
  duration: 1s;
  background: #000000;
  scene s {
    start: 0s;
    duration: 1s;
    path tri {
      at: 0px 0px;
      d: "M 100 20 L 180 180 L 20 180 Z";
      fill: #FF4040;
      stroke: #FFFFFF;
      stroke-width: 4px;
    }
    mask window {
      at: 50px 50px;
      size: 100px 100px;
      radius: 16px;
    }
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        img = CpuReferenceRenderer(vir).render_frame(0)
        # Center pixel inside triangle & inside mask should be red
        r, g, b, a = img.getpixel((100, 120))
        self.assertGreater(r, 200)
        self.assertLess(g, 100)
        # Corner outside mask should be masked to background/black
        self.assertEqual(img.getpixel((10, 10))[0], 0)

    def test_02_color_adjustment_presets(self) -> None:
        src = """@version 0.2;
video grade_test {
  size: 100px 100px;
  fps: 30;
  duration: 1s;
  scene s {
    start: 0s;
    duration: 1s;
    rect swatch { at: 0px 0px; size: 100px 100px; fill: #FF3030; }
    adjustment noir_grade { preset: noir; opacity: 1; }
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        img = CpuReferenceRenderer(vir).render_frame(0)
        r, g, b, _ = img.getpixel((50, 50))
        # Noir desaturates red swatch so R == G == B
        self.assertAlmostEqual(r, g, delta=2)
        self.assertAlmostEqual(g, b, delta=2)

    def test_03_transition_wipe_left_and_parallax(self) -> None:
        src = """@version 0.2;
video tr_test {
  size: 200px 100px;
  fps: 30;
  duration: 2s;
  scene a {
    start: 0s;
    duration: 1.5s;
    space: parallax-2.5d;
    camera cam { at: 0px 0px; }
    plane bg {
      depth: 0.5;
      rect r { at: 0px 0px; size: 200px 100px; fill: #1040AA; }
    }
    track cam.at { key 0s: 0px 0px; key 1s: 20px 0px; }
  }
  scene b {
    start: 0.5s;
    duration: 1.5s;
    rect r2 { at: 0px 0px; size: 200px 100px; fill: #E0A020; }
  }
  transition w {
    kind: wipe-left;
    from: a;
    to: b;
    start: 0.5s;
    duration: 1s;
  }
}"""
        vir, diags = compile_source(src)
        self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
        r = CpuReferenceRenderer(vir)
        # At t=1.0s (frame 30), wipe-left is 50%: left half is scene b (gold), right half is scene a (blue)
        mid = r.render_frame(30)
        left_px = mid.getpixel((25, 50))
        right_px = mid.getpixel((140, 50))
        self.assertGreater(left_px[0], 180)   # gold R
        self.assertGreater(right_px[2], 140)  # blue B

    def test_04_footage_clip_decoding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fdir = td / "src_frames"
            fdir.mkdir()
            for i in range(15):
                c = (20, 180, 60, 255) if i < 8 else (200, 40, 200, 255)
                Image.new("RGBA", (64, 64), c).save(fdir / f"frame_{i:06d}.png")
            mp4 = td / "src.mp4"
            encode_sequence(fdir, mp4, fps_num=15, fps_den=1, fmt="mp4")

            vsl_p = td / "comp.vsl"
            vsl_p.write_text("""@version 0.2;
video comp {
  size: 128px 64px;
  fps: 15;
  duration: 1s;
  scene s {
    start: 0s;
    duration: 1s;
    clip bg {
      src: asset("src.mp4");
      at: 0px 0px;
      size: 128px 64px;
      fit: fill;
      start: 0s;
      trim-start: 0s;
      rate: 1;
    }
  }
}""", encoding="utf-8")
            vir, diags = compile_file(vsl_p)
            self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
            r = CpuReferenceRenderer(vir, base_dir=td)
            f0 = r.render_frame(0)
            self.assertGreater(f0.getpixel((64, 32))[1], 140)  # green

    def test_05_world3d_glb_loading_and_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            glb = td / "tri.glb"
            _write_minimal_glb(glb)
            mesh = load_glb_mesh(glb)
            self.assertIsNotNone(mesh)
            verts, tris = mesh  # type: ignore[misc]
            self.assertEqual(verts.shape, (3, 3))
            self.assertEqual(tris.shape, (1, 3))

            vsl_p = td / "scene3d.vsl"
            vsl_p.write_text("""@version 0.3;
video d3 {
  size: 320px 180px;
  fps: 24;
  duration: 2s;
  background: #0D1117;
  scene hill {
    start: 0s;
    duration: 2s;
    space: world-3d;
    model hero { src: asset("tri.glb"); position: vec3(0m, 0m, 0m); }
    camera main {
      position: vec3(0m, 0.8m, 4m);
      target: hero;
      focal-length: 35mm;
      sensor-width: 36mm;
      near: 0.05m;
      far: 100m;
    }
    light sun { kind: directional; rotation: vec3(30deg, 25deg, 0deg); intensity: 1.2; color: #FFD4A0; }
    track main.position { key 0s: vec3(0m, 0.8m, 4m); key 2s: vec3(0m, 0.8m, 2m) ease(in-out-cubic); }
    active-camera: main;
  }
}""", encoding="utf-8")
            vir, diags = compile_file(vsl_p)
            self.assertFalse(diags.has_errors, [d.format_human() for d in diags.items])
            r = CpuReferenceRenderer(vir, base_dir=td)
            f0 = r.render_frame(0)
            f47 = r.render_frame(47)
            # Dolly forward must visibly change the projected frame
            self.assertNotEqual(r.frame_hash(f0), r.frame_hash(f47))


if __name__ == "__main__":
    unittest.main()
