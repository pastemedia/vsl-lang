"""GSL Graphic IR (.gir v0.1/v0.2) vector renderer for VSL `graphic` nodes (ADR-002 & ADR-004).

Supports both:
- Canonical `pastemedia/gsl-lang` GIR v0.2 (`gir_version`, `document.size_mm`, `pages[].nodes[]`,
  `x_mm`/`y_mm`/`w_mm`/`h_mm`/`font_size_pt`, `GSLColor` RGB/CMYK dicts)
- Legacy simplified `{width, height, elements[]}` JSON fixtures

Maps GSL's physical mm coordinate space explicitly onto VSL's target raster box
without assuming identical physical DPI meanings (ADR-004).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from .fonts import load_font
from .types import Color


def _rgba(val: Any, default: Tuple[int, int, int, int] = (255, 255, 255, 255)) -> Tuple[int, int, int, int]:
    if isinstance(val, str):
        if val.startswith("#"):
            return Color.from_hex(val).to_rgba8()
        try:
            return Color.from_name(val).to_rgba8()
        except ValueError:
            pass
    if isinstance(val, dict):
        # GSLColor v0.2: {"space": "rgb"|"cmyk", "channels": [...], "alpha": 1.0}
        if "space" in val and "channels" in val:
            space = str(val.get("space", "rgb")).lower()
            ch = [float(x) for x in val.get("channels", [0, 0, 0])]
            alpha = max(0.0, min(1.0, float(val.get("alpha", 1.0))))
            if space == "cmyk" and len(ch) >= 4:
                c, m, y, k = ch[0], ch[1], ch[2], ch[3]
                r = (1.0 - c) * (1.0 - k)
                g = (1.0 - m) * (1.0 - k)
                b = (1.0 - y) * (1.0 - k)
                return Color(r, g, b, alpha).to_rgba8()
            if len(ch) >= 3:
                return Color(ch[0], ch[1], ch[2], alpha).to_rgba8()
        if "r" in val:
            return Color(val["r"], val["g"], val["b"], val.get("a", 1.0)).to_rgba8()
    return default


def _fit_transform(src_w: float, src_h: float, target_w: int, target_h: int, fit: str) -> Tuple[float, float, float, float]:
    if fit == "fill":
        return target_w / src_w, target_h / src_h, 0.0, 0.0
    if fit == "cover":
        s = max(target_w / src_w, target_h / src_h)
        return s, s, (target_w - src_w * s) / 2.0, (target_h - src_h * s) / 2.0
    s = min(target_w / src_w, target_h / src_h)
    return s, s, (target_w - src_w * s) / 2.0, (target_h - src_h * s) / 2.0


def _with_opacity(rgba: Tuple[int, int, int, int], opacity: float) -> Tuple[int, int, int, int]:
    a = int(round(rgba[3] * max(0.0, min(1.0, opacity))))
    return (rgba[0], rgba[1], rgba[2], a)


def _draw_gir_v02_nodes(
    canvas: Image.Image,
    nodes: List[Dict[str, Any]],
    sx: float,
    sy: float,
    ox: float,
    oy: float,
    *,
    base_dir: Optional[Path] = None,
    pt_to_mm: float = 25.4 / 72.0,
) -> None:
    import re
    from .security import resolve_under_root

    draw = ImageDraw.Draw(canvas)
    s_min = min(sx, sy)
    for el in nodes:
        if not el.get("visible", True):
            continue
        opacity = float(el.get("opacity", 1.0))
        if opacity <= 0.0:
            continue
        kind = str(el.get("kind", el.get("type", "")))
        x = ox + float(el.get("x_mm", el.get("x", 0.0))) * sx
        y = oy + float(el.get("y_mm", el.get("y", 0.0))) * sy
        w = float(el.get("w_mm", el.get("width", el.get("w", 0.0)))) * sx
        h = float(el.get("h_mm", el.get("height", el.get("h", 0.0)))) * sy

        if kind == "rect":
            rad = int(round(float(el.get("radius_mm", el.get("radius", 0.0))) * s_min))
            fill_c = _with_opacity(_rgba(el.get("fill"), (255, 255, 255, 255)), opacity)
            stroke = el.get("stroke")
            sw = int(round(float(el.get("stroke_width_mm", 0.0)) * s_min)) if stroke else 0
            outline_c = _with_opacity(_rgba(stroke), opacity) if stroke else None
            box = [int(round(x)), int(round(y)), int(round(x + w)), int(round(y + h))]
            if rad > 0:
                draw.rounded_rectangle(box, radius=rad, fill=fill_c, outline=outline_c, width=sw)
            else:
                draw.rectangle(box, fill=fill_c, outline=outline_c, width=sw)
        elif kind in ("circle", "ellipse"):
            fill_c = _with_opacity(_rgba(el.get("fill"), (255, 255, 255, 255)), opacity)
            if kind == "circle":
                r = float(el.get("r_mm", el.get("r", 0.5 * min(el.get("w_mm", 20.0), el.get("h_mm", 20.0))))) * s_min
                draw.ellipse([int(round(x - r)), int(round(y - r)), int(round(x + r)), int(round(y + r))], fill=fill_c)
            else:
                draw.ellipse([int(round(x)), int(round(y)), int(round(x + w)), int(round(y + h))], fill=fill_c)
        elif kind == "line":
            tx = ox + float(el.get("to_x_mm", el.get("x_mm", 0.0))) * sx
            ty = oy + float(el.get("to_y_mm", el.get("y_mm", 0.0))) * sy
            sw = max(1, int(round(float(el.get("stroke_width_mm", 0.25)) * s_min)))
            draw.line([x, y, tx, ty], fill=_with_opacity(_rgba(el.get("stroke"), (255, 255, 255, 255)), opacity), width=sw)
        elif kind == "path":
            d_str = str(el.get("d", ""))
            nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", d_str)]
            if len(nums) >= 4:
                pts = [(x + nums[i] * sx, y + nums[i + 1] * sy) for i in range(0, len(nums) - 1, 2)]
                fill_c = _with_opacity(_rgba(el.get("fill"), (255, 255, 255, 255)), opacity) if el.get("fill") is not None else None
                stroke_c = _with_opacity(_rgba(el.get("stroke"), (0, 0, 0, 0)), opacity) if el.get("stroke") is not None else None
                if len(pts) >= 3 and fill_c is not None:
                    draw.polygon(pts, fill=fill_c, outline=stroke_c)
                elif stroke_c is not None:
                    draw.line(pts, fill=stroke_c, width=max(1, int(round(float(el.get("stroke_width_mm", 0.25)) * s_min))))
        elif kind == "image" and base_dir is not None:
            raw_src = str(el.get("src", ""))
            if raw_src and w >= 1 and h >= 1:
                try:
                    img_p = resolve_under_root(base_dir, raw_src)
                    if img_p.exists() and img_p.is_file():
                        sub_im = Image.open(img_p).convert("RGBA").resize((max(1, int(round(w))), max(1, int(round(h)))), Image.Resampling.LANCZOS)
                        canvas.alpha_composite(sub_im, (int(round(x)), int(round(y))))
                        draw = ImageDraw.Draw(canvas)
                except (ValueError, OSError):
                    pass
        elif kind == "text":
            content = str(el.get("content", el.get("text", "")))
            fam = str(el.get("font_family", el.get("font-family", el.get("font", "Inter"))))
            if "font_size_pt" in el:
                fsize = float(el["font_size_pt"]) * pt_to_mm * s_min
            else:
                fsize = float(el.get("font-size", el.get("size", 32.0))) * s_min
            weight = str(el.get("font_weight", el.get("font-weight", "normal")))
            if weight in ("600", "700", "800", "900"):
                weight = "bold"
            align = str(el.get("align", el.get("text_align", "left"))).lower()
            fill_c = _with_opacity(_rgba(el.get("fill"), (255, 255, 255, 255)), opacity)
            font, _ = load_font(fam, max(6.0, fsize), weight)
            tx = x
            if w > 0 and align in ("center", "right"):
                bbox = draw.textbbox((0, 0), content, font=font)
                tw = float(bbox[2] - bbox[0])
                tx = x + (w - tw) * 0.5 if align == "center" else x + (w - tw)
            draw.text((tx, y), content, font=font, fill=fill_c)
        elif kind == "group" and el.get("children"):
            _draw_gir_v02_nodes(canvas, el["children"], sx, sy, x, y, base_dir=base_dir, pt_to_mm=pt_to_mm)


def render_gir_asset(
    gir_path: Path,
    target_w: int,
    target_h: int,
    fit: str = "contain",
    page_index: int = 0,
) -> Optional[Image.Image]:
    """Render a GSL .gir JSON file (v0.2 or legacy) into an RGBA Pillow Image sized to (target_w, target_h)."""
    if not gir_path.exists():
        return None
    try:
        data = json.loads(gir_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None

    doc = data.get("document", data)
    img = Image.new("RGBA", (max(1, target_w), max(1, target_h)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    base_dir = gir_path.parent

    # Canonical pastemedia/gsl-lang GIR v0.2 layout (physical mm coordinates)
    if "size_mm" in doc and "pages" in doc:
        size_mm = doc.get("size_mm", [210.0, 297.0])
        src_w, src_h = float(size_mm[0]), float(size_mm[1])
        if src_w <= 0 or src_h <= 0:
            return None
        sx, sy, ox, oy = _fit_transform(src_w, src_h, target_w, target_h, fit)
        pages = doc.get("pages", [])
        if 0 <= page_index < len(pages):
            page = pages[page_index]
            bg = page.get("background")
            if bg:
                draw.rectangle(
                    [int(round(ox)), int(round(oy)), int(round(ox + src_w * sx)), int(round(oy + src_h * sy))],
                    fill=_rgba(bg, (0, 0, 0, 0)),
                )
            _draw_gir_v02_nodes(img, page.get("nodes", []), sx, sy, ox, oy, base_dir=base_dir)
        return img

    # Legacy simplified GIR fixture fallback
    src_w = float(doc.get("width", target_w))
    src_h = float(doc.get("height", target_h))
    if src_w <= 0 or src_h <= 0:
        return None
    sx, sy, ox, oy = _fit_transform(src_w, src_h, target_w, target_h, fit)
    bg = doc.get("background")
    if bg:
        draw.rectangle(
            [int(round(ox)), int(round(oy)), int(round(ox + src_w * sx)), int(round(oy + src_h * sy))],
            fill=_rgba(bg, (0, 0, 0, 0)),
        )
    _draw_gir_v02_nodes(img, doc.get("elements", doc.get("nodes", [])), sx, sy, ox, oy, base_dir=base_dir)
    return img
