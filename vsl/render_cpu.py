"""Authoritative deterministic CPU 2D reference renderer (ADR-003) — v0.3.0.

Supports:
- Linear-sRGB & sRGB compositing via IEC 61966-2-1 LUTs
- Static frame-state caching & resumable frame jobs
- 2D primitives: rect, path (Cairo SVG path subset), image, text (HarfBuzz/RAQM)
- v0.2: clip (FFmpeg footage), mask, adjustment (color grade presets), plane (2.5D parallax), transitions
- v0.3: world-3d software projection adapter pass (glTF/GLB + camera + directional light)
"""

from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import cairo  # type: ignore[import-not-found]
except ImportError:
    cairo = None  # type: ignore[assignment]
import numpy as np
from PIL import Image, ImageDraw

from .adapter_3d import render_world3d_pass
from .diagnostics import DiagnosticBag
from .fonts import load_font
from .footage import FootageDecoder
from .gir_render import render_gir_asset
from .security import resolve_under_root
from .timeline import evaluate_frame_state
from .types import Color


# Precomputed IEC 61966-2-1 LUTs for fast exact linear-sRGB compositing
_U8_NORM = np.arange(256, dtype=np.float32) / 255.0
_SRGB_TO_LIN_LUT = np.where(_U8_NORM <= 0.04045, _U8_NORM / 12.92, np.power((_U8_NORM + 0.055) / 1.055, 2.4)).astype(np.float32)
_LIN_GRID = np.linspace(0.0, 1.0, 4096, dtype=np.float32)
_LIN_TO_SRGB_U8_LUT = np.rint(
    np.where(_LIN_GRID <= 0.0031308, _LIN_GRID * 12.92, 1.055 * np.power(_LIN_GRID, 1.0 / 2.4) - 0.055) * 255.0
).astype(np.uint8)


def composite_rgba(
    dst_img: Image.Image,
    src_img: Image.Image,
    *,
    opacity: float = 1.0,
    blend: str = "normal",
    working_color: str = "linear-srgb",
) -> Image.Image:
    """Alpha-composite src_img over dst_img in linear-sRGB or sRGB working space."""
    opacity = max(0.0, min(1.0, float(opacity)))
    if opacity <= 0.0:
        return dst_img

    if working_color == "srgb" and blend == "normal" and opacity == 1.0:
        return Image.alpha_composite(dst_img, src_img)

    dst_u8 = np.asarray(dst_img, dtype=np.uint8)
    src_u8 = np.asarray(src_img, dtype=np.uint8)

    src_a = (src_u8[..., 3:4].astype(np.float32) / 255.0) * opacity
    dst_a = dst_u8[..., 3:4].astype(np.float32) / 255.0

    if working_color == "linear-srgb":
        dst_rgb = _SRGB_TO_LIN_LUT[dst_u8[..., :3]]
        src_rgb = _SRGB_TO_LIN_LUT[src_u8[..., :3]]
    else:
        dst_rgb = dst_u8[..., :3].astype(np.float32) / 255.0
        src_rgb = src_u8[..., :3].astype(np.float32) / 255.0

    if blend == "multiply":
        blended = dst_rgb * src_rgb
    elif blend == "screen":
        blended = 1.0 - (1.0 - dst_rgb) * (1.0 - src_rgb)
    elif blend == "add":
        blended = np.clip(dst_rgb + src_rgb, 0.0, 1.0)
    elif blend == "overlay":
        blended = np.where(dst_rgb < 0.5, 2.0 * dst_rgb * src_rgb, 1.0 - 2.0 * (1.0 - dst_rgb) * (1.0 - src_rgb))
    else:
        blended = src_rgb

    out_a = src_a + dst_a * (1.0 - src_a)
    safe_a = np.where(out_a > 1e-6, out_a, 1.0)
    out_rgb = (blended * src_a + dst_rgb * dst_a * (1.0 - src_a)) / safe_a

    if working_color == "linear-srgb":
        idx = np.clip(np.rint(out_rgb * 4095.0).astype(np.int32), 0, 4095)
        rgb_u8 = _LIN_TO_SRGB_U8_LUT[idx]
    else:
        rgb_u8 = np.rint(np.clip(out_rgb, 0.0, 1.0) * 255.0).astype(np.uint8)

    a_u8 = np.rint(np.clip(out_a, 0.0, 1.0) * 255.0).astype(np.uint8)
    out_u8 = np.concatenate([rgb_u8, a_u8], axis=-1)
    return Image.fromarray(out_u8, mode="RGBA")


