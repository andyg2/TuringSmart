# Handoff

**Last updated:** 2026-12-30
**State:** M0, M1 and M2 complete. The editor runs: open it, design a panel, save it, push it to the screen. M3 (the theme.yaml importer) is next.

## Where things stand

Repository, assets and specification are in place. The architecture went through a significant
revision on day one after a spike invalidated three v1 assumptions; `docs/app_spec.md` is now at
v2 and its revision history records what changed. Read v2, not the commit history, for current
intent.

Toolchain is installed in `.venv` (Python 3.12.10): skia-python, Pillow, pydantic, FastAPI,
uvicorn, PyYAML, numpy, pytest, pyinstaller.

Next work is **M1: panel model plus Skia compositor plus `POST /api/render`**.

## Decisions

| Question | Decision | Why |
|----------|----------|-----|
| Panel format | Own format, one-way import of stock `theme.yaml` | Owner designs their own panels only. Stock format cannot express layers, alpha, gradients or shadows. |
| Renderer | Skia (`skia-python`) | Native AA, paths, gradients, blur, blend modes. Measured at 28 MB bundled, not the 50-60 MB first assumed. |
| Transmission | Composite full frame in memory, blit dirty rectangles | Device primitive is a rectangle blit, so patching is free. Gives real alpha and kills ghosting. |
| Exported exe | Panel fully embedded, tray icon, clean shutdown | A single file to hand over, nothing to lose. |
| Display sizes | All sizes parameterised, 3.5" first | Cheap now, expensive to retrofit. |
| Write into stock install? | Deferred | Owner will decide once the tool's shape is clearer. |

## Spike results, 2026-12-30

Do not redo this work. Python 3.12.10 on Windows:

| Test | Result |
|------|--------|
| `skia-python` install and import | Clean |
| Skia visual quality vs Pillow | Clearly better on arcs and line graphs; gradients, glow and translucency are not practical in Pillow at all |
| Pillow 4x supersampling as a middle path | Genuinely good, and free, but moot once layers and alpha were chosen |
| PyInstaller onefile, Skia, no numpy | 14.9 MB, **fails at runtime** |
| PyInstaller onefile, Skia + numpy | **28 MB, runs standalone and renders correctly** |

**Trap:** `skia-python` imports `numpy` lazily, so PyInstaller does not detect it. The export build
must pass `--hidden-import numpy`, or the exe dies with `ModuleNotFoundError` on a clean machine.
The 14.9 MB build above looked like a success until it was actually run.

## Confirmed device protocol

From `library/lcd/lcd_comm_rev_a.py` in the upstream reference clone. This is the only thing we
need from upstream; everything above the driver is our own design.

- `SendCommand(DISPLAY_BITMAP, x0, y0, x1, y1)` sets an inclusive destination rectangle.
  `DISPLAY_BITMAP` is command byte 197.
- Pixels for that rectangle follow, row-major, **RGB565 little-endian**, 2 bytes per pixel,
  chunked into `display_width * 8` byte writes.
- Full frame is 320 x 480 x 2 = 307,200 bytes. Port opens at `115200` with RTS/CTS.
- Other revisions differ. Rev C uses a compressed BGRA path. Abstract to `blit(rect, pixels)`.

**Unresolved:** whether `115200` is the true line rate or a nominal value ignored by the USB CDC
device. At a real 115200 a full frame takes roughly 27 seconds. Measure on the physical device at
M6 before designing any refresh strategy that assumes headroom.

**Remember to dither** when converting to RGB565. The panel is 16-bit; the compositor is 24-bit.
Gradients will band without it.

## M1 is done

`POST /api/render` takes a panel document plus a phase and returns a PNG from the same compositor
the runtime will use. Verified end to end: a panel document renders and pushes to the physical
screen via `tools/render_panel.py --push`.

Built:

