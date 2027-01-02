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

- `vsl init --template vertical-promo` — Scaffold a starter VSL project
- `vsl check <file> [--strict] [--json]` — Parse, type-check, and emit structured diagnostics
- `vsl fmt <file> [--write]` — Canonical lossless source formatting
- `vsl lock <file>` — Write SHA-256 asset lockfile (`*.vsl.lock.json`)
- `vsl compile <file> --out <file.vir>` — Compile to versioned Video IR (`.vir`)
- `vsl preview <file> --frame <n> --out <out.png>` — Render a single deterministic frame
- `vsl render <file> --format frames|mp4|webm --out <path>` — Render frames or encode video with FFmpeg + Rec.709 color tagging
- `vsl patch <file> <changes.vpatch.json> [--dry-run]` — Transactional AI edits with `expectedRevision` hash check
- `vsl inspect <media> --json` — Independent `ffprobe` QC report
- `vsl pack <file> --out <file.vpack>` — Bundle portable ZIP project with manifest & security checks
- `vsl schema --out <schema.json>` — Export JSON Schema from the property registry
- `vsl lsp` — Run zero-dependency JSON-RPC 2.0 Language Server over stdio
- `vsl studio` — Launch 100% offline local VSL Studio IDE (`http://127.0.0.1:8765/`)

## Architecture

- **Python Reference Toolchain (`vsl/`)**: Complete lexer, recursive-descent parser, canonical formatter, exact rational timeline (`fractions.Fraction`), style cascade, VIR compiler, linear-sRGB CPU 2D reference renderer, HarfBuzz/RAQM text shaping, WAV audio mixer, FFmpeg encoder + `ffprobe` QC, transactional patch engine, `.vpack` bundler, LSP server, and offline Studio IDE.
- **Rust Core Starter (`crates/` + `sdk/include/vsl.h`)**: Multi-crate workspace (`vsl-types`, `vsl-syntax`, `vsl-sdk`) mirroring the Master Plan repository structure with C ABI header.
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


