# TuringSmart - Application Specification

**Status:** v3 (2026-12-31)
**Owner:** andyg2

v3 supersedes v2: the importer is dropped, and readings beyond this machine come from data sources
named per instance. See "Revision history" at the end for what changed and why.

## 1. Purpose

TuringSmart is a web-based visual editor for Turing Smart Screen panels. You design a display
layout in a browser, see a live preview, save it, and export it as a **single self-contained
Windows executable** that drives the screen with no Python install and no supporting files.

> design in browser -> save -> Build EXE -> `MyPanel.exe` -> double-click

## 2. Scope

### In scope
- Browser UI for designing panels: layers, widgets, styling, data binding.
- Live preview rendered by the same engine the exported runtime uses.
- TuringSmart's own panel format. Stock `theme.yaml` files are not imported.
- Data sources beyond this machine's own readings (section 7), each one bindable by path.
- Built-in background editor: crop, scale, adjust, draw panels and gradients, blur.
- Export to a standalone `.exe` with the panel **fully embedded**, no sidecar files.
- Exported runtime runs with a tray icon and clean shutdown.
- Live push to an attached screen over COM while editing.
- All upstream display sizes, with 3.5" built and tested first.

### Out of scope (v1)
- Reading or writing stock `theme.yaml`.
- Any hosted or multi-user version. TuringSmart runs on localhost against local files.
- A hosted or shared catalogue of sources. Each source is configured on the machine using it.

## 3. Decisions and their rationale

| Decision | Choice | Why |
|----------|--------|-----|
| Panel format | **Own format**, no import | The owner designs their own panels and does not need stock-app compatibility. The stock format cannot express layers, alpha, gradients or shadows, and those are wanted. |
| Reading names | **The source's own path**, numbered per instance | No standard names such as `weather.temperature`. A panel binds `/weather1/temperature_2m`, exactly what the source returned, so three weather sources never collide and nothing is guessed. |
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
| Cost per rectangle | **0.046 ms**, measured by sweeping rectangle counts (below) |
| Full 320x480 frame | **1,265 ms**, i.e. 0.79 fps |

So full-frame repaint is not viable: one frame per second would consume 126% of the link.

**The rule that matters most, and the one that cost the most to find:**

> **Write the 6-byte command on its own. Never concatenate it with the pixel data.**

A single `write(command + pixels)` is accepted, moves bytes at exactly the normal 250 KB/s, raises
nothing, and **is never drawn**. Worse, it leaves the device mis-parsing what follows, so later
rectangles land in the wrong place. Writing the command, then the data, works. There is no
difference in throughput between the two, which is precisely why this survived a full round of
benchmarking: every measurement was of bytes on the wire, and the panel was never looked at.

`tests/test_device_protocol.py` asserts the two writes stay separate, because no exception will
ever tell you.

**Cost model**, with the command written separately:

```
milliseconds = (pixel_bytes + 6 * rectangles) / 256  +  0.046 * rectangles
```

The second term is the per-rectangle cost of its own write. It is small but not negligible: at 130
rectangles it is 6 ms, around 8% of a typical update.

**Convert the frame to RGB565 once, then slice it with numpy.** Cropping with PIL and converting
per tile costs 8.7 ms at fine granularity against 0.24 ms for numpy slicing, a 36x difference.
That host-side cost is invisible on the wire and easy to misattribute to the device.

**Tile size**, swept on hardware against the real demo panel, median of 12 ticks:

| Tile | Rects | Bytes | Time |
|------|-------|-------|------|
| 1px | 467 | 12,420 | 86.1 ms |
| **2px** | **200** | **13,103** | **69.5 ms** |
| 3px | 126 | 14,565 | 70.7 ms |
| 4px | 84 | 16,400 | 74.0 ms |
| 6px | 59 | 20,073 | 86.6 ms |
| 8px | 45 | 24,593 | 101.9 ms |
| 12px | 32 | 32,157 | 130.7 ms |

**Use 2px tiles.** 3px is within 2% and either is defensible; it degrades quickly outside that.
Granularity trades wasted pixel area against per-rectangle cost.

**The device drops pixels at the start of a blit.** Demonstrated on hardware: three different
write strategies produced *identical* artefacts, so it is deterministic rather than lost data, and
one measured case lost exactly 3 pixels, which is 6 bytes, the length of a command. The visible
result is nibbled edges on thin antialiased strokes and gradient boundaries, and stale-looking
fragments of the previous frame. Solid shapes never show it, because their interiors are repainted
by neighbouring rectangles.

