# Moon Phase Render

Render the Moon for a date and time using a command-line tool or Python API. The default renderer uses NumPy and Pillow with NASA elevation and color maps. It works offline after installation, without Blender. The CLI saves a PNG and a JSON file with the Moon's illumination, position and distance from Earth.

<img src="examples/2026-12-27.png" width="240" alt="A rendering of the waning gibbous Moon on 27 December 2026">

*The default NumPy renderer, 27 December 2026 at 15:46 UTC.*

## Install and set up

Install from [PyPI](https://pypi.org/project/moon-phase-render/) using [Python 3.10 or newer](https://www.python.org/downloads/). Pip installs Astronomy Engine, NumPy and Pillow.

```bash
python -m pip install moon-phase-render
moon-phase-render
```

Use `python3` instead of `python` if that is how Python is named on your system, or `py -3` on Windows. You can also run the tool as `python -m moon_phase_render` if the installed command is not on your PATH.

To update, run `python -m pip install --upgrade moon-phase-render`.

<details>
<summary>Optional: create a virtual environment</summary>

On Linux or macOS:

```bash
python3 -m venv .moon-env
source .moon-env/bin/activate
python -m pip install moon-phase-render
moon-phase-render
```

On Windows:

```powershell
py -3 -m venv .moon-env
.\.moon-env\Scripts\python.exe -m pip install moon-phase-render
.\.moon-env\Scripts\moon-phase-render.exe
```

</details>

The 2k color and elevation maps are included (3.3 MiB). Try the default renderer without downloading anything:

```sh
moon-phase-render --date 2026-12-27T15:46:00Z --offline --output moon.png
```

Progress goes to standard error. Use `--quiet` on the CLI or `log=None` in Python to hide it. Errors are still reported.

Version 0.5 adds latitude/longitude views and explicit observer fields for
applications using the Python API. See [view from a location](#view-from-a-latitude-and-longitude).

## Choosing a renderer

NumPy runs in your Python process. To use the previous Cycles renderer, install [Blender 5.x](https://www.blender.org/download/) separately and select it explicitly:

```sh
moon-phase-render --backend numpy --output numpy.png
moon-phase-render --backend blender --output blender.png
```

Both use the same lunar geometry, framing and brightness adjustment. NumPy approximates terrain shadows, so expect some differences around crater rims, the outer edge and the line between day and night.

**Upgrading from 0.3:** Calls without renderer options now use NumPy. For compatibility, passing `--blender PATH` or `--threads N` still selects Blender if you omit `--backend`. Don't combine either with `--backend numpy`. A saved Blender path or `MOON_PHASE_RENDER_BLENDER` only locates Blender when selected. Use different output paths to keep both versions of a render.

## Map detail and image size

You can select the map resolution with `--map-size` and set the image dimensions separately with `--width`:

```bash
moon-phase-render --date 2024-02-13T00:00:00Z --map-size 8k --width 1024
```

| Map set | Color map | Automatic elevation | Download / cached files |
|---|---|---|---:|
| `2k` — default | 2048 × 1024 JPEG | 4 pixels/degree | Included (3.3 MiB); original download 4.4 MiB |
| `4k` | 4096 × 2048 TIFF | 4 pixels/degree | 63.0 MiB |
| `8k` | 8192 × 4096 TIFF | 16 pixels/degree | 295.3 MiB |
| `16k` | 16384 × 8192 TIFF | 64 pixels/degree | 1.88 GiB |
| `full` | 27360 × 13680 TIFF | 64 pixels/degree | 3.43 GiB |

These are the full-globe color maps from the NASA CGI Moon Kit. All three global floating-point elevation resolutions are supported. You can override the automatic pairing with `--elevation-size`:

| Elevation setting | Map dimensions | File size |
|---|---|---:|
| `4` | 1440 × 720 | 3.96 MiB |
| `16` | 5760 × 2880 | 63.3 MiB |
| `64` | 23040 × 11520 | 1012.6 MiB |

For example, `moon-phase-render --map-size 16k --elevation-size 16` renders with the 16k color map and medium elevation map, downloading them if needed. Shared files are stored once. Downloads check free space first and keep an additional 16 MiB reserve. You can still use `setup-assets` with the same map options to fill the cache ahead of time, then render with `--offline`.

Both backends accept widths from **4 to 65,536 pixels**, subject to available memory and the installed renderer's limits. The default is 512.

| Square output | Raw image size before PNG compression |
|---|---:|
| 512 × 512 — default | 1 MiB |
| 2048 × 2048 | 16 MiB |
| 8192 × 8192 | 256 MiB |
| 16384 × 16384 | 1 GiB |
| 32768 × 32768 | 4 GiB |
| 65536 × 65536 | 16 GiB |

Large renders need additional memory for maps, intermediate calculations and antialiasing. NumPy processes the shading in strips but keeps the maps and final image in memory. Start with a small width before trying the largest presets.

## Cache and saved settings

With no map directory override, a 2k render using the default 4 pixels/degree elevation reads the [bundled maps](src/data/README.md) directly. Neither renderer needs an initial download or a writable cache for that case.

Other combinations and explicit map directories use the original NASA files. Missing or damaged files are downloaded and verified unless you pass `--offline`. The selection order is `--assets-dir`, `MOON_PHASE_RENDER_ASSETS_DIR`, saved configuration, then the platform cache. If you have configured a map directory, the renderer uses it even for 2k instead of silently substituting packaged files.

`setup-assets` explicitly populates the writable cache, even for 2k. `assets-info` and `clear-assets` inspect and manage that cache, not the bundled maps. Its default locations are:

- On **Windows**, maps are stored in `%LOCALAPPDATA%\moon-phase-render\maps`.
- On **Linux**, maps are stored in `~/.cache/moon-phase-render/maps`, or under `XDG_CACHE_HOME` if set.
- On **macOS**, maps are stored in `~/Library/Caches/moon-phase-render/maps`.

```bash
moon-phase-render assets-info
moon-phase-render clear-assets --map-size 8k
moon-phase-render clear-assets
```

Cleanup removes known maps and unfinished downloads. Shared elevation files are kept when another cached color set could use them. Unrelated files are preserved.

You can save a different map location once, rather than passing it on every command. For example, on Windows:

```powershell
moon-phase-render config --assets-dir "D:\MoonMaps"
moon-phase-render config --blender "C:\Program Files\Blender Foundation\Blender 5.0\blender.exe"
moon-phase-render config
```

The last command shows the configuration file and effective map location. `config --reset` removes saved settings without deleting maps. Per-command arguments override saved settings. Configuration is optional; the defaults work without a file. Blender is detected on PATH or in its usual Windows installation folder.

## One-off images

For a single image, you can use a temporary download:

```bash
moon-phase-render --map-size 4k --temporary-maps
```

Temporary maps are deleted after the render attempt, including on failure. Existing cached maps are kept. This mode requires an internet connection and cannot be combined with `--assets-dir` or `--offline`.

## Usage and Python

If you do not provide a date, the current time is used. A date on its own, such as `--date 2024-02-13`, uses **noon UTC** (`2024-02-13T12:00:00Z`). You can also give an ISO timestamp with seconds, such as `2024-02-13T00:00:00Z`; if the timezone is omitted, UTC is used. Image widths from **4 to 65,536** pixels are supported.

Images and JSON state files are saved in `renders/`. Repeating a date, time and image size replaces those files. You can use `--state-only` to print the astronomical information or `--help` to see all options.

Images are transparent by default. You can choose a black background and filename with:

```bash
moon-phase-render --output moon.png --transparent-background false
```

Brightness adjusts smoothly with the illuminated fraction to preserve surface detail at fuller phases while keeping thin crescents bright. This is visual tuning; the images are not calibrated photometry.

### Render from Python with a date and time

Pass an ISO date (noon UTC), an ISO timestamp (UTC if no timezone is given), or a timezone-aware `datetime` through the `date` argument. Omitting it uses the current time:

```python
from datetime import datetime, timezone
from moon_phase_render import render_moon

instant = datetime(2024, 2, 13, 0, 0, tzinfo=timezone.utc)
result = render_moon(
    date=instant,
    width=1024,
    output="renders/crescent.png",
    transparent_background=False,
)
print(result.image_path)
print(result.state_path)
```

### Use the image in another application

`render_image` returns a Pillow RGBA image directly. It uses NumPy, opens no Blender process and writes no PNG or JSON. You can pass a date or reuse a calculated state:

```python
from moon_phase_render import calculate_state, render_image

state = calculate_state("2026-12-27T15:46:00Z")
image = render_image(state=state, width=1024, offline=True, log=None)
print(image.size, state["illumination_fraction"])
```

The same map options apply, so requesting other maps may populate the download cache. To save files with Blender from Python, use `render_moon(backend="blender")` or `render_state(state, backend="blender")` instead.

### View from a latitude and longitude

Pass GPS coordinates as latitude, then longitude, in degrees. South and west
are negative. The observer is at sea level, with local zenith up:

```sh
moon-phase-render --location 52.52 13.405 --offline --output berlin.png
```

```python
state = calculate_state("2026-12-27T15:46:00Z", location=(52.52, 13.405))
image = render_image(state=state, width=1024, offline=True, log=None)
# Or calculate and render in one call:
image = render_image("2026-12-27T15:46:00Z", location=(-33.87, 151.21), log=None)
```

`render_moon` accepts the same `location` option for PNG/JSON output with either
backend. Use `--location LAT LON --state-only` to inspect the observer geometry.
Do not pass a new location alongside `state=`: a saved state already records it.
Coordinates are used locally; exported JSON includes them. There is no GPS-device
access, geolocation lookup or automatic location detection.

Without a location, the view remains geocentric with J2000 north up. With a
location, parallax changes the visible surface and local zenith sets the tilt.
The Moon is still rendered below the horizon and during daylight. At the exact
zenith/nadir, where local up is ambiguous, a stable celestial-axis fallback is
used. Refraction, light-time corrections and eclipses are not modeled.

The square view spans 2.1 lunar radii, so the reference disk fills about 95.2%
of its width. `observer_direction`, `observer_distance_km` and `sub_observer`
describe the selected observer in both modes. `earth_direction`,
`earth_distance_km`, `sub_earth` and `axis_position_angle_deg` always describe
Earth's center and celestial-north reference. `axis_image_angle_deg` describes
the pole's angle in the chosen image, while `illumination_fraction` describes
the selected observer's view.

Geocentric JSON retains schema version 1. New local states use version 3 with
`location` and `north_reference="local_zenith"` (or `"J2000_fallback"` at a
degenerate zenith/nadir). `sky_basis` provides J2000 unit vectors in image-right,
up, toward-Moon order for applications drawing a sky around the disk. Existing
version-1 geocentric and experimental version-2 local JSON remain accepted for
replay; version 2 used the older Earth-field names for the observer.

### Print or save JSON without an image

The command-line `--state-only` option calculates the full astronomical state and prints JSON to standard output. Add `--state-output` to save it as well:

```bash
moon-phase-render --date 2024-02-13T00:00:00Z --state-only
moon-phase-render --date 2024-02-13T00:00:00Z --state-only --state-output moon.json
```

From Python, `calculate_state` returns the same dictionary. Use `write_state` to save it, or `json.dumps` to print it. This path requires neither Blender nor surface maps and makes no network requests:

```python
import json
from datetime import datetime, timezone
from moon_phase_render import calculate_state, write_state

instant = datetime(2024, 2, 13, 0, 0, tzinfo=timezone.utc)
state = calculate_state(date=instant)
print(json.dumps(state, indent=2, allow_nan=False))
write_state("moon.json", state)
```

Naive `datetime` objects and leap-second notation are rejected.

### Render previously saved JSON

Load the state and pass it to `render_state` to render without recalculating the astronomy:

```python
import json
from moon_phase_render import render_state

with open("moon.json", encoding="utf-8") as handle:
    state = json.load(handle)

result = render_state(
    state=state,
    width=2048,
    map_size="4k",
    output="renders/replayed.png",
)
```

The JSON records geometry. Keep the map selection and render options separately to repeat the same image.

### Choose maps and render offline

You can fill a chosen cache ahead of time, select elevation detail independently of the color map, and prevent downloads during rendering:

```python
from pathlib import Path
from moon_phase_render import render_moon, setup_assets

maps = setup_assets(
    assets_dir=Path("moon-maps"),
    map_size="4k",
    elevation_size=16,
)
result = render_moon(
    date="2024-02-13T00:00:00Z",
    assets_dir=maps,
    map_size="4k",
    elevation_size=16,
    offline=True,
    width=1024,
)
```

Use the same map selections for setup and rendering. For a one-off download that is removed after the attempt, use `render_moon(date="2024-02-13T00:00:00Z", temporary_maps=True)`. It cannot be combined with `assets_dir` or `offline=True`.

## How the images are created

We calculate the Earth and Sun directions in coordinates attached to the Moon, then use them to set the view and lighting around its mapped surface. This geometry determines the phase, libration and tilt of the disk. We use [Astronomy Engine by Don Cross](https://github.com/cosinekitty/astronomy) for the starting positions and lunar orientation, and render with elevation and color maps from [NASA/GSFC SVS and the LRO, LROC and LOLA teams](https://science.nasa.gov/svs/cgi-moon-kit/).

[How it works](How-it-works.md) explains the calculation and rendering process, the Python API and the accuracy limits in more detail. The project code is available under the [MIT license](LICENSE).

## Python API reference

Import the public functions directly from `moon_phase_render`. In the three render functions, all arguments after `date` or `state` are keyword-only. In `setup_assets` and `clear_assets`, all arguments after `assets_dir` are keyword-only.

| Function | Parameters | Purpose and return value |
|---|---|---|
| `calculate_state` | `date=None, location=None` | Calculate geometry without an image, maps or Blender; return a JSON-compatible `dict` |
| `write_state` | `path, state` | Save a dictionary as indented JSON, create parent directories and replace an existing file; return `None` |
| `render_image` | `date=None` or `state=...`, plus image and map options | Return a Pillow RGBA image in memory using NumPy |
| `render_moon` | `date=None`, plus all shared render options below | Calculate geometry and render a PNG; return `RenderResult` |
| `render_state` | Required `state`, plus all shared render options below | Render a supplied state dictionary; return `RenderResult` |
| `setup_assets` | `assets_dir=None, map_size="2k", elevation_size="auto", force=False, log=True` | Download a map set, reusing verified cached files; return its directory as a `Path` |
| `cache_info` | `assets_dir=None` | Return a `dict` with the directory, cached bytes, partial-download bytes and map availability; report availability using file sizes, without checksum verification |
| `clear_assets` | `assets_dir=None, map_size="all", elevation_size="auto"` | Remove recognized maps and download fragments, preserving unrelated files and shared elevation when clearing one set; return the number of bytes removed |

### All API parameters

“File renderers” means `render_moon` and `render_state`. “All renderers” also includes `render_image`. Defaults shown as `None` are the actual Python defaults; the description explains how they are resolved.

| Parameter | Used by | Default | Accepted values and behavior |
|---|---|---|---|
| `date` | `calculate_state`, `render_moon`, `render_image` | `None` | A timezone-aware `datetime`, ISO date (noon UTC), or ISO timestamp with seconds (UTC if no timezone is given); `None` uses now |
| `state` | `render_state`, `write_state`, `render_image` | Required except for `render_image` | State dictionary from `calculate_state` or `json.load`. In `render_image`, pass either a date or a state, not both |
| `path` | `write_state` | Required | String or path-like JSON destination; parent directories are created and an existing file is replaced |
| `width` | All renderers | `512` | Integer side length of the square image, 4–65,536 pixels, subject to available memory and backend limits |
| `location` | `calculate_state`, `render_moon`, `render_image` | `None` | `(latitude, longitude)` in degrees, within ±90/±180; sea-level observer and local zenith up. Omit for geocentric north-up. Cannot be combined with `state=` |
| `output` | File renderers | `None` | String or path-like PNG destination with a `.png` extension; `None` selects a dated filename in `renders/` under the current working directory |
| `state_output` | File renderers | `None` | String or path-like JSON destination; `None` uses the image path with a `.json` suffix; must differ from `output` |
| `assets_dir` | All renderers, `setup_assets`, `cache_info`, `clear_assets` | `None` | String or path-like map directory. Overrides the default bundled 2k maps; see [cache settings](#cache-and-saved-settings) |
| `map_size` | All renderers, `setup_assets`, `clear_assets` | `"2k"`; `"all"` for `clear_assets` | Color-map set: `"2k"`, `"4k"`, `"8k"`, `"16k"`, `"full"`; `clear_assets` uses `"all"` to remove all recognized sets and also accepts `None` for compatibility |
| `elevation_size` | All renderers, `setup_assets`, `clear_assets` | `"auto"` | `4`, `16` or `64` pixels per degree, as integers or strings; `"auto"` selects 4 for 2k/4k, 16 for 8k and 64 for 16k/full; ignored when clearing all sets |
| `temporary_maps` | All renderers | `False` | Boolean; download into a private temporary directory and remove it after success or failure; cannot be combined with `assets_dir` or `offline=True` |
| `offline` | All renderers | `False` | Boolean; `True` uses local maps without downloading and raises `FileNotFoundError` if any are missing; checks presence rather than checksums (oversized TIFFs may also require verification); cannot be combined with `temporary_maps=True` |
| `backend` | File renderers | `None` | `"numpy"` or `"blender"`; defaults to NumPy unless you explicitly pass `blender` or `threads` |
| `blender` | File renderers | `None` | Executable name or path; `None` resolves `MOON_PHASE_RENDER_BLENDER`, saved configuration or automatic discovery |
| `threads` | File renderers | `None` | Blender only: positive integer CPU thread limit; `None` keeps Blender's default |
| `transparent_background` | All renderers | `True` | Boolean; transparent space when `True`, opaque black when `False`; the lunar disk remains opaque |
| `log` | All renderers, `setup_assets` | `True` | `True` reports live progress to the current `sys.stderr`; an open text stream redirects it; `None` or `False` silences progress |
| `force` | `setup_assets` | `False` | Boolean; `True` downloads the selected files again even when cached files pass verification |

### Results and errors

| Public type | Meaning |
|---|---|
| `RenderResult` | Render result with `image_path` and `state_path` (`Path`), `state` (`dict`), `elapsed_seconds` (`float`), `backend` (`"numpy"` or `"blender"`), `map_size` (`str`) and the resolved `elevation_size` (`"4"`, `"16"` or `"64"`) |
| `RenderError` | `RuntimeError` subclass for missing Blender, failed renders or invalid PNG output |
| `AssetDownloadError` | `RuntimeError` subclass for download, verification or download-space failures |

Invalid arguments or state data raise `ValueError`; local file failures raise `OSError` subclasses. JSON-only output can also raise the usual JSON serialization errors for values that cannot be serialized. `write_state` returns `None` and writes only the supplied dictionary; it does not calculate geometry or render an image. Writes replace the destination atomically, preserving an existing JSON file if serialization or writing fails.

We validate a freshly rendered PNG's chunk checksums and complete image data before replacing an existing image. A rendering failure preserves the previous PNG and leaves the new state sidecar available for diagnosis. Repeating the same date and image size uses the same default output paths, so keep separate filenames when you want to retain multiple versions.

## Development

For source installs and development, clone this repository or download it using **Code → Download ZIP**. Open a terminal in the project folder, then install an editable copy with the development tools:

```bash
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -v
```

All package files live directly in `src/`; `pyproject.toml` maps that directory to the import name `moon_phase_render`. Editable installation makes source changes available without reinstalling. The tests use small local fixtures and subprocesses; running them requires no map downloads or Blender installation. Reference checks use the installed Astronomy Engine dependency. CI runs the same test suite on Linux, Windows and macOS.

Build and check the source distribution and wheel with:

```bash
python -m build
python -m twine check dist/*
```

For a manual Blender check, run `moon-phase-render --backend blender --date 2024-02-13 --offline --width 128`. The default maps are included.
