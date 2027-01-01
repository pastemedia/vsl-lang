"""Exact rational timeline and deterministic frame-state evaluator."""

from __future__ import annotations

import copy
from fractions import Fraction
import math
from typing import Any, Dict, List, Optional, Tuple

from .types import Color, FrameRate


def apply_easing(t: float, easing: str) -> float:
    """Evaluate easing function on normalized segment progress t in [0, 1]."""
    t = max(0.0, min(1.0, t))
    if easing == "linear":
        return t
    if easing == "step":
        return 1.0 if t >= 1.0 else 0.0
    if easing == "in-quad":
        return t * t
    if easing == "out-quad":
        return 1.0 - (1.0 - t) * (1.0 - t)
    if easing == "in-out-quad":
        return 2 * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 2) / 2.0
    if easing == "in-cubic":
        return t * t * t
    if easing == "out-cubic":
        return 1.0 - ((1.0 - t) ** 3)
    if easing == "in-out-cubic":
        return 4 * t * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2.0
    if easing == "in-sine":
        return 1.0 - math.cos((t * math.pi) / 2.0)
    if easing == "out-sine":
        return math.sin((t * math.pi) / 2.0)
    if easing == "in-out-sine":
        return -(math.cos(math.pi * t) - 1.0) / 2.0
    if easing == "in-expo":
        return 0.0 if t == 0.0 else 2.0 ** (10.0 * t - 10.0)
    if easing == "out-expo":
        return 1.0 if t == 1.0 else 1.0 - (2.0 ** (-10.0 * t))
    return t


def _interpolate_value(a: Any, b: Any, u: float, working_color: str = "linear-srgb") -> Any:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a + (b - a) * u
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [_interpolate_value(x, y, u, working_color) for x, y in zip(a, b)]
    if isinstance(a, dict) and isinstance(b, dict):
        if a.get("kind") == "color" and b.get("kind") == "color":
            ca = Color(a["r"], a["g"], a["b"], a["a"])
            cb = Color(b["r"], b["g"], b["b"], b["a"])
            if working_color == "linear-srgb":
                la = ca.to_linear()
                lb = cb.to_linear()
                mixed = tuple(la[i] + (lb[i] - la[i]) * u for i in range(4))
                return Color.from_linear(*mixed).to_dict()
            return Color(
                ca.r + (cb.r - ca.r) * u,
                ca.g + (cb.g - ca.g) * u,
                ca.b + (cb.b - ca.b) * u,
                ca.a + (cb.a - ca.a) * u,
            ).to_dict()
        if a.get("kind") == "vec3" and b.get("kind") == "vec3":
            return {
                "kind": "vec3",
                "x": a["x"] + (b["x"] - a["x"]) * u,
                "y": a["y"] + (b["y"] - a["y"]) * u,
                "z": a["z"] + (b["z"] - a["z"]) * u,
                "unit": a.get("unit", ""),
            }
    # Discrete fallback: step
    return b if u >= 1.0 else a


def evaluate_track(track: Dict[str, Any], local_time: Fraction, working_color: str = "linear-srgb") -> Any:
    """Evaluate a sorted keyframe track at exact rational scene-local time."""
    keys = track.get("keys", [])
    if not keys:
        return None

    first_t = Fraction(keys[0]["time"]["num"], keys[0]["time"]["den"])
    if local_time <= first_t:
        return keys[0]["value"]

    last_t = Fraction(keys[-1]["time"]["num"], keys[-1]["time"]["den"])
    if local_time >= last_t:
        return keys[-1]["value"]

    for i in range(len(keys) - 1):
        t0 = Fraction(keys[i]["time"]["num"], keys[i]["time"]["den"])
        t1 = Fraction(keys[i + 1]["time"]["num"], keys[i + 1]["time"]["den"])
        if t0 <= local_time <= t1:
            if t1 == t0:
                return keys[i + 1]["value"]
            raw_t = float((local_time - t0) / (t1 - t0))
            # Easing on destination key controls segment arriving at it (Spec §4.5)
            easing = keys[i + 1].get("easing", "linear")
            u = apply_easing(raw_t, easing)
            return _interpolate_value(keys[i]["value"], keys[i + 1]["value"], u, working_color)

    return keys[-1]["value"]


def _apply_override_tree(nodes: List[Dict[str, Any]], node_name: str, prop: str, value: Any) -> None:
    for n in nodes:
        if n["name"] == node_name:
            n["properties"][prop] = value
        if n.get("children"):
            _apply_override_tree(n["children"], node_name, prop, value)


def evaluate_frame_state(vir: Dict[str, Any], frame_index: int) -> Dict[str, Any]:
    """Deterministically evaluate active scenes and node properties at frame n.

    Frame n evaluates at exact rational time n * fps.den / fps.num.
    Scene intervals are half-open [start, end).
    Seek-independent: depends strictly on VIR and frame_index.
    """
    proj = vir["project"]
    fps = FrameRate(proj["fps"]["num"], proj["fps"]["den"])
    t = fps.frame_time(frame_index)
    working_color = proj.get("workingColor", "linear-srgb")

    active_scenes: List[Dict[str, Any]] = []
    for scene in vir.get("scenes", []):
        s_start = Fraction(scene["start"]["num"], scene["start"]["den"])
        s_end = Fraction(scene["end"]["num"], scene["end"]["den"])
        if s_start <= t < s_end:
            local_t = t - s_start
            nodes_copy = copy.deepcopy(scene["nodes"])
            for tr in scene.get("tracks", []):
                val = evaluate_track(tr, local_t, working_color=working_color)
                if val is not None:
                    _apply_override_tree(nodes_copy, tr["node"], tr["property"], val)
            active_scenes.append({
                "id": scene["id"],
                "name": scene["name"],
                "localTime": {"num": local_t.numerator, "den": local_t.denominator, "seconds": float(local_t)},
                "properties": copy.deepcopy(scene["properties"]),
                "nodes": nodes_copy,
            })

    # Check active transitions
    active_transitions: List[Dict[str, Any]] = []
    for tr in vir.get("transitions", []):
        tp = tr["properties"]
        t_start_d = tp.get("start", {"num": 0, "den": 1})
        t_dur_d = tp.get("duration", {"num": 1, "den": 1})
        t_start = Fraction(t_start_d["num"], t_start_d["den"])
        t_dur = Fraction(t_dur_d["num"], t_dur_d["den"])
        if t_dur > 0 and t_start <= t < t_start + t_dur:
            progress = float((t - t_start) / t_dur)
            active_transitions.append({
                "id": tr["id"],
                "kind": tp.get("kind", "crossfade"),
                "from": tp.get("from", {}).get("path"),
                "to": tp.get("to", {}).get("path"),
                "progress": progress,
            })

    return {
        "frameIndex": frame_index,
        "time": {"num": t.numerator, "den": t.denominator, "seconds": float(t)},
        "width": proj["width"],
        "height": proj["height"],
        "background": proj["background"],
        "workingColor": working_color,
        "activeScenes": active_scenes,
        "activeTransitions": active_transitions,
    }
