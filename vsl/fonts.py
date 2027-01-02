"""Cross-platform font discovery with HarfBuzz/RAQM shaping support."""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any, Dict, Optional, Tuple

try:
    from PIL import ImageFont, features
except ImportError:  # pragma: no cover - zero-dependency core install
    ImageFont = None  # type: ignore[assignment]
    features = None  # type: ignore[assignment]


_FONT_CACHE: Dict[Tuple[str, str], Optional[Path]] = {}

FONT_DIRS = [
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / ".local/share/fonts",
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts"),
    Path("C:/Windows/Fonts"),
]


def has_raqm() -> bool:
    """Return True if Pillow was built with libRaqm (HarfBuzz/FriBidi) for Indic/Meitei Mayek/RTL shaping."""
    if features is None:
        return False
    try:
        return bool(features.check("raqm"))
    except Exception:
        return False


def find_font_path(family: str, weight: str = "normal") -> Optional[Path]:
    """Locate a TrueType/OpenType font file for the given family and weight."""
    key = (family.lower().strip(), weight.lower().strip())
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    # 1. Try fontconfig (fc-match) if available on Linux/macOS
    try:
        style = "Bold" if weight in ("bold", "semibold") else "Regular"
        res = subprocess.run(
            ["fc-match", "-f", "%{file}\n%{family}\n", f"{family}:style={style}"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if res.returncode == 0:
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            if len(lines) >= 2:
                fpath, matched_fam = Path(lines[0]), lines[1].lower()
                if fpath.exists() and (family.lower() in matched_fam or matched_fam in family.lower()):
                    _FONT_CACHE[key] = fpath
                    return fpath
    except Exception:
        pass

    # 2. Scan standard OS font directories
    target = family.lower().replace(" ", "")
    want_bold = weight in ("bold", "semibold")
    best: Optional[Path] = None
    for d in FONT_DIRS:
        if not d.exists():
            continue
        for ext in ("*.ttf", "*.otf", "*.ttc"):
            for fp in d.rglob(ext):
                stem = fp.stem.lower().replace(" ", "").replace("-", "").replace("_", "")
                if target in stem:
                    is_bold = "bold" in stem
                    if is_bold == want_bold:
                        _FONT_CACHE[key] = fp
                        return fp
                    if best is None:
                        best = fp

    _FONT_CACHE[key] = best
    return best


def load_font(family: str, size_px: float, weight: str = "normal") -> Tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    """Load font with RAQM layout engine when available. Returns (font, found_exact)."""
    size_int = max(1, int(round(size_px)))
    path = find_font_path(family, weight)
    layout_kwargs = {}
    if has_raqm() and hasattr(ImageFont, "Layout"):
        layout_kwargs["layout_engine"] = ImageFont.Layout.RAQM

    if path is not None:
        try:
            return ImageFont.truetype(str(path), size=size_int, **layout_kwargs), True
        except Exception:
            pass

    # Fallback to Inter or DejaVuSans if requested font is missing
    for fallback in ("Inter", "DejaVu Sans", "Noto Sans"):
        fp = find_font_path(fallback, weight)
        if fp is not None:
            try:
                return ImageFont.truetype(str(fp), size=size_int, **layout_kwargs), False
            except Exception:
                continue

    return ImageFont.load_default(), False


SCRIPT_CANDIDATE_FONTS: Dict[str, Tuple[str, ...]] = {
    "latin": ("Inter", "DejaVu Sans", "Noto Sans"),
    "bengali": ("Noto Sans Bengali", "Lohit Bengali", "FreeSans"),
    "devanagari": ("Noto Sans Devanagari", "Lohit Devanagari", "FreeSans"),
    "meitei-mayek": ("Noto Sans Meetei Mayek", "Meetei Mayek", "Eeyek Unicode"),
}


def check_script_support() -> Dict[str, object]:
    """Report HarfBuzz/RAQM shaping status and installed font candidates per Master Plan §13."""
    raqm_ok = has_raqm()
    scripts: Dict[str, Dict[str, object]] = {}
    for script, candidates in SCRIPT_CANDIDATE_FONTS.items():
        found = None
        for fam in candidates:
            fp = find_font_path(fam, "normal")
            if fp is not None:
                found = str(fp)
                break
        scripts[script] = {
            "available": found is not None,
            "fontPath": found,
            "shapingReady": (found is not None) and (raqm_ok or script == "latin"),
        }
    return {"raqm": raqm_ok, "scripts": scripts}

