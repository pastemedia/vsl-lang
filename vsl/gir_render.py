"""GSL Graphic IR (.gir) vector renderer for VSL `graphic` nodes (ADR-002 & ADR-004).

Maps GSL's static 2D coordinate space explicitly onto VSL's target raster box
without assuming identical physical DPI meanings (ADR-004).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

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
    if isinstance(val, dict) and "r" in val:
        return Color(val["r"], val["g"], val["b"], val.get("a", 1.0)).to_rgba8()
    return default


def render_gir_asset(gir_path: Path, target_w: int, target_h: int, fit: str = "contain") -> Optional[Image.Image]:
    """Render a GSL .gir JSON file into an RGBA Pillow Image sized to (target_w, target_h)."""
    if not gir_path.exists():
        return None
    try:
        data = json.loads(gir_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    doc = data.get("document", data)
    src_w = float(doc.get("width", target_w))
    src_h = float(doc.get("height", target_h))
    if src_w <= 0 or src_h <= 0:
        return None

    if fit == "fill":
        sx, sy = target_w / src_w, target_h / src_h
        ox, oy = 0.0, 0.0
    elif fit == "cover":
        s = max(target_w / src_w, target_h / src_h)
        sx = sy = s
        ox = (target_w - src_w * s) / 2.0
        oy = (target_h - src_h * s) / 2.0
    else:  # contain
        s = min(target_w / src_w, target_h / src_h)
        sx = sy = s
        ox = (target_w - src_w * s) / 2.0
        oy = (target_h - src_h * s) / 2.0

    img = Image.new("RGBA", (max(1, target_w), max(1, target_h)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg = doc.get("background")
    if bg:
        draw.rectangle(
            [int(round(ox)), int(round(oy)), int(round(ox + src_w * sx)), int(round(oy + src_h * sy))],
            fill=_rgba(bg, (0, 0, 0, 0)),
        )

    for el in doc.get("elements", doc.get("nodes", [])):
        kind = el.get("kind", el.get("type", ""))
        x = ox + float(el.get("x", 0.0)) * sx
        y = oy + float(el.get("y", 0.0)) * sy
        w = float(el.get("width", el.get("w", 0.0))) * sx
        h = float(el.get("height", el.get("h", 0.0))) * sy

        if kind == "rect":
            rad = int(round(float(el.get("radius", 0.0)) * min(sx, sy)))
            fill_c = _rgba(el.get("fill"), (255, 255, 255, 255))
            box = [int(round(x)), int(round(y)), int(round(x + w)), int(round(y + h))]
            if rad > 0:
                draw.rounded_rectangle(box, radius=rad, fill=fill_c)
            else:
                draw.rectangle(box, fill=fill_c)
        elif kind == "circle":
            r = float(el.get("r", 10.0)) * min(sx, sy)
            fill_c = _rgba(el.get("fill"), (255, 255, 255, 255))
            draw.ellipse([int(round(x - r)), int(round(y - r)), int(round(x + r)), int(round(y + r))], fill=fill_c)
        elif kind == "text":
            content = str(el.get("content", el.get("text", "")))
            fam = str(el.get("font-family", el.get("font", "Inter")))
            fsize = float(el.get("font-size", el.get("size", 32.0))) * min(sx, sy)
            fill_c = _rgba(el.get("fill"), (255, 255, 255, 255))
            font, _ = load_font(fam, max(6.0, fsize), str(el.get("font-weight", "normal")))
            draw.text((x, y), content, font=font, fill=fill_c)

    return img
