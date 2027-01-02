"""Exact rational timeline and deterministic frame-state evaluator."""

from __future__ import annotations

import copy
from fractions import Fraction
import math
from typing import Any, Dict, List, Optional, Tuple

from .types import Color, FrameRate


def _cubic_bezier(x1: float, y1: float, x2: float, y2: float, x: float) -> float:
    """Solve parametric cubic-bezier(x1, y1, x2, y2) for y at progress x in [0, 1]."""
    x = max(0.0, min(1.0, x))
    if x <= 0.0 or x >= 1.0:
        return x
    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx
    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    def sample_x(t: float) -> float:
        return ((ax * t + bx) * t + cx) * t

    def sample_y(t: float) -> float:
        return ((ay * t + by) * t + cy) * t

    def deriv_x(t: float) -> float:
        return (3.0 * ax * t + 2.0 * bx) * t + cx

    # Newton-Raphson with bounded bisection fallback
    lo, hi, t = 0.0, 1.0, x
    for _ in range(8):
        err = sample_x(t) - x
        if abs(err) < 1e-6:
            return sample_y(t)
        dx = deriv_x(t)
        if abs(dx) < 1e-6:
            break
        t -= err / dx
        if t < lo or t > hi:
            break
    for _ in range(16):
        mid = 0.5 * (lo + hi)
        if sample_x(mid) < x:
            lo = mid
        else:
            hi = mid
    return sample_y(0.5 * (lo + hi))


def apply_easing(t: float, easing: Any) -> float:
    """Evaluate easing function on normalized segment progress t in [0, 1].

    Supports named presets, `cubic-bezier(x1, y1, x2, y2)` strings, and KineIR easing dicts.
    """
    t = max(0.0, min(1.0, t))
    if isinstance(easing, dict):
        pts = easing.get("points")
        if isinstance(pts, (list, tuple)) and len(pts) == 4:
            return _cubic_bezier(float(pts[0]), float(pts[1]), float(pts[2]), float(pts[3]), t)
        easing = easing.get("css") or easing.get("kind") or "linear"

    name = str(easing).strip().lower()
    if name.startswith("cubic-bezier(") and name.endswith(")"):
        inner = name[len("cubic-bezier(") : -1]
        parts = [p.strip() for p in inner.split(",")]
        if len(parts) == 4:
            try:
                return _cubic_bezier(float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]), t)
            except ValueError:
                return t
    if name in ("linear",):
        return t
    if name in ("step", "step-end"):
        return 1.0 if t >= 1.0 else 0.0
    if name == "step-start":
        return 0.0 if t <= 0.0 else 1.0
    if name == "in-quad":
        return t * t
    if name == "out-quad":
        return 1.0 - (1.0 - t) * (1.0 - t)
    if name == "in-out-quad":
        return 2 * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 2) / 2.0
    if name in ("in-cubic", "ease-in"):
        return t * t * t
    if name in ("out-cubic", "ease-out"):
        return 1.0 - ((1.0 - t) ** 3)
    if name in ("in-out-cubic", "ease-in-out", "ease"):
        return 4 * t * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2.0
    if name == "in-sine":
        return 1.0 - math.cos((t * math.pi) / 2.0)
    if name == "out-sine":
        return math.sin((t * math.pi) / 2.0)
    if name == "in-out-sine":
        return -(math.cos(math.pi * t) - 1.0) / 2.0
    if name == "in-expo":
        return 0.0 if t == 0.0 else 2.0 ** (10.0 * t - 10.0)
    if name == "out-expo":
        return 1.0 if t == 1.0 else 1.0 - (2.0 ** (-10.0 * t))
    return t


def interpolate_angle_shortest(a_deg: float, b_deg: float, u: float) -> float:
    """Interpolate two angles in degrees along the shortest arc."""
    delta = ((b_deg - a_deg + 180.0) % 360.0) - 180.0
    return a_deg + delta * u


def _interpolate_value(a: Any, b: Any, u: float, working_color: str = "linear-srgb", prop: str = "") -> Any:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if prop in ("rotate", "rotation", "angle"):
            return interpolate_angle_shortest(float(a), float(b), u)
        return a + (b - a) * u
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [_interpolate_value(x, y, u, working_color, prop=prop) for x, y in zip(a, b)]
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
            if prop in ("rotation", "rotate"):
                return {
                    "kind": "vec3",
                    "x": interpolate_angle_shortest(float(a["x"]), float(b["x"]), u),
                    "y": interpolate_angle_shortest(float(a["y"]), float(b["y"]), u),
                    "z": interpolate_angle_shortest(float(a["z"]), float(b["z"]), u),
                    "unit": a.get("unit", "deg"),
                }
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
    prop = str(track.get("property", ""))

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
            return _interpolate_value(keys[i]["value"], keys[i + 1]["value"], u, working_color, prop=prop)

    return keys[-1]["value"]


