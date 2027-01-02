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


def _parse_kine_rational(obj: Any) -> "Fraction":
    """Parse a KineIR v1 rational (`{"n": "1", "d": "2"}`) or legacy VSL rational (`{"num": 1, "den": 2}`)."""
    from fractions import Fraction

    if isinstance(obj, dict):
        if "n" in obj and "d" in obj:
            return Fraction(int(str(obj["n"])), int(str(obj["d"])))
        if "num" in obj and "den" in obj:
            return Fraction(int(obj["num"]), int(obj["den"]))
    return Fraction(0, 1)


def _map_kine_easing(easing_obj: Any) -> str:
    """Map KineIR v1 easing objects or CSS easing names to VSL easing identifiers.

    Preserves exact cubic-bezier control points losslessly when present.
    """
    if isinstance(easing_obj, str):
        css = easing_obj.strip().lower()
        pts = None
    elif isinstance(easing_obj, dict):
        css = str(easing_obj.get("css") or easing_obj.get("kind") or "linear").strip().lower()
        pts = easing_obj.get("points")
    else:
        return "linear"

    mapping = {
        "linear": "linear",
        "ease": "in-out-cubic",
        "ease-in": "in-cubic",
        "ease-out": "out-cubic",
        "ease-in-out": "in-out-cubic",
        "step-end": "step",
        "step": "step",
    }
    if isinstance(pts, (list, tuple)) and len(pts) == 4 and css not in mapping:
        p = [round(float(x), 6) for x in pts]
        return f"cubic-bezier({p[0]}, {p[1]}, {p[2]}, {p[3]})"
    return mapping.get(css, css if css else "linear")