def apply_color_adjustment(
    img: Image.Image,
    *,
    preset: str = "none",
    exposure: float = 0.0,
    contrast: float = 1.0,
    saturation: float = 1.0,
    opacity: float = 1.0,
    working_color: str = "linear-srgb",
) -> Image.Image:
    """Apply non-destructive v0.2 color grade & tonal adjustments."""
    arr_u8 = np.asarray(img, dtype=np.uint8)
    alpha_u8 = arr_u8[..., 3:4]
    if working_color == "linear-srgb":
        base_rgb = _SRGB_TO_LIN_LUT[arr_u8[..., :3]].copy()
    else:
        base_rgb = arr_u8[..., :3].astype(np.float32) / 255.0
    rgb = base_rgb.copy()

    # Preset color grading
    if preset == "noir":
        luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        rgb = np.stack([luma, luma, luma], axis=-1)
        contrast *= 1.25
    elif preset == "cinematic-warm":
        rgb[..., 0] *= 1.08
        rgb[..., 1] *= 1.01
        rgb[..., 2] *= 0.90
        contrast *= 1.08
    elif preset == "teal-orange":
        luma = 0.2126 * rgb[..., 0:1] + 0.7152 * rgb[..., 1:2] + 0.0722 * rgb[..., 2:3]
        shadows = np.clip(1.0 - luma * 1.4, 0.0, 1.0)
        highs = np.clip((luma - 0.35) * 1.5, 0.0, 1.0)
        rgb[..., 0:1] += highs * 0.10 - shadows * 0.06
        rgb[..., 1:2] += shadows * 0.04
        rgb[..., 2:3] += shadows * 0.12 - highs * 0.06
    elif preset == "vivid":
        saturation *= 1.35
        contrast *= 1.1

    if abs(exposure) > 1e-4:
        rgb = rgb * (2.0 ** exposure)
    if abs(contrast - 1.0) > 1e-4:
        pivot = 0.18 if working_color == "linear-srgb" else 0.5
        rgb = (rgb - pivot) * contrast + pivot
    if abs(saturation - 1.0) > 1e-4:
        luma = 0.2126 * rgb[..., 0:1] + 0.7152 * rgb[..., 1:2] + 0.0722 * rgb[..., 2:3]
        rgb = luma + (rgb - luma) * saturation

    rgb = np.clip(rgb, 0.0, 1.0)
    if opacity < 1.0:
        rgb = base_rgb * (1.0 - opacity) + rgb * opacity

    if working_color == "linear-srgb":
        idx = np.clip(np.rint(rgb * 4095.0).astype(np.int32), 0, 4095)
        rgb_u8 = _LIN_TO_SRGB_U8_LUT[idx]
    else:
        rgb_u8 = np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)

    out = np.concatenate([rgb_u8, alpha_u8], axis=-1)
    return Image.fromarray(out, mode="RGBA")