def _combine_additive_value(prev: Any, delta: Any, prop: str, working_color: str = "linear-srgb") -> Any:
    """Combine two concurrent track evaluations additively under `policy: additive`."""
    from .registry import PROPERTIES

    ps = PROPERTIES.get(prop)
    if isinstance(prev, (int, float)) and isinstance(delta, (int, float)):
        res = float(prev) + float(delta)
        if ps is not None:
            if ps.min_value is not None:
                res = max(ps.min_value, res)
            if ps.max_value is not None:
                res = min(ps.max_value, res)
        return res
    if isinstance(prev, list) and isinstance(delta, list) and len(prev) == len(delta):
        return [
            float(x) + float(y) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else y
            for x, y in zip(prev, delta)
        ]
    if isinstance(prev, dict) and isinstance(delta, dict):
        if prev.get("kind") == "vec3" and delta.get("kind") == "vec3":
            return {
                "kind": "vec3",
                "x": float(prev["x"]) + float(delta["x"]),
                "y": float(prev["y"]) + float(delta["y"]),
                "z": float(prev["z"]) + float(delta["z"]),
                "unit": prev.get("unit", delta.get("unit", "")),
            }
        if prev.get("kind") == "color" and delta.get("kind") == "color":
            ca = Color(prev["r"], prev["g"], prev["b"], prev["a"])
            cb = Color(delta["r"], delta["g"], delta["b"], delta["a"])
            if working_color == "linear-srgb":
                la, lb = ca.to_linear(), cb.to_linear()
                return Color.from_linear(
                    min(1.0, la[0] + lb[0]),
                    min(1.0, la[1] + lb[1]),
                    min(1.0, la[2] + lb[2]),
                    min(1.0, max(la[3], lb[3])),
                ).to_dict()
            return Color(
                min(1.0, ca.r + cb.r),
                min(1.0, ca.g + cb.g),
                min(1.0, ca.b + cb.b),
                min(1.0, max(ca.a, cb.a)),
            ).to_dict()
    return delta


def _resolve_override_node(nodes: List[Dict[str, Any]], node_target: str) -> Optional[Dict[str, Any]]:
    """Locate target node by scoped path (`group/node`), exact ID, or leaf name."""
    if "/" in node_target:
        parts = [p for p in node_target.split("/") if p]
        cur_list = nodes
        found: Optional[Dict[str, Any]] = None
        for part in parts:
            found = next((n for n in cur_list if n.get("name") == part or n.get("id") == part), None)
            if found is None:
                return None
            cur_list = found.get("children", [])
        return found

    matches: List[Dict[str, Any]] = []

    def collect_id(lst: List[Dict[str, Any]]) -> None:
        for n in lst:
            if n.get("id") == node_target:
                matches.append(n)
            if n.get("children"):
                collect_id(n["children"])

    collect_id(nodes)
    if matches:
        return matches[0]

    def collect_name(lst: List[Dict[str, Any]]) -> None:
        for n in lst:
            if n.get("name") == node_target:
                matches.append(n)
            if n.get("children"):
                collect_name(n["children"])

    collect_name(nodes)
    return matches[0] if matches else None


def _apply_override_tree(
    nodes: List[Dict[str, Any]],
    node_target: str,
    prop: str,
    value: Any,
    *,
    additive: bool = False,
    written_channels: Optional[set[Tuple[str, str]]] = None,
    working_color: str = "linear-srgb",
) -> bool:
    """Apply animated property override by scoped path (`group/node` or `id`) or unique leaf name."""
    found = _resolve_override_node(nodes, node_target)
    if found is None:
        return False
    chan_key = (str(found.get("id", node_target)), prop)
    if additive and written_channels is not None and chan_key in written_channels and prop in found["properties"]:
        found["properties"][prop] = _combine_additive_value(found["properties"][prop], value, prop, working_color=working_color)
    else:
        found["properties"][prop] = value
    if written_channels is not None:
        written_channels.add(chan_key)
    return True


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
    additive = proj.get("policy") == "additive"

    active_scenes: List[Dict[str, Any]] = []
    for scene in vir.get("scenes", []):
        s_start = Fraction(scene["start"]["num"], scene["start"]["den"])
        s_end = Fraction(scene["end"]["num"], scene["end"]["den"])
        if s_start <= t < s_end:
            local_t = t - s_start
            nodes_copy = copy.deepcopy(scene["nodes"])
            written_channels: set[Tuple[str, str]] = set()
            for tr in scene.get("tracks", []):
                val = evaluate_track(tr, local_t, working_color=working_color)
                if val is not None:
                    _apply_override_tree(
                        nodes_copy,
                        tr["node"],
                        tr["property"],
                        val,
                        additive=additive,
                        written_channels=written_channels,
                        working_color=working_color,
                    )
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
