# TuringSmart - Application Specification

**Status:** Draft v1 (2026-12-30)
**Owner:** andyg2

## 1. Purpose

TuringSmart is a web-based visual editor for Turing Smart Screen themes. It lets you lay out a
display interface in a browser, see a pixel-exact preview, save it as a standard theme folder, and
export it as a **single self-contained Windows executable** that drives the screen with no Python
install and no separate system monitor application.

The headline flow is:

> design in browser -> save theme -> click Export -> receive `MyTheme.exe` -> double-click, screen lights up

## 2. Scope

### In scope
- Browser UI for placing, moving, resizing and styling every widget the theme format supports.
- Pixel-exact preview rendered by the same PIL pipeline the real display uses.
- Load and save standard `theme.yaml` + `background.png` theme folders.
- Asset management: background upload, font picker, image library.
- Export of a standalone `.exe` that renders the designed theme on the physical device.
- Live push to an attached screen over the COM port while editing.
- All upstream display sizes, with 3.5" built and tested first.

### Out of scope (v1)
- Packaging the **editor itself** as an executable. The editor stays a local web app that you start
  from a terminal. Only the exported theme runtime is an exe.
- Replacing Turing System Monitor as a general purpose always-on daemon with a config wizard.
- Any hosted or multi-user version. TuringSmart runs on localhost against the local filesystem.
- Designing new sensor types. We consume the sensor catalogue the theme format already defines.

## 3. Hard constraints

### 3.1 Theme format compatibility is non-negotiable
Any theme TuringSmart writes **must** load unmodified in upstream `turing-smart-screen-python`, and
any upstream theme **must** open in TuringSmart. The YAML schema is a fixed external contract, not
ours to extend. `schema/theme_example.yaml` and `schema/default.yaml` are the source of truth and
are copied verbatim from the reference install.

If a feature needs data the format cannot express, the feature is wrong, not the format.

### 3.2 There is no alpha compositing
The renderer has no transparency model. A widget that appears to sit on a gradient is actually
re-sampling the background image at its own coordinates, via `BACKGROUND_IMAGE: background.png`.
Consequences for the editor:

- Every text, graph, radial and line graph widget needs either `BACKGROUND_COLOR` (solid fill) or
  `BACKGROUND_IMAGE` (fake transparency). The editor must always set one.
- Glow, glass, gradients and shadows have to be baked into `background.png`. The editor cannot
  offer them as live widget effects.
- Moving a widget changes what it re-samples, so the preview must re-render rather than translate
  pixels.

### 3.3 Ghosting
Variable-width text leaves fragments of the previous value behind, because only the widget's own
box is repainted. The editor must prevent this by default:

- Warn when a text widget uses a proportional font without a fixed `WIDTH`/`HEIGHT`.
- Offer one-click "pin size to widest value" using the sensor's maximum string (for example `100%`,
  `9999 MHz`, `1011.8 M/s`).
- Prefer monospace fonts in the default picker ordering.

### 3.4 Licensing
Upstream `turing-smart-screen-python` is **GPL-3.0**. TuringSmart copies its assets and YAML schema
and will port its render and display code, so this repository is a derivative work.

- Private use triggers no obligation. The repo is private.
- If an exported `.exe` or the editor is ever distributed, it must be GPL-3.0 with source offered.
- Bundled fonts carry their own licences, preserved in `assets/fonts/*/LICENSE*` and `OFL*`.

## 4. Architecture

Decision: **Python backend + browser UI.** Chosen so that preview uses the real renderer rather
than a reimplementation, so the editor can read and write theme folders directly, so it can reach
the COM port, and so PyInstaller can produce the exported exe from the same codebase.

```
browser (canvas editor, property panel)
    |  HTTP + JSON, debounced
    v
FastAPI backend (localhost)
    |-- schema/      pydantic models <-> theme.yaml
    |-- render/      PIL pipeline, ported from upstream
    |-- sensors/     live (LHM/psutil) and stub providers
    |-- device/      COM discovery, per-revision drivers
    +-- export/      PyInstaller build of runtime + theme
```

### 4.1 Interaction split
Dragging a widget must feel instant, but the authoritative image comes from PIL. So:

- The browser draws **approximate** widget boxes on a canvas overlay for hit-testing and dragging.
- On change (debounced, roughly 150 ms) the backend re-renders the full frame and returns a PNG.
- The PNG is the truth. The overlay is only a handle layer.