def _render_svg_path_cairo(
    w: int,
    h: int,
    d: str,
    ox: float,
    oy: float,
    fill_rgba: Tuple[int, int, int, int],
    stroke_rgba: Tuple[int, int, int, int],
    stroke_width: float,
) -> Image.Image:
    """Render an SVG path (`M`, `L`, `H`, `V`, `C`, `Q`, `Z`) using pycairo."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(surf)
    ctx.translate(ox, oy)

    tokens = re.findall(r"[MLHVCQZmlhvcqz]|-?\d+(?:\.\d+)?", d)
    i = 0
    cmd = ""
    cx, cy = 0.0, 0.0

    def next_f() -> float:
        nonlocal i
        if i >= len(tokens):
            raise ValueError(f"Truncated SVG path data: unexpected end of arguments for '{cmd}'")
        try:
            val = float(tokens[i])
        except ValueError as exc:
            raise ValueError(f"Invalid SVG path coordinate {tokens[i]!r} for '{cmd}'") from exc
        i += 1
        return val

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        if cmd == "M":
            cx, cy = next_f(), next_f()
            ctx.move_to(cx, cy)
            cmd = "L"
        elif cmd == "m":
            cx, cy = cx + next_f(), cy + next_f()
            ctx.move_to(cx, cy)
            cmd = "l"
        elif cmd == "L":
            cx, cy = next_f(), next_f()
            ctx.line_to(cx, cy)
        elif cmd == "l":
            cx, cy = cx + next_f(), cy + next_f()
            ctx.line_to(cx, cy)
        elif cmd == "H":
            cx = next_f()
            ctx.line_to(cx, cy)
        elif cmd == "h":
            cx += next_f()
            ctx.line_to(cx, cy)
        elif cmd == "V":
            cy = next_f()
            ctx.line_to(cx, cy)
        elif cmd == "v":
            cy += next_f()
            ctx.line_to(cx, cy)
        elif cmd == "C":
            x1, y1, x2, y2, cx, cy = next_f(), next_f(), next_f(), next_f(), next_f(), next_f()
            ctx.curve_to(x1, y1, x2, y2, cx, cy)
        elif cmd == "Q":
            qx, qy, nx, ny = next_f(), next_f(), next_f(), next_f()
            c1x = cx + (2.0 / 3.0) * (qx - cx)
            c1y = cy + (2.0 / 3.0) * (qy - cy)
            c2x = nx + (2.0 / 3.0) * (qx - nx)
            c2y = ny + (2.0 / 3.0) * (qy - ny)
            ctx.curve_to(c1x, c1y, c2x, c2y, nx, ny)
            cx, cy = nx, ny
        elif cmd in ("Z", "z"):
            ctx.close_path()
            cmd = ""
        else:
            i += 1

    if fill_rgba[3] > 0:
        ctx.set_source_rgba(fill_rgba[0] / 255.0, fill_rgba[1] / 255.0, fill_rgba[2] / 255.0, fill_rgba[3] / 255.0)
        ctx.fill_preserve()
    if stroke_width > 0 and stroke_rgba[3] > 0:
        ctx.set_source_rgba(stroke_rgba[0] / 255.0, stroke_rgba[1] / 255.0, stroke_rgba[2] / 255.0, stroke_rgba[3] / 255.0)
        ctx.set_line_width(stroke_width)
        ctx.stroke()

    buf = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape((h, w, 4))
    # Cairo ARGB32 on little-endian is BGRA premultiplied -> convert to straight RGBA
    b, g, r, a = buf[..., 0], buf[..., 1], buf[..., 2], buf[..., 3]
    af = a.astype(np.float32) / 255.0
    safe_a = np.where(af > 1e-6, af, 1.0)
    rgba = np.stack([
        np.clip(np.rint((r.astype(np.float32) / 255.0) / safe_a * 255.0), 0, 255).astype(np.uint8),
        np.clip(np.rint((g.astype(np.float32) / 255.0) / safe_a * 255.0), 0, 255).astype(np.uint8),
        np.clip(np.rint((b.astype(np.float32) / 255.0) / safe_a * 255.0), 0, 255).astype(np.uint8),
        a,
    ], axis=-1)
    return Image.fromarray(rgba, mode="RGBA")


def _color_dict_to_rgba8(c: Any, default: Tuple[int, int, int, int] = (255, 255, 255, 255)) -> Tuple[int, int, int, int]:
    if isinstance(c, dict) and c.get("kind") == "color":
        return Color(c["r"], c["g"], c["b"], c["a"]).to_rgba8()
    if isinstance(c, str):
        if c.startswith("#"):
            return Color.from_hex(c).to_rgba8()
        try:
            return Color.from_name(c).to_rgba8()
        except ValueError:
            pass
    return default


def _fit_image(img: Image.Image, target_w: int, target_h: int, fit: str) -> Image.Image:
    target_w = max(1, target_w)
    target_h = max(1, target_h)
    iw, ih = img.size
    if iw == 0 or ih == 0:
        return Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))

    if fit == "fill":
        return img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    if fit == "none":
        canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        canvas.paste(img, (0, 0))
        return canvas
    if fit == "cover":
        scale = max(target_w / iw, target_h / ih)
        nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        left = (nw - target_w) // 2
        top = (nh - target_h) // 2
        return resized.crop((left, top, left + target_w, top + target_h))

    scale = min(target_w / iw, target_h / ih)
    nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    canvas.paste(resized, ((target_w - nw) // 2, (target_h - nh) // 2))
    return canvas


def _measure_text_width(draw: ImageDraw.ImageDraw, text: str, font: Any, letter_spacing: float = 0.0) -> float:
    if not text:
        return 0.0
    bbox = draw.textbbox((0, 0), text, font=font)
    base_w = float(bbox[2] - bbox[0])
    if abs(letter_spacing) > 1e-4 and len(text) > 1:
        base_w += (len(text) - 1) * letter_spacing
    return max(0.0, base_w)


def _draw_text_line(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[float, float],
    text: str,
    font: Any,
    fill: Tuple[int, int, int, int],
    letter_spacing: float = 0.0,
) -> None:
    if not text:
        return
    if abs(letter_spacing) <= 1e-4 or len(text) <= 1:
        draw.text(xy, text, font=font, fill=fill)
        return
    cx, cy = xy
    for ch in text:
        draw.text((cx, cy), ch, font=font, fill=fill)
        cb = draw.textbbox((0, 0), ch, font=font)
        adv = float(cb[2] - cb[0]) if ch != " " else float(draw.textbbox((0, 0), "n", font=font)[2]) * 0.5
        cx += adv + letter_spacing


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, letter_spacing: float = 0.0) -> List[str]:
    lines: List[str] = []
    for para in text.split("\n"):
        if not para:
            lines.append("")
            continue
        words = para.split(" ")
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if _measure_text_width(draw, cand, font, letter_spacing) <= max_width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines or [""]


def _apply_2d_transform(layer: Image.Image, props: Dict[str, Any], cx: float, cy: float) -> Image.Image:
    """Apply optional 2D scale and clockwise rotation (degrees) around center (cx, cy) in a single affine pass."""
    import math

    raw_scale = props.get("scale", 1.0)
    if isinstance(raw_scale, (list, tuple)) and len(raw_scale) >= 2:
        sx, sy = float(raw_scale[0]), float(raw_scale[1])
    else:
        s_val = float(raw_scale) if isinstance(raw_scale, (int, float)) else 1.0
        sx, sy = s_val, s_val

    raw_rot = props.get("rotation", 0.0)
    if isinstance(raw_rot, dict) and raw_rot.get("kind") == "vec3":
        rot_deg = float(raw_rot.get("z", 0.0))
    else:
        rot_deg = float(raw_rot) if isinstance(raw_rot, (int, float)) else 0.0

    if abs(sx - 1.0) < 1e-6 and abs(sy - 1.0) < 1e-6 and abs(rot_deg) < 1e-6:
        return layer
    if abs(sx) < 1e-4 or abs(sy) < 1e-4:
        return Image.new("RGBA", layer.size, (0, 0, 0, 0))

    rad = math.radians(rot_deg)
    cos_t, sin_t = math.cos(rad), math.sin(rad)
    a = cos_t / sx
    b = sin_t / sx
    c = cx - a * cx - b * cy
    d = -sin_t / sy
    e = cos_t / sy
    f = cy - d * cx - e * cy
    return layer.transform(layer.size, Image.Transform.AFFINE, (a, b, c, d, e, f), resample=Image.Resampling.BICUBIC)


def _apply_alpha_mask_box(
    canvas: Image.Image,
    x: float,
    y: float,
    nw: int,
    nh: int,
    radius: int = 0,
    opacity: float = 1.0,
) -> Image.Image:
    w, h = canvas.size
    mask_img = Image.new("L", (w, h), 0)
    mdraw = ImageDraw.Draw(mask_img)
    box = [int(round(x)), int(round(y)), int(round(x + nw)), int(round(y + nh))]
    fill_val = int(round(255 * max(0.0, min(1.0, opacity))))
    if radius > 0:
        mdraw.rounded_rectangle(box, radius=radius, fill=fill_val)
    else:
        mdraw.rectangle(box, fill=fill_val)
    arr = np.asarray(canvas, dtype=np.uint8).copy()
    m_arr = np.asarray(mask_img, dtype=np.float32) / 255.0
    arr[..., 3] = np.rint(arr[..., 3].astype(np.float32) * m_arr).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


class CpuReferenceRenderer:
    """Deterministic CPU 2D reference renderer with v0.2 footage/mask/grade and v0.3 3D pass."""

    def __init__(self, vir: Dict[str, Any], base_dir: Optional[Path] = None, diags: Optional[DiagnosticBag] = None) -> None:
        self.vir = vir
        self.base_dir = base_dir or Path.cwd()
        self.diags = diags or DiagnosticBag()
        self._image_cache: Dict[str, Image.Image] = {}
        self._footage = FootageDecoder()
        self._missing_fonts_warned: set[str] = set()

    def _load_image_asset(self, rel_path: str, node_id: str | None = None) -> Optional[Image.Image]:
        if rel_path in self._image_cache:
            return self._image_cache[rel_path]
        try:
            full = resolve_under_root(self.base_dir, rel_path)
        except ValueError as exc:
            self.diags.warning("VSL-ASSET-002", f"Unsafe image path rejected: {exc}", related_target=node_id)
            return None
        if not full.exists():
            self.diags.warning("VSL-ASSET-001", f"Image asset missing: {rel_path}", related_target=node_id)
            return None
        img = Image.open(full).convert("RGBA")
        self._image_cache[rel_path] = img
        return img

    def render_frame(self, frame_index: int) -> Image.Image:
        """Render frame n deterministically into an RGBA Pillow Image."""
        state = evaluate_frame_state(self.vir, frame_index)
        w, h = state["width"], state["height"]
        working_color = state["workingColor"]
        bg_rgba = _color_dict_to_rgba8(state["background"], (0, 0, 0, 255))
        canvas = Image.new("RGBA", (w, h), bg_rgba)

        scenes = state["activeScenes"]
        transitions = state["activeTransitions"]

        if len(scenes) == 2 and transitions:
            tr = transitions[0]
            s_from = next((s for s in scenes if s["name"] == tr["from"]), scenes[0])
            s_to = next((s for s in scenes if s["name"] == tr["to"]), scenes[1])
            img_from = self._render_scene(s_from, w, h, working_color)
            img_to = self._render_scene(s_to, w, h, working_color)
            p = max(0.0, min(1.0, tr["progress"]))
            kind = tr["kind"]
            if kind == "slide-left":
                dx = int(round(w * p))
                l_from = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                l_from.paste(img_from, (-dx, 0), img_from)
                l_to = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                l_to.paste(img_to, (w - dx, 0), img_to)
                canvas = composite_rgba(canvas, l_from, opacity=1.0, working_color=working_color)
                canvas = composite_rgba(canvas, l_to, opacity=1.0, working_color=working_color)
            elif kind == "slide-up":
                dy = int(round(h * p))
                l_from = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                l_from.paste(img_from, (0, -dy), img_from)
                l_to = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                l_to.paste(img_to, (0, h - dy), img_to)
                canvas = composite_rgba(canvas, l_from, opacity=1.0, working_color=working_color)
                canvas = composite_rgba(canvas, l_to, opacity=1.0, working_color=working_color)
            elif kind == "wipe-left":
                cut = int(round(w * p))
                canvas = composite_rgba(canvas, img_from, opacity=1.0, working_color=working_color)
                if cut > 0:
                    crop_to = img_to.crop((0, 0, cut, h))
                    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    layer.paste(crop_to, (0, 0), crop_to)
                    canvas = composite_rgba(canvas, layer, opacity=1.0, working_color=working_color)
            elif kind == "zoom-in":
                canvas = composite_rgba(canvas, img_from, opacity=1.0 - p, working_color=working_color)
                scale = 0.85 + 0.15 * p
                zw, zh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                zoomed = img_to.resize((zw, zh), Image.Resampling.LANCZOS)
                layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                layer.paste(zoomed, ((w - zw) // 2, (h - zh) // 2), zoomed)
                canvas = composite_rgba(canvas, layer, opacity=p, working_color=working_color)
            else:
                canvas = composite_rgba(canvas, img_from, opacity=1.0, working_color=working_color)
                canvas = composite_rgba(canvas, img_to, opacity=p, working_color=working_color)
            return canvas

        for scene in scenes:
            scene_img = self._render_scene(scene, w, h, working_color)
            s_opacity = float(scene["properties"].get("opacity", 1.0))
            canvas = composite_rgba(canvas, scene_img, opacity=s_opacity, working_color=working_color)

        return canvas

    def _render_node_list(
        self,
        target_canvas: Image.Image,
        nodes_list: List[Dict[str, Any]],
        w: int,
        h: int,
        working_color: str,
        *,
        offset: Tuple[float, float],
        cam: Tuple[float, float],
        local_t: Fraction,
    ) -> Image.Image:
        """Render an ordered sibling list with support for both targeted masks (`target: node`) and container-scoped masks."""
        ordered = sorted(
            enumerate(nodes_list),
            key=lambda item: (int(item[1]["properties"].get("z-index", 0)), item[0]),
        )
        sibling_names = {n.get("name") for _, n in ordered}
        targeted_masks: Dict[str, List[Dict[str, Any]]] = {}
        consumed_mask_ids: set[int] = set()

        for idx, n in ordered:
            if n.get("kind") == "mask":
                t_ref = n.get("properties", {}).get("target")
                t_name = t_ref.get("path") if isinstance(t_ref, dict) else None
                if t_name and t_name in sibling_names:
                    targeted_masks.setdefault(t_name, []).append(n)
                    consumed_mask_ids.add(idx)

        for idx, node in ordered:
            if idx in consumed_mask_ids:
                continue
            masks_for_node = targeted_masks.get(node.get("name", ""))
            if masks_for_node:
                isolated = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                isolated = self._render_node(isolated, node, w, h, working_color, offset=offset, cam=cam, local_t=local_t)
                for mnode in masks_for_node:
                    isolated = self._render_node(isolated, mnode, w, h, working_color, offset=offset, cam=cam, local_t=local_t)
                target_canvas = composite_rgba(target_canvas, isolated, opacity=1.0, working_color=working_color)
            else:
                target_canvas = self._render_node(
                    target_canvas,
                    node,
                    w,
                    h,
                    working_color,
                    offset=offset,
                    cam=cam,
                    local_t=local_t,
                )
        return target_canvas

    def _render_scene(self, scene: Dict[str, Any], w: int, h: int, working_color: str) -> Image.Image:
        props = scene["properties"]
        bg = props.get("background")
        has_explicit_bg = bg is not None and bg != self.vir["project"].get("background")
        fg_canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

        local_t = Fraction(scene["localTime"]["num"], scene["localTime"]["den"])

        # v0.3 world-3d pass if requested
        if props.get("space") == "world-3d":
            pass_3d = render_world3d_pass(scene, w, h, self.base_dir, diags=self.diags)
            fg_canvas = composite_rgba(fg_canvas, pass_3d, opacity=1.0, working_color=working_color)

        # Camera offset for 2.5D parallax
        cam_dx, cam_dy = 0.0, 0.0
        for n in scene["nodes"]:
            if n["kind"] == "camera":
                at = n["properties"].get("at", [0.0, 0.0])
                cam_dx, cam_dy = float(at[0]), float(at[1])

        fg_canvas = self._render_node_list(
            fg_canvas,
            scene["nodes"],
            w,
            h,
            working_color,
            offset=(0.0, 0.0),
            cam=(cam_dx, cam_dy),
            local_t=local_t,
        )
        if has_explicit_bg:
            bg_canvas = Image.new("RGBA", (w, h), _color_dict_to_rgba8(bg, (0, 0, 0, 0)))
            return composite_rgba(bg_canvas, fg_canvas, opacity=1.0, working_color=working_color)
        return fg_canvas

    def _render_node(
        self,
        canvas: Image.Image,
        node: Dict[str, Any],
        w: int,
        h: int,
        working_color: str,
        *,
        offset: Tuple[float, float],
        cam: Tuple[float, float],
        local_t: Fraction,
    ) -> Image.Image:
        kind = node["kind"]
        props = node["properties"]
        opacity = float(props.get("opacity", 1.0))
        if opacity <= 0.0:
            return canvas

        blend = str(props.get("blend", "normal"))
        at = props.get("at", [0.0, 0.0])
        x = float(at[0]) + offset[0]
        y = float(at[1]) + offset[1]
        size = props.get("size", [float(w), float(h)])
        nw = max(1, int(round(float(size[0]))))
        nh = max(1, int(round(float(size[1]))))
        cx, cy = x + nw * 0.5, y + nh * 0.5

        if kind in ("layer", "group", "plane"):
            depth = float(props.get("depth", 0.0)) if kind == "plane" else 0.0
            px_off = (x - cam[0] * (1.0 + depth), y - cam[1] * (1.0 + depth))
            sub = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            sub = self._render_node_list(
                sub,
                node.get("children", []),
                w,
                h,
                working_color,
                offset=px_off,
                cam=cam,
                local_t=local_t,
            )
            if str(props.get("clip-content", "none")) == "bounds":
                sub = _apply_alpha_mask_box(sub, px_off[0], px_off[1], nw, nh, radius=0, opacity=1.0)
            sub = _apply_2d_transform(sub, props, px_off[0] + nw * 0.5, px_off[1] + nh * 0.5)
            return composite_rgba(canvas, sub, opacity=opacity, blend=blend, working_color=working_color)

        if kind == "rect":
            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            fill_c = _color_dict_to_rgba8(props.get("fill"), (255, 255, 255, 255))
            stroke_c = _color_dict_to_rgba8(props.get("stroke"), (0, 0, 0, 0))
            sw = int(round(float(props.get("stroke-width", 0.0))))
            rad = int(round(float(props.get("radius", 0.0))))
            box = [int(round(x)), int(round(y)), int(round(x + nw)), int(round(y + nh))]
            if rad > 0:
                draw.rounded_rectangle(box, radius=rad, fill=fill_c, outline=stroke_c if sw > 0 else None, width=sw)
            else:
                draw.rectangle(box, fill=fill_c, outline=stroke_c if sw > 0 else None, width=sw)
            layer = _apply_2d_transform(layer, props, cx, cy)
            return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)

        if kind == "path":
            d_str = str(props.get("d", ""))
            if not d_str:
                return canvas
            if cairo is None:
                self.diags.warning(
                    "VSL-PATH-002",
                    f"pycairo is not installed; skipping SVG path node '{node['id']}'. Install `vsl-lang[svg]`.",
                    related_target=node["id"],
                )
                return canvas
            fill_c = _color_dict_to_rgba8(props.get("fill"), (255, 255, 255, 255))
            stroke_c = _color_dict_to_rgba8(props.get("stroke"), (0, 0, 0, 0))
            sw = float(props.get("stroke-width", 0.0))
            try:
                layer = _render_svg_path_cairo(w, h, d_str, x, y, fill_c, stroke_c, sw)
            except ValueError as exc:
                self.diags.warning("VSL-PATH-001", f"Malformed SVG path on '{node['id']}': {exc}", related_target=node["id"])
                return canvas
            layer = _apply_2d_transform(layer, props, cx, cy)
            return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)

        if kind == "graphic":
            src = props.get("src")
            if isinstance(src, dict) and src.get("path"):
                try:
                    gir_path = resolve_under_root(self.base_dir, src["path"])
                except ValueError as exc:
                    self.diags.warning("VSL-ASSET-002", f"Unsafe graphic path rejected: {exc}", related_target=node["id"])
                    return canvas
                g_img = render_gir_asset(gir_path, nw, nh, str(props.get("fit", "contain")))
                if g_img is None:
                    self.diags.warning("VSL-ASSET-001", f"Graphic asset missing or invalid: {src['path']}", related_target=node["id"])
                    return canvas
                layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                layer.paste(g_img, (int(round(x)), int(round(y))), g_img)
                layer = _apply_2d_transform(layer, props, cx, cy)
                return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)
            return canvas

        if kind == "image":
            src = props.get("src")
            if isinstance(src, dict) and src.get("path"):
                img = self._load_image_asset(src["path"], node_id=node["id"])
                if img is not None:
                    fitted = _fit_image(img, nw, nh, str(props.get("fit", "contain")))
                    rad = int(round(float(props.get("radius", 0.0))))
                    if rad > 0:
                        fitted = _apply_alpha_mask_box(fitted, 0.0, 0.0, fitted.width, fitted.height, radius=rad, opacity=1.0)
                    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    layer.paste(fitted, (int(round(x)), int(round(y))), fitted)
                    layer = _apply_2d_transform(layer, props, cx, cy)
                    return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)
            return canvas

        if kind == "clip":
            src = props.get("src")
            if isinstance(src, dict) and src.get("path"):
                try:
                    clip_path = resolve_under_root(self.base_dir, src["path"])
                except ValueError as exc:
                    self.diags.warning("VSL-ASSET-002", f"Unsafe clip path rejected: {exc}", related_target=node["id"])
                    return canvas
                start_d = props.get("start", {"num": 0, "den": 1})
                trim_d = props.get("trim-start", {"num": 0, "den": 1})
                dur_d = props.get("duration")
                rate = float(props.get("rate", 1.0))
                clip_start = Fraction(start_d["num"], start_d["den"])
                trim_start = Fraction(trim_d["num"], trim_d["den"])
                if dur_d is not None:
                    clip_dur = Fraction(dur_d["num"], dur_d["den"])
                    if local_t >= clip_start + clip_dur:
                        return canvas
                if local_t >= clip_start:
                    src_t = trim_start + Fraction(float(local_t - clip_start) * rate).limit_denominator(100000)
                    frame_img = self._footage.decode_frame(clip_path, src_t)
                    if frame_img is None:
                        self.diags.warning("VSL-FOOTAGE-001", f"Unable to decode frame from clip '{src['path']}' (missing file or ffmpeg).", related_target=node["id"])
                        return canvas
                    fitted = _fit_image(frame_img, nw, nh, str(props.get("fit", "cover")))
                    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    layer.paste(fitted, (int(round(x)), int(round(y))), fitted)
                    layer = _apply_2d_transform(layer, props, cx, cy)
                    return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)
            return canvas

        if kind == "mask":
            rad = int(round(float(props.get("radius", 0.0))))
            return _apply_alpha_mask_box(canvas, x, y, nw, nh, radius=rad, opacity=opacity)

        if kind == "adjustment":
            return apply_color_adjustment(
                canvas,
                preset=str(props.get("preset", "none")),
                exposure=float(props.get("exposure", 0.0)),
                contrast=float(props.get("contrast", 1.0)),
                saturation=float(props.get("saturation", 1.0)),
                opacity=opacity,
                working_color=working_color,
            )

        if kind == "text":
            content = str(props.get("content", ""))
            if not content:
                return canvas
            family = str(props.get("font-family", "Inter"))
            fsize = float(props.get("font-size", 48.0))
            fweight = str(props.get("font-weight", "normal"))
            align = str(props.get("align", "left"))
            line_h_mult = float(props.get("line-height", 1.25))
            letter_sp = float(props.get("letter-spacing", 0.0))
            fill_c = _color_dict_to_rgba8(props.get("fill"), (255, 255, 255, 255))

            font, found_exact = load_font(family, fsize, fweight)
            if not found_exact and family not in self._missing_fonts_warned:
                self._missing_fonts_warned.add(family)
                self.diags.warning(
                    "VSL-FONT-001",
                    f"Font family '{family}' not found on system; using fallback font.",
                    related_target=node["id"],
                    suggested_repair="Install the font or bundle it inside the .vpack project.",
                )

            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            lines = _wrap_text(draw, content, font, nw, letter_spacing=letter_sp)
            cur_y = y
            step_y = fsize * line_h_mult
            for ln in lines:
                tw = _measure_text_width(draw, ln, font, letter_spacing=letter_sp)
                if align == "center":
                    tx = x + (nw - tw) / 2.0
                elif align == "right":
                    tx = x + (nw - tw)
                else:
                    tx = x
                _draw_text_line(draw, (tx, cur_y), ln, font, fill_c, letter_spacing=letter_sp)
                cur_y += step_y

            layer = _apply_2d_transform(layer, props, cx, cy)
            return composite_rgba(canvas, layer, opacity=opacity, blend=blend, working_color=working_color)

        return canvas

    def frame_hash(self, img: Image.Image) -> str:
        """Exact SHA-256 hash of rendered RGBA pixel bytes."""
        return "sha256:" + hashlib.sha256(img.tobytes()).hexdigest()

    def _collect_resolved_fonts(self) -> Dict[str, Optional[str]]:
        from .fonts import find_font_path

        families: set[str] = set()

        def walk(nodes: List[Dict[str, Any]]) -> None:
            for n in nodes:
                if n.get("kind") == "text":
                    families.add(str(n.get("properties", {}).get("font-family", "Inter")))
                if n.get("children"):
                    walk(n["children"])

        for sc in self.vir.get("scenes", []):
            walk(sc.get("nodes", []))
        return {fam: str(p) if (p := find_font_path(fam)) is not None else None for fam in sorted(families)}

    def render_sequence(
        self,
        out_dir: Path,
        *,
        resume: bool = True,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        """Render full frame sequence to PNGs with static frame-state caching and resumable job manifest."""
        from . import __version__

        out_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = out_dir / "render_job.json"
        frame_count = int(self.vir["project"]["frameCount"])
        cache_key_payload = {
            "vir": self.vir,
            "env": {
                "vslVersion": __version__,
                "cairoAvailable": cairo is not None,
                "fonts": self._collect_resolved_fonts(),
            },
        }
        ir_hash = hashlib.sha256(json.dumps(cache_key_payload, sort_keys=True).encode("utf-8")).hexdigest()

        completed: Dict[str, str] = {}
        if resume and manifest_path.exists():
            try:
                prev = json.loads(manifest_path.read_text(encoding="utf-8"))
                if prev.get("irHash") == ir_hash:
                    completed = dict(prev.get("frames", {}))
            except Exception:
                completed = {}

        rendered_now = 0
        reused = 0
        state_cache: Dict[str, Tuple[Path, str]] = {}
        try:
            for idx in range(frame_count):
                fname = f"frame_{idx:06d}.png"
                fpath = out_dir / fname
                if resume and fname in completed and fpath.exists():
                    reused += 1
                else:
                    st = evaluate_frame_state(self.vir, idx)

                    def _has_clip_node(nodes: List[Dict[str, Any]]) -> bool:
                        for n in nodes:
                            if n.get("kind") == "clip":
                                return True
                            if n.get("children") and _has_clip_node(n["children"]):
                                return True
                        return False

                    has_clip = any(_has_clip_node(s["nodes"]) for s in st["activeScenes"])
                    sig_obj: Dict[str, Any] = {
                        "width": st["width"],
                        "height": st["height"],
                        "background": st["background"],
                        "workingColor": st["workingColor"],
                        "activeScenes": [{"id": s["id"], "properties": s["properties"], "nodes": s["nodes"]} for s in st["activeScenes"]],
                        "activeTransitions": st["activeTransitions"],
                    }
                    if has_clip:
                        sig_obj["frameIndex"] = idx
                    sig = hashlib.sha256(json.dumps(sig_obj, sort_keys=True).encode("utf-8")).hexdigest()
                    if sig in state_cache:
                        prev_path, prev_hash = state_cache[sig]
                        fpath.write_bytes(prev_path.read_bytes())
                        completed[fname] = prev_hash
                        reused += 1
                    else:
                        img = self.render_frame(idx)
                        img.save(fpath, format="PNG")
                        fhash = self.frame_hash(img)
                        completed[fname] = fhash
                        state_cache[sig] = (fpath, fhash)
                        rendered_now += 1
                if progress_cb:
                    progress_cb(idx + 1, frame_count)
        finally:
            self._footage.close()

        job_info = {
            "irHash": ir_hash,
            "frameCount": frame_count,
            "renderedNow": rendered_now,
            "reusedFromCache": reused,
            "frames": completed,
        }
        manifest_path.write_text(json.dumps(job_info, indent=2), encoding="utf-8")
        return job_info
