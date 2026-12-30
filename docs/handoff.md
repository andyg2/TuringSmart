# Handoff

**Last updated:** 2026-12-30
**State:** M0 complete. Repository scaffolded, assets imported, specification written. No code yet.

## Where things stand

The repository exists with its assets, schema contract and documentation in place. Nothing has
been built. `app/`, `runtime/` and `tools/` are present but `app/` and `runtime/` are empty
placeholders.

The next piece of work is **M1: the renderer**, and it gates everything else.

## Decisions already made

These were settled at kickoff. Revisit them only with a reason, and record the reason here.

| Question | Decision | Why |
|----------|----------|-----|
| What does the exe do? | The editor **exports** a runnable exe that displays the designed theme. The editor itself stays a local web app. | The deliverable people want to hand around is the running screen, not the design tool. |
| Architecture | Python (FastAPI) backend plus browser UI | Preview goes through the real PIL renderer rather than a JS reimplementation; gives filesystem and COM access; PyInstaller produces the exported exe from the same codebase. |
| Display sizes | All upstream sizes, parameterised, with 3.5" built and tested first | Multi-size is nearly free if designed in from the start, expensive to retrofit. |
| Assets | Curated set, not all 243 MB | The full `res/` folder is 243 MB, of which 168 MB is CJK fonts and most of the rest is artwork for screens we do not own. |

## What was imported, and what was deliberately left out

Source: `C:\Users\Andy\AppData\Local\Programs\Turing System Monitor\res` (v3.10.0).

**Imported (22 MB total):**
- `assets/fonts/` - 7 Latin families: jetbrains-mono, roboto, roboto-mono, geforce, generale-mono,
  digital, racespace. Licence files and `_preview.png` images kept, because the preview images are
  what a font picker UI should display.
- `assets/templates/` - 39 themes whose canvas is 320x480 or 480x320, complete and renderable.
- `assets/templates/_other-sizes/` - 7 themes covering the other sizes, reduced to `theme.yaml`
  plus `preview.png`. **These will not render.** They exist so layout conventions at other
  resolutions can be read. Do not treat them as working themes.
- `assets/backgrounds/` - the example blank canvases.
- `schema/theme_example.yaml`, `schema/default.yaml` - verbatim, the format contract.
- `tools/scale_theme.py`, `tools/font-preview.py`.

**Left out on purpose:**
- CJK font families: GlowSansSC-Compressed (69 MB), SourceHanSansCN (56 MB), BoutiqueBitmap9x9
  (29 MB), fusion-pixel (8.4 MB), misaki (3.4 MB), Cubic_11 (2.7 MB). 168 MB total. If CJK support
  is ever needed, re-import from the reference install rather than committing them now.
- `res/docs/` - 6.4 MB of hardware photographs for the config wizard.
- Full artwork for non-3.5" themes, as described above.
- `racespace/original/` and the Glyphr Studio `.gs2` project files.

## Next task: M1, the renderer

The goal is `POST /api/render` taking a theme document plus a sensor snapshot and returning a PNG
that matches what the hardware would show.

Suggested order:
1. Clone `github.com/mathoudebine/turing-smart-screen-python` somewhere **outside** this repo as a
   read-only reference. The installed app is frozen and cannot be read.
2. Model the schema with pydantic from `schema/default.yaml`, which enumerates every sensor and the
   widget types each one accepts. `schema/theme_example.yaml` gives every property with comments.
3. Port the four widget renderers: TEXT, GRAPH, RADIAL, LINE_GRAPH. RADIAL is the fiddly one
   because of `ANGLE_STEPS` and `ANGLE_SEP` segmentation.
4. Build the stub sensor provider. Make stub values the **widest plausible string** per sensor so
   ghosting shows up at design time rather than on the physical screen.
5. Validate: render each theme in `assets/templates/` and compare to its shipped `preview.png`.
   That is the acceptance test for M1.

Step 5 is the real check. The shipped previews were produced by the renderer we are porting, so a
close match means the port is faithful. A mismatch means our port is wrong.

## Known traps

- **No alpha.** Transparency is faked by re-sampling `background.png` at the widget's coordinates.
  A widget that moves must re-render, not translate.
- **Ghosting.** Only a widget's own box is repainted, so narrowing text leaves debris.
- **`GPU.MEMORY`** is deprecated in favour of `MEMORY_PERCENT` and `MEMORY_USED`. Parse it for old
  themes, never emit it.
- **`3.5inchTheme2` and several other templates omit `DISPLAY_SIZE`.** The size has to be inferred
  from `background.png` dimensions. The parser must tolerate a missing key.
- **Weather needs an API key.** The reference install has `WEATHER_API_KEY` empty, so weather
  widgets render blank there. Not a bug in the renderer.
- **Hardware revision A gets hot at high brightness.** The reference install runs at 20%. Anything
  we write that drives the panel should not default higher.

## Environment

- GitHub CLI authenticated as `andyg2`. Remote: `andyg2/TuringSmart`, private.
- Working copy: `C:\Users\Andy\TuringSmart`.
- Windows 10 Pro. PowerShell is primary, Git Bash available.
- Physical device present: Turing Smart Screen 3.5", revision A, currently running the stock
  Turing System Monitor on the `3.5inchTheme2` theme.

## Open questions for the owner

Carried from the specification, still unanswered:

1. Should an exported exe embed its theme permanently, or read a theme folder sitting beside it?
2. Should the exported runtime have a tray icon and clean shutdown, or is a console window
   acceptable?
3. Should TuringSmart be able to write themes straight into the Turing System Monitor install so
   the existing app picks them up, or only export to a folder of your choosing?
4. Is a built-in background editor wanted (crop, darken, draw panels), or is baking artwork in a
   real image editor the expected workflow?

## Repository conventions worth knowing

`CLAUDE.md` exists in the working copy but is **intentionally not tracked**. A global gitignore
rule at `C:\Users\Andy\.config\git\ignore` excludes it in every repository by policy. A fresh
clone will not have it, and that is expected rather than an oversight. Recreate it locally from
`docs/app_spec.md` if you need it on another machine.

The repository's own `.gitignore` is force-added, because the same global rule blocks root
dotfiles and a project without ignore rules will accumulate virtual environments, PyInstaller
output and exported executables.
