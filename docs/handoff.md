# Handoff

**Last updated:** 2026-12-31
**State:** M0, M1, M2, M4, M5, M6 and M7 (data sources) complete; M3 is cancelled. The editor runs, Build EXE produces a standalone app that drives the panel from live readings and the data sources configured in Settings. See "Data sources" below for the latest work.

## Where things stand

Repository, assets and specification are in place. `docs/app_spec.md` is at v3 and its revision
history records what changed and why. Read the spec, not the commit history, for current intent.

Toolchain is installed in `.venv` (Python 3.12.10): skia-python, Pillow, pydantic, FastAPI,
uvicorn, PyYAML, numpy, pytest, pyinstaller.


## Decisions

| Question | Decision | Why |
|----------|----------|-----|
| Panel format | Own format, no import | Owner designs their own panels only. Stock format cannot express layers, alpha, gradients or shadows. |
| Reading names | The source's own path, numbered per instance (`/weather1/temperature_2m`) | No standard names: they broke multiple sources of one kind and guessed at meaning. |
| Saved and example panels | Disposable during development | Rework or rebuild them whenever that is the better change. |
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

## M3 is cancelled

The theme.yaml importer was dropped on request: the point of this project is designing new panels,
not reproducing stock ones. `assets/templates/` stays only as sample art.

## M5 is done

`Export .exe` in the editor produces a single file that needs nothing beside it.

| | |
|---|---|
| Size | 41 MB, built in about 30 seconds |
| Embedded | the panel document, its images, and only the fonts it references (one font, 200 KB, not the 9 MB library) |
| Sensors | live, via psutil, plus NVML for NVIDIA GPUs with no elevation needed |
| Interface | tray icon with a live status line, Reconnect, and Quit |
| Config | optional `TuringSmart.ini` beside the exe for brightness and interval; none required |
| Unplugging | survives it: waits, reconnects, redraws, counts the reconnects |
| Footprint | 6.6 MB RAM, 4 threads |

Verified by copying the exe to an empty folder with no repository, no virtualenv and no Python, and
running it against the panel.

### Live sensors

`app/backend/sensors/live.py`. Anything unavailable reads zero and is listed in `unavailable`
rather than raising, so a panel bound to a sensor the machine lacks shows 0 instead of killing the
runtime on someone else's hardware. On this machine 7 paths are unavailable: CPU temperature and
fan need LibreHardwareMonitor and administrator rights, and weather needs an API key.

Network interfaces are auto-selected as the two busiest non-virtual ones, which picked `Ethernet`
and `wt0` correctly here. Ping is a TCP connect time, so no raw sockets and no elevation.

### Dirty-rect transmission (M6's core, landed early)

A runtime pushing full frames at 1,200 ms would have been a poor deliverable, so `FrameStreamer`
came forward from M6. It marks dirty 3px tiles, then merges only where merging wastes nothing:
horizontally adjacent tiles in a row, then vertically stacked runs of equal extent.

Measured on the panel with the demo: first frame 1,279 ms, then **62 ms a tick, 21x faster**. That
is higher than the 12.9 ms synthetic figure because this panel redraws a 288x58 line graph every
tick. The cost model predicted 60 ms, so the implementation is behaving exactly as modelled.

Still outstanding from M6: **RGB565 dithering**. Gradients will band on a 16-bit wire until it is done.

### Disconnect and reconnect

A panel on a USB cable gets knocked out, and a monitor that dies permanently the first time that
happens is not much of a monitor. A missing display is therefore a condition the loop waits
through, not an error it exits on.

- Absent at startup is no longer fatal: the exe opens into the tray and waits, so plugging the
  panel in afterwards works.
- Lost mid-run: state goes `connected` -> `waiting` -> `connected`, with backoff from 1s to 8s.
- Every reconnect builds a fresh `Display` **and** a fresh `FrameStreamer`. The streamer must be
  new: an unplugged device loses its memory, so the cached previous frame is a lie and the panel
  has to be redrawn whole. There is a test asserting the streamer is not reused.
- `Display.__post_init__` re-runs `find_port()`, so a panel that comes back on a different COM
  port is still found.
- The tray repaints amber or grey, posts a notification, and counts reconnects in its status line.
- The editor polls every 4s and toasts when the panel comes or goes.

Verified on hardware by stealing the serial port mid-run and giving it back: recovered 1.5s after
the port was free, frames went 6 -> 18, one reconnect counted.

