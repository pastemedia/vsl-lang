"""Declarative VSL node & property registry (single source of truth for validation, LSP, and AI schema)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class PropertySpec:
    name: str
    value_type: str  # raster_pair, raster_length, time, fps, color, scalar, int, string, enum, asset, vec3, lens_length, world_distance, ref, freq, class_list
    default: Any = None
    allowed_values: Tuple[str, ...] = ()
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    inheritable: bool = False
    animatable: bool = True
    profile: str = "0.1"
    backend: str = "cpu-2d"
    description: str = ""

    def to_schema(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "type": self.value_type,
            "inheritable": self.inheritable,
            "animatable": self.animatable,
            "profile": self.profile,
            "backend": self.backend,
        }
        if self.default is not None:
            out["default"] = self.default
        if self.allowed_values:
            out["enum"] = list(self.allowed_values)
        if self.min_value is not None:
            out["min"] = self.min_value
        if self.max_value is not None:
            out["max"] = self.max_value
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class NodeSpec:
    kind: str
    role: str
    profile: str
    allowed_children: Tuple[str, ...] = ()
    properties: Tuple[str, ...] = ()
    backend: str = "cpu-2d"


# Shared property definitions
PROPERTIES: Dict[str, PropertySpec] = {
    # Video / Project
    "size": PropertySpec("size", "raster_pair", default=[1920.0, 1080.0], min_value=0.0, description="Width and height in delivery raster pixels."),
    "fps": PropertySpec("fps", "fps", default={"num": 30, "den": 1}, animatable=False, description="Exact rational frame rate (e.g. 30 or ratio(30000, 1001))."),
    "duration": PropertySpec("duration", "time", default=None, animatable=False, description="Total duration in s, ms, or f."),
    "start": PropertySpec("start", "time", default={"num": 0, "den": 1}, animatable=False, description="Start time on parent timeline."),
    "seed": PropertySpec("seed", "int", default=0, animatable=False, description="Deterministic PRNG seed for reproducible evaluation."),
    "background": PropertySpec("background", "color", default="#000000", description="Canvas or scene background color."),
    "working-color": PropertySpec("working-color", "enum", default="linear-srgb", allowed_values=("linear-srgb", "srgb"), animatable=False, description="Compositing working color space."),
    # Transform & layout
    "at": PropertySpec("at", "raster_pair", default=[0.0, 0.0], description="Top-left position in screen raster pixels."),
    "opacity": PropertySpec("opacity", "scalar", default=1.0, min_value=0.0, max_value=1.0, description="Layer opacity [0..1]."),
    "rotation": PropertySpec("rotation", "angle_or_vec3", default=0.0, description="2D rotation angle (deg/rad) or 3D Euler vec3."),
    "scale": PropertySpec("scale", "scalar_or_pair", default=1.0, description="Uniform or X/Y scale factor."),
    "z-index": PropertySpec("z-index", "int", default=0, animatable=False, description="Explicit compositing order within parent."),
    "blend": PropertySpec("blend", "enum", default="normal", allowed_values=("normal", "multiply", "screen", "overlay", "add"), description="Compositing blend mode."),
    "class": PropertySpec("class", "string_or_ident", default="", animatable=False, description="Style rule class name."),
    "clip-content": PropertySpec("clip-content", "enum", default="none", allowed_values=("none", "bounds"), animatable=False, description="Clip child drawing to node bounds."),
    # Shapes & visual styling
    "fill": PropertySpec("fill", "color", default="#FFFFFF", inheritable=True, description="Fill color for text or vector shape."),
    "stroke": PropertySpec("stroke", "color", default="transparent", description="Stroke color."),
    "stroke-width": PropertySpec("stroke-width", "raster_length", default=0.0, min_value=0.0, description="Stroke width in px."),
    "radius": PropertySpec("radius", "raster_length", default=0.0, min_value=0.0, description="Corner radius for rect in px."),
    "d": PropertySpec("d", "string", default="", animatable=False, description="SVG-like path data string."),
    # Media & typography
    "src": PropertySpec("src", "asset", default=None, animatable=False, description="Hash-locked asset reference asset(\"...\")."),
    "fit": PropertySpec("fit", "enum", default="contain", allowed_values=("contain", "cover", "fill", "none"), animatable=False, description="Media fit mode within target box."),
    "content": PropertySpec("content", "string", default="", animatable=False, description="UTF-8 text string content."),
    "font-family": PropertySpec("font-family", "string", default="Inter", inheritable=True, animatable=False, description="Font family name."),
    "font-size": PropertySpec("font-size", "raster_length", default=48.0, min_value=1.0, inheritable=True, description="Font size in px."),
    "font-weight": PropertySpec("font-weight", "enum", default="normal", allowed_values=("normal", "bold", "light", "medium", "semibold"), inheritable=True, animatable=False, description="Font weight."),
    "align": PropertySpec("align", "enum", default="left", allowed_values=("left", "center", "right"), inheritable=True, animatable=False, description="Horizontal text alignment."),
    "line-height": PropertySpec("line-height", "scalar", default=1.25, min_value=0.5, inheritable=True, description="Line height multiplier."),
    "letter-spacing": PropertySpec("letter-spacing", "raster_length", default=0.0, inheritable=True, description="Additional tracking in px."),
    # Output
    "format": PropertySpec("format", "enum", default="mp4", allowed_values=("mp4", "webm", "frames", "wav"), animatable=False, description="Delivery container format."),
    "codec": PropertySpec("codec", "enum", default="h264", allowed_values=("h264", "vp9", "png", "pcm"), animatable=False, description="Video/audio codec."),
    "color": PropertySpec("color", "color_or_profile", default="rec709", description="Output color profile (rec709/srgb) or light/material color."),
    "audio-rate": PropertySpec("audio-rate", "freq", default=48000, animatable=False, description="Audio sample rate in Hz."),
    "target-lufs": PropertySpec("target-lufs", "scalar", default=None, min_value=-60.0, max_value=0.0, animatable=False, profile="0.2", description="Integrated loudness normalization target in LUFS (ITU-R BS.1770-4)."),
    # v0.2 Audio / Motion / Transition / 2.5D
    "target": PropertySpec("target", "ref", default=None, animatable=False, profile="0.2", description="Target node reference."),
    "gain": PropertySpec("gain", "scalar", default=1.0, min_value=0.0, max_value=4.0, profile="0.2", description="Linear audio gain."),
    "fade-in": PropertySpec("fade-in", "time", default={"num": 0, "den": 1}, animatable=False, profile="0.2", description="Audio fade-in duration."),
    "fade-out": PropertySpec("fade-out", "time", default={"num": 0, "den": 1}, animatable=False, profile="0.2", description="Audio fade-out duration."),
    "trim-start": PropertySpec("trim-start", "time", default={"num": 0, "den": 1}, animatable=False, profile="0.2", description="Source clip trim start."),
    "rate": PropertySpec("rate", "scalar", default=1.0, min_value=0.05, max_value=16.0, animatable=False, profile="0.2", description="Footage playback rate."),
    "kind": PropertySpec("kind", "enum", default="crossfade", allowed_values=("crossfade", "slide-left", "slide-up", "wipe-left", "zoom-in", "directional", "point", "ambient", "spot"), animatable=False, profile="0.2", description="Transition or light kind."),
    "from": PropertySpec("from", "ref", default=None, animatable=False, profile="0.2", description="Outgoing scene reference."),
    "to": PropertySpec("to", "ref", default=None, animatable=False, profile="0.2", description="Incoming scene reference."),
    "depth": PropertySpec("depth", "scalar", default=0.0, profile="0.2", description="2.5D parallax plane depth."),
    "preset": PropertySpec("preset", "enum", default="none", allowed_values=("none", "cinematic-warm", "noir", "vivid", "teal-orange"), animatable=False, profile="0.2", description="Color grade preset."),
    "exposure": PropertySpec("exposure", "scalar", default=0.0, min_value=-3.0, max_value=3.0, profile="0.2", description="Exposure offset in stops."),
    "contrast": PropertySpec("contrast", "scalar", default=1.0, min_value=0.0, max_value=3.0, profile="0.2", description="Contrast multiplier."),
    "saturation": PropertySpec("saturation", "scalar", default=1.0, min_value=0.0, max_value=3.0, profile="0.2", description="Saturation multiplier."),
    "policy": PropertySpec("policy", "enum", default="reject", allowed_values=("reject", "last-wins", "additive"), animatable=False, profile="0.1", description="Track conflict resolution policy."),
    # v0.3 3D Cinematic profile
    "space": PropertySpec("space", "enum", default="screen-2d", allowed_values=("screen-2d", "parallax-2.5d", "world-3d"), animatable=False, profile="0.2", description="Scene coordinate space."),
    "position": PropertySpec("position", "vec3", default=[0.0, 0.0, 0.0], profile="0.3", backend="adapter-3d", description="3D world position vec3(x, y, z)."),
    "clip": PropertySpec("clip", "string", default="", animatable=False, profile="0.3", backend="adapter-3d", description="Animation clip name inside 3D model."),
    "material": PropertySpec("material", "ref", default=None, animatable=False, profile="0.3", backend="adapter-3d", description="Referenced 3D material node."),
    "focal-length": PropertySpec("focal-length", "lens_length", default=35.0, min_value=1.0, profile="0.3", backend="adapter-3d", description="Camera lens focal length in mm."),
    "sensor-width": PropertySpec("sensor-width", "lens_length", default=36.0, min_value=1.0, profile="0.3", backend="adapter-3d", description="Camera sensor width in mm."),
    "near": PropertySpec("near", "world_distance", default=0.05, min_value=0.001, profile="0.3", backend="adapter-3d", description="Camera near clipping plane."),
    "far": PropertySpec("far", "world_distance", default=200.0, min_value=0.1, profile="0.3", backend="adapter-3d", description="Camera far clipping plane."),
    "intensity": PropertySpec("intensity", "scalar", default=1.0, min_value=0.0, profile="0.3", backend="adapter-3d", description="Relative exposure light intensity."),
    # v0.3/v0.4 Persistent character continuity (Spec §5.3)
    "identity": PropertySpec("identity", "string", default="", animatable=False, profile="0.3", description="Persistent character identity ID."),
    "wardrobe": PropertySpec("wardrobe", "string", default="", animatable=False, profile="0.3", description="Character wardrobe identifier."),
    "voice": PropertySpec("voice", "string", default="", animatable=False, profile="0.3", description="Authorized voice reference ID."),
    "pose": PropertySpec("pose", "string", default="", animatable=False, profile="0.3", description="Explicit scene pose name."),
    "rig-revision": PropertySpec("rig-revision", "string", default="", animatable=False, profile="0.3", description="Pinned character rig revision."),
    "continuity": PropertySpec("continuity", "string", default="", animatable=False, profile="0.3", description="Explicit continuity snapshot reference."),
    "active-camera": PropertySpec("active-camera", "ref", default=None, animatable=False, profile="0.3", backend="adapter-3d", description="Active 3D camera node."),
}


NODES: Dict[str, NodeSpec] = {
    "video": NodeSpec(
        "video", "Project container and delivery timeline", "0.1",
        allowed_children=("scene", "output", "audio", "transition"),
        properties=("size", "fps", "duration", "seed", "background", "working-color", "policy"),
    ),
    "output": NodeSpec(
        "output", "Delivery encoding profile", "0.1",
        properties=("format", "codec", "color", "audio-rate", "target-lufs"),
    ),
    "scene": NodeSpec(
        "scene", "Timed composition interval", "0.1",
        allowed_children=("layer", "group", "rect", "path", "image", "text", "graphic", "motion", "clip", "audio", "mask", "adjustment", "plane", "camera", "model", "light", "material", "actor"),
        properties=("start", "duration", "background", "space", "active-camera", "opacity", "class"),
    ),
    "layer": NodeSpec(
        "layer", "Compositing layer container", "0.1",
        allowed_children=("layer", "group", "rect", "path", "image", "text", "graphic", "clip", "mask", "adjustment"),
        properties=("at", "size", "opacity", "rotation", "scale", "z-index", "blend", "clip-content", "class"),
    ),
    "group": NodeSpec(
        "group", "Grouped transform container", "0.1",
        allowed_children=("group", "rect", "path", "image", "text", "graphic", "clip", "mask", "adjustment"),
        properties=("at", "size", "opacity", "rotation", "scale", "z-index", "blend", "clip-content", "class"),
    ),
    "rect": NodeSpec(
        "rect", "2D vector rectangle", "0.1",
        properties=("at", "size", "fill", "stroke", "stroke-width", "radius", "opacity", "rotation", "scale", "z-index", "blend", "class"),
    ),
    "path": NodeSpec(
        "path", "2D vector path", "0.1",
        properties=("at", "size", "d", "fill", "stroke", "stroke-width", "opacity", "rotation", "scale", "z-index", "blend", "class"),
    ),
    "image": NodeSpec(
        "image", "Raster image asset", "0.1",
        properties=("src", "at", "size", "fit", "opacity", "rotation", "scale", "z-index", "blend", "radius", "class"),
    ),
    "text": NodeSpec(
        "text", "Shaped UTF-8 text block", "0.1",
        properties=("content", "at", "size", "font-family", "font-size", "font-weight", "fill", "align", "line-height", "letter-spacing", "opacity", "rotation", "scale", "z-index", "blend", "class"),
    ),
    "graphic": NodeSpec(
        "graphic", "Imported GSL/GIR or SVG graphic", "0.2",
        properties=("src", "at", "size", "fit", "opacity", "rotation", "scale", "z-index", "blend", "class"),
    ),
    "motion": NodeSpec(
        "motion", "External Kine/KineIR motion binding", "0.2",
        properties=("src", "target", "start", "duration", "rate"),
    ),
    "clip": NodeSpec(
        "clip", "Time-based video footage clip", "0.2",
        properties=("src", "at", "size", "fit", "start", "duration", "trim-start", "rate", "opacity", "rotation", "scale", "z-index", "blend", "class"),
    ),
    "audio": NodeSpec(
        "audio", "Timed audio track", "0.2",
        properties=("src", "start", "duration", "trim-start", "gain", "fade-in", "fade-out"),
    ),
    "mask": NodeSpec(
        "mask", "Non-destructive alpha mask", "0.2",
        properties=("target", "at", "size", "radius", "opacity"),
    ),
    "adjustment": NodeSpec(
        "adjustment", "Color/grade adjustment layer", "0.2",
        properties=("preset", "exposure", "contrast", "saturation", "opacity", "blend", "class"),
    ),
    "transition": NodeSpec(
        "transition", "Explicit scene-to-scene transition", "0.2",
        properties=("kind", "from", "to", "start", "duration"),
    ),
    "plane": NodeSpec(
        "plane", "2.5D parallax plane", "0.2",
        allowed_children=("rect", "image", "text", "graphic", "group", "clip", "mask", "adjustment"),
        properties=("at", "size", "depth", "opacity", "rotation", "scale", "z-index", "class"),
    ),
    "camera": NodeSpec(
        "camera", "2.5D or 3D camera", "0.2",
        properties=("at", "position", "target", "focal-length", "sensor-width", "near", "far", "rotation"),
        backend="adapter-3d",
    ),
    "model": NodeSpec(
        "model", "3D glTF/USD model asset", "0.3",
        properties=("src", "position", "rotation", "scale", "clip", "material", "color", "opacity"),
        backend="adapter-3d",
    ),
    "light": NodeSpec(
        "light", "3D scene light", "0.3",
        properties=("kind", "position", "rotation", "intensity", "color"),
        backend="adapter-3d",
    ),
    "material": NodeSpec(
        "material", "3D surface material override", "0.3",
        properties=("color", "opacity"),
        backend="adapter-3d",
    ),
    "actor": NodeSpec(
        "actor", "Persistent character with continuity metadata", "0.3",
        properties=("identity", "wardrobe", "voice", "pose", "rig-revision", "continuity", "position", "at", "opacity"),
    ),
}

KNOWN_EASINGS = (
    "linear",
    "step",
    "in-quad",
    "out-quad",
    "in-out-quad",
    "in-cubic",
    "out-cubic",
    "in-out-cubic",
    "in-sine",
    "out-sine",
    "in-out-sine",
    "in-expo",
    "out-expo",
)


def export_registry_schema() -> Dict[str, Any]:
    """Export JSON schema from the registry for AI constrained generation & LSP."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "VSL Node and Property Registry",
        "version": "0.3.0",
        "easings": list(KNOWN_EASINGS),
        "nodes": {
            k: {
                "role": v.role,
                "profile": v.profile,
                "backend": v.backend,
                "allowedChildren": list(v.allowed_children),
                "properties": list(v.properties),
            }
            for k, v in NODES.items()
        },
        "properties": {k: v.to_schema() for k, v in PROPERTIES.items()},
    }
