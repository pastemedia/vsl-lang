# VSL ↔ GSL Integration (`pastemedia/gsl-lang`)

VSL integrates with **[GSL (`pastemedia/gsl-lang`)](https://github.com/pastemedia/gsl-lang)** via GSL's canonical **`GIR v0.2`** JSON contract (`schemas/gir.schema.json`), honoring **ADR-002** (single graphic IR) and **ADR-004** (explicit print-to-video coordinate mapping).

## Coordinate & Color Mapping (ADR-004)

| Concept | `GIR v0.2` (`gsl-lang`) | VSL (`vsl-lang`) |
|---|---|---|
| Page dimensions | `document.size_mm` (millimetres) | Mapped explicitly to `graphic` node box (`size: Wpx Hpx; fit: contain|cover|fill;`) |
| Node geometry | `x_mm`, `y_mm`, `w_mm`, `h_mm`, `radius_mm`, `stroke_width_mm` | Scaled via `fit` transform (`sx, sy, ox, oy`) |
| Typography | `font_size_pt` (points) | Converted `pt -> mm -> px` (`25.4 / 72.0 * scale`) |
| Colors | `GSLColor` `{space: "rgb"|"cmyk", channels, alpha}` | Converted deterministically to RGBA8 (CMYK via subtractive preview transform) |
| Pages | `document.pages[i].nodes[]` | Rendered per `page_index` (default `0`) |

## Usage

```vsl
@version 0.2;
@import "brand.gsl" as brand;

scene title_card {
  start: 0s;
  duration: 4s;

  graphic poster {
    src: asset("poster.gir");
    at: 80px 160px;
    size: 920px 1300px;
    fit: contain;
  }
}
```