### The bug that invalidated the benchmarks

Nothing the driver sent had ever been displayed. `blit_many` concatenated each 6-byte command with
its pixel data into one `write()`. The panel accepts that at exactly the normal 250 KB/s, raises
nothing, and never draws it; it also leaves the device mis-parsing subsequent data, so later
rectangles land in the wrong place.

It survived a full round of benchmarking because every measurement was of **bytes on the wire**,
and the benchmarks signed off on their own throughput numbers without anyone looking at the panel.
The one tool that did work, `tools/device_test.py`, wrote the command separately, which is why it
was the only thing ever seen on screen.

Found by painting four quadrants with four different write strategies and asking which appeared.

Corrected figures, re-measured on hardware with the fix in:

| | Before (invalid) | Now |
|---|---|---|
| Typical tick | 12.9 ms, claimed 93x | **69.5 ms, 18x** |
| Tile size | 3px | **2px** (3px within 2%) |
| Cost per rectangle | 0.025 ms | **0.046 ms** |
| Merge rule | merge under 3 wasted pixels | **merge only where nothing is wasted** |

Both sweeps were redone against the real demo panel rather than a synthetic delta.

### Traps this milestone added

- A windowed PyInstaller build has no console, so errors must reach a MessageBox. Device problems
  are phrased for a person ("The display is in use by another program"), never as a traceback.
- Only one build at a time. PyInstaller shares a work directory and concurrent builds collide.
- `--hidden-import numpy` is still mandatory, and now `pystray._win32` too.

## Running the editor

```
.venv/Scripts/python -m uvicorn app.backend.main:app --port 8765 --reload
```

**Restart it after changing backend code.** Python loads modules once, so editing a driver does
not reach a running server. This cost a debugging round: the protocol fix was in the file and the
editor was still pushing through the broken code. `--reload` handles it, and watchfiles is now a
dependency so it actually works.

If the port will not bind, find the real owner by start time, because `Get-CimInstance` with a
CommandLine filter misses uvicorn's children:

```powershell
Get-NetTCPConnection -LocalPort 8765 | Select State,OwningProcess,CreationTime
Get-Process python | Select Id,StartTime      # match CreationTime to find the pid
```

### Push is incremental

The editor keeps the panel connection open between pushes, so only the first one sends a full
frame. Measured: 1,324 ms to open and draw, then 73-108 ms per push, **12x faster**.

The connection is dropped after 20 seconds idle, and `POST /api/device/release` drops it on
demand. Holding the COM port forever would stop an exported exe, or the stock app, from using the
panel while the editor sits open.

A canvas size change reopens the device, and any device error drops the connection so the next
push redraws whole rather than diffing against a frame the panel no longer holds.

## Solved: artefacts on soft-edged elements

**The device drops a few pixels at the start of every blit.** Fixed by growing each dirty
rectangle 1px before sending, so the loss lands on margin rather than on content.

How it was found, after three wrong theories:

| Step | Result |
|---|---|
| Replay 25 frames against a virtual framebuffer | **0** wrong pixels. The streamer is exact, so the fault is below it |
| 6,300 2x2 blits painting one block | Perfectly solid. Small rectangles are fine |
| Paint black, overpaint white, same rectangles | No residue. The device does not under-paint a rectangle |
| Command packing round-trip over 10-bit space | 0 failures. Coordinates are encoded correctly |
| Blit shapes into red reference outlines | 8 of 10 perfect; two lost pixels **at the start**, one losing exactly 3 pixels = 6 bytes = one command |
| Same edit, 3 different write strategies | **Identical** artefacts. Deterministic, not dropped data |
| Flush after command / pause between / send twice | None helped |
| Grow 1px / grow 2px / merge / full-width rows | Grown and full-width clean; merged-but-tight still broken |

The last row is the one that pins the mechanism down. Merging produces fewer, larger rectangles and
does not help, so it is not about rectangle count. Growth helps because it moves the start of each
blit off the content.

The user's own observations did most of the narrowing: that only edges were affected, that the
blurred glow never failed, and a photograph showing the diagonals crisp while thin ellipse outlines
had breaks in them.

Cost: 75 ms to 116 ms per tick, still 11x faster than a full frame. Not optional.

**Confirmed in the real workflow**: nudge a layer in the editor and push, repeatedly, with no
artefacts. That is the test that counts, and it is the one that kept failing before.

### Two lessons about testing this