This keeps one renderer, not two, which is the whole reason for the Python backend.

### 4.2 Preview data
Preview defaults to **stub sensors** so values look like a loaded machine rather than an idle one,
matching how upstream preview images show `67 C` and `50%`. A toggle switches to live sensors for
checking real string widths. Stub values must include each sensor's widest plausible string so
ghosting problems show up at design time.

### 4.3 Export pipeline
1. Validate the theme against the schema.
2. Collect the theme folder, plus **only the fonts actually referenced** by the theme.
3. Stage the `runtime/` package, which is a trimmed display driver loop with no editor code.
4. Run PyInstaller `--onefile`, embedding the theme folder as bundled data.
5. Return the exe for download.

The exported exe must:
- Auto-discover the COM port and sensor backend by default (`AUTO`/`AUTO`).
- Write a `TuringSmart.ini` beside itself on first run for overrides (COM port, brightness,
  network interface names, ping host).
- Accept `--config <path>` to point elsewhere.
- Exit cleanly with a readable message when no display is found, never a stack trace.

## 5. Display sizes

Canvas dimensions derive from `DISPLAY_SIZE` plus `DISPLAY_ORIENTATION`. Verified against the
reference install:

| DISPLAY_SIZE | Landscape | Portrait  |
|--------------|-----------|-----------|
| 0.96"        | 160x80    | 80x160    |
| 2.1"         | 480x480   | 480x480   |
| 3.5"         | 480x320   | 320x480   |
| 4.6"         | 960x320   | 320x960   |
| 5"           | 800x480   | 480x800   |
| 5.2"         | 1280x720  | 720x1280  |
| 8"           | 1280x800  | 800x1280  |
| 8.8"         | 1920x480  | 480x1920  |

Reverse orientation is a runtime config concern, not a theme property, and is not editable here.

**Primary target: 3.5" (Turing Smart Screen, hardware revision A).** Build and test against it
first; keep every dimension parameterised so the others are configuration, not code changes.

## 6. Theme format reference

A theme is a folder containing `theme.yaml`, `background.png`, and optionally `preview.png`.
Fonts are referenced by relative path into a shared font directory and are never copied into the
theme folder.

### 6.1 Top level

| Key | Purpose |
|-----|---------|
| `author` | Credit string. A leading `@` is treated as a GitHub username. |
| `display.DISPLAY_SIZE` | One of the sizes in section 5. |
| `display.DISPLAY_ORIENTATION` | `portrait` or `landscape`. |
| `display.DISPLAY_RGB_LED` | Backplate LED colour, flagship hardware only. |
| `static_images` | Named image overlays, drawn in declaration order, back to front. |
| `static_text` | Named fixed text, drawn in declaration order. |
| `STATS` | The sensor widget tree. |

### 6.2 Widget types

| Type | Renders | Key properties |
|------|---------|----------------|
| `TEXT` | A sensor value as text | `X`, `Y`, `WIDTH`, `HEIGHT`, `FONT`, `FONT_SIZE`, `FONT_COLOR`, `ALIGN`, `ANCHOR`, `SHOW_UNIT` |
| `GRAPH` | Horizontal bar fill | `X`, `Y`, `WIDTH`, `HEIGHT`, `MIN_VALUE`, `MAX_VALUE`, `BAR_COLOR`, `BAR_OUTLINE` |
| `RADIAL` | Arc gauge, optionally segmented, optional centre text | `X`, `Y`, `RADIUS`, `WIDTH`, `ANGLE_START`, `ANGLE_END`, `ANGLE_STEPS`, `ANGLE_SEP`, `CLOCKWISE`, `BAR_COLOR`, `SHOW_TEXT` |
| `LINE_GRAPH` | Rolling history plot | `X`, `Y`, `WIDTH`, `HEIGHT`, `HISTORY_SIZE`, `AUTOSCALE`, `LINE_COLOR`, `LINE_WIDTH`, `AXIS`, `AXIS_COLOR`, `AXIS_FONT` |

Every widget also takes `SHOW` plus exactly one of `BACKGROUND_COLOR` or `BACKGROUND_IMAGE`.
`ANCHOR` follows Pillow text anchor codes. Colours are `R, G, B` strings, not hex.

