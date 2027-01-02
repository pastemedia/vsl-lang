"""Transactional AI patch engine (.vpatch.json) with expectedRevision verification."""

from __future__ import annotations

import copy
import hashlib
from fractions import Fraction
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .diagnostics import DiagnosticBag
from .formatter import format_module
from .parser import (
    BlockNode,
    CallExpr,
    Declaration,
    DimensionExpr,
    Keyframe,
    Module,
    NumberExpr,
    PathExpr,
    TrackNode,
    parse_source,
)
from .semantics import compile_source
from .types import FrameRate, parse_fraction_decimal


def sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _escape_vsl_string(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")


def _extract_module_fps(module: Module) -> FrameRate:
    video = next((n for n in module.nodes if n.kind == "video"), None)
    if video is not None:
        decl = next((d for d in video.declarations if d.name == "fps" and d.values), None)
        if decl is not None:
            v = decl.values[0]
            if isinstance(v, NumberExpr):
                try:
                    f = parse_fraction_decimal(v.raw)
                    if f > 0:
                        return FrameRate(f.numerator, f.denominator)
                except Exception:
                    pass
            if isinstance(v, CallExpr) and v.name == "ratio" and len(v.args) == 2:
                if isinstance(v.args[0], NumberExpr) and isinstance(v.args[1], NumberExpr):
                    try:
                        n, d = int(v.args[0].raw), int(v.args[1].raw)
                        if n > 0 and d > 0:
                            return FrameRate(n, d)
                    except Exception:
                        pass
    return FrameRate(30, 1)


def _time_expr_to_seconds(expr: Any, fps: Optional[FrameRate] = None) -> Optional[Fraction]:
    if not isinstance(expr, DimensionExpr):
        return None
    try:
        val = parse_fraction_decimal(expr.raw)
    except Exception:
        return None
    if expr.unit == "s":
        return val
    if expr.unit == "ms":
        return val / Fraction(1000, 1)
    if expr.unit == "f" and fps is not None:
        return val * Fraction(fps.den, fps.num)
    return None


def _times_match(a: DimensionExpr, b: DimensionExpr, fps: Optional[FrameRate] = None) -> bool:
    if a.unit == b.unit:
        try:
            return parse_fraction_decimal(a.raw) == parse_fraction_decimal(b.raw)
        except Exception:
            return a.raw == b.raw
    sa = _time_expr_to_seconds(a, fps)
    sb = _time_expr_to_seconds(b, fps)
    if sa is not None and sb is not None:
        return sa == sb
    return False


def _parse_value_fragment(raw_value: Any) -> List[Any]:
    """Parse a JSON patch value into VSL AST value expressions with injection guards."""
    if isinstance(raw_value, bool):
        vsl_str = "true" if raw_value else "false"
    elif isinstance(raw_value, (int, float)):
        vsl_str = str(raw_value)
    elif isinstance(raw_value, str):
        if any(ch in raw_value for ch in (";", "{", "}", "\x00")):
            raise ValueError(f"Rejected unsafe delimiter in patch value: {raw_value!r}")
        vsl_str = raw_value
    else:
        raise ValueError(f"Unsupported patch value type: {type(raw_value).__name__}")

    probe = f"@version 0.1; video _p {{ _x: {vsl_str}; }}"
    mod, diags = parse_source(probe, filename="<patch>")
    if (
        diags.has_errors
        or len(mod.nodes) != 1
        or len(mod.nodes[0].declarations) != 1
        or mod.nodes[0].children
        or mod.nodes[0].tracks
        or mod.nodes[0].rules
        or mod.rules
        or mod.imports
    ):
        raise ValueError(f"Invalid VSL value in patch: {raw_value!r}")
    return mod.nodes[0].declarations[0].values


def _parse_time_fragment(time_str: str) -> DimensionExpr:
    if any(ch in time_str for ch in (";", "{", "}", "\x00")):
        raise ValueError(f"Rejected unsafe delimiter in patch time: {time_str!r}")
    probe = f"@version 0.1; video _p {{ start: {time_str}; }}"
    mod, diags = parse_source(probe, filename="<patch>")
    if (
        diags.has_errors
        or len(mod.nodes) != 1
        or len(mod.nodes[0].declarations) != 1
        or len(mod.nodes[0].declarations[0].values) != 1
        or mod.nodes[0].children
        or mod.nodes[0].tracks
        or mod.nodes[0].rules
        or mod.rules
        or mod.imports
        or not isinstance(mod.nodes[0].declarations[0].values[0], DimensionExpr)
    ):
        raise ValueError(f"Invalid VSL time in patch: {time_str!r}")
    return mod.nodes[0].declarations[0].values[0]


def _find_node_by_path(module: Module, target_path: str) -> Optional[BlockNode]:
    parts = target_path.split("/")
    cur_list = module.nodes
    found: Optional[BlockNode] = None
    for part in parts:
        found = next((n for n in cur_list if n.name == part), None)
        if found is None:
            return None
        cur_list = found.children
    return found


def _resolve_scene_and_track_dotted(module: Module, target_path: str) -> Tuple[Optional[BlockNode], str]:
    """Split 'video/scene/group/node.prop' or 'video/scene/group.node.prop' into (scene_node, 'group.node.prop')."""
    parts = [p for p in target_path.split("/") if p]
    if len(parts) < 3:
        return None, ""
    scene = _find_node_by_path(module, "/".join(parts[:2]))
    if scene is None:
        return None, ""
    rem = ".".join(parts[2:])
    return scene, rem


def _find_track_by_path(module: Module, target_path: str) -> Optional[TrackNode]:
    scene, track_target = _resolve_scene_and_track_dotted(module, target_path)
    if scene is None or not track_target:
        return None
    return next((t for t in scene.tracks if t.target.dotted == track_target), None)


def apply_patch_text(
    source_text: str,
    patch: Dict[str, Any],
    *,
    base_dir: Optional[Path] = None,
    dry_run: bool = False,
    require_revision: bool = True,
) -> Dict[str, Any]:
    """Validate and atomically apply a .vpatch.json transaction to VSL source text."""
    actual_rev = sha256_text(source_text)
    expected_rev = patch.get("expectedRevision")
    if require_revision and not expected_rev:
        return {
            "ok": False,
            "error": "MISSING_REVISION",
            "actualRevision": actual_rev,
            "message": "expectedRevision is required to prevent concurrent overwrites.",
        }
    if expected_rev and expected_rev != actual_rev:
        return {
            "ok": False,
            "error": "REVISION_MISMATCH",
            "expectedRevision": expected_rev,
            "actualRevision": actual_rev,
            "message": "Source file hash does not match expectedRevision; aborting to prevent concurrent overwrite.",
        }

    module, p_diags = parse_source(source_text, filename="<source>")
    if p_diags.has_errors:
        return {"ok": False, "error": "PARSE_ERROR", "diagnostics": p_diags.to_list()}

    working = copy.deepcopy(module)
    fps = _extract_module_fps(working)
    ops = patch.get("operations", [])
    applied: List[Dict[str, Any]] = []
    affected_targets: List[str] = []

    for idx, op in enumerate(ops):
        kind = op.get("op")
        target = op.get("target", "")

        try:
            if kind == "set":
                node = _find_node_by_path(working, target)
                if node is None:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                prop = op.get("property")
                if not prop:
                    return {"ok": False, "error": "MISSING_PROPERTY", "operationIndex": idx}
                vals = _parse_value_fragment(op["value"])
                existing = next((d for d in node.declarations if d.name == prop), None)
                if existing is not None:
                    existing.values = vals
                else:
                    node.declarations.append(Declaration(name=prop, values=vals, span=node.span))  # type: ignore[arg-type]
                applied.append({"op": "set", "target": target, "property": prop})
                affected_targets.append(target)

            elif kind == "insert":
                parent = _find_node_by_path(working, target)
                if parent is None:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                node_kind = str(op.get("kind", "")).strip()
                node_name = str(op.get("name", "")).strip()
                if not node_kind or not node_name:
                    return {"ok": False, "error": "INVALID_INSERT_SPEC", "operationIndex": idx}
                decls: List[Declaration] = []
                for k, v in (op.get("properties") or {}).items():
                    decls.append(Declaration(name=str(k), values=_parse_value_fragment(v), span=parent.span))
                parent.children.append(
                    BlockNode(kind=node_kind, name=node_name, declarations=decls, children=[], tracks=[], rules=[], span=parent.span)
                )
                applied.append({"op": "insert", "target": f"{target}/{node_name}", "kind": node_kind})
                affected_targets.append(f"{target}/{node_name}")

            elif kind == "set-key":
                track = _find_track_by_path(working, target)
                if track is None:
                    return {"ok": False, "error": "TRACK_NOT_FOUND", "operationIndex": idx, "target": target}
                time_str = str(op.get("time", ""))
                t_expr = _parse_time_fragment(time_str)
                vals = _parse_value_fragment(op["value"])
                easing = op.get("easing")
                matched_keys = [k for k in track.keys if _times_match(k.time, t_expr, fps)]
                if not matched_keys:
                    return {"ok": False, "error": "KEY_NOT_FOUND", "operationIndex": idx, "target": target, "time": time_str}
                matched_keys[0].values = vals
                if easing is not None:
                    matched_keys[0].easing = easing
                applied.append({"op": "set-key", "target": target, "time": time_str})
                affected_targets.append(target)

            elif kind == "edit-track":
                scene, track_target = _resolve_scene_and_track_dotted(working, target)
                if scene is None or not track_target:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                raw_keys = op.get("keys")
                if not isinstance(raw_keys, list) or not raw_keys:
                    return {"ok": False, "error": "INVALID_TRACK_KEYS", "operationIndex": idx}
                new_keys: List[Keyframe] = []
                for kf in raw_keys:
                    t_expr = _parse_time_fragment(str(kf["time"]))
                    vals = _parse_value_fragment(kf["value"])
                    easing = kf.get("easing")
                    new_keys.append(Keyframe(time=t_expr, values=vals, easing=easing, span=scene.span))
                existing_track = next((t for t in scene.tracks if t.target.dotted == track_target), None)
                if existing_track is not None:
                    existing_track.keys = new_keys
                else:
                    scene.tracks.append(
                        TrackNode(target=PathExpr(parts=track_target.split("."), span=scene.span), keys=new_keys, span=scene.span)
                    )
                applied.append({"op": "edit-track", "target": target})
                affected_targets.append(target)

            elif kind == "replace-asset":
                node = _find_node_by_path(working, target)
                if node is None:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                asset_path = _escape_vsl_string(str(op.get("asset", "")))
                vals = _parse_value_fragment(f'asset("{asset_path}")')
                existing = next((d for d in node.declarations if d.name == "src"), None)
                if existing is not None:
                    existing.values = vals
                else:
                    node.declarations.append(Declaration(name="src", values=vals, span=node.span))  # type: ignore[arg-type]
                applied.append({"op": "replace-asset", "target": target, "asset": asset_path})
                affected_targets.append(target)

            elif kind == "remove":
                parts = target.split("/")
                if len(parts) < 2:
                    return {"ok": False, "error": "INVALID_REMOVE_TARGET", "operationIndex": idx, "target": target}
                parent = _find_node_by_path(working, "/".join(parts[:-1]))
                if parent is None:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                before = len(parent.children)
                parent.children = [c for c in parent.children if c.name != parts[-1]]
                if len(parent.children) == before:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                applied.append({"op": "remove", "target": target})
                affected_targets.append(target)

            elif kind == "retime":
                node = _find_node_by_path(working, target)
                if node is None:
                    return {"ok": False, "error": "TARGET_NOT_FOUND", "operationIndex": idx, "target": target}
                for field_name in ("start", "duration"):
                    if field_name in op:
                        vals = _parse_value_fragment(op[field_name])
                        existing = next((d for d in node.declarations if d.name == field_name), None)
                        if existing is not None:
                            existing.values = vals
                        else:
                            node.declarations.append(Declaration(name=field_name, values=vals, span=node.span))  # type: ignore[arg-type]
                applied.append({"op": "retime", "target": target})
                affected_targets.append(target)

            else:
                return {"ok": False, "error": "UNSUPPORTED_OP", "operationIndex": idx, "op": kind}
        except (ValueError, KeyError) as exc:
            return {"ok": False, "error": "INVALID_OPERATION", "operationIndex": idx, "message": str(exc)}

    new_source = format_module(working)
    # Atomic semantic validation before commit
    _, c_diags = compile_source(new_source, filename="<patched>", base_dir=base_dir, strict=True)
    if c_diags.has_errors:
        return {
            "ok": False,
            "error": "POST_PATCH_VALIDATION_FAILED",
            "diagnostics": c_diags.to_list(),
        }

    return {
        "ok": True,
        "dryRun": dry_run,
        "previousRevision": actual_rev,
        "newRevision": sha256_text(new_source),
        "appliedOperations": applied,
        "affectedTargets": affected_targets,
        "source": new_source,
    }
