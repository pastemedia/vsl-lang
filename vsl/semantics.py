"""Semantic analysis, style cascade resolution, and Video IR (VIR) compiler."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .adapters import build_capability_report, load_gsl_tokens, load_kine_tracks
from .diagnostics import DiagnosticBag, Span, VslError
from .parser import (
    BlockNode,
    CallExpr,
    ColorExpr,
    Declaration,
    DimensionExpr,
    IdentExpr,
    Module,
    NumberExpr,
    PathExpr,
    RuleNode,
    StringExpr,
    TrackNode,
    ValueExpr,
    parse_source,
)
from .registry import KNOWN_EASINGS, NODES, PROPERTIES
from .security import normalize_rel_path, resolve_under_root
from .types import Color, FrameRate, RasterLength, RationalTime, parse_fraction_decimal


VIR_SCHEMA_VERSION = "0.1"

_CSS_EASING_ALIASES = ("ease", "ease-in", "ease-out", "ease-in-out", "step-start", "step-end")


def _hash_file(path: Path) -> Optional[str]:
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _is_valid_easing(easing: str) -> bool:
    if easing in KNOWN_EASINGS or easing in _CSS_EASING_ALIASES:
        return True
    low = easing.strip().lower()
    if low.startswith("cubic-bezier(") and low.endswith(")"):
        parts = [p.strip() for p in low[len("cubic-bezier(") : -1].split(",")]
        if len(parts) != 4:
            return False
        try:
            x1, y1, x2, y2 = (float(p) for p in parts)
        except ValueError:
            return False
        return (
            all(math.isfinite(v) for v in (x1, y1, x2, y2))
            and 0.0 <= x1 <= 1.0
            and 0.0 <= x2 <= 1.0
        )
    return False


def _resolve_import_token(path_expr: PathExpr, imports: Dict[str, Dict[str, Any]]) -> Any:
    if not path_expr.parts:
        return None
    root = path_expr.parts[0]
    if root not in imports:
        return None
    cur: Any = imports[root]
    for seg in path_expr.parts[1:]:
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        else:
            return None
    return cur


class Compiler:
    """Validates a parsed VSL Module and lowers it to canonical Video IR (VIR)."""

    def __init__(
        self,
        module: Module,
        diags: DiagnosticBag,
        *,
        base_dir: Optional[Path] = None,
        strict: bool = True,
        source_text: str = "",
    ) -> None:
        self.module = module
        self.diags = diags
        self.base_dir = (base_dir or Path.cwd()).resolve()
        self.strict = strict
        self.source_text = source_text
        self.imports: Dict[str, Dict[str, Any]] = {}
        self.assets: Dict[str, Dict[str, Any]] = {}
        self.fps = FrameRate(30, 1)
        self.video_size: Tuple[float, float] = (1920.0, 1080.0)
        self.profile_version = "0.1"

    def _lock_asset_path(
        self,
        raw_rel: str,
        span: Optional[Span],
        err_code: str,
        *,
        warn_missing: bool = True,
    ) -> Optional[Tuple[str, Path, Optional[str]]]:
        try:
            norm_rel = normalize_rel_path(raw_rel)
            full = resolve_under_root(self.base_dir, norm_rel)
        except ValueError as exc:
            self.diags.error(
                err_code,
                f"Unsafe path rejected: {raw_rel!r} ({exc}).",
                span,
            )
            return None
        exists = full.exists() and full.is_file()
        digest = _hash_file(full) if exists else None
        self.assets[norm_rel] = {
            "path": norm_rel,
            "exists": exists,
            "sha256": digest,
            "bytes": full.stat().st_size if exists else 0,
        }
        if warn_missing and not exists:
            self.diags.warning(
                "VSL-ASSET-001",
                f"Referenced asset not found on disk: {norm_rel!r}.",
                span,
                suggested_repair=f"Place the file at {norm_rel} or update asset(\"...\").",
            )
        return norm_rel, full, digest

    def compile(self) -> Dict[str, Any]:
        # 1. Check @version
        if self.module.version is None:
            self.diags.warning(
                "VSL-SEM-001",
                "Missing @version directive; defaulting to 0.1.",
                self.module.span,
                suggested_repair="Add `@version 0.1;` at line 1.",
            )
        else:
            self.profile_version = self.module.version.version
            if self.profile_version not in ("0.1", "0.2", "0.3"):
                self.diags.error(
                    "VSL-SEM-002",
                    f"Unsupported @version {self.profile_version!r}. Supported: 0.1, 0.2, 0.3.",
                    self.module.version.span,
                )

        # 2. Resolve @import (GSL / GIR modules) with strict root containment + asset locking
        for imp in self.module.imports:
            locked = self._lock_asset_path(imp.path, imp.span, "VSL-SEC-003", warn_missing=False)
            if locked is None:
                continue
            _, imp_path, _ = locked
            self.imports[imp.alias] = load_gsl_tokens(imp_path, self.diags, imp.span)

        # 3. Locate video root node
        video_nodes = [n for n in self.module.nodes if n.kind == "video"]
        if not video_nodes:
            self.diags.error("VSL-SEM-003", "Module must contain a `video <name> { ... }` block.", self.module.span)
            return {}
        if len(video_nodes) > 1:
            self.diags.warning("VSL-SEM-004", "Multiple `video` blocks found; compiling the first.", video_nodes[1].span)

        video = video_nodes[0]
        return self._compile_video(video)

    def _compile_video(self, video: BlockNode) -> Dict[str, Any]:
        # First pass on video declarations: extract fps first so frame-unit times (`12f`) resolve accurately
        raw_decls = {d.name: d for d in video.declarations}
        if "fps" in raw_decls:
            self.fps = self._eval_fps(raw_decls["fps"])

        video_props = self._eval_declarations(video, video.declarations, inherited={}, ref_box=self.video_size, allow_percent_size=False)

        # Canvas size
        size_val = video_props.get("size", [1920.0, 1080.0])
        width = int(round(size_val[0]))
        height = int(round(size_val[1]))
        if width <= 0 or height <= 0:
            self.diags.error("VSL-SEM-005", f"Video dimensions must be positive, got {width}x{height}.", video.span)
        else:
            self.video_size = (float(width), float(height))

        # Duration & exact rational frame count
        dur_dict = video_props.get("duration")
        if dur_dict is None:
            self.diags.error("VSL-SEM-006", "Video block requires an explicit `duration` (e.g. `duration: 10s;`).", video.span)
            duration_frac = Fraction(1, 1)
        else:
            duration_frac = Fraction(dur_dict["num"], dur_dict["den"])
            if duration_frac <= 0:
                self.diags.error("VSL-SEM-007", "Video duration must be positive.", video.span)
                duration_frac = Fraction(1, 1)

        frame_count, aligned = self.fps.frame_count(duration_frac)
        if not aligned:
            self.diags.warning(
                "VSL-TIME-001",
                f"Video duration ({float(duration_frac):.6f}s) is not frame-aligned at {self.fps.num}/{self.fps.den} fps; emitting ceil = {frame_count} frames.",
                video.span,
            )

        conflict_policy = video_props.get("policy", "reject")
        all_rules = list(self.module.rules) + list(video.rules)

        scenes: List[Dict[str, Any]] = []
        outputs: List[Dict[str, Any]] = []
        audio_tracks: List[Dict[str, Any]] = []
        transitions: List[Dict[str, Any]] = []

        seen_scene_names: set[str] = set()
        for child in video.children:
            if child.kind == "scene":
                if child.name in seen_scene_names:
                    self.diags.error("VSL-SEM-008", f"Duplicate scene name '{child.name}'.", child.span)
                seen_scene_names.add(child.name)
                scenes.append(self._compile_scene(video.name, child, all_rules, conflict_policy))
            elif child.kind == "output":
                out_props = self._eval_declarations(child, child.declarations, inherited={}, ref_box=self.video_size)
                outputs.append({"id": f"{video.name}/{child.name}", "name": child.name, "properties": out_props})
            elif child.kind == "audio":
                aud_props = self._eval_declarations(child, child.declarations, inherited={}, ref_box=self.video_size)
                audio_tracks.append({"id": f"{video.name}/{child.name}", "name": child.name, "properties": aud_props})
            elif child.kind == "transition":
                tr_props = self._eval_declarations(child, child.declarations, inherited={}, ref_box=self.video_size)
                transitions.append({"id": f"{video.name}/{child.name}", "name": child.name, "properties": tr_props})
            else:
                self.diags.error("VSL-SEM-009", f"Node '{child.kind}' is not allowed directly inside 'video'.", child.span)

        # Validate primary scene intervals: half-open [start, end), no overlaps in v0.1 unless covered by transition
        transition_pairs = {((t["properties"].get("from") or {}).get("path"), (t["properties"].get("to") or {}).get("path")) for t in transitions}
        sorted_scenes = sorted(scenes, key=lambda s: (Fraction(s["start"]["num"], s["start"]["den"]), s["name"]))
        for idx in range(len(sorted_scenes) - 1):
            a = sorted_scenes[idx]
            b = sorted_scenes[idx + 1]
            a_end = Fraction(a["end"]["num"], a["end"]["den"])
            b_start = Fraction(b["start"]["num"], b["start"]["den"])
            if b_start < a_end:
                if (a["name"], b["name"]) not in transition_pairs:
                    self.diags.error(
                        "VSL-TIME-002",
                        f"Overlapping primary scenes '{a['name']}' (ends {float(a_end)}s) and '{b['name']}' (starts {float(b_start)}s). Use an explicit `transition` node in v0.2+ or make intervals half-open [start, end).",
                        related_target=b["id"],
                    )

        source_hash = "sha256:" + hashlib.sha256(self.source_text.encode("utf-8")).hexdigest() if self.source_text else ""

        vir: Dict[str, Any] = {
            "virVersion": VIR_SCHEMA_VERSION,
            "vslVersion": self.profile_version,
            "sourceHash": source_hash,
            "project": {
                "id": video.name,
                "width": width,
                "height": height,
                "fps": self.fps.to_dict(),
                "duration": {"num": duration_frac.numerator, "den": duration_frac.denominator, "seconds": float(duration_frac)},
                "frameCount": frame_count,
                "seed": video_props.get("seed", 0),
                "background": video_props.get("background", Color.from_hex("#000000").to_dict()),
                "workingColor": video_props.get("working-color", "linear-srgb"),
                "policy": conflict_policy,
            },
            "assets": self.assets,
            "scenes": scenes,
            "transitions": transitions,
            "audio": audio_tracks,
            "outputs": outputs,
        }
        vir["capabilities"] = build_capability_report(vir, backend="cpu-2d")
        return vir

    def _compile_scene(
        self,
        video_name: str,
        scene: BlockNode,
        inherited_rules: List[RuleNode],
        conflict_policy: str,
    ) -> Dict[str, Any]:
        scene_id = f"{video_name}/{scene.name}"
        scene_rules = inherited_rules + list(scene.rules)
        props = self._eval_declarations(scene, scene.declarations, inherited={}, rules=scene_rules, ref_box=self.video_size)

        start_d = props.get("start", {"num": 0, "den": 1, "seconds": 0.0})
        dur_d = props.get("duration")
        if dur_d is None:
            self.diags.error("VSL-SEM-010", f"Scene '{scene.name}' requires an explicit `duration`.", scene.span)
            dur_frac = Fraction(1, 1)
        else:
            dur_frac = Fraction(dur_d["num"], dur_d["den"])
            if dur_frac <= 0:
                self.diags.error("VSL-SEM-011", f"Scene '{scene.name}' duration must be positive.", scene.span)
                dur_frac = Fraction(1, 1)

        start_frac = Fraction(start_d["num"], start_d["den"])
        end_frac = start_frac + dur_frac

        nodes: List[Dict[str, Any]] = []
        path_index: Dict[str, Tuple[Dict[str, Any], Tuple[float, float]]] = {}
        leaf_index: Dict[str, List[Tuple[str, Dict[str, Any], Tuple[float, float]]]] = {}
        motion_children: List[BlockNode] = []
        extra_tracks: List[Dict[str, Any]] = []

        # Inheritable defaults from scene
        inherited_props = {k: v for k, v in props.items() if k in PROPERTIES and PROPERTIES[k].inheritable}

        for child in scene.children:
            if child.kind == "motion":
                motion_children.append(child)
                continue
            compiled = self._compile_node(scene_id, child, scene_rules, inherited_props, ref_box=self.video_size, rel_prefix="", path_index=path_index, leaf_index=leaf_index)
            nodes.append(compiled)

        for mchild in motion_children:
            mprops = self._eval_declarations(mchild, mchild.declarations, inherited={}, ref_box=self.video_size)
            src_ref = mprops.get("src")
            target_ref = mprops.get("target")
            if src_ref and target_ref:
                try:
                    kine_path = resolve_under_root(self.base_dir, src_ref["path"])
                except ValueError as exc:
                    self.diags.error("VSL-SEC-004", f"Unsafe motion asset path rejected: {exc}", mchild.span)
                    continue
                raw_target = str(target_ref["path"]).replace(".", "/")
                resolved_target = raw_target if raw_target in path_index else str(target_ref["path"])
                extra_tracks.extend(
                    load_kine_tracks(kine_path, resolved_target, self.diags, mchild.span, fps=self.fps.fraction)
                )

        # Compile tracks & detect animation conflicts
        tracks: List[Dict[str, Any]] = []
        writers: Dict[str, List[str]] = {}

        for tr in scene.tracks:
            compiled_tr = self._compile_track(scene_id, tr, path_index, leaf_index)
            if compiled_tr is not None:
                key_id = compiled_tr["target"]
                writers.setdefault(key_id, []).append("vsl-track")
                tracks.append(compiled_tr)

        for etr in extra_tracks:
            key_id = etr["target"]
            writers.setdefault(key_id, []).append(etr.get("source", "kine"))
            tracks.append(etr)

        for target_chan, sources in writers.items():
            if len(sources) > 1 and conflict_policy == "reject":
                self.diags.error(
                    "VSL-ANIM-001",
                    f"Animation conflict on channel '{target_chan}': {len(sources)} writers ({', '.join(sources)}) with policy 'reject'.",
                    scene.span,
                    related_target=f"{scene_id}/{target_chan}",
                    suggested_repair="Remove duplicate track or set `policy: last-wins;` or `policy: additive;` on the video block.",
                )

        return {
            "id": scene_id,
            "name": scene.name,
            "start": {"num": start_frac.numerator, "den": start_frac.denominator, "seconds": float(start_frac)},
            "duration": {"num": dur_frac.numerator, "den": dur_frac.denominator, "seconds": float(dur_frac)},
            "end": {"num": end_frac.numerator, "den": end_frac.denominator, "seconds": float(end_frac)},
            "properties": props,
            "nodes": nodes,
            "tracks": tracks,
        }

    def _compile_node(
        self,
        parent_id: str,
        node: BlockNode,
        rules: List[RuleNode],
        inherited: Dict[str, Any],
        *,
        ref_box: Tuple[float, float],
        rel_prefix: str,
        path_index: Dict[str, Tuple[Dict[str, Any], Tuple[float, float]]],
        leaf_index: Dict[str, List[Tuple[str, Dict[str, Any], Tuple[float, float]]]],
    ) -> Dict[str, Any]:
        node_id = f"{parent_id}/{node.name}"
        rel_path = f"{rel_prefix}/{node.name}" if rel_prefix else node.name
        if node.kind not in NODES:
            self.diags.error("VSL-SEM-012", f"Unknown node kind '{node.kind}'.", node.span)

        props = self._eval_declarations(node, node.declarations, inherited=inherited, rules=rules, ref_box=ref_box)
        child_inherited = dict(inherited)
        for k, v in props.items():
            if k in PROPERTIES and PROPERTIES[k].inheritable:
                child_inherited[k] = v

        sz = props.get("size")
        child_box = (float(sz[0]), float(sz[1])) if isinstance(sz, list) and len(sz) == 2 else ref_box

        children: List[Dict[str, Any]] = []
        for c in node.children:
            children.append(
                self._compile_node(
                    node_id,
                    c,
                    rules,
                    child_inherited,
                    ref_box=child_box,
                    rel_prefix=rel_path,
                    path_index=path_index,
                    leaf_index=leaf_index,
                )
            )

        compiled = {
            "id": node_id,
            "kind": node.kind,
            "name": node.name,
            "properties": props,
            "children": children,
            "span": node.span.to_dict() if node.span else None,
        }
        path_index[rel_path] = (compiled, ref_box)
        leaf_index.setdefault(node.name, []).append((rel_path, compiled, ref_box))
        return compiled

    def _compile_track(
        self,
        scene_id: str,
        track: TrackNode,
        path_index: Dict[str, Tuple[Dict[str, Any], Tuple[float, float]]],
        leaf_index: Dict[str, List[Tuple[str, Dict[str, Any], Tuple[float, float]]]],
    ) -> Optional[Dict[str, Any]]:
        parts = track.target.parts
        if len(parts) < 2:
            self.diags.error(
                "VSL-ANIM-002",
                f"Track target '{track.target.dotted}' must be `<node>.<property>` or `<group>.<node>.<property>`.",
                track.target.span,
            )
            return None

        prop_name = parts[-1]
        if len(parts) > 2:
            rel_target = "/".join(parts[:-1])
            if rel_target not in path_index:
                self.diags.error(
                    "VSL-ANIM-003",
                    f"Scoped track target node '{rel_target}' not found in scene '{scene_id}'.",
                    track.target.span,
                    related_target=track.target.dotted,
                )
                return None
            resolved_node = rel_target
            _, parent_box = path_index[rel_target]
        else:
            leaf_name = parts[0]
            matches = leaf_index.get(leaf_name, [])
            if not matches:
                self.diags.error(
                    "VSL-ANIM-003",
                    f"Track target node '{leaf_name}' not found in scene '{scene_id}'.",
                    track.target.span,
                    related_target=track.target.dotted,
                )
                return None
            if len(matches) > 1:
                candidates = ", ".join(m[0].replace("/", ".") for m in matches)
                self.diags.error(
                    "VSL-ANIM-008",
                    f"Ambiguous track target '{leaf_name}' matches {len(matches)} nodes in scene '{scene_id}' ({candidates}).",
                    track.target.span,
                    related_target=track.target.dotted,
                    suggested_repair=f"Qualify with parent scope, e.g. `track {matches[0][0].replace('/', '.')}.{prop_name}`.",
                )
                return None
            resolved_node, _, parent_box = matches[0]

        prop_spec = PROPERTIES.get(prop_name)
        if prop_spec is None:
            self.diags.error("VSL-ANIM-004", f"Unknown animated property '{prop_name}'.", track.target.span)
            return None
        if not prop_spec.animatable:
            self.diags.error("VSL-ANIM-005", f"Property '{prop_name}' is not animatable.", track.target.span)
            return None

        seen_times: set[Fraction] = set()
        compiled_keys: List[Dict[str, Any]] = []
        for kf in track.keys:
            try:
                rt = RationalTime.from_unit(kf.time.raw, kf.time.unit, self.fps)
            except ValueError:
                self.diags.error(
                    "VSL-TIME-003",
                    f"Invalid time unit '{kf.time.unit}' on keyframe; expected s, ms, or f.",
                    kf.time.span,
                    expected_type="time",
                )
                continue
            if rt.seconds < 0:
                self.diags.error("VSL-TIME-004", "Keyframe time cannot be negative.", kf.time.span)
                continue
            if rt.seconds in seen_times:
                self.diags.error(
                    "VSL-ANIM-006",
                    f"Duplicate keyframe time {kf.time.raw}{kf.time.unit} on track '{track.target.dotted}'.",
                    kf.span,
                )
                continue
            seen_times.add(rt.seconds)

            easing = kf.easing or "linear"
            if not _is_valid_easing(easing):
                self.diags.error(
                    "VSL-ANIM-007",
                    f"Unknown or invalid easing '{easing}'. Expected a preset ({', '.join(KNOWN_EASINGS)}) or cubic-bezier(x1, y1, x2, y2) with x1, x2 in [0, 1].",
                    kf.span,
                )
                easing = "linear"

            val = self._eval_property_value(prop_name, kf.values, kf.span, ref_box=parent_box)
            compiled_keys.append({
                "time": rt.to_dict(),
                "value": val,
                "easing": easing,
            })

        compiled_keys.sort(key=lambda k: Fraction(k["time"]["num"], k["time"]["den"]))
        canonical_target = f"{resolved_node}.{prop_name}"
        return {
            "target": canonical_target,
            "node": resolved_node,
            "property": prop_name,
            "keys": compiled_keys,
        }

    def _eval_declarations(
        self,
        node: BlockNode,
        declarations: List[Declaration],
        *,
        inherited: Dict[str, Any],
        rules: Optional[List[RuleNode]] = None,
        ref_box: Tuple[float, float] = (1920.0, 1080.0),
        allow_percent_size: bool = True,
    ) -> Dict[str, Any]:
        # Cascade: default < inherited < rules (type < .class < #id, source order) < explicit
        result: Dict[str, Any] = {}
        spec = NODES.get(node.kind)
        if spec:
            for pname in spec.properties:
                ps = PROPERTIES[pname]
                if ps.default is not None:
                    result[pname] = self._default_to_ir(ps)

        # Inherited
        for k, v in inherited.items():
            if spec is None or k in spec.properties:
                result[k] = v

        # Determine node class if declared
        node_classes: List[str] = []
        for d in declarations:
            if d.name == "class" and d.values:
                v0 = d.values[0]
                if isinstance(v0, (StringExpr, IdentExpr)):
                    raw_cls = v0.value if isinstance(v0, StringExpr) else v0.name
                    node_classes.extend(raw_cls.split())

        # Matching rules ordered by specificity: type (1) < class (2) < id (3)
        if rules:
            matched: List[Tuple[int, int, RuleNode]] = []
            for idx, r in enumerate(rules):
                if r.selector_kind == "type" and r.selector_name == node.kind:
                    matched.append((1, idx, r))
                elif r.selector_kind == "class" and r.selector_name in node_classes:
                    matched.append((2, idx, r))
                elif r.selector_kind == "id" and r.selector_name == node.name:
                    matched.append((3, idx, r))
            matched.sort(key=lambda t: (t[0], t[1]))
            for _, _, r in matched:
                for d in r.declarations:
                    val = self._eval_property_value(d.name, d.values, d.span, ref_box=ref_box)
                    if val is not None:
                        result[d.name] = val

        # Explicit declarations
        for d in declarations:
            if d.name not in PROPERTIES:
                if self.strict:
                    self.diags.error(
                        "VSL-TYPE-001",
                        f"Unknown property '{d.name}' on '{node.kind} {node.name}'.",
                        d.span,
                        suggested_repair="Check the VSL property registry for valid property names.",
                    )
                continue
            if spec is not None and d.name not in spec.properties and self.strict:
                self.diags.warning(
                    "VSL-TYPE-002",
                    f"Property '{d.name}' is not standard on '{node.kind}' nodes.",
                    d.span,
                )
            allow_pct = allow_percent_size or d.name != "size"
            val = self._eval_property_value(d.name, d.values, d.span, ref_box=ref_box, allow_percent=allow_pct)
            if val is not None:
                result[d.name] = val

        return result

    def _default_to_ir(self, ps: Any) -> Any:
        if ps.value_type == "color" and isinstance(ps.default, str):
            if ps.default.startswith("#"):
                return Color.from_hex(ps.default).to_dict()
            return Color.from_name(ps.default).to_dict()
        return ps.default

    def _eval_fps(self, decl: Declaration) -> FrameRate:
        if not decl.values:
            self.diags.error("VSL-TYPE-003", "Missing fps value.", decl.span, expected_type="fps")
            return FrameRate(30, 1)
        v = decl.values[0]
        if isinstance(v, NumberExpr):
            f = parse_fraction_decimal(v.raw)
            if f <= 0:
                self.diags.error("VSL-TYPE-004", "fps must be positive.", v.span, expected_type="fps")
                return FrameRate(30, 1)
            return FrameRate(f.numerator, f.denominator)
        if isinstance(v, CallExpr) and v.name == "ratio" and len(v.args) == 2:
            if isinstance(v.args[0], NumberExpr) and isinstance(v.args[1], NumberExpr):
                num = int(v.args[0].raw)
                den = int(v.args[1].raw)
                if num > 0 and den > 0:
                    return FrameRate(num, den)
        self.diags.error("VSL-TYPE-004", "Invalid fps; expected positive number or ratio(num, den).", decl.span, expected_type="fps")
        return FrameRate(30, 1)

    def _eval_property_value(
        self,
        prop_name: str,
        values: List[ValueExpr],
        span: Span,
        *,
        ref_box: Tuple[float, float] = (1920.0, 1080.0),
        allow_percent: bool = True,
    ) -> Any:
        ps = PROPERTIES.get(prop_name)
        if ps is None or not values:
            return None

        vt = ps.value_type
        v0 = values[0]

        # Resolve imported GSL token references like `brand.palette.ink`
        if isinstance(v0, PathExpr):
            resolved = _resolve_import_token(v0, self.imports)
            if resolved is not None:
                if isinstance(resolved, str) and resolved.startswith("#"):
                    v0 = ColorExpr(value=resolved, span=v0.span)
                    values = [v0]
                elif isinstance(resolved, str):
                    v0 = StringExpr(value=resolved, span=v0.span)
                    values = [v0]

        if vt == "fps":
            return self.fps.to_dict()

        if vt == "time":
            if isinstance(v0, DimensionExpr):
                try:
                    return RationalTime.from_unit(v0.raw, v0.unit, self.fps).to_dict()
                except ValueError:
                    pass
            self.diags.error("VSL-TYPE-005", f"Property '{prop_name}' expects time with unit s, ms, or f.", span, expected_type="time")
            return None

        if vt == "raster_pair":
            allowed_units = ("px", "%") if allow_percent else ("px",)
            if len(values) == 2 and all(isinstance(x, DimensionExpr) and x.unit in allowed_units for x in values):
                d0: DimensionExpr = values[0]  # type: ignore[assignment]
                d1: DimensionExpr = values[1]  # type: ignore[assignment]
                a = RasterLength(float(d0.raw), d0.unit).resolve(ref_box[0])
                b = RasterLength(float(d1.raw), d1.unit).resolve(ref_box[1])
                if prop_name == "size" and (a < 0 or b < 0):
                    self.diags.error("VSL-TYPE-006", "Size dimensions must be nonnegative.", span, expected_type="raster_pair")
                return [a, b]
            unit_hint = "px" if not allow_percent else "px or %"
            self.diags.error("VSL-TYPE-007", f"Property '{prop_name}' expects two raster lengths in {unit_hint} (e.g. 1080px 1920px).", span, expected_type="raster_pair")
            return None

        if vt == "raster_length":
            if isinstance(v0, DimensionExpr) and v0.unit in ("px", "%"):
                ref_scalar = ref_box[1] if prop_name == "font-size" else min(ref_box[0], ref_box[1])
                val = RasterLength(float(v0.raw), v0.unit).resolve(ref_scalar)
                if ps.min_value is not None and val < ps.min_value:
                    self.diags.error("VSL-TYPE-008", f"Property '{prop_name}' must be >= {ps.min_value}.", span)
                return val
            self.diags.error("VSL-TYPE-009", f"Property '{prop_name}' expects raster length in px or %.", span, expected_type="raster_length")
            return None

        if vt == "world_distance":
            if isinstance(v0, DimensionExpr) and v0.unit in ("m", "cm"):
                meters = float(v0.raw) / (100.0 if v0.unit == "cm" else 1.0)
                return meters
            self.diags.error("VSL-TYPE-010", f"Property '{prop_name}' expects world distance in m or cm (not screen px).", span, expected_type="world_distance")
            return None

        if vt == "lens_length":
            if isinstance(v0, DimensionExpr) and v0.unit == "mm":
                return float(v0.raw)
            self.diags.error("VSL-TYPE-011", f"Property '{prop_name}' expects lens length in mm.", span, expected_type="lens_length")
            return None

        if vt == "freq":
            if isinstance(v0, DimensionExpr) and v0.unit == "Hz":
                return int(round(float(v0.raw)))
            self.diags.error("VSL-TYPE-012", f"Property '{prop_name}' expects frequency in Hz (e.g. 48000Hz).", span, expected_type="freq")
            return None

        if vt == "int":
            if isinstance(v0, NumberExpr):
                return int(round(float(v0.raw)))
            self.diags.error("VSL-TYPE-013", f"Property '{prop_name}' expects an integer.", span, expected_type="int")
            return None

        if vt == "scalar":
            if isinstance(v0, NumberExpr):
                val = float(v0.raw)
                if ps.min_value is not None and val < ps.min_value:
                    self.diags.error("VSL-TYPE-014", f"Property '{prop_name}' ({val}) is below minimum {ps.min_value}.", span)
                if ps.max_value is not None and val > ps.max_value:
                    self.diags.error("VSL-TYPE-015", f"Property '{prop_name}' ({val}) exceeds maximum {ps.max_value}.", span)
                return val
            self.diags.error("VSL-TYPE-016", f"Property '{prop_name}' expects a scalar number.", span, expected_type="scalar")
            return None

        if vt == "scalar_or_pair":
            if len(values) == 1 and isinstance(v0, NumberExpr):
                s = float(v0.raw)
                return [s, s]
            if len(values) == 2 and all(isinstance(x, NumberExpr) for x in values):
                return [float(values[0].raw), float(values[1].raw)]  # type: ignore[union-attr]
            self.diags.error("VSL-TYPE-017", f"Property '{prop_name}' expects 1 or 2 scalar numbers.", span)
            return None

        if vt == "angle_or_vec3":
            if isinstance(v0, DimensionExpr) and v0.unit in ("deg", "rad"):
                return float(v0.raw) if v0.unit == "deg" else math.degrees(float(v0.raw))
            if isinstance(v0, CallExpr) and v0.name == "vec3":
                return self._eval_vec3(v0)
            self.diags.error("VSL-TYPE-018", f"Property '{prop_name}' expects angle (deg/rad) or vec3(...).", span)
            return None

        if vt == "vec3":
            if isinstance(v0, CallExpr) and v0.name == "vec3":
                return self._eval_vec3(v0)
            self.diags.error("VSL-TYPE-019", f"Property '{prop_name}' expects vec3(x, y, z).", span, expected_type="vec3")
            return None

        if vt == "color":
            return self._eval_color(v0, span)

        if vt == "color_or_profile":
            if isinstance(v0, IdentExpr) and v0.name in ("rec709", "srgb", "display-p3"):
                return v0.name
            return self._eval_color(v0, span)

        if vt == "string":
            if isinstance(v0, StringExpr):
                return v0.value
            self.diags.error("VSL-TYPE-020", f"Property '{prop_name}' expects a quoted string.", span, expected_type="string")
            return None

        if vt == "string_or_ident":
            if isinstance(v0, StringExpr):
                return v0.value
            if isinstance(v0, IdentExpr):
                return v0.name
            self.diags.error("VSL-TYPE-021", f"Property '{prop_name}' expects a string or identifier.", span)
            return None

        if vt == "enum":
            if isinstance(v0, IdentExpr) and v0.name in ps.allowed_values:
                return v0.name
            self.diags.error(
                "VSL-TYPE-022",
                f"Invalid enum value for '{prop_name}'. Expected one of: {', '.join(ps.allowed_values)}.",
                span,
                expected_type=f"enum({', '.join(ps.allowed_values)})",
            )
            return None

        if vt == "asset":
            if isinstance(v0, CallExpr) and v0.name == "asset" and len(v0.args) == 1 and isinstance(v0.args[0], StringExpr):
                rel = v0.args[0].value
                locked = self._lock_asset_path(rel, v0.span, "VSL-SEC-004", warn_missing=True)
                if locked is None:
                    return None
                norm_rel, _, digest = locked
                return {"kind": "asset", "path": norm_rel, "sha256": digest}
            self.diags.error("VSL-TYPE-023", f"Property '{prop_name}' expects asset(\"relative/path\").", span, expected_type="asset")
            return None

        if vt == "ref":
            if isinstance(v0, IdentExpr):
                return {"kind": "ref", "path": v0.name}
            if isinstance(v0, PathExpr):
                return {"kind": "ref", "path": v0.dotted}
            self.diags.error("VSL-TYPE-024", f"Property '{prop_name}' expects a node reference.", span, expected_type="ref")
            return None

        return None

    def _eval_color(self, expr: ValueExpr, span: Span) -> Optional[Dict[str, Any]]:
        if isinstance(expr, ColorExpr):
            try:
                return Color.from_hex(expr.value).to_dict()
            except ValueError as exc:
                self.diags.error("VSL-TYPE-025", str(exc), span, expected_type="color")
                return None
        if isinstance(expr, IdentExpr):
            try:
                return Color.from_name(expr.name).to_dict()
            except ValueError:
                self.diags.error("VSL-TYPE-025", f"Unknown color name '{expr.name}'.", span, expected_type="color")
                return None
        if isinstance(expr, CallExpr) and expr.name in ("rgb", "rgba"):
            nums = [float(a.raw) for a in expr.args if isinstance(a, NumberExpr)]
            if len(nums) in (3, 4):
                r, g, b = (c / 255.0 if max(nums[:3]) > 1.0 else c for c in nums[:3])
                a = nums[3] if len(nums) == 4 else 1.0
                return Color(r, g, b, a).to_dict()
        self.diags.error("VSL-TYPE-025", "Invalid color expression.", span, expected_type="color")
        return None

    def _eval_vec3(self, call: CallExpr) -> Optional[Dict[str, Any]]:
        if len(call.args) != 3:
            self.diags.error("VSL-TYPE-026", "vec3() requires exactly 3 arguments.", call.span, expected_type="vec3")
            return None
        vals: List[float] = []
        units: List[str] = []
        for a in call.args:
            if isinstance(a, DimensionExpr):
                vals.append(float(a.raw))
                units.append(a.unit)
            elif isinstance(a, NumberExpr):
                vals.append(float(a.raw))
                units.append("")
            else:
                self.diags.error("VSL-TYPE-026", "vec3() components must be numbers or dimensions.", call.span)
                return None
        if len(set(units)) > 1:
            self.diags.error("VSL-TYPE-027", f"vec3() components must share a homogeneous unit, got {units}.", call.span)
            return None
        return {"kind": "vec3", "x": vals[0], "y": vals[1], "z": vals[2], "unit": units[0]}


def compile_source(
    source: str,
    *,
    filename: str = "<memory>",
    base_dir: Optional[Path] = None,
    strict: bool = True,
) -> Tuple[Dict[str, Any], DiagnosticBag]:
    """Parse, validate, and compile VSL source into Video IR (VIR)."""
    diags = DiagnosticBag()
    module, diags = parse_source(source, filename=filename, diags=diags)
    if diags.has_errors:
        return {}, diags
    compiler = Compiler(module, diags, base_dir=base_dir, strict=strict, source_text=source)
    vir = compiler.compile()
    return vir, diags


def compile_file(path: Path, *, strict: bool = True) -> Tuple[Dict[str, Any], DiagnosticBag]:
    source = path.read_text(encoding="utf-8")
    return compile_source(source, filename=str(path), base_dir=path.parent, strict=strict)
