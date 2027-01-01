"""UTF-8 lexer for VSL with byte-offset spans and security bounds."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

from .diagnostics import DiagnosticBag, Span


MAX_SOURCE_BYTES = 8 * 1024 * 1024  # 8 MiB safety bound

KNOWN_UNITS = ("px", "ms", "cm", "mm", "deg", "rad", "Hz", "s", "m", "f", "%")


@dataclass(frozen=True)
class Token:
    kind: str  # AT_IDENT, IDENT, NUMBER, DIMENSION, STRING, COLOR, LBRACE, RBRACE, LPAREN, RPAREN, COLON, SEMI, COMMA, DOT, HASH, EOF
    value: str
    span: Span
    unit: str = ""


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch == "_"


def _is_ident_cont(ch: str) -> bool:
    return ch.isalnum() or ch in ("_", "-")


def tokenize(source: str, filename: str = "<memory>", diags: DiagnosticBag | None = None) -> List[Token]:
    """Tokenize VSL UTF-8 source into a list of tokens ending with EOF."""
    if diags is None:
        diags = DiagnosticBag()

    raw_bytes = source.encode("utf-8")
    if len(raw_bytes) > MAX_SOURCE_BYTES:
        diags.error(
            "VSL-LEX-000",
            f"Source size ({len(raw_bytes)} bytes) exceeds safety limit ({MAX_SOURCE_BYTES} bytes).",
            Span(0, 0, 1, 1, file=filename),
        )
        return [Token("EOF", "", Span(0, 0, 1, 1, file=filename))]

    tokens: List[Token] = []
    n = len(source)
    i = 0
    line = 1
    col = 1
    byte_pos = 0

    def advance(count: int = 1) -> None:
        nonlocal i, line, col, byte_pos
        for _ in range(count):
            ch = source[i]
            byte_pos += len(ch.encode("utf-8"))
            i += 1
            if ch == "\n":
                line += 1
                col = 1
            else:
                col += 1

    while i < n:
        ch = source[i]

        # Whitespace
        if ch in " \t\r\n":
            advance()
            continue

        # Line comment //
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                advance()
            continue

        # Block comment /* ... */
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            start_b, start_l, start_c = byte_pos, line, col
            advance(2)
            closed = False
            while i + 1 < n:
                if source[i] == "*" and source[i + 1] == "/":
                    advance(2)
                    closed = True
                    break
                advance()
            if not closed:
                while i < n:
                    advance()
                diags.error(
                    "VSL-LEX-001",
                    "Unterminated block comment.",
                    Span(start_b, byte_pos, start_l, start_c, line, col, file=filename),
                    suggested_repair="Add closing '*/'.",
                )
            continue

        start_b, start_l, start_c = byte_pos, line, col

        # Single-char punctuation
        if ch == "{":
            advance()
            tokens.append(Token("LBRACE", "{", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == "}":
            advance()
            tokens.append(Token("RBRACE", "}", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == "(":
            advance()
            tokens.append(Token("LPAREN", "(", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == ")":
            advance()
            tokens.append(Token("RPAREN", ")", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == ":":
            advance()
            tokens.append(Token("COLON", ":", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == ";":
            advance()
            tokens.append(Token("SEMI", ";", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == ",":
            advance()
            tokens.append(Token("COMMA", ",", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue
        if ch == ".":
            advance()
            tokens.append(Token("DOT", ".", Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue

        # Directive @version, @import
        if ch == "@":
            advance()
            ident_start = i
            while i < n and _is_ident_cont(source[i]):
                advance()
            word = source[ident_start:i]
            if not word:
                diags.error(
                    "VSL-LEX-002",
                    "Expected directive name after '@'.",
                    Span(start_b, byte_pos, start_l, start_c, line, col, filename),
                )
            else:
                tokens.append(Token("AT_IDENT", "@" + word, Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue

        # Hash: either hex color (#RGB/#RGBA/#RRGGBB/#RRGGBBAA) or #id selector
        if ch == "#":
            advance()
            val_start = i
            while i < n and _is_ident_cont(source[i]):
                advance()
            body = source[val_start:i]
            is_hex = len(body) in (3, 4, 6, 8) and all(c in "0123456789abcdefABCDEF" for c in body)
            # In rule selectors (#headline), parser can accept either COLOR or HASH_IDENT.
            kind = "COLOR" if is_hex else "HASH_IDENT"
            tokens.append(Token(kind, "#" + body, Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue

        # String literal
        if ch == '"':
            advance()
            chars: List[str] = []
            closed = False
            while i < n:
                c = source[i]
                if c == '"':
                    advance()
                    closed = True
                    break
                if c == "\\":
                    advance()
                    if i >= n:
                        break
                    esc = source[i]
                    advance()
                    esc_map = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
                    chars.append(esc_map.get(esc, esc))
                elif c == "\n":
                    diags.error(
                        "VSL-LEX-003",
                        "Unterminated string literal before newline.",
                        Span(start_b, byte_pos, start_l, start_c, line, col, filename),
                        suggested_repair='Close the string with `"` before the line break.',
                    )
                    break
                else:
                    chars.append(c)
                    advance()
            if not closed:
                diags.error(
                    "VSL-LEX-003",
                    "Unterminated string literal.",
                    Span(start_b, byte_pos, start_l, start_c, line, col, filename),
                    suggested_repair='Add closing `"`.',
                )
            tokens.append(Token("STRING", "".join(chars), Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue

        # Number or Dimension (including signed negative number)
        if ch.isdigit() or (ch == "-" and i + 1 < n and source[i + 1].isdigit()):
            num_start = i
            if ch == "-":
                advance()
            while i < n and source[i].isdigit():
                advance()
            if i < n and source[i] == "." and i + 1 < n and source[i + 1].isdigit():
                advance()
                while i < n and source[i].isdigit():
                    advance()
            num_str = source[num_start:i]

            # Check for attached unit
            unit_found = ""
            if i < n and (source[i].isalpha() or source[i] == "%"):
                unit_start = i
                if source[i] == "%":
                    advance()
                else:
                    while i < n and source[i].isalpha():
                        advance()
                unit_found = source[unit_start:i]

            span = Span(start_b, byte_pos, start_l, start_c, line, col, filename)
            if unit_found:
                tokens.append(Token("DIMENSION", num_str, span, unit=unit_found))
            else:
                tokens.append(Token("NUMBER", num_str, span))
            continue

        # Identifier (allows decimal inside hyphenated enum tokens like 'parallax-2.5d')
        if _is_ident_start(ch):
            ident_start = i
            while i < n and (
                _is_ident_cont(source[i])
                or (source[i] == "." and i > ident_start and source[i - 1].isdigit() and i + 1 < n and source[i + 1].isdigit())
            ):
                advance()
            word = source[ident_start:i]
            tokens.append(Token("IDENT", word, Span(start_b, byte_pos, start_l, start_c, line, col, filename)))
            continue

        # Unknown character
        advance()
        diags.error(
            "VSL-LEX-004",
            f"Unexpected character {ch!r}.",
            Span(start_b, byte_pos, start_l, start_c, line, col, filename),
        )

    tokens.append(Token("EOF", "", Span(byte_pos, byte_pos, line, col, line, col, filename)))
    return tokens
