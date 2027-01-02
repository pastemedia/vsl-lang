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
from PIL import Image

from .diagnostics import DiagnosticBag
from .security import resolve_under_root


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


def _euler_xyz_matrix(rx_deg: float, ry_deg: float, rz_deg: float) -> np.ndarray:
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
    rot_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    rot_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return rot_z @ rot_y @ rot_x


def _load_glb_mesh_info(glb_path: Path) -> Optional[Tuple[np.ndarray, np.ndarray, bool]]:
    """Safely parse (vertices, triangles, double_sided) from a binary glTF 2.0 (.glb) file with full bounds checks."""
    if not glb_path.exists() or not glb_path.is_file():
        return None
    try:
        data = glb_path.read_bytes()
    except OSError:
        return None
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
                parsed = json.loads(chunk_data.decode("utf-8"))
                if isinstance(parsed, dict):
                    gltf_json = parsed
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
        elif chunk_type == 0x004E4942:  # BIN
            bin_chunk = chunk_data

    if not gltf_json or not bin_chunk:
        return None

    try:
        meshes = gltf_json.get("meshes", [])
        if not isinstance(meshes, list) or not meshes:
            return None
        prims = meshes[0].get("primitives", [])
        if not isinstance(prims, list) or not prims:
            return None
        prim = prims[0]
        accessors = gltf_json["accessors"]
        views = gltf_json["bufferViews"]

        pos_idx = int(prim["attributes"]["POSITION"])
        pos_acc = accessors[pos_idx]
        if int(pos_acc.get("componentType", 5126)) != 5126 or pos_acc.get("type", "VEC3") != "VEC3":
            return None
        pos_view = views[int(pos_acc["bufferView"])]
        pos_off = int(pos_view.get("byteOffset", 0)) + int(pos_acc.get("byteOffset", 0))
        pos_stride = int(pos_view.get("byteStride", 12)) or 12
        pos_count = int(pos_acc["count"])
        if pos_count <= 0 or pos_stride < 12 or pos_off < 0:
            return None
        needed_pos_bytes = (pos_count - 1) * pos_stride + 12
        if pos_off + needed_pos_bytes > len(bin_chunk):
            return None
        if pos_stride == 12:
            verts = np.frombuffer(bin_chunk, dtype="<f4", count=pos_count * 3, offset=pos_off).reshape(-1, 3)
        else:
            verts_list = [
                struct.unpack_from("<fff", bin_chunk, pos_off + i * pos_stride)
                for i in range(pos_count)
            ]
            verts = np.array(verts_list, dtype=np.float32)

        if "indices" in prim:
            idx_acc = accessors[int(prim["indices"])]
            idx_view = views[int(idx_acc["bufferView"])]
            idx_off = int(idx_view.get("byteOffset", 0)) + int(idx_acc.get("byteOffset", 0))
            ctype = int(idx_acc["componentType"])
            if ctype == 5123:
                dtype: Any = "<u2"
            elif ctype == 5125:
                dtype = "<u4"
            elif ctype == 5121:
                dtype = np.uint8
            else:
                return None
            idx_count = int(idx_acc["count"])
            elem_size = np.dtype(dtype).itemsize
            if idx_count <= 0 or idx_count % 3 != 0 or idx_off < 0 or idx_off + idx_count * elem_size > len(bin_chunk):
                return None
            tris = np.frombuffer(bin_chunk, dtype=dtype, count=idx_count, offset=idx_off).astype(np.int32).reshape(-1, 3)
        else:
            if len(verts) == 0 or len(verts) % 3 != 0:
                return None
            tris = np.arange(len(verts), dtype=np.int32).reshape(-1, 3)

        # Critical bounds check: reject any out-of-range triangle vertex index
        if tris.size == 0 or int(np.min(tris)) < 0 or int(np.max(tris)) >= len(verts):
            return None

        double_sided = False
        materials = gltf_json.get("materials")
        mat_idx = prim.get("material")
        if isinstance(materials, list) and isinstance(mat_idx, int) and 0 <= mat_idx < len(materials):
            double_sided = bool(materials[mat_idx].get("doubleSided", False))
        elif len(tris) < 4:
            # Open single-polygon meshes without an explicit material default to double-sided
            double_sided = True

        return verts.astype(np.float64), tris, double_sided
    except (KeyError, IndexError, TypeError, ValueError, struct.error):
        return None


def load_glb_mesh(glb_path: Path) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """Parse vertices (Nx3 float64) and triangle indices (Mx3 int32) from a binary glTF 2.0 (.glb) file."""
    info = _load_glb_mesh_info(glb_path)
    if info is None:
        return None
    return info[0], info[1]


def make_unit_cube(scale: Tuple[float, float, float] = (1.0, 1.0, 1.0)) -> Tuple[np.ndarray, np.ndarray]:
    """Build a right-handed unit cube with outward counter-clockwise face winding."""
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
        [4, 5, 6], [4, 6, 7],  # +Z front
        [1, 0, 3], [1, 3, 2],  # -Z back
        [5, 1, 2], [5, 2, 6],  # +X right
        [0, 4, 7], [0, 7, 3],  # -X left
        [7, 6, 2], [7, 2, 3],  # +Y top
        [0, 1, 5], [0, 5, 4],  # -Y bottom
    ], dtype=np.int32)
    return v, f


