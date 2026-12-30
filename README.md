# TuringSmart

A web-based visual editor for Turing Smart Screen themes.

Design a display layout in your browser, see a pixel-exact preview, save it as a standard theme
folder, and export it as a single self-contained Windows executable that drives the screen with no
Python install required.

```
design in browser  ->  save theme  ->  Export  ->  MyTheme.exe  ->  double-click
```

## Status

Working. The editor runs, panels render pixel-exact against the device, and the export button
produces a standalone exe that needs nothing installed. See `docs/handoff.md` for current state
and `docs/app_spec.md` for the full specification.

## Running the editor

```
editor.cmd          start it, and open it in a browser
editor-stop.cmd     stop it
```

Closing the editor's own console window stops it too. It serves on
<http://127.0.0.1:8765>.

First time, or after pulling:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### Running an exported app at the same time

Only one process can open the COM port, so an app and the editor cannot both hold it. They do not
have to: **while the editor is running it owns the port**, and an exported app sends its frames
through the editor, which puts them on the panel. Close the editor and the app takes the panel
itself, within about a second. Open it again and the app hands it back, also within about a second.

Nothing needs configuring for that. To test it, start an app and then use `editor.cmd` and
`editor-stop.cmd` while watching the screen.

The app's own flags, if you want to override the behaviour:

| | |
|---|---|
| `--editor URL` | route through an editor somewhere other than the default |
| `--direct` | take the port first, using the editor only if the port is held |
| `--no-editor` | never route through an editor |

`editor` and `direct` can also go in `TuringSmart.ini` beside the exe.

## Screenshots

### Start from a sample
<img width="1560" height="838" alt="image" src="https://github.com/user-attachments/assets/888e9692-cce6-4b90-8089-0ae38e61cd30" />

### Original
<img width="1560" height="838" alt="image" src="https://github.com/user-attachments/assets/e6099e77-0e0e-4e2d-af33-22af9f67f57e" />

### Customize
<img width="1560" height="838" alt="image" src="https://github.com/user-attachments/assets/a93843f0-c4b6-4749-b496-138decd08179" />


### Build Executable

<img width="1920" height="907" alt="image" src="https://github.com/user-attachments/assets/a83ee575-5117-49e0-97e0-db5992082903" />


### Run

https://github.com/user-attachments/assets/29281fd7-55e0-4e43-b248-d6ae06770725

#### The possibilities are endless!

https://github.com/user-attachments/assets/552f95f9-d8e7-43d6-92ce-01e87b88cbbe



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