| Module | Purpose |
|--------|---------|
| `app/backend/model/` | `style.py` (colours, fills, gradients, strokes, shadows), `geometry.py` (anchored placement), `layers.py` (6 layer types), `panel.py` (canvas and document) |
| `app/backend/render/` | `paint.py` (model to Skia paints, font cache), `compositor.py` (layer stack to RGBA frame, with static-layer caching) |
| `app/backend/sensors/` | `base.py` (Reading, Snapshot), `stub.py` (39 deterministic binding paths with history) |
| `app/backend/api/render.py` | render, sensors, fonts, sizes, examples |
| `examples/demo.panel.yaml` | 19 layers exercising every layer type |
| `tests/` | 33 tests |

Run it: `uvicorn app.backend.main:app --reload --port 8765`
Render one: `python tools/render_panel.py examples/demo.panel.yaml --push`

### Compositor performance, measured

Composite time for the 19-layer demo went from 86.8 ms to **26.6 ms**, roughly 38 fps, 2.7% of a
second at 1 Hz. Three fixes got it there, and each is a trap worth remembering:

1. **A full-canvas linear gradient costs 16 ms; a solid fill costs 0.15 ms.** A hundredfold
   difference, on the CPU rasteriser. This is why `Compositor` bakes the background and every
   static layer into a cached base image and blits it each frame.
2. **Never apply a shadow or gradient per sub-shape.** Drawing 26 radial segments each with its
   own drop shadow cost 70 ms, because an image filter forces an offscreen layer per call, and the
   gradient shader was rebuilt 26 times. Accumulating all segments into one path and drawing once
   with one paint fixed it. It also looks better: one merged glow instead of 26 overlapping ones.
3. **Readback is 8 ms** and is now the floor. Unavoidable without a different surface strategy.

### Traps found the hard way in M1

- **`surface.toarray()` returns native BGRA, not RGBA.** Red and blue come out swapped, and the
  image looks entirely plausible otherwise. Always pass
  `colorType=skia.kRGBA_8888_ColorType`. This has bitten twice now, so
  `tests/test_channel_order.py` guards it.
- **A `BeforeValidator` does not run when its annotated type is wrapped in `Optional`.** That is
  why `style.py` defines `Fill` and `OptionalFill` separately rather than using `Optional[Fill]`.
  Without it, `track: "#222"` is rejected while `fill: "#222"` is accepted, which is baffling.
- **`validate_default=True` is load-bearing.** Fields like `fill: Fill = "#ffffff"` default to a
  raw string, and without default validation the coercion never runs, so the renderer receives a
  `str` where it expects a fill model and crashes. Any panel omitting an optional fill would have
  failed. A test caught it.
- **A discriminator field must not have a default.** `type: Literal["text"] = "text"` is dropped by
  `exclude_defaults=True` when saving, producing a document that cannot be loaded back. Every
  layer's `type` is required for this reason. `SolidFill` instead serialises to its shorthand
  colour string, which sidesteps the same problem and keeps saved panels readable.

## M2 is done

The editor works end to end. `uvicorn app.backend.main:app --port 8765`, open
<http://127.0.0.1:8765>, and you get a three pane editor: layer tree, live stage, property panel.

Verified by driving a real browser with Playwright: loads the demo, renders 19 layers with 19 hit
boxes, selection populates 21 property fields and 4 resize handles, drag moves the layer and the
backend re-renders, add and undo both work, no console errors.

| Area | What exists |
|------|-------------|
| Stage | Live preview from `/api/frame`, debounced and never more than one request in flight. Overlay of hit boxes, drag to move, corner handles to resize, zoom 50-250%. |
| Layer tree | Top of stack at the top of the list, visibility toggle, reorder, duplicate, delete, add menu for all six layer types. |
| Properties | Per-type forms: placement and anchors, geometry, sensor binding picker, font picker, fill editor that handles both plain colours and gradient stops, stroke and shadow editors. |
| Panels | Save, open, delete under `panels/`. Examples load read-only. |
| Device | Status dot polled every 15s, "Push to screen" sends the current design. |
| Keyboard | Ctrl+Z / Ctrl+Shift+Z undo and redo, Ctrl+S save, Delete removes, arrows nudge (Shift for 10px), Escape deselects. |

