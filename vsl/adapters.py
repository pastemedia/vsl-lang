"""Adapters for GSL (.gsl/.gir), Kine (.kine), and v0.3 3D capability reporting."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from .diagnostics import DiagnosticBag, Span


def load_gsl_tokens(gsl_path: Path, diags: DiagnosticBag, span: Optional[Span] = None) -> Dict[str, Any]:
    """Read exported tokens (e.g. palette colors, font families) from a .gsl or .gir file.

    Non-destructive: never rewrites the external GSL source.
    """
    tokens: Dict[str, Any] = {}
    if not gsl_path.exists():
        diags.error(
            "VSL-ADAPT-001",
            f"Imported GSL module not found: {gsl_path}",
            span,
            suggested_repair="Check the @import relative path.",
        )
        return tokens

    text = gsl_path.read_text(encoding="utf-8")
    if gsl_path.suffix.lower() == ".gir" or text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                tokens.update(data.get("tokens", data.get("palette", {})))
                return tokens
        except json.JSONDecodeError as exc:
            diags.error("VSL-ADAPT-002", f"Invalid GIR JSON in {gsl_path}: {exc}", span)
            return tokens

    # Lightweight GSL token extractor for `palette { ink: #112233; }` or `token palette.ink: #112233;`
    block_pat = re.compile(r"(?:palette|tokens)\s*\{([^}]*)\}", re.MULTILINE | re.DOTALL)
    for m in block_pat.finditer(text):
        body = m.group(1)
        palette_dict: Dict[str, str] = tokens.setdefault("palette", {})
        for decl in re.finditer(r"([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*([^;]+);", body):
            palette_dict[decl.group(1).strip()] = decl.group(2).strip().strip('"')

    # Also support flat `palette.ink: #112233;` lines
    for decl in re.finditer(r"([A-Za-z_][A-Za-z0-9_.-]*)\s*:\s*(#[0-9A-Fa-f]{3,8}|\"[^\"]*\");", text):
        key = decl.group(1).strip()
        val = decl.group(2).strip().strip('"')
        if "." in key:
            parts = key.split(".")
            cur = tokens
            for p in parts[:-1]:
                cur = cur.setdefault(p, {})
            cur[parts[-1]] = val

    return tokens


def load_kine_tracks(
    kine_path: Path,
    target_node: str,
    diags: DiagnosticBag,
    span: Optional[Span] = None,
    fps: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Load Kine (.kine or KineIR JSON) motion tracks and lower them to VSL channel format."""
    from fractions import Fraction

    if not kine_path.exists():
        diags.error(
            "VSL-ADAPT-003",
            f"Referenced Kine motion file not found: {kine_path}",
            span,
        )
        return []

    fps_frac = fps if isinstance(fps, Fraction) else Fraction(30, 1)
    text = kine_path.read_text(encoding="utf-8")
    channels: List[Dict[str, Any]] = []

    if text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
            for tr in data.get("tracks", []):
                prop = tr.get("property", "opacity")
                keys = tr.get("keys", [])
                channels.append({
                    "target": f"{target_node}.{prop}",
                    "node": target_node,
                    "property": prop,
                    "source": str(kine_path),
                    "keys": keys,
                })
            return channels
        except json.JSONDecodeError as exc:
            diags.error("VSL-ADAPT-004", f"Invalid KineIR JSON in {kine_path}: {exc}", span)
            return []

    # Minimal .kine DSL track lowering: `animate opacity { 0s: 0; 1s: 1 ease(out-cubic); }`
    tr_pat = re.compile(r"(?:animate|track)\s+([A-Za-z_][A-Za-z0-9_-]*)\s*\{([^}]*)\}", re.DOTALL)
    for m in tr_pat.finditer(text):
        prop = m.group(1)
        body = m.group(2)
        keys = []
        for km in re.finditer(r"(?:key\s+)?([0-9.]+)(s|ms|f)\s*:\s*([^;]+);", body):
            t_raw = Fraction(km.group(1))
            t_unit = km.group(2)
            if t_unit == "ms":
                t_frac = t_raw / Fraction(1000, 1)
            elif t_unit == "f":
                t_frac = t_raw / fps_frac
            else:
                t_frac = t_raw
            rhs = km.group(3).strip()
            easing = "linear"
            em = re.search(r"ease\(([A-Za-z0-9_-]+)\)", rhs)
            if em:
                easing = em.group(1)
                rhs = rhs[: em.start()].strip()
            try:
                val: Any = float(rhs)
            except ValueError:
                val = rhs
            keys.append({
                "time": {"num": t_frac.numerator, "den": t_frac.denominator, "seconds": float(t_frac)},
                "value": val,
                "easing": easing,
            })
        if keys:
            channels.append({
                "target": f"{target_node}.{prop}",
                "node": target_node,
                "property": prop,
                "source": str(kine_path),
                "keys": keys,
            })

    return channels


def build_capability_report(vir: Dict[str, Any], backend: str = "cpu-2d") -> Dict[str, Any]:
    """Inspect VIR and report supported vs. unsupported backend capabilities (ADR-003)."""
    unsupported: List[Dict[str, Any]] = []
    used_features: List[str] = ["cpu-2d"]

    for scene in vir.get("scenes", []):
        space = scene.get("properties", {}).get("space", "screen-2d")
        if space == "world-3d":
            if "world-3d" not in used_features:
                used_features.append("world-3d")
            if backend == "cpu-2d":
                unsupported.append({
                    "scene": scene["id"],
                    "feature": "world-3d",
                    "requiredBackend": "adapter-3d",
                    "message": f"Scene '{scene['id']}' uses space: world-3d; CPU 2D reference renderer renders diagnostic proxy unless a 3D adapter (glTF/Godot/Bevy/Blender) is attached.",
                })
        elif space == "parallax-2.5d":
            if "parallax-2.5d" not in used_features:
                used_features.append("parallax-2.5d")

        for node in scene.get("nodes", []):
            kind = node.get("kind")
            if kind in ("model", "light", "material") and backend == "cpu-2d":
                unsupported.append({
                    "node": node["id"],
                    "feature": f"node:{kind}",
                    "requiredBackend": "adapter-3d",
                    "message": f"3D node '{node['id']}' ({kind}) requires a 3D backend adapter; explicit fallback diagnostic emitted.",
                })

    return {
        "backend": backend,
        "usedFeatures": used_features,
        "fullySupported": len(unsupported) == 0,
        "unsupported": unsupported,
    }
