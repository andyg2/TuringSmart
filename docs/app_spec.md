# TuringSmart - Application Specification

**Status:** Draft v2 (2026-12-30)
**Owner:** andyg2

v2 supersedes v1. The format and renderer decisions changed after a spike; see
"Revision history" at the end for what changed and why.

## 1. Purpose

TuringSmart is a web-based visual editor for Turing Smart Screen panels. You design a display
layout in a browser, see a live preview, save it, and export it as a **single self-contained
Windows executable** that drives the screen with no Python install and no supporting files.

> design in browser -> save -> Export -> `MyPanel.exe` -> double-click

## 2. Scope

### In scope
- Browser UI for designing panels: layers, widgets, styling, data binding.
- Live preview rendered by the same engine the exported runtime uses.
- TuringSmart's own panel format, with one-way import of stock `theme.yaml` files.
- Built-in background editor: crop, scale, adjust, draw panels and gradients, blur.
- Export to a standalone `.exe` with the panel **fully embedded**, no sidecar files.
- Exported runtime runs with a tray icon and clean shutdown.
- Live push to an attached screen over COM while editing.
- All upstream display sizes, with 3.5" built and tested first.

### Out of scope (v1)
- Packaging the **editor** as an executable. It stays a local web app started from a terminal.
- Exporting back to stock `theme.yaml`. Import is one-way.
- Any hosted or multi-user version. TuringSmart runs on localhost against local files.
- New sensor types beyond the catalogue in section 7.

## 3. Decisions and their rationale

| Decision | Choice | Why |
|----------|--------|-----|
| Panel format | **Own format**, one-way import of `theme.yaml` | The owner designs their own panels and does not need stock-app compatibility. The stock format cannot express layers, alpha, gradients or shadows, and those are wanted. |
| Renderer | **Skia** (`skia-python`) | Real 2D engine: anti-aliasing, paths, gradients, blend modes, blur, shadows. Pillow needs manual work for all of these and draws aliased arcs. Measured, not assumed; see section 4.3. |
| Compositing | Full RGBA frame in memory, dirty-rect transmission | Decouples compositing from transport. Gives real alpha and removes text ghosting, at the same bandwidth cost as upstream's approach. |
| Exported exe | Panel fully embedded, tray icon, clean shutdown | A single file to hand to someone, with no loose assets to lose. |
| Display sizes | All upstream sizes, parameterised; 3.5" first | Nearly free up front, expensive to retrofit. |

## 4. Hard constraints

### 4.1 Compositing is in memory, transmission is incremental

**Confirmed device behaviour (rev A, `lcd_comm_rev_a.py`).** The panel's native primitive is a
rectangle blit, not a frame push:

1. `SendCommand(DISPLAY_BITMAP, x0, y0, x1, y1)` sets an inclusive destination rectangle.
   `DISPLAY_BITMAP` is command byte 197.
2. The pixels for that rectangle are streamed row-major as **RGB565 little-endian**, 2 bytes per
   pixel, chunked into `display_width * 8` byte serial writes.

A full-frame push is just the degenerate case where the rectangle is the whole screen
(320 x 480 x 2 = 307,200 bytes). The hardware is built for patching, so patching is free to us.

Other hardware revisions differ; rev C has a compressed BGRA path. The driver layer therefore
exposes a single `blit(rect, pixels)` and each revision implements it as it must.

**Bandwidth is measured, on the actual device** (2026-12-30, COM3, `tools/bench_device.py`):

| Measurement | Value |
|-------------|-------|
| Throughput | **250 KB/s** (256,000 bytes/s, 2.05 Mbit/s), perfectly linear with byte count |
| Nominal `115200` baud | **Ignored.** Real rate is 22x it, as expected for USB CDC |
| Serial chunk size | **Irrelevant.** 512 bytes to 307,200 bytes all give 250.0 KB/s. Upstream's `width * 8` chunking is arbitrary |
| Fixed cost per blit | **~0.1 ms** |
| Full 320x480 frame | **1,202 ms**, i.e. 0.83 fps |

So full-frame repaint is not viable: one frame per second would consume 120% of the link.

**Cost model.** `milliseconds = bytes / 256 + 0.1 * number_of_blits`. Both terms matter; the
second one is easy to overlook and bites at high blit counts.

**Strategy comparison** on a realistic tick where 5 of 8 readouts changed and a gauge moved,
730 pixels actually different, 0.48% of the panel (`tools/bench_strategies.py`):