def _vec3_to_np(v: Any, default: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> np.ndarray:
    if isinstance(v, dict) and v.get("kind") == "vec3":
        return np.array([float(v["x"]), float(v["y"]), float(v["z"])], dtype=np.float64)
    if isinstance(v, (list, tuple)) and len(v) == 3:
        return np.array([float(v[0]), float(v[1]), float(v[2])], dtype=np.float64)
    return np.array(default, dtype=np.float64)


def _scale_to_np(v: Any) -> np.ndarray:
    if isinstance(v, dict) and v.get("kind") == "vec3":
        return np.array([float(v["x"]), float(v["y"]), float(v["z"])], dtype=np.float64)
    if isinstance(v, (list, tuple)) and len(v) == 2:
        return np.array([float(v[0]), float(v[1]), float(v[0])], dtype=np.float64)
    if isinstance(v, (int, float)):
        s = float(v)
        return np.array([s, s, s], dtype=np.float64)
    return np.array([1.0, 1.0, 1.0], dtype=np.float64)


def _rot_to_matrix(v: Any) -> np.ndarray:
    if isinstance(v, dict) and v.get("kind") == "vec3":
        return _euler_xyz_matrix(float(v["x"]), float(v["y"]), float(v["z"]))
    if isinstance(v, (int, float)) and abs(float(v)) > 1e-6:
        return _euler_xyz_matrix(0.0, float(v), 0.0)
    return np.eye(3, dtype=np.float64)


def render_world3d_pass(
    scene: Dict[str, Any],
    w: int,
    h: int,
    base_dir: Path,
    diags: Optional[DiagnosticBag] = None,
) -> Image.Image:
    """Render all 3D models in a `space: world-3d` scene using active camera, lights, and per-pixel z-buffer."""
    nodes = scene.get("nodes", [])
    by_name = {n["name"]: n for n in nodes}
    materials_by_name = {n["name"]: n["properties"] for n in nodes if n.get("kind") == "material"}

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

    # Collect scene lights (directional, ambient, point)
    dir_lights: List[Tuple[np.ndarray, np.ndarray, float]] = []
    point_lights: List[Tuple[np.ndarray, np.ndarray, float]] = []
    ambient_lin = np.array([0.18, 0.18, 0.18], dtype=np.float64)
    found_any_light = False

    for n in nodes:
        if n["kind"] != "light":
            continue
        found_any_light = True
        lp = n["properties"]
        lkind = str(lp.get("kind", "directional"))
        c = lp.get("color")
        lcol = np.array([c["r"], c["g"], c["b"]], dtype=np.float64) if isinstance(c, dict) and c.get("kind") == "color" else np.array([1.0, 0.96, 0.9], dtype=np.float64)
        lcol_lin = np.power(np.clip(lcol, 0.0, 1.0), 2.2)
        lint = float(lp.get("intensity", 1.0))
        if lkind == "ambient":
            ambient_lin = ambient_lin + lcol_lin * lint
        elif lkind == "point":
            lpos = _vec3_to_np(lp.get("position"), (0.0, 3.0, 3.0))
            point_lights.append((lpos, lcol_lin, lint))
        else:
            if lkind == "spot" and diags is not None:
                diags.warning("VSL-3D-003", f"Spot light '{n.get('id')}' approximated as directional light on software 3D backend.", related_target=n.get("id"))
            rot = _vec3_to_np(lp.get("rotation"), (30.0, 25.0, 0.0))
            rx, ry = math.radians(rot[0]), math.radians(rot[1])
            ldir = _normalize(np.array([math.sin(ry) * math.cos(rx), math.sin(rx) + 0.4, math.cos(ry) * math.cos(rx)]))
            dir_lights.append((ldir, lcol_lin, lint))

    if not found_any_light:
        default_dir = _normalize(np.array([0.4, 0.8, 0.5], dtype=np.float64))
        default_col_lin = np.power(np.array([1.0, 0.96, 0.9], dtype=np.float64), 2.2)
        dir_lights.append((default_dir, default_col_lin, 1.0))

    view = _look_at(eye, target)
    proj = _perspective(focal_mm, sensor_mm, w / max(1.0, float(h)), near, far)
    vp = proj @ view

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
        *,
        cull_backfaces: bool,
    ) -> None:
        x0, y0, z0 = p0
        x1, y1, z1 = p1
        x2, y2, z2 = p2
        area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        # In Y-down screen space, right-handed CCW front faces have negative signed area
        if cull_backfaces:
            if area >= -1e-6:
                return
        elif abs(area) < 1e-6:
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
        in_frustum = inside & (z_interp >= -1.0) & (z_interp <= 1.0)
        sub_z = z_buf[min_y : max_y + 1, min_x : max_x + 1]
        closer = in_frustum & (z_interp < sub_z)
        if not np.any(closer):
            return
        alpha_u8 = rgba[3]
        sub_c = color_buf[min_y : max_y + 1, min_x : max_x + 1]
        if alpha_u8 >= 255:
            sub_z[closer] = z_interp[closer]
            sub_c[closer] = rgba
        elif alpha_u8 > 0:
            af = alpha_u8 / 255.0
            src_rgb = np.array(rgba[:3], dtype=np.float32)
            dst_px = sub_c[closer].astype(np.float32)
            out_rgb = np.clip(np.rint(src_rgb * af + dst_px[:, :3] * (1.0 - af)), 0, 255).astype(np.uint8)
            out_a = np.clip(np.rint(alpha_u8 + dst_px[:, 3] * (1.0 - af)), 0, 255).astype(np.uint8)
            sub_c[closer] = np.column_stack([out_rgb, out_a])

    model_idx = 0
    for n in nodes:
        if n["kind"] != "model":
            continue
        mp = n["properties"]
        if mp.get("clip") and diags is not None:
            diags.warning(
                "VSL-3D-003",
                f"Skeletal animation clip {mp['clip']!r} on '{n.get('id')}' requires an external 3D backend; rendering static bind pose.",
                related_target=n.get("id"),
            )
        pos = _vec3_to_np(mp.get("position"), (0.0, 0.0, 0.0))
        scale_vec = _scale_to_np(mp.get("scale", 1.0))
        rot_mat = _rot_to_matrix(mp.get("rotation", 0.0))
        opacity = max(0.0, min(1.0, float(mp.get("opacity", 1.0))))
        if opacity <= 0.0:
            model_idx += 1
            continue

        # Resolve base color & opacity from material reference or explicit model color
        base_rgb = palette[model_idx % len(palette)]
        mat_ref = mp.get("material")
        if isinstance(mat_ref, dict) and mat_ref.get("path") in materials_by_name:
            mat_p = materials_by_name[mat_ref["path"]]
            mc = mat_p.get("color")
            if isinstance(mc, dict) and mc.get("kind") == "color":
                base_rgb = np.array([mc["r"], mc["g"], mc["b"]], dtype=np.float64)
            opacity *= max(0.0, min(1.0, float(mat_p.get("opacity", 1.0))))
        mc_direct = mp.get("color")
        if isinstance(mc_direct, dict) and mc_direct.get("kind") == "color":
            base_rgb = np.array([mc_direct["r"], mc_direct["g"], mc_direct["b"]], dtype=np.float64)

        src = mp.get("src")
        mesh_info = None
        if isinstance(src, dict) and src.get("path"):
            try:
                glb_path = resolve_under_root(base_dir, src["path"])
                mesh_info = _load_glb_mesh_info(glb_path)
            except ValueError as exc:
                if diags is not None:
                    diags.warning("VSL-3D-002", f"Unsafe 3D model path rejected: {exc}", related_target=n.get("id"))
        if mesh_info is None:
            if diags is not None:
                diags.warning(
                    "VSL-3D-001",
                    f"Model '{n.get('id', n.get('name'))}' missing or unreadable; rendering deterministic proxy box.",
                    related_target=n.get("id"),
                )
            proxy_scale = (2.4, 1.4, 2.4) if model_idx == 0 else (0.7, 1.7, 0.7)
            pv, pt = make_unit_cube(proxy_scale)
            mesh_info = (pv, pt, False)

        verts, tris, double_sided = mesh_info
        world_verts = ((verts * scale_vec) @ rot_mat.T) + pos
        base_col_lin = np.power(np.clip(base_rgb, 0.0, 1.0), 2.2)
        alpha_u8 = int(round(opacity * 255.0))
        model_idx += 1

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
            area_screen = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
            if not double_sided and area_screen >= -1e-6:
                continue

            e1 = world_verts[i1] - world_verts[i0]
            e2 = world_verts[i2] - world_verts[i0]
            normal = _normalize(np.cross(e1, e2))
            if double_sided and area_screen > 0.0:
                normal = -normal

            illum_lin = ambient_lin.copy()
            for ldir, lcol_lin, lint in dir_lights:
                ndotl = max(0.0, float(np.dot(normal, ldir)))
                illum_lin = illum_lin + lcol_lin * (0.82 * ndotl * lint)
            if point_lights:
                centroid = (world_verts[i0] + world_verts[i1] + world_verts[i2]) / 3.0
                for lpos, lcol_lin, lint in point_lights:
                    to_l = lpos - centroid
                    dist_sq = max(0.25, float(np.dot(to_l, to_l)))
                    ndotl = max(0.0, float(np.dot(normal, _normalize(to_l))))
                    illum_lin = illum_lin + lcol_lin * (ndotl * lint / (1.0 + 0.15 * dist_sq))

            shade_lin = np.clip(base_col_lin * illum_lin, 0.0, 1.0)
            shade_srgb = np.power(shade_lin, 1.0 / 2.2)
            rgba = (
                int(round(shade_srgb[0] * 255)),
                int(round(shade_srgb[1] * 255)),
                int(round(shade_srgb[2] * 255)),
                alpha_u8,
            )
            _rasterize_tri(p0, p1, p2, rgba, cull_backfaces=not double_sided)

    return Image.fromarray(color_buf, mode="RGBA")
