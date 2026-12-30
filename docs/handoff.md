# Handoff

**Last updated:** 2026-12-30
**State:** M0 complete, M1 starting. Architecture settled and de-risked by spike. No app code yet.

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

## Next task: M1

Goal: `POST /api/render` takes a panel document plus a sensor snapshot and returns a PNG.

1. Define the TuringSmart panel format properly. Section 6 of the spec is a sketch, not a schema.
   Model it with pydantic.
2. Build the Skia compositor: layer stack to RGBA frame. Widget kinds first needed are text, bar,
   radial and line graph.
3. Stub sensor provider with realistic mid-load values.
4. Expose the render endpoint.

Note the acceptance test from v1 of the spec, diffing against the 39 shipped `preview.png` files,
**no longer applies**. We are not porting upstream's renderer, so pixel parity is meaningless.
Judge M1 by whether a hand-written panel document renders correctly and legibly.

The imported templates remain useful as parser fixtures for M3, when the `theme.yaml` importer is
built. They are not design references.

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
