# VSL — Video Styling Language (`v0.3.0`)

**Style the scene. Direct the time. Render the film.**

VSL is a standalone-first, declarative, deterministic, AI-native language for designing and rendering videos. It pairs with **GSL** (static 2D graphic composition) and **Kine** (extended motion choreography) through versioned IR contracts while working completely standalone offline.

## Quick Start

```bash
pip install -e .
vsl init --template vertical-promo --out promo.vsl
vsl check promo.vsl --strict --json
vsl compile promo.vsl --out promo.vir
vsl preview promo.vsl --frame 45 --out preview.png
vsl render promo.vsl --format mp4 --out promo.mp4
vsl inspect promo.mp4 --json
```

## CLI Commands

- `vsl init [--template vertical-promo|title-card|lower-third|explainer-30s]` — Scaffold a starter VSL project
- `vsl check <file> [--strict] [--json]` — Parse, type-check, and emit structured diagnostics
- `vsl fmt <file> [--write]` — Canonical source formatting (including `cubic-bezier(...)` & scoped tracks)
- `vsl lock <file>` — Write SHA-256 asset lockfile (`*.vsl.lock.json`, including `@import` modules)
- `vsl compile <file> --out <file.vir>` — Compile to versioned Video IR (`.vir`)
- `vsl export-kine <file> --out <file.kine.ir.json>` — Export tracks to lossless `KineIR v1` with SHA-256 `buildHash`
- `vsl preview <file> [--frame <n>] --out <out.png>` — Render a single deterministic frame
- `vsl audit <file> --out <sheet.png>` — Render first, middle, last, and cut-adjacent visual review contact sheet
- `vsl render <file> [--format frames|mp4|webm] [--target-lufs -16] --out <path>` — Render frames or encode video with ITU-R BS.1770-4 loudness & post-encode A/V sync QC
- `vsl patch <file> <changes.vpatch.json> [--dry-run]` — Transactional AI edits with `expectedRevision` hash check
- `vsl inspect <media> [--expected-duration <sec>] [--json]` — Independent `ffprobe` & A/V sync drift QC report
- `vsl pack <file> --out <file.vpack>` — Bundle portable ZIP project with manifest, `@import` modules & security checks
- `vsl continuity <file> [--json]` — Audit persistent `actor` wardrobe, rig-revision, voice, and pose continuity across cuts
- `vsl doctor [--json]` — Report installed rendering/encoding dependencies and HarfBuzz/RAQM script shaping readiness
- `vsl schema [--out <schema.json>]` — Export JSON Schema from the property registry
- `vsl lsp` — Run zero-dependency JSON-RPC 2.0 Language Server (`diagnostics`, `hover`, `completion`, `formatting`) over stdio
- `vsl studio [--host 127.0.0.1] [--port 8765]` — Launch 100% offline local VSL Studio IDE with CSRF/DNS-rebinding guards

## Architecture

- **Python Reference Toolchain (`vsl/`)**: Zero-dependency core (lexer, bounded recursive-descent parser, canonical formatter, exact rational timeline, scoped/additive track evaluator, VIR compiler, transactional patch engine, `.vpack` bundler, `KineIR v1` & `GIR v0.2` adapters, continuity auditor, and LSP server) plus optional `[render]`/`[svg]` engines (linear-sRGB CPU 2D reference renderer, 3D z-buffer glTF/GLB rasterizer, HarfBuzz/RAQM text shaping, persistent-pipe FFmpeg footage decoder, ITU-R BS.1770-4 WAV mixer, FFmpeg encoder + `ffprobe` A/V sync QC, and Studio IDE).
- **Rust Core Workspace (`crates/` + `sdk/include/vsl.h`)**: Multi-crate workspace (`vsl-types`, `vsl-syntax`, `vsl-vir`, `vsl-sdk`, `vsl-cli`) with exact `i128`-backed rational timing, UTF-8-safe bounded parser, canonical VIR summary compiler, and panic-free `extern "C"` ABI.
- **Spec & Schemas (`grammar/`, `schemas/`)**: Frozen G0 EBNF grammar and registry-generated JSON Schema.

## Testing

```bash
python3 -m unittest discover -s tests -v
```

## Ecosystem Links

- **Kine (`pastemedia/kine-lang`)**: https://github.com/pastemedia/kine-lang — Motion choreography language compiled to `KineIR v1` (`spec/kine-ir.schema.json`). See [docs/kine-integration.md](docs/kine-integration.md) for the bidirectional VSL ↔ `KineIR v1` bridge contract (`vsl export-kine`).
- **GSL (`pastemedia/gsl-lang`)**: https://github.com/pastemedia/gsl-lang — Print-native declarative graphic composition language compiled to `GIR v0.2` (`schemas/gir.schema.json`). See [docs/gsl-integration.md](docs/gsl-integration.md) for explicit physical-to-raster mapping (ADR-004).

## Install Extras

- `pip install -e .` — Zero-dependency core (lexer, parser, formatter, semantics, VIR, patch, `.vpack`, LSP, `export-kine`, continuity, schema).
- `pip install -e '.[render]'` — Adds `Pillow` and `numpy` for CPU rendering, `vsl audit` contact sheets, and audio mixing.
- `pip install -e '.[all]'` — Adds `pycairo` for Cairo SVG `path` rendering.