The first "confirmation" was worth nothing. The run animated 45 frames and the final frame was
clean, but intermediate frames were not, and only the final one was ever seen. A test of a
transient fault has to make the damage **accumulate** or it proves nothing.

The second attempt accumulated correctly but slid the shapes 22px a frame, which dirties almost
everything and produces large contiguous rectangles. Large rectangles were never the failing case.
**The failing case is a 1px nudge**, which dirties only thin slivers and produces exactly the small
tight rectangles the device mishandles. A test has to move things by a pixel, not by twenty.

Both mistakes have the same shape as measuring bytes on the wire instead of pixels on the glass:
a test that looks thorough while exercising the wrong thing.

## Picture frame

An image layer whose `source` is a folder becomes a slideshow: it advances every `interval`
seconds, `order` is sequential or a stable shuffle, and `focus` decides what survives the crop.
That last one matters more than it sounds: a landscape photo on a portrait panel loses most of its
width, and a centre crop takes chins rather than faces. `focus: [0.5, 0.35]` fixes it.

`examples/frame.panel.yaml`, saved as the panel "Picture frame": photo, a gradient scrim so the
clock stays readable over a bright image, clock and date.

- Decoded and scaled pictures are cached, keyed on path and mtime. Without it a camera JPEG costs
  more to decode than the entire rest of the composite: 163 ms against 37 ms once warm.
- A slideshow counts as **dynamic**, or it would be baked into the cached static base and freeze on
  its first picture.
- `dither: false` on that panel. Dithering helps gradients and does nothing for photographs, which
  carry their own texture; measured, it was marginally worse on a real photo.
Measured on hardware with one photo held:

| | |
|---|---|
| Photo change | 1 rect, 300 KB, **1,329 ms** (the whole image changes, so a full frame is correct) |
| Clock tick | 20 rects, 3.8 KB, **21 ms**, 78x less data |
| Nothing changed | 0 rects, 0 bytes, 4 ms |

So a picture frame costs 2% of the link while holding a photo, and pays 1.3 s each time it
advances. At the default 20 s interval that is 6% of the time; do not set the interval very low.

- A folder source is **not embedded** in an exported exe. Embedding a photo folder would make the
  exe enormous and defeat the point, so this is the one case where an exe reads from disk. The
  build result lists such sources under `external`.

## Dithering

Ordered 8x8 Bayer, and the ordering is the whole design. An error-diffused dither changes every
pixel downstream of any change, so one moving gauge would dirty the entire panel and the
incremental push would collapse back to full frames. Ordered dithering keeps unchanged pixels
byte-identical: measured cost is **+1.4% rectangles, +3.7% bytes**.

Gradient ramp, local average error against the true 24-bit image: **1.63 -> 1.34**, worst case
7.00 -> 4.25. On a photograph it is 1.745 -> 1.908, i.e. slightly worse, which is why it is a
per-panel setting (`canvas.dither`) rather than a global.

## M4: the background editor, and the controls around it

**Pictures.** `library/` holds images imported through the editor; panels reference them as
`library/<name>`. Uploads are confined to that folder twice over: the incoming name is reduced to a
bare filename, and every path is re-checked against the library root before it is opened. Either
alone would do; both means a mistake in one is not a way out of the folder.

**The darkroom.** `ImageLayer.adjust`: blur, brightness, contrast, saturation, vignette, tint.
Applied **after** fitting, so the numbers mean the same thing when the photo is swapped for one of
a different size. Results are cached on path, mtime, target size, fit, focus and the adjustment
tuple, because decoding a camera JPEG costs more than the whole rest of the composite.

**A missing picture no longer takes the panel down.** It draws a hatched placeholder naming the
file. In the editor that puts the message where the problem is; in an exported app it means a
missing photo costs you the photo rather than the display. Three cases are covered: file gone,
folder gone, file present but unreadable.

**Export.** A single picture is embedded wherever it lives, including outside the repo, with its
source rewritten to `images/<name>` and same-name collisions numbered. A slideshow folder is
deliberately left outside and listed under `external`.

### Controls