**Fix: grow every rectangle by 1px before sending.** The lost pixels then land on margin that is
repainted with what is already there, so nothing visible goes missing. Verified on hardware against
thin ellipse outlines, which is the worst case.

Merging alone does **not** fix it. Fewer, larger rectangles still start hard against the changed
pixels, and the first few are still lost. Confirmed in the same test: grown rectangles clean,
merged-but-tight rectangles still broken.

| Strategy | Rects | Time | Thin curves |
|---|---|---|---|
| Tight (no growth) | 204 | 75 ms | **broken** |
| Merged to gap 12, still tight | 148 | 62 ms | **broken** |
| **Grown 1px, gap 2** | **148** | **118 ms** | **clean** |
| Grown 2px | 199 | 176 ms | clean |
| Full-width rows | 88 | 230 ms | clean |

Growth roughly doubles the bytes, because a 2x2 rectangle becomes 4x4. That is the price of
correctness on this hardware and it is not optional.

**Real figures** for the diagnostic panel, 45 incremental frames:

| | |
|---|---|
| Full frame | 1,265 ms |
| Typical tick | **116 ms, 153 rectangles, 25 KB** |
| Speed-up | **11x** |
| Link use at 1 Hz | 12% |

Earlier revisions of this document claimed 12.9 ms and 93x, then 69.5 ms and 18x. The first came
from a driver whose output never reached the screen; the second was measured before the dropped
start-pixels were known, so it was fast but visibly wrong. Both are withdrawn.

### 4.1.1 Dither on the way out
The wire format is RGB565: 5 bits red, 6 green, 5 blue. The compositor works at 8 bits per channel,
so every frame is quantised on transmission. Smooth gradients, which the format now supports, will
band visibly on a 16-bit panel unless the RGB565 conversion dithers. Build dithering into the
conversion from the start rather than retrofitting it after the first gradient looks wrong.

### 4.2 No import, no export to the stock format
The importer (M3) was cancelled: the point is designing new panels. `assets/templates/` stays as
sample art only. Do not add a `theme.yaml` reader or writer without revisiting this.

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
    |-- sensors/    psutil readings, the preview stub, and connectors/ for data sources
    |-- device/     COM discovery, per-revision drivers, dirty-rect push
    +-- export/     PyInstaller build of runtime + embedded panel
```

### 5.1 One renderer
Preview and the exported runtime share the **same Skia compositor**. The browser canvas draws drag
handles and hit boxes only. If pixel layout logic appears in JavaScript, that is a bug.

### 5.2 Preview data
Every preview route (canvas, Play, push, thumbnails, the cost report and the format preview) draws
the same readings: stub values for this machine's own readings, plus a value for every bound
reading the stub lacks. A reading from a connected source previews moving by 3% around the value
the source last returned, so a design is judged against real magnitudes. One that nothing supplies
moves within its layer's min and max, or 0 to 100.

The runtime is not touched: on the screen a reading nothing supplies is 0. So the canvas marks
every layer bound to such a reading with a red overlay (`#ca121261`), and the invented preview
value can never pass for a real one.

Editor files are served with `Cache-Control: no-cache`, so a reload always runs the current code.

### 5.3 The editor as a program
The editor ships as one exe (`TuringSmart-Editor-n.n.n.exe`), built by GitHub Actions when an
`n.n.n` tag is pushed. It starts the server on 127.0.0.1:8765, opens the browser and sits in the
tray. The program's own files (page, examples, fonts) are unpacked from the exe; everything the user
makes goes to `Documents\TuringSmart` (panels, library, settings.json, Built apps).

A frozen program cannot run PyInstaller, so the editor carries a prebuilt **player**: the runtime
with no panel. Build EXE copies the player and appends the panel to the copy as a zip, followed by
its length and a 16-byte marker. The player unpacks it into its own temporary folder at start-up.
PyInstaller's loader searches back from the end of the file for its archive, so the appended data
does not disturb it. A build takes about a second. Running from source without a player, Build EXE
still uses PyInstaller.

### 5.4 Export pipeline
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

Two kinds of binding.

**This machine's own readings** use dotted paths, measured by the app itself (psutil). Some are
unavailable on some machines, and the editor says which. CPU temperature is not among them:
Windows gives no way to read it without a driver, so it comes from a source such as Core Temp.

