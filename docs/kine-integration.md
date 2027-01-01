# VSL ↔ Kine Integration (`pastemedia/kine-lang`)

VSL integrates with **[Kine (`pastemedia/kine-lang`)](https://github.com/pastemedia/kine-lang)** through Kine's canonical **`KineIR v1`** JSON contract (`spec/kine-ir.schema.json`), keeping both languages completely standalone-first (Master Plan ADR-001 / ADR-002 / Gate G4).

## Architecture Boundary

| Responsibility | Authority | Interchange |
|---|---|---|
| Video canvas, scenes, cuts, layer scheduling, delivery | **VSL** (`vsl-lang`) | VIR (`.vir`) |
| Motion choreography, easing, timelines, reactive tracks | **Kine** (`kine-lang`) | `KineIR v1` (`kine.ir.json`) |

## Format Mapping

| Field | `KineIR v1` (`kine-lang`) | VSL VIR (`vsl-lang`) |
|---|---|---|
| Rational time | `{"n": "1", "d": "2"}` (stringified BigInt) | `{"num": 1, "den": 2, "seconds": 0.5}` |
| Effect timing | `container.start + effect.start + effect.duration * keyframe.offset` | Sorted track keyframes with exact `Fraction` times |
| Easing | `{"kind": "bezier", "css": "ease-out", "points": [...]}` | Mapped to `linear`, `in-cubic`, `out-cubic`, `in-out-cubic`, `step` |
| Integrity hash | `buildHash` (64-char hex SHA-256) | `sourceHash` (`sha256:...`) |

## Usage

### Import `KineIR v1` into VSL

Compile a Kine project in `kine-lang`:

```bash
node packages/cli/src/cli.mjs compile --project examples/omega-promo --target web
```

Reference the generated `kine.ir.json` in a `.vsl` scene using a `motion` block:

```vsl
@version 0.2;

scene opening {
  start: 0s;
  duration: 4s;

  motion title {
    src: asset("dist/kine.ir.json");
    target: title;
  }
}
```

### Export VSL tracks to `KineIR v1`

```bash
vsl export-kine film.vsl --out film.kine.ir.json
```

The exported JSON conforms to `KineIR v1` required top-level fields (`irVersion: 1`, `project`, `scenes`, `timelines`, and `buildHash`).