| Was | Is |
|---|---|
| Hex in a text box | Picker: saturation square, hue and alpha strips, palette, recents, opacity presets, all over a chequerboard so alpha is visible |
| A `<select>` of ~35 sensor paths | Searchable, grouped, showing each reading's current value; aliases so "lag" finds ping and "ram" finds memory; an unknown binding is flagged red |
| A `<select>` of 66 font names | Searchable, grouped, **each row drawn in its own typeface** (`/api/fonts/file/...` serves the same files the renderer uses) |
| Nine compass words in a dropdown | A 3x3 grid laid out the way the anchors sit |
| Gradient stops as number pairs | The gradient itself, with draggable stops, click to recolour, double-click to add, right-click to remove, plus an angle dial and seven ready-made ramps |
| Nothing selected: empty panel | Panel-wide settings: canvas background, dither, and what the panel is |

Presets for every layer type (8 picture looks, 6 text effects, 4 bar, 4 dial, 4 graph). All of them
are reachable by hand; what they buy is a starting point.

**Live preview with clean undo.** Dragging a colour or a slider updates the panel as you drag. The
undo snapshot is taken at the **first** preview, not on release: by release the panel already holds
a dragged value, and undo would land wherever the gesture passed. `props.js` tracks an open gesture
for this.

**On the stage:** dragging snaps to canvas edges and centres and to every other layer's edges and
centres, showing the lines it caught; Alt holds it free. Guides live in their own layer because the
overlay is rebuilt on every render.

**Layer list:** drag to reorder (paint order is list order, and the step buttons made a twenty-layer
move nineteen clicks).

**Demos:** Minimal, Neon and Overlook, plus a gallery that renders each example rather than listing
filenames. `test_every_example_binds_to_readings_that_exist` guards them: a binding with a typo
reads zero and says nothing, and two of my own panels were guilty of exactly that.

### Running cost

The stage shows what the panel costs to keep on the screen, from `POST /api/cost`, which
composites a few frames and counts what a push would send without needing the panel. The timing
model is **fitted to hardware**, not guessed: bytes at the measured link rate, **0.174 ms per
rectangle**, **14.9 ms per update**. Within 3% of three real measurements, and the editor's figures
came back within 5% of the panel.

Why it exists: only changed pixels are sent, so a panel's running cost is set by how much of it
moves rather than how complicated it looks. Measured on the panel:

| | Per tick |
|---|---|
| Minimal | 10.3 KB, 66 ms |
| Overlook | 20.6 KB, 119 ms |
| **Neon** | **75.5 KB, 383 ms** |

Neon is seven times Minimal because it is nothing but glows, and a blurred shadow spreads one
changing value across a wide area. Nothing in the editor said so until this did.

### Format previews

`GET /api/format` runs a spec through `Reading.formatted`, the same code the renderer uses. It also
reports when a spec **silently fell back**, which is the real trap: a numeric format on a text
reading is ignored rather than raising, so the panel looks like it works and shows the wrong thing.

### Two bugs worth remembering

- `controls.js` used `api` without importing it. The preview's own `catch` swallowed the
  `ReferenceError` and showed an empty box, so it looked like a quiet backend. The catch now
  rethrows `ReferenceError` and `TypeError`: a failed request should stay quiet, a mistake in the
  file should not.
- Live preview nearly broke undo. The snapshot has to be taken at the **first** preview, not on
  release, or undo lands wherever the drag passed.

## Testing an exe without closing the editor

Only one process can open COM3, so until now running an exported app meant closing the editor
first, and the usual result of forgetting was a confusing permission error from whichever lost.

They no longer compete. **A running editor owns the port**; the app sends its frames to
`POST /api/device/frame` (a PNG in the body, settings in headers) and the editor blits them,
diffing against what is actually on the glass so the transmission stays incremental. With no
editor, the app takes the port itself. Neither side is configured: each works it out from whether
`/api/health` answers.

Measured on the hardware, with a real 39 MB onefile exe:

| | Switch |
|---|---|
| No editor, app starts | takes the port in 1.0 s |
| Editor starts while the app runs | hands over in 1.0 s |
| Editor closes while the app runs | takes the port back in 1.0 s |

The editor's status dot turns amber while an app is feeding it, and says which app and that a push
of your own will be overwritten by its next frame.

Flags: `--editor URL` to point elsewhere, `--direct` to try the port first and use the editor only
if it is held, `--no-editor` to never route through one. Both also settable in `TuringSmart.ini`.

### Three things this got wrong first

- **The idle timeout had no owner.** `IDLE_CLOSE` reaped the editor's port only inside `_acquire`,
  so one push held COM3 until another push arrived - the comment promised it was dropped after a
  short idle period and nothing was ever looking. This defeated the whole feature before it
  started. A background thread now does it.
