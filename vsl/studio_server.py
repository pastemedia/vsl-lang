"""Local 100% offline VSL Studio web IDE server (`vsl studio`)."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
from typing import Any, Dict

from .formatter import format_source
from .patch import apply_patch_text, sha256_text
from .render_cpu import CpuReferenceRenderer
from .semantics import compile_source


STUDIO_MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB max request payload
STUDIO_MAX_DIMENSION = 4096

STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>VSL Studio — Video Styling Language IDE</title>
<style>
  body { margin:0; font-family: system-ui, sans-serif; background:#0d1117; color:#e6edf3; display:grid; grid-template-rows:48px 1fr; height:100vh; }
  header { background:#161b22; border-bottom:1px solid #30363d; display:flex; align-items:center; justify-content:space-between; padding:0 16px; }
  main { display:grid; grid-template-columns:1fr 1fr; height:100%; overflow:hidden; }
  .pane { display:flex; flex-direction:column; border-right:1px solid #30363d; overflow:hidden; }
  textarea { flex:1; background:#0d1117; color:#c9d1d9; border:none; padding:14px; font-family:ui-monospace, monospace; font-size:13px; resize:none; outline:none; }
  .toolbar { padding:8px 12px; background:#161b22; border-top:1px solid #30363d; display:flex; gap:8px; align-items:center; }
  button { background:#238636; color:#fff; border:none; border-radius:6px; padding:6px 12px; cursor:pointer; font-weight:600; }
  button.sec { background:#30363d; }
  .preview { flex:1; display:flex; align-items:center; justify-content:center; background:#010409; overflow:auto; padding:12px; }
  .preview img { max-width:100%; max-height:100%; border:1px solid #30363d; }
  pre { height:160px; margin:0; padding:10px; overflow:auto; background:#161b22; border-top:1px solid #30363d; font-size:12px; }
</style>
</head>
<body>
<header>
  <strong>VSL Studio <span style="opacity:.6">v0.3.0</span></strong>
  <div>
    <button class="sec" onclick="doFormat()">Format</button>
    <button onclick="doPreview()">Compile &amp; Preview</button>
  </div>
</header>
<main>
  <div class="pane">
    <textarea id="src">@version 0.1;

video studio_demo {
  size: 640px 360px;
  fps: 30;
  duration: 3s;
  background: #11151A;

  scene intro {
    start: 0s;
    duration: 3s;

    rect card {
      at: 60px 60px;
      size: 520px 240px;
      fill: #1F6FEB;
      radius: 20px;
    }

    text title {
      content: "VSL Studio Preview";
      at: 80px 140px;
      size: 480px 100px;
      font-family: "Inter";
      font-size: 44px;
      align: center;
      fill: white;
    }

    track title.opacity {
      key 0s: 0;
      key 1s: 1 ease(out-cubic);
    }
  }
}
</textarea>
    <div class="toolbar">
      <label>Frame: <input id="frame" type="range" min="0" max="89" value="45" oninput="frameVal.textContent=this.value; doPreview();"></label>
      <span id="frameVal">45</span>
    </div>
  </div>
  <div class="pane">
    <div class="preview"><img id="img" alt="VSL Frame Preview"></div>
    <pre id="diag">Ready.</pre>
  </div>
</main>
<script>
async function doFormat() {
  const r = await fetch('/api/format', {method:'POST', body: JSON.stringify({source: src.value})});
  const j = await r.json();
  if (j.formatted) src.value = j.formatted;
  diag.textContent = JSON.stringify(j, null, 2);
}
async function doPreview() {
  const r = await fetch('/api/preview', {method:'POST', body: JSON.stringify({source: src.value, frame: Number(frame.value)})});
  const j = await r.json();
  if (j.pngBase64) img.src = 'data:image/png;base64,' + j.pngBase64;
  if (j.frameCount) frame.max = Math.max(0, j.frameCount - 1);
  diag.textContent = JSON.stringify({ok: j.ok, frameHash: j.frameHash, diagnostics: j.diagnostics}, null, 2);
}
doPreview();
</script>
</body>
</html>
"""


def run_studio_server(host: str = "127.0.0.1", port: int = 8765, base_dir: Path | None = None) -> None:
    root_dir = base_dir or Path.cwd()

    class Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, data: Dict[str, Any]) -> None:
            raw = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                raw = STUDIO_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self._json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._json(400, {"ok": False, "error": "Invalid Content-Length header"})
                return
            if length < 0 or length > STUDIO_MAX_BODY_BYTES:
                self._json(413, {"ok": False, "error": f"Request body exceeds {STUDIO_MAX_BODY_BYTES} bytes limit"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("JSON body must be an object")
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self._json(400, {"ok": False, "error": f"Invalid JSON payload: {exc}"})
                return

            source = body.get("source", "")
            if not isinstance(source, str):
                self._json(400, {"ok": False, "error": "'source' must be a string"})
                return

            if self.path == "/api/format":
                try:
                    self._json(200, {"ok": True, "formatted": format_source(source)})
                except Exception as exc:
                    self._json(400, {"ok": False, "error": str(exc)})
                return

            if self.path == "/api/compile":
                vir, diags = compile_source(source, base_dir=root_dir, strict=True)
                self._json(200, {
                    "ok": not diags.has_errors,
                    "sourceHash": sha256_text(source),
                    "capabilities": vir.get("capabilities"),
                    "vir": vir,
                    "diagnostics": diags.to_list(),
                })
                return

            if self.path == "/api/patch":
                patch_obj = body.get("patch")
                if not isinstance(patch_obj, dict):
                    self._json(400, {"ok": False, "error": "'patch' object is required"})
                    return
                res = apply_patch_text(source, patch_obj, base_dir=root_dir, dry_run=bool(body.get("dryRun", False)))
                self._json(200 if res.get("ok") else 400, res)
                return

            if self.path == "/api/preview":
                vir, diags = compile_source(source, base_dir=root_dir, strict=True)
                if diags.has_errors:
                    self._json(200, {"ok": False, "diagnostics": diags.to_list()})
                    return
                pw = int(vir["project"]["width"])
                ph = int(vir["project"]["height"])
                if pw > STUDIO_MAX_DIMENSION or ph > STUDIO_MAX_DIMENSION:
                    self._json(400, {"ok": False, "error": f"Preview dimensions {pw}x{ph} exceed {STUDIO_MAX_DIMENSION}px limit"})
                    return
                frame = int(body.get("frame", 0))
                frame_count = int(vir["project"]["frameCount"])
                frame = max(0, min(frame_count - 1, frame))
                renderer = CpuReferenceRenderer(vir, base_dir=root_dir, diags=diags)
                img = renderer.render_frame(frame)
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                self._json(200, {
                    "ok": True,
                    "frameCount": frame_count,
                    "frameHash": renderer.frame_hash(img),
                    "pngBase64": base64.b64encode(buf.getvalue()).decode("ascii"),
                    "diagnostics": diags.to_list(),
                })
                return

            self._json(404, {"error": "Unknown API endpoint"})

    httpd = HTTPServer((host, port), Handler)
    print(f"VSL Studio listening at http://{host}:{port}/")
    httpd.serve_forever()
