"""Zero-dependency JSON-RPC 2.0 Language Server Protocol (LSP) server for VSL."""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, List, Optional

from .formatter import format_source
from .registry import KNOWN_EASINGS, NODES, PROPERTIES
from .semantics import compile_source


def _read_message() -> Optional[Dict[str, Any]]:
    headers: Dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        decoded = line.decode("ascii", errors="ignore").strip()
        if not decoded:
            break
        if ":" in decoded:
            k, v = decoded.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    body = sys.stdin.buffer.read(length)
    return json.loads(body.decode("utf-8"))


def _send_message(payload: Dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
    sys.stdout.buffer.write(header + raw)
    sys.stdout.buffer.flush()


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
        return items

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
                    "serverInfo": {"name": "vsl-lsp", "version": "0.1.0"},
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
