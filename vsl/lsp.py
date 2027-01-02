"""Zero-dependency JSON-RPC 2.0 Language Server Protocol (LSP) server for VSL."""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, List, Optional

from . import __version__
from .formatter import format_source
from .registry import KNOWN_EASINGS, NODES, PROPERTIES
from .security import MAX_SOURCE_BYTES
from .semantics import compile_source

MAX_LSP_MESSAGE_BYTES = MAX_SOURCE_BYTES * 2


def _read_message() -> Optional[Dict[str, Any]]:
    headers: Dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline(4096)
        if not line:
            return None
        decoded = line.decode("ascii", errors="ignore").strip()
        if not decoded:
            break
        if ":" in decoded:
            k, v = decoded.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    try:
        length = int(headers.get("content-length", "0"))
    except ValueError:
        return None
    if length <= 0 or length > MAX_LSP_MESSAGE_BYTES:
        return None
    body = sys.stdin.buffer.read(length)
    if len(body) < length:
        return None
    return json.loads(body.decode("utf-8"))


def _send_message(payload: Dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
    sys.stdout.buffer.write(header + raw)
    sys.stdout.buffer.flush()


def _word_at_position(text: str, line: int, character: int) -> str:
    lines = text.splitlines()
    if line < 0 or line >= len(lines):
        return ""
    ln = lines[line]
    if not ln:
        return ""
    idx = max(0, min(len(ln) - 1, character))
    is_word = lambda ch: ch.isalnum() or ch in ("_", "-")
    if not is_word(ln[idx]) and idx > 0 and is_word(ln[idx - 1]):
        idx -= 1
    if not is_word(ln[idx]):
        return ""
    start = idx
    while start > 0 and is_word(ln[start - 1]):
        start -= 1
    end = idx + 1
    while end < len(ln) and is_word(ln[end]):
        end += 1
    return ln[start:end]


class VslLanguageServer:
    """In-process / stdio LSP server providing diagnostics, hover, completions, and formatting."""

    def __init__(self) -> None:
        self.documents: Dict[str, str] = {}

    def diagnostics_for(self, uri: str, text: str) -> List[Dict[str, Any]]:
        _, diags = compile_source(text, filename=uri, strict=True)
        out: List[Dict[str, Any]] = []
        for d in diags.items:
            sev = 1 if d.severity == "error" else (2 if d.severity == "warning" else 3)
            sl = max(0, (d.span.line - 1) if d.span else 0)
            sc = max(0, (d.span.col - 1) if d.span else 0)
            el = max(sl, (d.span.end_line - 1) if d.span else sl)
            ec = max(sc, (d.span.end_col - 1) if d.span else sc + 1)
            out.append({
                "range": {"start": {"line": sl, "character": sc}, "end": {"line": el, "character": ec}},
                "severity": sev,
                "code": d.code,
                "source": "vsl",
                "message": d.message,
            })
        return out

    def completion_items(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for k, spec in NODES.items():
            items.append({"label": k, "kind": 7, "detail": f"VSL node (v{spec.profile})", "documentation": spec.role})
        for k, ps in PROPERTIES.items():
            items.append({"label": k, "kind": 10, "detail": f"{ps.value_type} (v{ps.profile})", "documentation": ps.description})
        for e in KNOWN_EASINGS:
            items.append({"label": f"ease({e})", "kind": 3, "detail": "VSL easing function"})
        items.append({"label": "ease(cubic-bezier(0.25, 0.1, 0.25, 1.0))", "kind": 3, "detail": "Custom cubic-bezier easing"})
        return items

    def hover_for(self, uri: str, line: int, character: int) -> Optional[Dict[str, Any]]:
        text = self.documents.get(uri, "")
        word = _word_at_position(text, line, character)
        if not word:
            return None
        if word in NODES:
            ns = NODES[word]
            props_str = ", ".join(f"`{p}`" for p in ns.properties) if ns.properties else "none"
            md = f"**`{ns.kind}`** — VSL Node *(v{ns.profile}, `{ns.backend}`)*\n\n{ns.role}\n\nProperties: {props_str}"
            return {"contents": {"kind": "markdown", "value": md}}
        if word in PROPERTIES:
            ps = PROPERTIES[word]
            meta = [f"type: `{ps.value_type}`", f"profile: `v{ps.profile}`", f"animatable: `{ps.animatable}`"]
            if ps.default is not None:
                meta.append(f"default: `{ps.default}`")
            md = f"**`{ps.name}`** — VSL Property ({', '.join(meta)})\n\n{ps.description}"
            return {"contents": {"kind": "markdown", "value": md}}
        if word in KNOWN_EASINGS or word == "cubic-bezier":
            md = f"**`{word}`** — VSL Timing Easing Curve\n\nEvaluated at exact rational keyframe progress in `timeline.apply_easing`."
            return {"contents": {"kind": "markdown", "value": md}}
        return None

    def handle_request(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params", {})

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "capabilities": {
                        "textDocumentSync": 1,
                        "completionProvider": {"triggerCharacters": [".", ":", "@"]},
                        "hoverProvider": True,
                        "documentFormattingProvider": True,
                    },
                    "serverInfo": {"name": "vsl-lsp", "version": __version__},
                },
            }

        if method in ("textDocument/didOpen", "textDocument/didChange"):
            td = params.get("textDocument", {})
            uri = td.get("uri", "")
            text = td.get("text") if method == "textDocument/didOpen" else params.get("contentChanges", [{}])[-1].get("text", "")
            self.documents[uri] = text
            _send_message({
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": self.diagnostics_for(uri, text)},
            })
            return None

        if method == "textDocument/completion":
            return {"jsonrpc": "2.0", "id": req_id, "result": self.completion_items()}

        if method == "textDocument/hover":
            uri = params.get("textDocument", {}).get("uri", "")
            pos = params.get("position", {})
            hover = self.hover_for(uri, int(pos.get("line", 0)), int(pos.get("character", 0)))
            return {"jsonrpc": "2.0", "id": req_id, "result": hover}

        if method == "textDocument/formatting":
            uri = params.get("textDocument", {}).get("uri", "")
            text = self.documents.get(uri, "")
            try:
                formatted = format_source(text, filename=uri)
                lines = text.splitlines()
                edits = [{
                    "range": {"start": {"line": 0, "character": 0}, "end": {"line": len(lines) + 1, "character": 0}},
                    "newText": formatted,
                }]
            except Exception:
                edits = []
            return {"jsonrpc": "2.0", "id": req_id, "result": edits}

        if method == "shutdown":
            return {"jsonrpc": "2.0", "id": req_id, "result": None}

        if req_id is not None:
            return {"jsonrpc": "2.0", "id": req_id, "result": None}
        return None


def run_stdio_lsp() -> None:
    server = VslLanguageServer()
    while True:
        msg = _read_message()
        if msg is None:
            break
        if msg.get("method") == "exit":
            break
        resp = server.handle_request(msg)
        if resp is not None:
            _send_message(resp)
