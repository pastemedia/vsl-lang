"""Deterministic visual audit contact sheet builder (`vsl audit`, Spec §13)."""

from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from .diagnostics import DiagnosticBag
from .types import FrameRate


def select_audit_frames(vir: Dict[str, Any]) -> List[int]:
    """Select first, middle, last, and cut-adjacent frames deterministically."""
    proj = vir["project"]
    frame_count = max(1, int(proj["frameCount"]))
    fps = FrameRate(int(proj["fps"]["num"]), int(proj["fps"]["den"]))

    selected: set[int] = {0, frame_count // 2, frame_count - 1}
    for scene in vir.get("scenes", []):
        s_start = Fraction(int(scene["start"]["num"]), int(scene["start"]["den"]))
        s_end = Fraction(int(scene["end"]["num"]), int(scene["end"]["den"]))
        for boundary in (s_start, s_end):
            f_idx = int(round(float(boundary * fps.num / fps.den)))
            for cand in (f_idx - 1, f_idx):
                if 0 <= cand < frame_count:
                    selected.add(cand)
    return sorted(selected)


def build_contact_sheet(
    vir: Dict[str, Any],
    base_dir: Path,
    out_path: Path,
    *,
    cols: int = 4,
    thumb_width: int = 360,
    diags: Optional[DiagnosticBag] = None,
) -> Dict[str, Any]:
    """Render selected audit frames into a single labeled contact-sheet PNG + JSON report."""
    from PIL import Image, ImageDraw
    from .render_cpu import CpuReferenceRenderer

    diags = diags or DiagnosticBag()
    frame_indices = select_audit_frames(vir)
    renderer = CpuReferenceRenderer(vir, base_dir=base_dir, diags=diags)

    proj_w = max(1, int(vir["project"]["width"]))
    proj_h = max(1, int(vir["project"]["height"]))
    thumb_w = max(64, int(thumb_width))
    thumb_h = max(36, int(round(thumb_w * (proj_h / proj_w))))
    pad = 12
    label_h = 22
    cols = max(1, min(cols, len(frame_indices)))
    rows = int(math.ceil(len(frame_indices) / cols))

    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * (thumb_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (13, 17, 23, 255))
    draw = ImageDraw.Draw(sheet)

    entries: List[Dict[str, Any]] = []
    for i, f_idx in enumerate(frame_indices):
        img = renderer.render_frame(f_idx)
        f_hash = renderer.frame_hash(img)
        thumb = img.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        r = i // cols
        c = i % cols
        px = pad + c * (thumb_w + pad)
        py = pad + r * (thumb_h + label_h + pad)
        sheet.paste(thumb, (px, py), thumb)
        draw.rectangle([px, py, px + thumb_w, py + thumb_h], outline=(48, 54, 61, 255), width=1)
        draw.text((px + 4, py + thumb_h + 4), f"f={f_idx}  {f_hash[7:19]}", fill=(201, 209, 217, 255))
        entries.append({"frame": f_idx, "hash": f_hash})

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
    return {
        "ok": True,
        "contactSheet": str(out_path),
        "dimensions": [sheet_w, sheet_h],
        "frameCount": len(entries),
        "frames": entries,
        "diagnostics": diags.to_list(),
    }
