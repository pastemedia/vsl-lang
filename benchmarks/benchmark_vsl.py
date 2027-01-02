"""Multi-scenario VSL vs HTML/CSS/JS vs JSON Scene Graph benchmark (Spec §8)."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List

from vsl.patch import apply_patch_text, sha256_text
from vsl.presets import get_template
from vsl.semantics import compile_source


def _approx_tokens(text: str) -> int:
    """Deterministic BPE-like token count proxy (words + punctuation + numbers)."""
    return len(re.findall(r"[A-Za-z_][A-Za-z0-9_-]*|[0-9]+(?:\.[0-9]+)?|#[0-9A-Fa-f]+|[^\sA-Za-z0-9_]", text))


VSL_PROMO = """@version 0.1;

video promo15 {
  size: 1080px 1920px;
  fps: 30;
  duration: 15s;
  background: #11151A;

  scene hook {
    start: 0s;
    duration: 5s;
    rect bar { at: 80px 1340px; size: 220px 10px; fill: #FFC860; radius: 5px; }
    text title { content: "OMEGA OFFSET PRINTERS"; at: 80px 1400px; size: 920px 200px; font-family: "Inter"; font-size: 64px; fill: white; }
    track title.opacity { key 0s: 0; key 1s: 1 ease(out-cubic); }
  }

  scene offer {
    start: 5s;
    duration: 5s;
    text body { content: "Books, Brochures, Packaging & Signage"; at: 80px 800px; size: 920px 260px; font-family: "Inter"; font-size: 56px; align: center; fill: #FFC860; }
    track body.opacity { key 0s: 0; key 0.8s: 1 ease(out-cubic); }
  }

  scene cta {
    start: 10s;
    duration: 5s;
    text end { content: "Print with confidence."; at: 80px 840px; size: 920px 220px; font-family: "Inter"; font-size: 72px; align: center; fill: white; }
    track end.opacity { key 0s: 0; key 0.5s: 1; key 4.5s: 1; key 5s: 0; }
  }
}
"""

HTML_PROMO = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body { margin: 0; width: 1080px; height: 1920px; background: #11151A; position: relative; overflow: hidden; font-family: Inter, sans-serif; }
  .scene { position: absolute; inset: 0; opacity: 0; }
  #bar { position: absolute; left: 80px; top: 1340px; width: 220px; height: 10px; background: #FFC860; border-radius: 5px; }
  #title { position: absolute; left: 80px; top: 1400px; width: 920px; height: 200px; font-size: 64px; color: #FFFFFF; opacity: 0; }
  #body { position: absolute; left: 80px; top: 800px; width: 920px; height: 260px; font-size: 56px; text-align: center; color: #FFC860; opacity: 0; }
  #end { position: absolute; left: 80px; top: 840px; width: 920px; height: 220px; font-size: 72px; text-align: center; color: #FFFFFF; opacity: 0; }
</style>
</head>
<body>
  <div id="hook" class="scene"><div id="bar"></div><div id="title">OMEGA OFFSET PRINTERS</div></div>
  <div id="offer" class="scene"><div id="body">Books, Brochures, Packaging &amp; Signage</div></div>
  <div id="cta" class="scene"><div id="end">Print with confidence.</div></div>
  <script>
    function outCubic(t) { return 1 - Math.pow(1 - Math.max(0, Math.min(1, t)), 3); }
    window.renderFrame = function(frameIndex) {
      const t = frameIndex / 30;
      document.getElementById("hook").style.opacity = (t >= 0 && t < 5) ? 1 : 0;
      document.getElementById("offer").style.opacity = (t >= 5 && t < 10) ? 1 : 0;
      document.getElementById("cta").style.opacity = (t >= 10 && t < 15) ? 1 : 0;
      document.getElementById("title").style.opacity = outCubic(t / 1.0);
      document.getElementById("body").style.opacity = outCubic((t - 5) / 0.8);
      const tc = t - 10;
      document.getElementById("end").style.opacity = tc < 0.5 ? tc / 0.5 : (tc > 4.5 ? (5 - tc) / 0.5 : 1);
    };
  </script>
</body>
</html>
"""

JSON_SCENE_GRAPH = json.dumps({
    "version": "0.1",
    "video": {
        "id": "promo15",
        "width": 1080,
        "height": 1920,
        "fps": {"num": 30, "den": 1},
        "durationSec": 15,
        "background": "#11151A",
        "scenes": [
            {
                "id": "hook", "startSec": 0, "durationSec": 5,
                "nodes": [
                    {"type": "rect", "id": "bar", "x": 80, "y": 1340, "w": 220, "h": 10, "fill": "#FFC860", "radius": 5},
                    {"type": "text", "id": "title", "content": "OMEGA OFFSET PRINTERS", "x": 80, "y": 1400, "w": 920, "h": 200, "fontFamily": "Inter", "fontSize": 64, "fill": "#FFFFFF"},
                ],
                "tracks": [{"target": "title.opacity", "keys": [{"t": 0, "v": 0}, {"t": 1, "v": 1, "ease": "out-cubic"}]}],
            },
            {
                "id": "offer", "startSec": 5, "durationSec": 5,
                "nodes": [
                    {"type": "text", "id": "body", "content": "Books, Brochures, Packaging & Signage", "x": 80, "y": 800, "w": 920, "h": 260, "fontFamily": "Inter", "fontSize": 56, "align": "center", "fill": "#FFC860"},
                ],
                "tracks": [{"target": "body.opacity", "keys": [{"t": 0, "v": 0}, {"t": 0.8, "v": 1, "ease": "out-cubic"}]}],
            },
            {
                "id": "cta", "startSec": 10, "durationSec": 5,
                "nodes": [
                    {"type": "text", "id": "end", "content": "Print with confidence.", "x": 80, "y": 840, "w": 920, "h": 220, "fontFamily": "Inter", "fontSize": 72, "align": "center", "fill": "#FFFFFF"},
                ],
                "tracks": [{"target": "end.opacity", "keys": [{"t": 0, "v": 0}, {"t": 0.5, "v": 1}, {"t": 4.5, "v": 1}, {"t": 5, "v": 0}]}],
            },
        ],
    },
}, indent=2)


try:
    import tiktoken  # type: ignore[import-not-found]

    _TIKTOKEN_ENC = tiktoken.get_encoding("cl100k_base")
except Exception:
    _TIKTOKEN_ENC = None


def _approx_tokens(text: str) -> int:
    """Deterministic BPE-like token count proxy (words + punctuation + numbers)."""
    return len(re.findall(r"[A-Za-z_][A-Za-z0-9_-]*|[0-9]+(?:\.[0-9]+)?|#[0-9A-Fa-f]+|[^\sA-Za-z0-9_]", text))


def _count_tokens(text: str) -> Dict[str, Optional[int]]:
    return {
        "proxy": _approx_tokens(text),
        "cl100k_base": len(_TIKTOKEN_ENC.encode(text)) if _TIKTOKEN_ENC is not None else None,
    }


def _bench_source(name: str, src: str) -> Dict[str, Any]:
    t0 = time.perf_counter()
    vir, diags = compile_source(src, strict=True)
    compile_ms = (time.perf_counter() - t0) * 1000.0
    tok = _count_tokens(src)
    return {
        "scenario": name,
        "bytes": len(src.encode("utf-8")),
        "lines": len(src.splitlines()),
        "tokens": tok["proxy"],
        "bpeTokens": tok["cl100k_base"],
        "compileMs": round(compile_ms, 3),
        "compileOk": not diags.has_errors,
        "frameCount": vir["project"]["frameCount"],
    }


def _make_dialogue_storyboard(shots: int = 10) -> str:
    scenes: List[str] = []
    for i in range(shots):
        speaker = "A" if i % 2 == 0 else "B"
        scenes.append(
            f'  scene shot_{i + 1} {{\n'
            f'    start: {i * 2}s;\n'
            f'    duration: 2s;\n'
            f'    text line_{i + 1} {{ content: "Speaker {speaker}: Line {i + 1}"; at: 120px 880px; size: 1680px 120px; font-family: "Inter"; font-size: 46px; fill: white; }}\n'
            f'  }}'
        )
    return "@version 0.1;\n\nvideo storyboard10 {\n  size: 1920px 1080px;\n  fps: 24;\n  duration: 20s;\n  background: #11151A;\n\n" + "\n\n".join(scenes) + "\n}\n"


SHORT_FILM_VSL = """@version 0.3;

video short_film {
  size: 1920px 1080px;
  fps: 24;
  duration: 18s;
  background: #0D1117;

  scene dawn_establishing {
    start: 0s;
    duration: 6.5s;
    space: parallax-2.5d;
    camera cam { at: 0px 0px; }
    plane sky {
      depth: 0.2;
      rect horizon { at: 0% 0%; size: 100% 100%; fill: #1B2738; }
    }
    plane ridge {
      depth: 0.8;
      text loc { content: "IMPHAL VALLEY — DAWN"; at: 120px 880px; size: 900px 90px; font-family: "Inter"; font-size: 42px; fill: #FFC860; }
    }
    actor hero { identity: "tomba"; wardrobe: "field-coat"; rig-revision: "rig-v1"; voice: "tomba-v1"; pose: "walking"; }
    track cam.at { key 0s: 0px 0px; key 6s: 40px 0px ease(cubic-bezier(0.22, 1.0, 0.36, 1.0)); }
  }

  scene workshop_cut {
    start: 6s;
    duration: 6.5s;
    group hud {
      at: 100px 100px;
      size: 600px 200px;
      rect badge { at: 0px 0px; size: 100% 100%; fill: #161B22; radius: 16px; }
      text label { content: "PRESS ROOM"; at: 24px 64px; size: 540px 80px; font-family: "Inter"; font-size: 40px; fill: white; }
    }
    actor hero { identity: "tomba"; wardrobe: "field-coat"; rig-revision: "rig-v1"; voice: "tomba-v1"; continuity: "dawn_establishing"; pose: "inspecting"; }
    adjustment grade { preset: cinematic-warm; opacity: 0.75; }
    track hud.badge.opacity { key 0s: 0; key 0.8s: 1 ease(out-cubic); }
  }

  scene closing_credits {
    start: 12s;
    duration: 6s;
    text title { content: "STYLE THE SCENE. DIRECT THE TIME."; at: 200px 480px; size: 1520px 140px; font-family: "Inter"; font-size: 56px; align: center; fill: white; }
    track title.opacity { key 0s: 0; key 1s: 1 ease(out-cubic); key 5s: 1; key 6s: 0; }
  }

  transition dissolve_1 { kind: crossfade; from: dawn_establishing; to: workshop_cut; start: 6s; duration: 0.5s; }
  transition wipe_2 { kind: wipe-left; from: workshop_cut; to: closing_credits; start: 12s; duration: 0.5s; }
  output master { format: mp4; codec: h264; color: rec709; audio-rate: 48000Hz; target-lufs: -16; }
}
"""


def run_benchmark() -> Dict[str, Any]:
    t0 = time.perf_counter()
    vir, diags = compile_source(VSL_PROMO, strict=True)
    compile_ms = (time.perf_counter() - t0) * 1000.0

    patch_payload = {
        "expectedRevision": sha256_text(VSL_PROMO),
        "operations": [
            {"op": "set", "target": "promo15/hook/title", "property": "fill", "value": "#FFD4A0"},
            {"op": "set-key", "target": "promo15/hook/title.opacity", "time": "1s", "value": 0.95},
        ],
    }
    t1 = time.perf_counter()
    patch_res = apply_patch_text(VSL_PROMO, patch_payload, dry_run=True)
    patch_ms = (time.perf_counter() - t1) * 1000.0

    vsl_tok_info = _count_tokens(VSL_PROMO)
    html_tok_info = _count_tokens(HTML_PROMO)
    json_tok_info = _count_tokens(JSON_SCENE_GRAPH)
    vsl_tok = vsl_tok_info["proxy"] or 0
    html_tok = html_tok_info["proxy"] or 0
    json_tok = json_tok_info["proxy"] or 0

    return {
        "benchmark": "15s-vertical-promo-3-scenes",
        "tokenizer": "tiktoken-cl100k_base+regex-proxy" if _TIKTOKEN_ENC is not None else "deterministic-regex-proxy-v1",
        "representations": {
            "vsl": {"bytes": len(VSL_PROMO.encode("utf-8")), "lines": len(VSL_PROMO.splitlines()), "tokens": vsl_tok, "bpeTokens": vsl_tok_info["cl100k_base"]},
            "html_css_js": {"bytes": len(HTML_PROMO.encode("utf-8")), "lines": len(HTML_PROMO.splitlines()), "tokens": html_tok, "bpeTokens": html_tok_info["cl100k_base"]},
            "json_scene_graph": {"bytes": len(JSON_SCENE_GRAPH.encode("utf-8")), "lines": len(JSON_SCENE_GRAPH.splitlines()), "tokens": json_tok, "bpeTokens": json_tok_info["cl100k_base"]},
        },
        "vslVsHtmlTokenRatio": round(vsl_tok / max(1, html_tok), 3),
        "vslVsJsonTokenRatio": round(vsl_tok / max(1, json_tok), 3),
        "vslCompileMs": round(compile_ms, 3),
        "vslCompileOk": not diags.has_errors,
        "vslFrameCount": vir["project"]["frameCount"],
        "vslPatchMs": round(patch_ms, 3),
        "vslPatchOk": patch_res["ok"],
        "vslPatchBytes": len(json.dumps(patch_payload).encode("utf-8")),
        "scenarios": [
            _bench_source("15s-vertical-promo", VSL_PROMO),
            _bench_source("30s-explainer", get_template("explainer-30s")),
            _bench_source("10-shot-dialogue-storyboard", _make_dialogue_storyboard(10)),
            _bench_source("multi-scene-short-film", SHORT_FILM_VSL),
        ],
    }


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
