"""Deterministic software 3D projection adapter for VSL v0.3 (`world-3d`, glTF/GLB).

Coordinate convention (Spec §4.3):
- Right-handed world space, Y up, camera looks along local -Z.
- Perspective projection driven by `focal-length` and `sensor-width` (mm).
- Supports binary glTF 2.0 (.glb) POSITION + INDICES mesh extraction plus
  procedural fallback geometry when a placeholder asset path is referenced.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import struct
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .diagnostics import DiagnosticBag
from .security import resolve_under_root
from .types import Color


def _normalize(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-8 else v


def _look_at(eye: np.ndarray, target: np.ndarray, up: np.ndarray = np.array([0.0, 1.0, 0.0])) -> np.ndarray:
    """Right-handed OpenGL/VSL view matrix (camera looks along -Z)."""
    f = _normalize(target - eye)
    r = _normalize(np.cross(f, up))
    if np.linalg.norm(r) < 1e-6:
        r = np.array([1.0, 0.0, 0.0])
    u = np.cross(r, f)
    m = np.eye(4, dtype=np.float64)
    m[0, :3] = r
    m[1, :3] = u
    m[2, :3] = -f
    m[0, 3] = -np.dot(r, eye)
    m[1, 3] = -np.dot(u, eye)
    m[2, 3] = np.dot(f, eye)
    return m


def _perspective(focal_mm: float, sensor_w_mm: float, aspect: float, near: float, far: float) -> np.ndarray:
    fov_x = 2.0 * math.atan(sensor_w_mm / (2.0 * max(1.0, focal_mm)))
    f_x = 1.0 / math.tan(fov_x / 2.0)
    f_y = f_x * aspect
    m = np.zeros((4, 4), dtype=np.float64)
    m[0, 0] = f_x
    m[1, 1] = f_y
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def load_glb_mesh(glb_path: Path) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """Parse vertices (Nx3 float32) and triangle indices (Mx3 int32) from a binary glTF 2.0 (.glb) file."""
    if not glb_path.exists():
        return None
    data = glb_path.read_bytes()
    if len(data) < 20 or data[:4] != b"glTF":
        return None
    _version, _total_len = struct.unpack_from("<II", data, 4)
    offset = 12
    gltf_json: Optional[Dict[str, Any]] = None
    bin_chunk = b""

    while offset + 8 <= len(data):
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + chunk_len > len(data):
            return None
        chunk_data = data[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A:  # JSON
            try:
                gltf_json = json.loads(chunk_data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
        elif chunk_type == 0x004E4942:  # BIN
            bin_chunk = chunk_data

    if not gltf_json or not bin_chunk:
        return None

    meshes = gltf_json.get("meshes", [])
    if not meshes:
        return None
    prim = meshes[0]["primitives"][0]
    accessors = gltf_json["accessors"]
    views = gltf_json["bufferViews"]

    pos_acc = accessors[prim["attributes"]["POSITION"]]
    pos_view = views[pos_acc["bufferView"]]
    pos_off = int(pos_view.get("byteOffset", 0)) + int(pos_acc.get("byteOffset", 0))
    pos_count = int(pos_acc["count"])
    if pos_off < 0 or pos_off + pos_count * 12 > len(bin_chunk):
        return None
    verts = np.frombuffer(bin_chunk, dtype=np.float32, count=pos_count * 3, offset=pos_off).reshape(-1, 3)

    if "indices" in prim:
        idx_acc = accessors[prim["indices"]]
        idx_view = views[idx_acc["bufferView"]]
        idx_off = int(idx_view.get("byteOffset", 0)) + int(idx_acc.get("byteOffset", 0))
        ctype = int(idx_acc["componentType"])
        dtype = np.uint16 if ctype == 5123 else (np.uint32 if ctype == 5125 else np.uint8)
        idx_count = int(idx_acc["count"])
        elem_size = np.dtype(dtype).itemsize
        if idx_count % 3 != 0 or idx_off < 0 or idx_off + idx_count * elem_size > len(bin_chunk):
            return None
        tris = np.frombuffer(bin_chunk, dtype=dtype, count=idx_count, offset=idx_off).astype(np.int32).reshape(-1, 3)
    else:
        if len(verts) % 3 != 0:
            return None
        tris = np.arange(len(verts), dtype=np.int32).reshape(-1, 3)

    return verts.astype(np.float64), tris


def make_unit_cube(scale: Tuple[float, float, float] = (1.0, 1.0, 1.0)) -> Tuple[np.ndarray, np.ndarray]:
    sx, sy, sz = scale
    v = np.array([
        [-0.5 * sx, 0.0, -0.5 * sz],
        [ 0.5 * sx, 0.0, -0.5 * sz],
        [ 0.5 * sx,  sy, -0.5 * sz],
        [-0.5 * sx,  sy, -0.5 * sz],
        [-0.5 * sx, 0.0,  0.5 * sz],
        [ 0.5 * sx, 0.0,  0.5 * sz],
        [ 0.5 * sx,  sy,  0.5 * sz],
        [-0.5 * sx,  sy,  0.5 * sz],
    ], dtype=np.float64)
    f = np.array([
        [0, 1, 2], [0, 2, 3],
        [4, 6, 5], [4, 7, 6],
        [0, 4, 5], [0, 5, 1],
        [3, 2, 6], [3, 6, 7],
        [1, 5, 6], [1, 6, 2],
        [0, 3, 7], [0, 7, 4],
    ], dtype=np.int32)
    return v, f


def _vec3_to_np(v: Any, default: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> np.ndarray:
    if isinstance(v, dict) and v.get("kind") == "vec3":
        return np.array([float(v["x"]), float(v["y"]), float(v["z"])], dtype=np.float64)
    if isinstance(v, (list, tuple)) and len(v) == 3:
        return np.array([float(v[0]), float(v[1]), float(v[2])], dtype=np.float64)
    return np.array(default, dtype=np.float64)


def render_world3d_pass(
    scene: Dict[str, Any],
    w: int,
    h: int,
    base_dir: Path,
    diags: Optional[DiagnosticBag] = None,
) -> Image.Image:
    """Render all 3D models in a `space: world-3d` scene using active camera and directional light."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    nodes = scene.get("nodes", [])
    by_name = {n["name"]: n for n in nodes}

    # Find active camera
    cam_ref = scene["properties"].get("active-camera")
    cam_name = cam_ref.get("path") if isinstance(cam_ref, dict) else None
    cam = by_name.get(cam_name) if cam_name else next((n for n in nodes if n["kind"] == "camera"), None)

    eye = np.array([0.0, 1.6, 6.0], dtype=np.float64)
    target = np.array([0.0, 0.8, 0.0], dtype=np.float64)
    focal_mm, sensor_mm, near, far = 35.0, 36.0, 0.05, 200.0

    if cam:
        cp = cam["properties"]
        eye = _vec3_to_np(cp.get("position"), (0.0, 1.6, 6.0))
        t_ref = cp.get("target")
        if isinstance(t_ref, dict) and t_ref.get("path") in by_name:
            target = _vec3_to_np(by_name[t_ref["path"]]["properties"].get("position"), (0.0, 0.8, 0.0)) + np.array([0.0, 0.6, 0.0])
        focal_mm = float(cp.get("focal-length", 35.0))
        sensor_mm = float(cp.get("sensor-width", 36.0))
        near = float(cp.get("near", 0.05))
        far = float(cp.get("far", 200.0))

    # Find directional light
    light_dir = _normalize(np.array([0.4, 0.8, 0.5], dtype=np.float64))
    light_col = np.array([1.0, 0.96, 0.9], dtype=np.float64)
    light_int = 1.0
    for n in nodes:
        if n["kind"] == "light":
            lp = n["properties"]
            rot = _vec3_to_np(lp.get("rotation"), (30.0, 25.0, 0.0))
            rx, ry = math.radians(rot[0]), math.radians(rot[1])
            light_dir = _normalize(np.array([math.sin(ry) * math.cos(rx), math.sin(rx) + 0.4, math.cos(ry) * math.cos(rx)]))
            c = lp.get("color")
            if isinstance(c, dict) and c.get("kind") == "color":
                light_col = np.array([c["r"], c["g"], c["b"]], dtype=np.float64)
            light_int = float(lp.get("intensity", 1.0))
            break

    view = _look_at(eye, target)
    proj = _perspective(focal_mm, sensor_mm, w / max(1.0, float(h)), near, far)
    vp = proj @ view

    # Linearize light color before shading (IEC 61966-2-1 approximation)
    light_col_lin = np.power(np.clip(light_col, 0.0, 1.0), 2.2)

    # Per-pixel RGBA framebuffer and depth z-buffer (replaces painter's sort)
    color_buf = np.zeros((h, w, 4), dtype=np.uint8)
    z_buf = np.full((h, w), np.inf, dtype=np.float32)

    palette = [
        np.array([0.28, 0.56, 0.88]),
        np.array([0.92, 0.68, 0.28]),
        np.array([0.36, 0.78, 0.60]),
    ]

    def _rasterize_tri(
        p0: Tuple[float, float, float],
        p1: Tuple[float, float, float],
        p2: Tuple[float, float, float],
        rgba: Tuple[int, int, int, int],
    ) -> None:
        x0, y0, z0 = p0
        x1, y1, z1 = p1
        x2, y2, z2 = p2
        area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        # Backface culling / degenerate guard
        if abs(area) < 1e-6:
            return
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(w - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if min_x > max_x or min_y > max_y:
            return

        xs = np.arange(min_x, max_x + 1, dtype=np.float32) + 0.5
        ys = np.arange(min_y, max_y + 1, dtype=np.float32) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        inv_area = 1.0 / area
        w0 = ((x1 - gx) * (y2 - gy) - (y1 - gy) * (x2 - gx)) * inv_area
        w1 = ((x2 - gx) * (y0 - gy) - (y2 - gy) * (x0 - gx)) * inv_area
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0.0) & (w1 >= 0.0) & (w2 >= 0.0)
        if not np.any(inside):
            return
        z_interp = w0 * z0 + w1 * z1 + w2 * z2
        sub_z = z_buf[min_y : max_y + 1, min_x : max_x + 1]
        closer = inside & (z_interp < sub_z)
        if not np.any(closer):
            return
        sub_z[closer] = z_interp[closer]
        sub_c = color_buf[min_y : max_y + 1, min_x : max_x + 1]
        sub_c[closer] = rgba

    model_idx = 0
    for n in nodes:
        if n["kind"] != "model":
            continue
        mp = n["properties"]
        pos = _vec3_to_np(mp.get("position"), (0.0, 0.0, 0.0))
        src = mp.get("src")
        mesh = None
        if isinstance(src, dict) and src.get("path"):
            try:
                glb_path = resolve_under_root(base_dir, src["path"])
                mesh = load_glb_mesh(glb_path)
            except ValueError as exc:
                if diags is not None:
                    diags.warning("VSL-3D-002", f"Unsafe 3D model path rejected: {exc}", related_target=n.get("id"))
        if mesh is None:
            if diags is not None:
                diags.warning(
                    "VSL-3D-001",
                    f"Model '{n.get('id', n.get('name'))}' missing or unreadable; rendering deterministic proxy box.",
                    related_target=n.get("id"),
                )
            scale = (2.4, 1.4, 2.4) if model_idx == 0 else (0.7, 1.7, 0.7)
            mesh = make_unit_cube(scale)

        verts, tris = mesh
        world_verts = verts + pos
        base_col_lin = np.power(palette[model_idx % len(palette)], 2.2)
        model_idx += 1

        # Transform all vertices to clip space
        hom = np.hstack([world_verts, np.ones((len(world_verts), 1), dtype=np.float64)])
        clip = (vp @ hom.T).T

        for tri in tris:
            i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
            c0, c1, c2 = clip[i0], clip[i1], clip[i2]
            if c0[3] <= near or c1[3] <= near or c2[3] <= near:
                continue
            ndc0, ndc1, ndc2 = c0[:3] / c0[3], c1[:3] / c1[3], c2[:3] / c2[3]
            p0 = (float((ndc0[0] * 0.5 + 0.5) * w), float((0.5 - ndc0[1] * 0.5) * h), float(ndc0[2]))
            p1 = (float((ndc1[0] * 0.5 + 0.5) * w), float((0.5 - ndc1[1] * 0.5) * h), float(ndc1[2]))
            p2 = (float((ndc2[0] * 0.5 + 0.5) * w), float((0.5 - ndc2[1] * 0.5) * h), float(ndc2[2]))
            # Face normal & linear-space Lambertian shading
            e1 = world_verts[i1] - world_verts[i0]
            e2 = world_verts[i2] - world_verts[i0]
            normal = _normalize(np.cross(e1, e2))
            ndotl = max(0.0, float(np.dot(normal, light_dir)))
            shade_lin = np.clip(base_col_lin * (0.18 + 0.82 * ndotl * light_int) * light_col_lin, 0.0, 1.0)
            shade_srgb = np.power(shade_lin, 1.0 / 2.2)
            rgba = (int(round(shade_srgb[0] * 255)), int(round(shade_srgb[1] * 255)), int(round(shade_srgb[2] * 255)), 255)
            _rasterize_tri(p0, p1, p2, rgba)

    return Image.fromarray(color_buf, mode="RGBA")