| Strategy | Blits | Bytes | Time | vs full frame |
|----------|-------|-------|------|---------------|
| Full frame | 1 | 307,200 | 1,202 ms | 1.0x |
| Per-widget boxes (upstream's model) | 9 | 129,522 | 508 ms | 2.4x |
| Dirty tiles, 16px | 20 | 10,240 | 41.4 ms | 29x |
| Dirty tiles, 8px | 45 | 5,760 | 26.6 ms | 45x |
| **Dirty tiles, 4px** | **95** | **3,040** | **21.6 ms** | **56x** |
| Dirty tiles, 2px | 268 | 2,144 | 43.8 ms | 27x |
| Row runs | 5 | 6,278 | 25.4 ms | 47x |
| Theoretical floor | - | 1,460 | 5.7 ms | 211x |

**Use 4px tiles.** Note 2px sends fewer bytes than 4px yet takes twice as long: past roughly 100
blits the per-blit cost dominates and finer granularity becomes counterproductive. This is the
trap in this design, and it is why the cost model above has two terms.

**Merge rule.** Coalescing two dirty rectangles into one saves 0.1 ms of blit overhead and costs
the wasted bytes in between. At 256 bytes per millisecond, merging pays whenever it adds fewer
than about **26 bytes, i.e. 13 pixels**, of untouched area. Implement merging against that
threshold rather than a fixed heuristic.

**Headroom.** At 21.6 ms per typical update the link supports roughly 46 updates per second. A
1 Hz panel uses about 2% of it, so there is ample room for smooth gauge animation later.

The design is therefore:

1. Composite the entire frame in memory as RGBA, with layers, alpha, gradients and shadows.
2. Diff against the previously transmitted frame.
3. Transmit only the changed rectangles.

Two consequences follow, and both are improvements over the stock app:

- **Real transparency works.** Upstream has none because each widget drew into its own small image
  and shipped that rectangle, so it had nothing to composite against. Holding the whole frame
  removes that limitation entirely. Transparency is not a hardware restriction.
- **Ghosting disappears.** Stock themes suffer debris when a value narrows, because only a
  widget's own box is repainted. A full composite overwrites the previous value every time, so
  neither fixed widget widths nor monospace fonts are required for correctness. They become purely
  aesthetic choices.

Note the difference from upstream precisely: their rectangles are **widget bounding boxes fixed at
design time**; ours are **actually changed pixels discovered at run time**. Same primitive, but
ours never retransmits unchanged pixels inside a widget box, costs nothing for a widget whose
value did not change, and composites overlapping translucent layers correctly.

### 4.1.1 Dither on the way out
The wire format is RGB565: 5 bits red, 6 green, 5 blue. The compositor works at 8 bits per channel,
so every frame is quantised on transmission. Smooth gradients, which the format now supports, will
band visibly on a 16-bit panel unless the RGB565 conversion dithers. Build dithering into the
conversion from the start rather than retrofitting it after the first gradient looks wrong.

### 4.2 Import is one-way and lossy by nature
Stock `theme.yaml` files import as a starting point. Nothing exports back. An imported panel is a
TuringSmart panel from that moment on. Do not add a `theme.yaml` writer without revisiting this.

### 4.3 Measured costs, not estimated
From a spike on 2026-12-30, Python 3.12.10 on Windows:

| Measurement | Result |
|-------------|--------|
| `skia-python` on Python 3.12 Windows | Installs and imports cleanly |
| PyInstaller `--onefile` with Skia, no numpy | 14.9 MB, **fails at runtime** |
| PyInstaller `--onefile` with Skia + numpy | **28 MB, runs standalone and renders correctly** |

`skia-python` imports `numpy` lazily, so PyInstaller does not detect it. The build **must** pass
`--hidden-import numpy` or the exe dies with `ModuleNotFoundError` the first time it is run on a
clean machine. This cost a build cycle to find; do not remove that flag.

Budget roughly 30 MB for a finished export once fonts and panel assets are embedded.

### 4.4 Licensing
The display drivers will be ported from `turing-smart-screen-python`, which is **GPL-3.0**. That
makes this repository a derivative work regardless of the format and renderer being our own.

- Private use triggers no obligation. The repo is private.
- Distributing an exported exe or the editor requires GPL-3.0 and a source offer.
- Bundled fonts keep their own licences, preserved in `assets/fonts/*/`.

## 5. Architecture

```
browser (layer tree, canvas, property panel, background editor)
    |  HTTP + JSON, debounced
    v
FastAPI backend (localhost)
    |-- model/      pydantic models for the TuringSmart panel format
    |-- render/     Skia compositor: layers -> RGBA frame
    |-- importers/  theme.yaml -> panel model
    |-- sensors/    live (LHM/psutil) and stub providers
    |-- device/     COM discovery, per-revision drivers, dirty-rect push
    +-- export/     PyInstaller build of runtime + embedded panel
```

### 5.1 One renderer
Preview and the exported runtime share the **same Skia compositor**. The browser canvas draws drag
handles and hit boxes only. If pixel layout logic appears in JavaScript, that is a bug.

### 5.2 Preview data
Preview defaults to stub sensors with plausible mid-load values. A toggle switches to live sensors.
Because ghosting is no longer possible (section 4.1), stub values no longer need to be the widest
plausible string; they should simply look realistic.

### 5.3 Export pipeline
1. Validate the panel model.
2. Collect the panel, its images, and only the fonts it actually references.
3. Serialise the lot into a single embedded data blob.
4. Stage `runtime/`, which contains the compositor, drivers and tray shell, and no editor code.
5. Run PyInstaller `--onefile --hidden-import numpy`.
6. Return the exe.

The exported exe must:
- Auto-discover the COM port and sensor backend.
- Show a tray icon with the panel name, and quit cleanly from its menu.
- Exit with a readable message when no display is found, never a stack trace.
- Carry no sidecar files. Everything is embedded.

## 6. The TuringSmart panel format

Sketch, to be finalised in M1. YAML on disk, JSON over the wire.

```yaml
turingsmart: 1
meta:   { name: My Panel, author: andyg2 }
canvas: { size: 3.5", orientation: portrait, background: "#0e1220" }
layers:
  - id: backdrop
    type: image
    source: bg.png
    fit: cover
    opacity: 0.85
  - id: cpu
    type: radial
    bind: cpu.percent
    at:   { x: 160, y: 120, anchor: center }
    geometry: { radius: 72, thickness: 16, start: 120, sweep: 300, segments: 20, gap: 5 }
    style:
      track:  { color: "#2d3442" }
      fill:   { type: sweep-gradient, stops: ["#ff5a00", "#ffc828", "#ff5a00"] }
      shadow: { blur: 7, color: "#ff8c00a0" }
      cap: round
```

Differences from the stock format that justify owning it:

| Capability | Stock `theme.yaml` | TuringSmart |
|------------|--------------------|-------------|
| Layers with z-order and opacity | No | Yes |
| Real alpha | No | Yes |
| Gradients | No | Linear, radial, sweep |
| Shadows and blur | No | Yes |
| Colour model | `"R, G, B"` strings | Hex with alpha |
| Data binding | Position in a fixed tree | Explicit `bind:` path |
| Reusable groups | No | Planned |
| Relative anchoring across sizes | No | Planned |

## 7. Sensor catalogue

Bindings use dotted paths. The underlying set is inherited from the stock format, since the sensor
backends are the same.

| Prefix | Bindings |
|--------|----------|
| `cpu.` | `percent`, `frequency`, `temperature`, `fan_speed`, `load.1`, `load.5`, `load.15` |
| `gpu.` | `percent`, `memory.percent`, `memory.used`, `memory.total`, `temperature`, `fps`, `fan_speed`, `frequency` |
| `memory.` | `virtual.percent`, `virtual.used`, `virtual.free`, `virtual.total`, `swap.percent` |
| `disk.` | `used`, `free`, `total`, `percent` |
| `net.` | `eth.up`, `eth.down`, `eth.uploaded`, `eth.downloaded`, and the same under `wlo.` |
| `date.` | `day`, `hour` (locale formatted) |
| `uptime.` | `seconds`, `formatted` |
| `weather.` | `temperature`, `temperature_felt`, `humidity`, `description`, `updated` |
| `ping` | Round-trip to the configured host |

Weather needs an OpenWeatherMap 3.0 API key. The reference install has none configured, so weather
bindings render blank there. The editor must mark them as needing a key at runtime.

## 8. Display sizes

Verified against the reference install's background dimensions:

| Size | Landscape | Portrait |
|------|-----------|----------|
| 0.96" | 160x80 | 80x160 |
| 2.1" | 480x480 | 480x480 |
| 3.5" | 480x320 | 320x480 |
| 4.6" | 960x320 | 320x960 |
| 5" | 800x480 | 480x800 |
| 5.2" | 1280x720 | 720x1280 |
| 8" | 1280x800 | 800x1280 |
| 8.8" | 1920x480 | 480x1920 |

**Primary target: 3.5", hardware revision A, 320x480 portrait.**

## 9. Milestones

| ID | Deliverable |
|----|-------------|
| M0 | Repo, assets, specification. Complete. |
| M1 | Panel model (pydantic) + Skia compositor + `POST /api/render` returning a PNG. **In progress.** |
| M2 | Browser editor: canvas, layer tree, property panel, drag and resize, open and save |
| M3 | `theme.yaml` importer |
| M4 | Background editor: crop, scale, adjust, gradients, panels, blur |
| M5 | Export to standalone exe with tray icon |
| M6 | Live push to device over COM with dirty-rect diffing |

M1 gates everything. Nothing in the UI is trustworthy until the compositor is real.

## 10. Deferred

- Whether TuringSmart writes panels into the stock install directly. Deferred by the owner until
  the shape of the tool is clearer.
- Reusable component groups and relative anchoring in the format. Designed for, not yet built.

## Revision history

**v2, 2026-12-30.** Three v1 assumptions were wrong and are corrected here.

1. v1 made stock `theme.yaml` compatibility a non-negotiable constraint. The owner only designs
   their own panels, so compatibility bought nothing while blocking layers, alpha and gradients.
   Now an own format with one-way import.
2. v1 stated "there is no alpha compositing" as a hard constraint. Reading the upstream source
   showed it is a consequence of their per-widget partial-repaint approach, not a hardware limit.
   Compositing a full frame in memory lifts it, and removes text ghosting as a side effect.
3. v1 assumed Pillow and estimated a Skia-based exe at 50-60 MB. Measured: **28 MB**, standalone
   and working. The estimate was wrong by roughly half, and the renderer choice changed with it.