def verify_kine_build_hash(data: Dict[str, Any]) -> bool:
    """Verify KineIR v1 SHA-256 buildHash if present (excluding buildHash field itself)."""
    import hashlib

    recorded = data.get("buildHash")
    if not isinstance(recorded, str) or len(recorded) != 64:
        return False
    without_hash = {k: v for k, v in data.items() if k != "buildHash"}
    canonical = json.dumps(without_hash, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest() == recorded


_VSL_PRESET_BEZIER_POINTS: Dict[str, List[float]] = {
    "in-quad": [0.55, 0.085, 0.68, 0.53],
    "out-quad": [0.25, 0.46, 0.45, 0.94],
    "in-out-quad": [0.455, 0.03, 0.515, 0.955],
    "in-sine": [0.47, 0.0, 0.745, 0.715],
    "out-sine": [0.39, 0.575, 0.565, 1.0],
    "in-out-sine": [0.445, 0.05, 0.55, 0.95],
    "in-expo": [0.95, 0.05, 0.795, 0.035],
    "out-expo": [0.19, 1.0, 0.22, 1.0],
}


def _coerce_kine_style_value(prop: str, raw_val: Any) -> Any:
    """Coerce KineIR stringified style values back to typed VSL values (numbers, colors, pairs)."""
    from .types import Color

    if isinstance(raw_val, (int, float)):
        return float(raw_val)
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if s.startswith("#"):
            try:
                return Color.from_hex(s).to_dict()
            except ValueError:
                pass
        if prop in ("fill", "stroke", "background", "color"):
            try:
                return Color.from_name(s).to_dict()
            except ValueError:
                pass
        try:
            return float(s)
        except ValueError:
            pass
        # Pair of px numbers, e.g. "80px 120px"
        parts = s.split()
        if len(parts) == 2 and all(p.endswith("px") for p in parts):
            try:
                return [float(parts[0][:-2]), float(parts[1][:-2])]
            except ValueError:
                pass
    return raw_val


def _format_vir_value_for_kine(val: Any) -> str:
    """Format a typed VSL VIR keyframe value cleanly for KineIR keyframe style maps."""
    if isinstance(val, dict):
        if val.get("kind") == "color" and val.get("hex"):
            return str(val["hex"])
        if val.get("kind") == "vec3":
            u = str(val.get("unit", ""))
            return f"{val['x']}{u} {val['y']}{u} {val['z']}{u}"
    if isinstance(val, list) and len(val) == 2 and all(isinstance(x, (int, float)) for x in val):
        return f"{val[0]}px {val[1]}px"
    return str(val)


def _vsl_easing_to_kine_obj(raw_easing: str) -> Dict[str, Any]:
    rev_map = {
        "linear": "linear",
        "in-cubic": "ease-in",
        "out-cubic": "ease-out",
        "in-out-cubic": "ease-in-out",
        "step": "step-end",
        "step-end": "step-end",
        "step-start": "step-start",
    }
    raw_lower = raw_easing.strip().lower()
    if raw_lower.startswith("cubic-bezier(") and raw_lower.endswith(")"):
        pts_str = raw_lower[len("cubic-bezier(") : -1].split(",")
        if len(pts_str) == 4:
            try:
                pts = [float(p.strip()) for p in pts_str]
                return {
                    "kind": "bezier",
                    "css": f"cubic-bezier({pts[0]}, {pts[1]}, {pts[2]}, {pts[3]})",
                    "points": pts,
                }
            except ValueError:
                pass
    if raw_lower in _VSL_PRESET_BEZIER_POINTS:
        pts = _VSL_PRESET_BEZIER_POINTS[raw_lower]
        return {
            "kind": "bezier",
            "css": f"cubic-bezier({pts[0]}, {pts[1]}, {pts[2]}, {pts[3]})",
            "points": list(pts),
        }
    return {"kind": "css", "css": rev_map.get(raw_lower, "linear")}


def _lower_kine_ir_v1(
    data: Dict[str, Any],
    target_node: str,
    source_label: str,
    diags: Optional[DiagnosticBag] = None,
    span: Optional[Span] = None,
) -> List[Dict[str, Any]]:
    """Lower KineIR v1 (`scenes[].effects[]` and `timelines[].effects[]`) into VSL channels."""
    from fractions import Fraction

    hash_ok = verify_kine_build_hash(data) if "buildHash" in data else None
    if hash_ok is False and diags is not None:
        diags.warning(
            "VSL-ADAPT-005",
            f"KineIR buildHash mismatch in '{source_label}'; motion payload does not match recorded buildHash.",
            span,
        )

    merged_channels: Dict[str, Dict[str, Any]] = {}
    containers: List[Dict[str, Any]] = list(data.get("scenes", [])) + list(data.get("timelines", []))
    for container in containers:
        c_start = _parse_kine_rational(container.get("start", {"n": "0", "d": "1"}))
        for eff in container.get("effects", []):
            eff_start = c_start + _parse_kine_rational(eff.get("start", {"n": "0", "d": "1"}))
            eff_dur = _parse_kine_rational(eff.get("duration", {"n": "0", "d": "1"}))
            vsl_easing = _map_kine_easing(eff.get("easing"))
            selector = eff.get("selector", "")

            prop_keys: Dict[str, List[Dict[str, Any]]] = {}
            for kf in eff.get("keyframes", []):
                offset_frac = Fraction(str(kf.get("offset", 0))).limit_denominator(10000)
                t_frac = eff_start + eff_dur * offset_frac
                style = kf.get("style", {})
                if not isinstance(style, dict):
                    continue
                for prop, raw_val in style.items():
                    val = _coerce_kine_style_value(prop, raw_val)
                    prop_keys.setdefault(prop, []).append({
                        "time": {"num": t_frac.numerator, "den": t_frac.denominator, "seconds": float(t_frac)},
                        "value": val,
                        "easing": vsl_easing if offset_frac > 0 else "linear",
                    })

            for prop, keys in prop_keys.items():
                keys.sort(key=lambda k: Fraction(k["time"]["num"], k["time"]["den"]))
                if prop not in merged_channels:
                    merged_channels[prop] = {
                        "target": f"{target_node}.{prop}",
                        "node": target_node,
                        "property": prop,
                        "source": source_label,
                        "kineEffectId": eff.get("id"),
                        "kineSelector": selector,
                        "kineIrVersion": 1,
                        "kineBuildHashValid": hash_ok,
                        "keys": list(keys),
                    }
                else:
                    existing_keys = merged_channels[prop]["keys"]
                    by_time = {Fraction(k["time"]["num"], k["time"]["den"]): k for k in existing_keys}
                    for nk in keys:
                        tk = Fraction(nk["time"]["num"], nk["time"]["den"])
                        # Keep existing arriving easing at segment join boundary if nk is offset 0 ("linear")
                        if tk in by_time and nk.get("easing") == "linear" and by_time[tk].get("easing") != "linear":
                            by_time[tk]["value"] = nk["value"]
                        else:
                            by_time[tk] = nk
                    merged_channels[prop]["keys"] = [by_time[t] for t in sorted(by_time.keys())]

    return list(merged_channels.values())


def export_vir_to_kine_ir(vir: Dict[str, Any]) -> Dict[str, Any]:
    """Export a VSL Video IR (VIR) document to a KineIR v1 payload (pastemedia/kine-lang)."""
    from fractions import Fraction
    import hashlib

    proj = vir.get("project", {})
    fps = proj.get("fps", {"num": 30, "den": 1})

    kine_scenes: List[Dict[str, Any]] = []
    for scene in vir.get("scenes", []):
        s_start = _parse_kine_rational(scene.get("start", {"num": 0, "den": 1}))
        s_end = _parse_kine_rational(scene.get("end", {"num": 0, "den": 1}))
        s_dur = max(Fraction(0, 1), s_end - s_start)
        effects: List[Dict[str, Any]] = []

        for idx, tr in enumerate(scene.get("tracks", [])):
            keys = tr.get("keys", [])
            if len(keys) < 2:
                continue
            prop = str(tr.get("property", "opacity"))
            node_name = str(tr.get("node", "node"))
            arriving_easings = [str(k.get("easing", "linear")).strip() for k in keys[1:]]

            if len(set(arriving_easings)) <= 1:
                # Single uniform-easing effect across all keyframes
                t0 = _parse_kine_rational(keys[0].get("time", {"num": 0, "den": 1}))
                t1 = _parse_kine_rational(keys[-1].get("time", {"num": 0, "den": 1}))
                dur = t1 - t0
                if dur <= 0:
                    continue
                easing_obj = _vsl_easing_to_kine_obj(arriving_easings[-1])
                kfs: List[Dict[str, Any]] = []
                for k in keys:
                    tk = _parse_kine_rational(k.get("time", {"num": 0, "den": 1}))
                    offset = float((tk - t0) / dur)
                    kfs.append({
                        "offset": max(0.0, min(1.0, offset)),
                        "style": {prop: _format_vir_value_for_kine(k.get("value"))},
                    })
                effects.append({
                    "id": f"{scene.get('id', 'scene')}.{node_name}.{prop}.{idx}",
                    "selector": f"#{node_name}",
                    "start": {"n": str(t0.numerator), "d": str(t0.denominator)},
                    "duration": {"n": str(dur.numerator), "d": str(dur.denominator)},
                    "iterations": 1,
                    "easing": easing_obj,
                    "keyframes": kfs,
                    "fill": "both",
                    "direction": "normal",
                    "reducedMotion": "instant",
                })
            else:
                # Multi-segment track with distinct per-segment easings -> emit lossless per-segment effects
                for seg_i in range(len(keys) - 1):
                    ka, kb = keys[seg_i], keys[seg_i + 1]
                    ta = _parse_kine_rational(ka.get("time", {"num": 0, "den": 1}))
                    tb = _parse_kine_rational(kb.get("time", {"num": 0, "den": 1}))
                    seg_dur = tb - ta
                    if seg_dur <= 0:
                        continue
                    easing_obj = _vsl_easing_to_kine_obj(str(kb.get("easing", "linear")))
                    effects.append({
                        "id": f"{scene.get('id', 'scene')}.{node_name}.{prop}.{idx}.s{seg_i}",
                        "selector": f"#{node_name}",
                        "start": {"n": str(ta.numerator), "d": str(ta.denominator)},
                        "duration": {"n": str(seg_dur.numerator), "d": str(seg_dur.denominator)},
                        "iterations": 1,
                        "easing": easing_obj,
                        "keyframes": [
                            {"offset": 0.0, "style": {prop: _format_vir_value_for_kine(ka.get("value"))}},
                            {"offset": 1.0, "style": {prop: _format_vir_value_for_kine(kb.get("value"))}},
                        ],
                        "fill": "both",
                        "direction": "normal",
                        "reducedMotion": "instant",
                    })

        kine_scenes.append({
            "id": str(scene.get("id", "scene")),
            "bind": f".{scene.get('name', 'scene')}",
            "trigger": None,
            "start": {"n": str(s_start.numerator), "d": str(s_start.denominator)},
            "end": {"n": str(s_end.numerator), "d": str(s_end.denominator)},
            "duration": {"n": str(s_dur.numerator), "d": str(s_dur.denominator)},
            "effects": effects,
        })

    payload: Dict[str, Any] = {
        "irVersion": 1,
        "project": {
            "name": str(proj.get("id", "vsl-project")),
            "version": 1,
            "fps": [int(fps.get("num", 30)), int(fps.get("den", 1))],
            "canvas": [int(proj.get("width", 1920)), int(proj.get("height", 1080))],
            "seed": int(proj.get("seed", 0)),
            "safeZone": "default",
        },
        "scenes": kine_scenes,
        "timelines": [],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload["buildHash"] = hashlib.sha256(canonical).hexdigest()
    return payload


def load_kine_tracks(
    kine_path: Path,
    target_node: str,
    diags: DiagnosticBag,
    span: Optional[Span] = None,
    fps: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Load Kine (.kine or KineIR v1 JSON) motion tracks and lower them to VSL channel format."""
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
            if isinstance(data, dict) and data.get("irVersion") == 1:
                return _lower_kine_ir_v1(data, target_node, str(kine_path), diags=diags, span=span)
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
