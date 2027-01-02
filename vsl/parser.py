"""Recursive-descent AST parser for VSL with lossless spans and bounded depth."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Union

from .diagnostics import DiagnosticBag, Span
from .lexer import Token, tokenize
from .security import MAX_AST_DEPTH as MAX_NESTING_DEPTH, MAX_NODES


# --- AST Nodes ---

@dataclass
class VersionDirective:
    version: str
    span: Span


@dataclass
class ImportDirective:
    path: str
    alias: str
    span: Span


@dataclass
class NumberExpr:
    raw: str
    span: Span


@dataclass
class DimensionExpr:
    raw: str
    unit: str
    span: Span


@dataclass
class StringExpr:
    value: str
    span: Span


@dataclass
class ColorExpr:
    value: str
    span: Span


@dataclass
class IdentExpr:
    name: str
    span: Span


@dataclass
class PathExpr:
    parts: List[str]
    span: Span

    @property
    def dotted(self) -> str:
        return ".".join(self.parts)


@dataclass
class CallExpr:
    name: str
    args: List["ValueExpr"]
    span: Span


ValueExpr = Union[NumberExpr, DimensionExpr, StringExpr, ColorExpr, IdentExpr, PathExpr, CallExpr]


@dataclass
class Declaration:
    name: str
    values: List[ValueExpr]
    span: Span


@dataclass
class Keyframe:
    time: DimensionExpr
    values: List[ValueExpr]
    easing: Optional[str]
    span: Span


@dataclass
class TrackNode:
    target: PathExpr
    keys: List[Keyframe]
    span: Span


@dataclass
class RuleNode:
    selector_kind: str  # "type" | "class" | "id"
    selector_name: str
    declarations: List[Declaration]
    span: Span


@dataclass
class BlockNode:
    kind: str  # e.g. video, scene, image, text, output, rect, camera, model, light, etc.
    name: str
    declarations: List[Declaration] = field(default_factory=list)
    children: List["BlockNode"] = field(default_factory=list)
    tracks: List[TrackNode] = field(default_factory=list)
    rules: List[RuleNode] = field(default_factory=list)
    span: Optional[Span] = None


@dataclass
class Module:
    version: Optional[VersionDirective]
    imports: List[ImportDirective]
    rules: List[RuleNode]
    nodes: List[BlockNode]
    span: Span


class Parser:
    """Recursive-descent parser for VSL v0.1–v0.3."""

    def __init__(self, tokens: List[Token], diags: DiagnosticBag, filename: str = "<memory>") -> None:
        self.tokens = tokens
        self.diags = diags
        self.filename = filename
        self.pos = 0
        self.depth = 0
        self.node_count = 0

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def advance(self) -> Token:
        tok = self.peek()
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def match(self, kind: str) -> Optional[Token]:
        if self.peek().kind == kind:
            return self.advance()
        return None

    def expect(self, kind: str, desc: str) -> Optional[Token]:
        tok = self.peek()
        if tok.kind == kind:
            return self.advance()
        self.diags.error(
            "VSL-PARSE-001",
            f"Expected {desc}, found {tok.kind} ({tok.value!r}).",
            tok.span,
            suggested_repair=f"Insert {desc}.",
        )
        return None

    def _sync_statement(self) -> None:
        while self.peek().kind not in ("SEMI", "RBRACE", "EOF"):
            self.advance()
        if self.peek().kind == "SEMI":
            self.advance()

    def parse_module(self) -> Module:
        start_span = self.peek().span
        version: Optional[VersionDirective] = None
        imports: List[ImportDirective] = []
        rules: List[RuleNode] = []
        nodes: List[BlockNode] = []

        while self.peek().kind != "EOF":
            tok = self.peek()
            if tok.kind == "AT_IDENT":
                if tok.value == "@version":
                    ver = self._parse_version()
                    if ver is not None:
                        if version is not None:
                            self.diags.error(
                                "VSL-PARSE-002",
                                "Duplicate @version directive.",
                                ver.span,
                                suggested_repair="Keep a single @version directive at the top of the file.",
                            )
                        else:
                            version = ver
                elif tok.value == "@import":
                    imp = self._parse_import()
                    if imp is not None:
                        imports.append(imp)
                else:
                    self.diags.error(
                        "VSL-PARSE-003",
                        f"Unknown directive {tok.value!r}.",
                        tok.span,
                    )
                    self._sync_statement()
            elif tok.kind == "IDENT" and tok.value == "rule":
                rule = self._parse_rule()
                if rule is not None:
                    rules.append(rule)
            elif tok.kind == "IDENT":
                node = self._parse_block_node()
                if node is not None:
                    nodes.append(node)
            else:
                self.diags.error(
                    "VSL-PARSE-004",
                    f"Unexpected token {tok.value!r} at module top level.",
                    tok.span,
                )
                self.advance()

        end_span = self.peek().span
        mod_span = Span(
            start_span.start,
            end_span.end,
            start_span.line,
            start_span.col,
            end_span.end_line,
            end_span.end_col,
            self.filename,
        )
        return Module(version=version, imports=imports, rules=rules, nodes=nodes, span=mod_span)

    def _parse_version(self) -> Optional[VersionDirective]:
        at_tok = self.advance()
        num_tok = self.expect("NUMBER", "version number (e.g. 0.1)")
        semi = self.expect("SEMI", "';'")
        if num_tok is None:
            self._sync_statement()
            return None
        end = semi.span if semi else num_tok.span
        span = Span(at_tok.span.start, end.end, at_tok.span.line, at_tok.span.col, end.end_line, end.end_col, self.filename)
        return VersionDirective(version=num_tok.value, span=span)

    def _parse_import(self) -> Optional[ImportDirective]:
        at_tok = self.advance()
        str_tok = self.expect("STRING", "import path string")
        as_tok = self.peek()
        if as_tok.kind == "IDENT" and as_tok.value == "as":
            self.advance()
        else:
            self.diags.error("VSL-PARSE-005", "Expected 'as' in @import directive.", as_tok.span)
        alias_tok = self.expect("IDENT", "import alias identifier")
        semi = self.expect("SEMI", "';'")
        if str_tok is None or alias_tok is None:
            self._sync_statement()
            return None
        end = semi.span if semi else alias_tok.span
        span = Span(at_tok.span.start, end.end, at_tok.span.line, at_tok.span.col, end.end_line, end.end_col, self.filename)
        return ImportDirective(path=str_tok.value, alias=alias_tok.value, span=span)

    def _parse_rule(self) -> Optional[RuleNode]:
        kw = self.advance()  # 'rule'
        tok = self.peek()
        sel_kind = "type"
        sel_name = ""
        if tok.kind == "DOT":
            self.advance()
            ident = self.expect("IDENT", "class selector name")
            sel_kind = "class"
            sel_name = ident.value if ident else ""
        elif tok.kind in ("HASH_IDENT", "COLOR"):
            self.advance()
            sel_kind = "id"
            sel_name = tok.value.lstrip("#")
        elif tok.kind == "IDENT":
            self.advance()
            sel_kind = "type"
            sel_name = tok.value
        else:
            self.diags.error("VSL-PARSE-006", "Expected rule selector (type, .class, or #id).", tok.span)
            self._sync_statement()
            return None

        if not self.expect("LBRACE", "'{'"):
            return None
        decls: List[Declaration] = []
        while self.peek().kind not in ("RBRACE", "EOF"):
            decl = self._parse_declaration()
            if decl is not None:
                decls.append(decl)
        rb = self.expect("RBRACE", "'}'")
        end = rb.span if rb else self.peek().span
        span = Span(kw.span.start, end.end, kw.span.line, kw.span.col, end.end_line, end.end_col, self.filename)
        return RuleNode(selector_kind=sel_kind, selector_name=sel_name, declarations=decls, span=span)

    def _parse_block_node(self) -> Optional[BlockNode]:
        self.depth += 1
        self.node_count += 1
        if self.depth > MAX_NESTING_DEPTH:
            self.diags.error(
                "VSL-SEC-001",
                f"Maximum nesting depth ({MAX_NESTING_DEPTH}) exceeded.",
                self.peek().span,
            )
            self.pos = len(self.tokens) - 1
            self.depth -= 1
            return None
        if self.node_count > MAX_NODES:
            self.diags.error(
                "VSL-SEC-002",
                f"Maximum node count ({MAX_NODES}) exceeded.",
                self.peek().span,
            )
            self.pos = len(self.tokens) - 1
            self.depth -= 1
            return None

        kind_tok = self.advance()
        name_tok = self.expect("IDENT", f"identifier name for '{kind_tok.value}' node")
        if name_tok is None:
            self._sync_statement()
            self.depth -= 1
            return None

        if not self.expect("LBRACE", "'{'"):
            self.depth -= 1
            return None

        decls: List[Declaration] = []
        children: List[BlockNode] = []
        tracks: List[TrackNode] = []
        rules: List[RuleNode] = []

        while self.peek().kind not in ("RBRACE", "EOF"):
            t0 = self.peek(0)
            t1 = self.peek(1)
            if t0.kind == "IDENT" and t0.value == "track":
                tr = self._parse_track()
                if tr is not None:
                    tracks.append(tr)
            elif t0.kind == "IDENT" and t0.value == "rule":
                rl = self._parse_rule()
                if rl is not None:
                    rules.append(rl)
            elif t0.kind == "IDENT" and t1.kind == "COLON":
                decl = self._parse_declaration()
                if decl is not None:
                    decls.append(decl)
            elif t0.kind == "IDENT" and t1.kind == "IDENT":
                child = self._parse_block_node()
                if child is not None:
                    children.append(child)
            else:
                self.diags.error(
                    "VSL-PARSE-007",
                    f"Unexpected token {t0.value!r} inside '{kind_tok.value} {name_tok.value}'.",
                    t0.span,
                )
                self._sync_statement()

        rb = self.expect("RBRACE", "'}'")
        end = rb.span if rb else self.peek().span
        span = Span(
            kind_tok.span.start,
            end.end,
            kind_tok.span.line,
            kind_tok.span.col,
            end.end_line,
            end.end_col,
            self.filename,
        )
        self.depth -= 1
        return BlockNode(
            kind=kind_tok.value,
            name=name_tok.value,
            declarations=decls,
            children=children,
            tracks=tracks,
            rules=rules,
            span=span,
        )

    def _parse_declaration(self) -> Optional[Declaration]:
        name_tok = self.expect("IDENT", "property name")
        if name_tok is None:
            self._sync_statement()
            return None
        if not self.expect("COLON", "':'"):
            self._sync_statement()
            return None
        values = self._parse_value_list(stop_kinds=("SEMI", "RBRACE", "EOF"))
        semi = self.expect("SEMI", "';'")
        end = semi.span if semi else self.peek().span
        span = Span(
            name_tok.span.start,
            end.end,
            name_tok.span.line,
            name_tok.span.col,
            end.end_line,
            end.end_col,
            self.filename,
        )
        return Declaration(name=name_tok.value, values=values, span=span)

    def _parse_track(self) -> Optional[TrackNode]:
        kw = self.advance()  # 'track'
        target = self._parse_path()
        if target is None:
            self._sync_statement()
            return None
        if not self.expect("LBRACE", "'{'"):
            return None
        keys: List[Keyframe] = []
        while self.peek().kind not in ("RBRACE", "EOF"):
            kf = self._parse_keyframe()
            if kf is not None:
                keys.append(kf)
        rb = self.expect("RBRACE", "'}'")
        end = rb.span if rb else self.peek().span
        span = Span(kw.span.start, end.end, kw.span.line, kw.span.col, end.end_line, end.end_col, self.filename)
        return TrackNode(target=target, keys=keys, span=span)

    def _parse_keyframe(self) -> Optional[Keyframe]:
        tok = self.peek()
        if tok.kind != "IDENT" or tok.value != "key":
            self.diags.error("VSL-PARSE-008", f"Expected 'key' inside track, found {tok.value!r}.", tok.span)
            self._sync_statement()
            return None
        kw = self.advance()
        time_tok = self.expect("DIMENSION", "time value (e.g. 0s, 500ms, 12f)")
        if time_tok is None:
            self._sync_statement()
            return None
        time_expr = DimensionExpr(raw=time_tok.value, unit=time_tok.unit, span=time_tok.span)
        if not self.expect("COLON", "':'"):
            self._sync_statement()
            return None

        values: List[ValueExpr] = []
        easing: Optional[str] = None
        while self.peek().kind not in ("SEMI", "RBRACE", "EOF"):
            if self.peek().kind == "IDENT" and self.peek().value == "ease" and self.peek(1).kind == "LPAREN":
                self.advance()  # ease
                self.advance()  # (
                if self.peek().kind == "IDENT" and self.peek().value == "cubic-bezier" and self.peek(1).kind == "LPAREN":
                    self.advance()  # cubic-bezier
                    self.advance()  # (
                    pts_vals = self._parse_value_list(stop_kinds=("RPAREN", "EOF"))
                    self.expect("RPAREN", "')'")
                    self.expect("RPAREN", "')'")
                    pts_strs = [pv.raw for pv in pts_vals if isinstance(pv, NumberExpr)]
                    if len(pts_vals) == 4 and len(pts_strs) == 4:
                        easing = f"cubic-bezier({', '.join(pts_strs)})"
                    else:
                        self.diags.error("VSL-PARSE-010", "cubic-bezier() requires 4 numeric control points.", kw.span)
                else:
                    ease_ident = self.expect("IDENT", "easing function name (e.g. out-cubic or cubic-bezier(...))")
                    self.expect("RPAREN", "')'")
                    if ease_ident is not None:
                        easing = ease_ident.value
                break
            val = self._parse_value()
            if val is None:
                break
            values.append(val)
            self.match("COMMA")

        semi = self.expect("SEMI", "';'")
        end = semi.span if semi else self.peek().span
        span = Span(kw.span.start, end.end, kw.span.line, kw.span.col, end.end_line, end.end_col, self.filename)
        return Keyframe(time=time_expr, values=values, easing=easing, span=span)

    def _parse_path(self) -> Optional[PathExpr]:
        first = self.expect("IDENT", "path identifier")
        if first is None:
            return None
        parts = [first.value]
        end_span = first.span
        while self.match("DOT"):
            nxt = self.expect("IDENT", "path segment after '.'")
            if nxt is None:
                break
            parts.append(nxt.value)
            end_span = nxt.span
        span = Span(
            first.span.start,
            end_span.end,
            first.span.line,
            first.span.col,
            end_span.end_line,
            end_span.end_col,
            self.filename,
        )
        return PathExpr(parts=parts, span=span)

    def _parse_value_list(self, stop_kinds: tuple[str, ...]) -> List[ValueExpr]:
        vals: List[ValueExpr] = []
        while self.peek().kind not in stop_kinds:
            val = self._parse_value()
            if val is None:
                break
            vals.append(val)
            self.match("COMMA")
        return vals

    def _parse_value(self) -> Optional[ValueExpr]:
        tok = self.peek()
        if tok.kind == "NUMBER":
            self.advance()
            return NumberExpr(raw=tok.value, span=tok.span)
        if tok.kind == "DIMENSION":
            self.advance()
            return DimensionExpr(raw=tok.value, unit=tok.unit, span=tok.span)
        if tok.kind == "STRING":
            self.advance()
            return StringExpr(value=tok.value, span=tok.span)
        if tok.kind == "COLOR":
            self.advance()
            return ColorExpr(value=tok.value, span=tok.span)
        if tok.kind == "IDENT":
            # Function call: ident(...)
            if self.peek(1).kind == "LPAREN":
                fn_tok = self.advance()
                self.advance()  # (
                args = self._parse_value_list(stop_kinds=("RPAREN", "EOF"))
                rp = self.expect("RPAREN", "')'")
                end = rp.span if rp else self.peek().span
                span = Span(
                    fn_tok.span.start,
                    end.end,
                    fn_tok.span.line,
                    fn_tok.span.col,
                    end.end_line,
                    end.end_col,
                    self.filename,
                )
                return CallExpr(name=fn_tok.value, args=args, span=span)
            # Dotted path: a.b.c
            if self.peek(1).kind == "DOT":
                return self._parse_path()
            self.advance()
            return IdentExpr(name=tok.value, span=tok.span)

        self.diags.error("VSL-PARSE-009", f"Unexpected token {tok.value!r} in value expression.", tok.span)
        self.advance()
        return None


def parse_source(source: str, filename: str = "<memory>", diags: DiagnosticBag | None = None) -> tuple[Module, DiagnosticBag]:
    """Tokenize and parse VSL source text into an AST Module."""
    from .security import MAX_SOURCE_BYTES

    if diags is None:
        diags = DiagnosticBag()
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        diags.error("VSL-SEC-003", f"Source size exceeds maximum allowed limit ({MAX_SOURCE_BYTES} bytes).", Span(0, 0, 1, 1, 1, 1, filename))
        return Module(version=None, imports=[], rules=[], nodes=[], span=Span(0, 0, 1, 1, 1, 1, filename)), diags
    tokens = tokenize(source, filename=filename, diags=diags)
    parser = Parser(tokens, diags=diags, filename=filename)
    module = parser.parse_module()
    return module, diags
