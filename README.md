# TuringSmart

A web-based visual editor for Turing Smart Screen panels.

Design a display layout in your browser, see a pixel-exact preview, save it, and build it into a
single self-contained Windows executable that drives the screen with no Python install required.

```
design in browser  ->  save panel  ->  Build EXE  ->  MyPanel.exe  ->  double-click
```

## Status

Working. The editor runs, panels render pixel-exact against the device, and the export button
produces a standalone exe that needs nothing installed. See `docs/handoff.md` for current state
and `docs/app_spec.md` for the full specification.

## Getting it

Download **TuringSmart-Editor-n.n.n.exe** from the latest release and run it. That is the whole
editor in one file, with nothing to install: it opens in your browser and sits in the tray, and you
quit it from the tray icon. Your panels, pictures, settings and built apps are kept in
`Documents\TuringSmart`.

### Making a release

Push a tag of the form `n.n.n`:

```
git tag 0.2.0
git push origin 0.2.0
```

GitHub Actions runs the tests, builds the editor and the player with `tools/build_release.py`,
starts the built editor to check it serves, renders and builds an app, and publishes the release.
The same script builds both exes locally, into `build/release/`.

## Running the editor from source

```
editor.cmd          start it, and open it in a browser
editor-stop.cmd     stop it
```

Closing the editor's own console window stops it too. It serves on
<http://127.0.0.1:8765>.

### Using it

- **Panels** opens the list of your saved panels and the examples. Load opens one and leaves the
  list open, so you can flick through; the red cross deletes a saved panel, after asking.
- **Gallery** starts a new panel from an example.
- **Play** animates the preview. Every bound reading moves: one from a connected source moves
  gently around its real value, and one nothing supplies moves within its layer's min and max.
- A layer drawn with a **red overlay** is bound to a reading nothing supplies, or one this machine
  cannot take. On the screen it shows 0. Select it and press Connect to fix it.
- **Settings** connects data sources: Core Temp, HWiNFO, LibreHardwareMonitor, Home Assistant,
  Prometheus, Glances, MQTT, any JSON over HTTP, weather (Open-Meteo) and exchange rates
  (Frankfurter). Each source you add gets its own section; tick the readings you want, and each
  becomes a binding named after the source, such as `/weather1/temperature_2m` or `/fx1/EUR`.
  Several of the same kind are fine: weather for three cities is `/weather1`, `/weather2` and
  `/weather3`.
- **Sources from spec files.** Most devices and services are not built in: each is a YAML spec
  file that describes it completely, in data. 95 ship with the editor, among them Pi-hole,
  AdGuard Home, Shelly, Tasmota, OctoPrint, Klipper, PrusaLink, WLED, Fronius, OpenDTU, a
  FRITZ!Box's DECT plugs and internet traffic, Proxmox, Nextcloud, Jellyfin, Emby, Immich,
  qBittorrent, SABnzbd, Syncthing, MPD, Tibber and aurora forecasts. Search
  for one in Settings, or install another with "Install a source from a spec file". The format
  is in [docs/specs.md](docs/specs.md), and `python tools/check_specs.py` checks a spec without
  the device.
- **Gallery** holds a ready-made panel for every one of those sources, beside the general
  examples. Filter it by typing, or by category, and open one as a starting point.
- **Build EXE** produces the standalone app, with the panel, its fonts, its pictures and its
  data sources embedded.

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

Panels use TuringSmart's own format, which adds layers, real alpha, gradients, shadows and named
data bindings that the stock `theme.yaml` cannot express. They do not open in the stock Turing
System Monitor, and stock themes are not imported: the point is designing new panels.

Supported canvases: 0.96", 2.1", 3.5", 4.6", 5", 5.2", 8" and 8.8", in both orientations.
Primary target is the 3.5" panel at 320x480.

## Licence

GPL-3.0, as a derivative work of
[turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python) by
Matthieu Houdebine. Bundled fonts retain their own licences, kept alongside them in
`assets/fonts/`.