| Prefix | Bindings |
|--------|----------|
| `cpu.` | `percent`, `frequency`, `load.1`, `load.5`, `load.15` |
| `gpu.` | `percent`, `memory.percent`, `memory.used`, `memory.total`, `temperature`, `fps`, `fan_speed`, `frequency` |
| `memory.` | `virtual.percent`, `virtual.used`, `virtual.free`, `virtual.total`, `swap.percent` |
| `disk.` | `used`, `free`, `total`, `percent` |
| `net.` | `eth.up`, `eth.down`, `eth.uploaded`, `eth.downloaded`, and the same under `wlo.` |
| `date.` | `day`, `hour` (locale formatted) |
| `uptime.` | `seconds`, `formatted` |
| `ping` | Round-trip to the configured host |

**Readings from a data source** are paths beginning with the source's name and number, followed by
the path the source itself returned: `/weather1/temperature_2m`, `/fx1/EUR`, `/lhm1/...`. Nothing
is renamed or mapped. Instance numbers only go up and are never reused, so removing `/weather2`
can never silently rebind a panel to a different city.

| Source | Name | Needs |
|--------|------|-------|
| Core Temp (shared memory) | `coretemp` | Core Temp running |
| HWiNFO (shared memory) | `hwinfo` | Shared Memory Support on |
| LibreHardwareMonitor | `lhm` | its web server on, or WMI |
| Home Assistant | `hass` | address and a long-lived token |
| Prometheus | `prom` | address and a query |
| Glances | `glances` | `glances -w` on the other machine |
| MQTT | `mqtt` | broker and topic |
| Any JSON over HTTP | `json` | an address; nested values are reachable, e.g. `data.result[0].temp` |
| Weather (Open-Meteo) | `weather` | coordinates, no key |
| Exchange rates (Frankfurter) | `fx` | a base currency (default USD), no key |

Adding a source probes it first; if nothing comes back, nothing is added. Its section on the
Settings page lists every reading it returned, with a tick to collect it and a green dot when the
open panel uses it. Changing a source's settings hides its readings until Save, then shows what the
new settings return; readings new in the data arrive ticked. The settings travel into a built exe.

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
| M0 | Repo, assets, specification. **Done.** |
| M1 | Panel model (pydantic) + Skia compositor + `POST /api/render` returning a PNG. **Done.** |
| M2 | Browser editor: canvas, layer tree, property panel, drag and resize, open and save. **Done.** |
| M3 | `theme.yaml` importer. **Cancelled.** |
| M4 | Background editor: crop, scale, adjust, gradients, panels, blur. **Done.** |
| M5 | Export to standalone exe with tray icon. **Done.** |
| M6 | Live push to device over COM with dirty-rect diffing. **Done.** |
| M7 | Data sources: per-instance paths, settings page, preview of unsupplied readings. **Done.** |

## 10. Deferred

- Whether TuringSmart writes panels into the stock install directly. Deferred by the owner until
  the shape of the tool is clearer.
- Reusable component groups and relative anchoring in the format. Designed for, not yet built.

## Revision history

**v3, 2026-12-31.**

1. The `theme.yaml` importer is cancelled, and with it any compatibility with the stock format.
2. Readings beyond this machine come from data sources, each bound by the path the source returned,
   prefixed with the source's name and instance number. Standard names such as
   `weather.temperature` were tried and dropped: they made a second weather source impossible
   without breaking granularity, and guessed at which field was meant.
3. The preview gives every bound reading a value, and the canvas marks in red the layers whose
   reading nothing supplies.

**v2, 2026-12-30.** Three v1 assumptions were wrong and are corrected here.

1. v1 made stock `theme.yaml` compatibility a non-negotiable constraint. The owner only designs
   their own panels, so compatibility bought nothing while blocking layers, alpha and gradients.
   Now an own format with one-way import.
2. v1 stated "there is no alpha compositing" as a hard constraint. Reading the upstream source
   showed it is a consequence of their per-widget partial-repaint approach, not a hardware limit.
   Compositing a full frame in memory lifts it, and removes text ghosting as a side effect.
3. v1 assumed Pillow and estimated a Skia-based exe at 50-60 MB. Measured: **28 MB**, standalone
   and working. The estimate was wrong by roughly half, and the renderer choice changed with it.
