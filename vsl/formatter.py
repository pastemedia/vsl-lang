"""Canonical deterministic formatter for VSL source files (`vsl fmt`)."""

from __future__ import annotations

from typing import List

from .parser import (
    BlockNode,
    CallExpr,
    ColorExpr,
    Declaration,
    DimensionExpr,
    IdentExpr,
    Keyframe,
    Module,
    NumberExpr,
    PathExpr,
    RuleNode,
    StringExpr,
    TrackNode,
    ValueExpr,
    parse_source,
)


def _escape_str(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def format_value(val: ValueExpr) -> str:
    if isinstance(val, NumberExpr):
        return val.raw
    if isinstance(val, DimensionExpr):
        return f"{val.raw}{val.unit}"
    if isinstance(val, StringExpr):
        return f'"{_escape_str(val.value)}"'
    if isinstance(val, ColorExpr):
        return val.value
    if isinstance(val, IdentExpr):
        return val.name
    if isinstance(val, PathExpr):
        return val.dotted
    if isinstance(val, CallExpr):
        args_str = ", ".join(format_value(a) for a in val.args)
        return f"{val.name}({args_str})"
    return str(val)


def _format_decl(decl: Declaration, indent: str) -> str:
    vals = " ".join(format_value(v) for v in decl.values)
    return f"{indent}{decl.name}: {vals};"


def _format_rule(rule: RuleNode, indent: str) -> str:
    prefix = "." if rule.selector_kind == "class" else ("#" if rule.selector_kind == "id" else "")
    lines = [f"{indent}rule {prefix}{rule.selector_name} {{"]
    for d in rule.declarations:
        lines.append(_format_decl(d, indent + "  "))
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def _format_key(kf: Keyframe, indent: str) -> str:
    vals = " ".join(format_value(v) for v in kf.values)
    ease = f" ease({kf.easing})" if kf.easing else ""
    return f"{indent}key {kf.time.raw}{kf.time.unit}: {vals}{ease};"


def _format_track(track: TrackNode, indent: str) -> str:
    lines = [f"{indent}track {track.target.dotted} {{"]
    for k in track.keys:
        lines.append(_format_key(k, indent + "  "))
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def _format_block(node: BlockNode, indent: str) -> str:
    lines = [f"{indent}{node.kind} {node.name} {{"]
    inner = indent + "  "
    for d in node.declarations:
        lines.append(_format_decl(d, inner))
    if node.declarations and (node.rules or node.children or node.tracks):
        lines.append("")
    for idx, r in enumerate(node.rules):
        if idx > 0:
            lines.append("")
        lines.append(_format_rule(r, inner))
    if node.rules and (node.children or node.tracks):
        lines.append("")
    for idx, c in enumerate(node.children):
        if idx > 0:
            lines.append("")
        lines.append(_format_block(c, inner))
    if node.children and node.tracks:
        lines.append("")
    for idx, tr in enumerate(node.tracks):
        if idx > 0:
            lines.append("")
        lines.append(_format_track(tr, inner))
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def format_module(module: Module) -> str:
    """Emit canonical VSL source for a parsed Module."""
    blocks: List[str] = []
    header: List[str] = []
    if module.version is not None:
        header.append(f"@version {module.version.version};")
    for imp in module.imports:
        header.append(f'@import "{_escape_str(imp.path)}" as {imp.alias};')
    if header:
        blocks.append("\n".join(header))
    for r in module.rules:
        blocks.append(_format_rule(r, ""))
    for n in module.nodes:
        blocks.append(_format_block(n, ""))
    return "\n\n".join(blocks) + "\n"


def format_source(source: str, filename: str = "<memory>") -> str:
    """Parse and format VSL source canonically."""
    module, diags = parse_source(source, filename=filename)
    if diags.has_errors:
        raise ValueError("\n".join(d.format_human() for d in diags.items))
    return format_module(module)
