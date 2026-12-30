# TuringSmart

A web-based visual editor for Turing Smart Screen themes.

Design a display layout in your browser, see a pixel-exact preview, save it as a standard theme
folder, and export it as a single self-contained Windows executable that drives the screen with no
Python install required.

```
design in browser  ->  save theme  ->  Export  ->  MyTheme.exe  ->  double-click
```

## Status

Early. The repository is scaffolded with its assets and format contract in place; the application
itself is not built yet. See `docs/handoff.md` for current state and `docs/app_spec.md` for the
full specification.

## Why

The stock theme workflow means hand-editing a 1600 line YAML file with absolute pixel coordinates,
guessing at positions, and restarting the monitor to see the result. This replaces that with a
visual editor, and replaces "install Python, install the monitor, copy a theme folder, edit a
config file" with a single executable.

## Compatibility

Themes produced here are standard `turing-smart-screen-python` themes and work in the stock
Turing System Monitor. Existing themes open here unchanged.

Supported canvases: 0.96", 2.1", 3.5", 4.6", 5", 5.2", 8" and 8.8", in both orientations.
Primary target is the 3.5" panel at 320x480.

## Licence

GPL-3.0, as a derivative work of
[turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python) by
Matthieu Houdebine. Bundled fonts retain their own licences, kept alongside them in
`assets/fonts/`.