### Frontend decision

Vanilla ES modules, no build step, served by FastAPI from the same origin. No npm install, no
second dev server, no CORS. The editor is form-driven rather than data-heavy, so a framework would
have cost more in toolchain than it saved. If the property panel outgrows this, migrating is
contained because each pane is already its own module.

### The one rule that shaped the design

The browser draws hit boxes and drag handles. It never draws panel content, and it never computes
placement. `/api/frame` returns the PNG **and** every layer's bounds, including the anchor factors
needed to turn a dragged box back into an anchored point. That keeps one renderer and one set of
layout rules, which is CLAUDE.md rule 1.

### Bug worth remembering

`TextLayer.size` is a font size, a float. Every other sized layer has `size` as a `Size` box. A
`getattr(layer, "size", None) is not None` check therefore gave text layers box resize handles,
and dragging one would have written `size.w` onto a number. Test for the `Size` type, not for the
attribute name.

## Next task: M3, the theme.yaml importer

Read a stock theme folder and produce a TuringSmart panel. The 39 themes in `assets/templates/`
are the fixtures: every one should import without error, and the result should render recognisably.
They are parser fixtures, not design references.

`schema/default.yaml` enumerates every stock sensor and the widget types each accepts;
`schema/theme_example.yaml` documents every property. Map stock `"R, G, B"` colours to hex, the
fixed `STATS` tree to `bind` paths, and `BACKGROUND_IMAGE` fake transparency to real alpha.

## What was imported, and what was left out

Source: `C:\Users\Andy\AppData\Local\Programs\Turing System Monitor\res` (v3.10.0).

**Imported (22 MB):** 7 Latin font families with licences and preview images; 39 renderable 3.5"
themes; 7 other-size themes reduced to `theme.yaml` plus `preview.png` (these will not render, they
are layout references); example background canvases; `schema/` copies of `theme_example.yaml` and
`default.yaml`; `tools/scale_theme.py` and `tools/font-preview.py`.

**Left out:** CJK font families totalling 168 MB (GlowSansSC 69 MB, SourceHanSansCN 56 MB,
BoutiqueBitmap9x9 29 MB, fusion-pixel 8.4 MB, misaki 3.4 MB, Cubic_11 2.7 MB); `res/docs/` hardware
photographs (6.4 MB); full artwork for non-3.5" themes; `racespace/original/` Glyphr Studio
sources. Re-import from the reference install if ever needed.

Note `schema/` holds the **stock** format, which is now an import source rather than our output
format. It is still the contract for the M3 importer, so keep it verbatim.

## Environment

- GitHub CLI authenticated as `andyg2`. Remote `andyg2/TuringSmart`, private.
- Working copy `C:\Users\Andy\TuringSmart`. Virtualenv at `.venv`.
- Upstream reference clone at `C:\Users\Andy\TuringSmart-reference\turing-smart-screen-python`,
  deliberately **outside** this repo so it is never committed. Read-only.
- Windows 10 Pro, PowerShell primary, Git Bash available. Node 24 available for the frontend.
- Physical device: Turing Smart Screen 3.5", revision A, 320x480 portrait, currently running the
  stock monitor.

## Repository conventions worth knowing

`CLAUDE.md` exists in the working copy but is **intentionally not tracked**. A global gitignore
rule at `C:\Users\Andy\.config\git\ignore` excludes it in every repository by policy. A fresh
clone will not have it, and that is expected rather than an oversight.

The repository's own `.gitignore` is force-added, because the same global rule blocks root
dotfiles and a project without ignore rules will accumulate virtual environments, PyInstaller
output and exported executables.