- **An editor that answers but will not draw trapped the app.** An older build has no frame
  endpoint, yet still answers `/api/health`, so the app chose it, failed, re-probed, chose it
  again, forever. It is now shunned for 30 s after a refusal.
- **The retry backoff was applied to a route change.** Backing off is right for an unplugged panel
  and wrong for a vanished editor, where the panel is sitting there free. It cost 1.9 s instead of
  0.9 s.

## Readings this machine cannot take on its own

`cpu.temperature` reads 0 on Windows because psutil cannot read it at all, and the editor's preview
invents a plausible 70 C, so a panel bound to it looked finished and showed nothing. Two parts to
the answer.

**Saying so.** `/api/sensors` reports, per reading, whether this machine can supply it. The editor
marks such a binding on the button and in the picker, and warns when a panel is opened.

**Fixing it.** A Settings page connects a hardware monitor the user installed themselves; nothing
of that kind is bundled, because it needs a driver that reads the hardware directly. Three kinds:
LibreHardwareMonitor over its web server (preferred: works from any process, no elevation on our
side), the same over WMI, and any JSON over HTTP, which keeps the project from being tied to one
monitor.

Setting one up is probe-then-add: a source that returns nothing is not added. There is no mapping
and no guessing which temperature is "the CPU": every reading keeps the source's own path, and the
user ticks the ones they want (see "Data sources").

Settings travel into an exe at build time, so an exported panel keeps its readings, and
`TuringSmart.settings.json` beside the exe overrides them. `--probe` makes a built exe print what it
can read and where its settings came from, so "why is this gauge zero" is answerable on a machine
with no Python.

### Why there is no "run as administrator" option

There was one, briefly. It is gone, and it should not come back without a reason that names a
machine it would fix.

Elevation cannot read a CPU temperature. Admin rights let you load a driver; they are not one, and
the reading comes from a driver this project does not ship and should not. Core Temp already gives
the real reading as an ordinary program, which is the whole point of connecting a monitor.

The only person it could have helped is someone running their monitor as administrator, and the fix
there is to stop doing that. The app says so when it happens, which is what `connectors/shm.py` is
for.

An option nobody can use is not free. Every user has to read it, work out whether it applies to
them, and dismiss it.

### What can actually read a CPU temperature

The settings page opens by probing, not guessing, and lists every option with the reason it cannot
be used. Probing is the only honest test: a program being installed says nothing about whether it
is running or whether its shared memory is switched on.

| | Asks of the user | Verified |
|---|---|---|
| **Core Temp** (shared memory) | that it is running | yes, on this machine |
| **HWiNFO** (shared memory) | Shared Memory Support on | layout only, not a live install |
| **LibreHardwareMonitor** (web) | web server on | against a captured fixture |
| **LibreHardwareMonitor** (WMI) | the `wmi` package | not reachable here |
| **Any JSON over HTTP** | an address | yes |

Core Temp is the one to reach for on Windows and the page says so: it needs no port, no package,
no configuration and no elevation from us. Measured against real load here: 37.3 C idle, 53.3 C
under six-way load, 39.6 C cooled.

Two dead ends, so they are not tried again. The ACPI thermal zones
(`Win32_PerfFormattedData_Counters_ThermalZoneInformation`) read without elevation and look like
the answer, but on this board all three sit at exactly 290 K through 22 seconds of full load;
`MSAcpi_ThermalZoneTemperature` is the same source, so elevation gains nothing. And psutil has no
temperature support on Windows at all.

**Tested against a captured `data.json` shape served by a stand-in, not against a live
LibreHardwareMonitor**, which is not installed here. The shape, the locale-comma values and the
recursive tree are taken from the documented format; the first real install may still turn up
something the fixture does not cover.

## Data sources (M7)

**Settings, one section per source.** Each connected source is a collapsible section headed
`Weather2 (address)  N readings  [x]`. Opening it probes the source and lists every reading it
returned: `[tick] [dot] /weather2/temperature_2m  26.6 C`. The dot is green when the open panel
uses that reading; unticking a green one, or removing a source whose readings are in use, warns
first. Turning a source off is unticking everything. Adding is a table of every kind with an Add
button, so several of one kind are fine.

**Changing a source's settings hides its readings until Save.** Shown, they would be the readings of
the settings being replaced. Save re-probes and updates the section in place: kept ticks stay,
unticks stay, readings new in the data arrive ticked. A tick does not redraw the list (it once
re-probed on every tick and emptied the filter box). Sections are recognised by kind and number,
not title, because the title includes the address.