Each sensor group carries an `INTERVAL` in seconds controlling refresh rate. Short intervals on
many widgets cause visible tearing and high CPU, so the editor should warn below 1 second.

### 6.3 Sensor catalogue

Authoritative list, from `schema/default.yaml`. "All four" means TEXT, GRAPH, RADIAL, LINE_GRAPH.

| Group | Sensor | Widgets |
|-------|--------|---------|
| CPU | `PERCENTAGE`, `FREQUENCY`, `TEMPERATURE`, `FAN_SPEED` | All four |
| CPU | `LOAD.ONE`, `LOAD.FIVE`, `LOAD.FIFTEEN` | TEXT |
| GPU | `PERCENTAGE`, `MEMORY_PERCENT`, `TEMPERATURE`, `FPS`, `FAN_SPEED`, `FREQUENCY` | All four |
| GPU | `MEMORY_USED`, `MEMORY_TOTAL` | TEXT |
| GPU | `MEMORY` | Deprecated, read for compatibility, never write |
| MEMORY | `VIRTUAL` | GRAPH, RADIAL, LINE_GRAPH, plus `USED`/`FREE`/`TOTAL`/`PERCENT_TEXT` |
| MEMORY | `SWAP` | GRAPH, RADIAL, LINE_GRAPH |
| DISK | `USED` | GRAPH, RADIAL, LINE_GRAPH, TEXT, PERCENT_TEXT |
| DISK | `TOTAL`, `FREE` | TEXT |
| NET | `ETH.*`, `WLO.*` with `UPLOAD`, `DOWNLOAD` | TEXT, LINE_GRAPH |
| NET | `ETH.*`, `WLO.*` with `UPLOADED`, `DOWNLOADED` | TEXT |
| DATE | `DAY`, `HOUR` | TEXT, locale formatted |
| UPTIME | `SECONDS`, `FORMATTED` | TEXT |
| WEATHER | `TEMPERATURE`, `TEMPERATURE_FELT`, `HUMIDITY`, `WEATHER_DESCRIPTION`, `UPDATE_TIME` | TEXT |
| PING | - | All four |
| CUSTOM | User-supplied data provider | `INTERVAL` |

Weather requires an OpenWeatherMap 3.0 API key. The editor must mark weather widgets as
"needs an API key at runtime" so a theme is not silently blank on someone else's machine.

## 7. Repository layout

```
TuringSmart/
├── CLAUDE.md               instructions for Claude Code sessions
├── README.md
├── app/
│   ├── backend/            FastAPI, renderer, sensors, device, export
│   └── frontend/           browser editor
├── runtime/                trimmed display loop bundled into exported exes
├── assets/
│   ├── fonts/              7 Latin families with licences and preview images
│   ├── backgrounds/        example blank canvases per size
│   └── templates/          39 working 3.5" starter themes
│       └── _other-sizes/   theme.yaml + preview only, layout reference
├── schema/                 theme_example.yaml, default.yaml (verbatim upstream)
├── tools/                  scale_theme.py, font-preview.py
└── docs/                   app_spec.md, handoff.md
```

## 8. Milestones

| ID | Deliverable | Notes |
|----|-------------|-------|
| M0 | Repo, assets, specification | Complete |
| M1 | Schema models and PIL renderer; `POST /api/render` returns a PNG | Port from upstream source. Unblocks everything. |
| M2 | Browser editor: canvas, widget tree, property panel, drag and resize, open and save | The bulk of the UI work. |
| M3 | Asset management: background upload, font picker with previews, size and orientation switching | |
| M4 | Export to standalone exe | The headline feature. |
| M5 | Live push to attached device over COM | Needs the physical 3.5" screen to test. |
| M6 | Validation and linting: ghosting, overlap, off-canvas, missing fonts, interval warnings | Can land incrementally from M2. |

M1 is the gate. Nothing in the UI can be trusted until the preview is the real renderer.

## 9. Open questions

1. Should exported exes embed a fixed theme, or support swapping the theme folder beside the exe?
2. Does the exported runtime need a tray icon and clean shutdown, or is a console window fine?
3. Should TuringSmart write themes directly into the Turing System Monitor install so the existing
   app picks them up, or only export to a chosen folder?
4. Is a built-in background image editor wanted (crop, darken, add panels), or is baking artwork
   externally in a real image editor the expected workflow?