**Exchange rates** are Frankfurter's 30 currencies against a base (default USD). The saved setting
is the base alone, so an unticked currency can be ticked again later. A rate is a plain number with
the currency as its unit; it once carried a caption as its text, which made every number format
print the caption instead.

**What gets read, and how often.** A running panel reads only the sources that supply a reading it
binds (`Panel.bound_paths()`), and a built exe carries only those sources' settings, so no unused
address or token travels inside it. mission-control once fetched weather and rates every 4 seconds
without showing either. Sources are read on a background thread every 4 seconds; the first read is
inline so the first frame has values. A slow source used to delay one frame, which then arrived
right before the next. Each network source has a **Cache seconds** setting (`cache` in the entry):
its answer is reused that long before asking again. Defaults by kind are in `CACHE_DEFAULTS`
(rates 3600, weather 900, JSON 30, Home Assistant 10, local monitors 0). A failed answer is retried
after at most 60 seconds.

**Preview.** Every preview route fills readings the stub lacks: near the real value for a connected
source, within the layer's range otherwise. The canvas route was missed the first time, which is
why Play showed an empty rates panel while its thumbnail moved; a test now guards it. Layers bound
to readings nothing supplies get a red overlay, and Connect beside the binding opens Settings,
scrolled to that source (the scroll has to run after `showModal`).

**Panels list.** Replaces the old select and Open button: Load (no confirm, list stays open) and,
for saved panels, delete with a confirm.

**Testing.** Browser tests run against a second server on port 8766 with `TURINGSMART_SETTINGS`
pointing at a scratch file. The editor on 8765 holds the user's real sources, and a test once
added a source to them.

## Validation and sanitising (2026-12-31)

The editor listens on 127.0.0.1, but any web page in the same browser can send it requests, and a
panel file can come from someone else. The checks, all in `app/backend/safety.py` or the models:

- **Host and Origin** (`main.py`): requests naming another host are refused (DNS rebinding), and
  changes whose `Origin` is another site are refused. The exported app and the test client send no
  Origin. Bodies over 48 MB are refused from the declared length.
- **Names before paths**: example and font names must be bare file names before they touch the
  filesystem, because on Windows even resolving `\\host\share` contacts the host and offers it
  the login's password hash.
- **Panels**: fonts must be inside the font folder; pictures must be local (no shares or URLs);
  formats may only use `{value}`, `{unit}`, `{text}` with widths up to 999; canvas, history,
  segments, text size, blur and layer count have ceilings.
- **Builds** embed only picture files, and fonts only from the font folder.
- **Data sources**: http and https only (urllib would read `file://`), replies capped at 8 MB, and
  a request carrying a token is not redirected.
- **Frontend**: build status is set as text, never HTML.

Not changed, by design: a built exe carries the data source settings, tokens included, because
the app needs them to read its sources. Anyone given the exe can extract them.

## The editor as a release (2026-12-31)

`tools/build_release.py` builds `TuringSmartPlayer.exe` and then `TuringSmart-Editor.exe`, which
carries the player. `.github/workflows/release.yml` runs it on an `n.n.n` tag: tests, build, a
self-check of the built editor (`--check` serves the page, renders an example and builds an app from
the player), then a GitHub release. `app/launcher.py` is the entry point; `app/backend/paths.py`
decides where files are read from and written to. A windowed exe has no stdout, so both the
editor and the player take `--log FILE`. `--probe` on a built app now names its embedded panel.

The release offers only the editor exe. The player is inside it, and as a download of its own it
did nothing when run but say it had no panel; run bare, it now says what it is. The editor stays on
8765 because panel apps only look for an editor there. Started while another editor holds that port,
the exe compares `home` from `/api/health` (a hash of the data folder, `paths.home_id()`): the same
folder means it is already running, so it opens it; a different one, such as the copy from source,
gets a message box saying to close it first. That box was never shown before: output goes to a log
file, and the box was only used when there was no output at all.

## Next task

Nothing is queued. Candidates: a security and validation pass over the API (started 2026-12-31),
and trying the data sources against live installs that have only been tested against fixtures
(LibreHardwareMonitor, HWiNFO).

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

Note `schema/` holds the **stock** format, kept verbatim for reference only. M3 (the importer it
was the contract for) is cancelled.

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
