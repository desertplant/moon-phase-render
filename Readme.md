# Moon Phase Render

This command-line tool and Python API can be used to generate rendered images of the Moon and astronomical information, including its phase, position and distance from Earth. The images are created by calculating the Moon's position for a given date and time and rendering its surface and illumination using elevation and color maps provided by NASA.

<img src="examples/2026-12-27.png" width="240" alt="A rendering of the waning gibbous Moon on 27 December 2026">

*This image shows the Moon on 27 December 2026 at 15:46 UTC.*

## Install and set up

You will need [Python 3.14 or newer](https://www.python.org/downloads/) with pip and a separate installation of [Blender 5.x](https://www.blender.org/download/). The Python dependency, `astronomy-engine`, is declared in [pyproject.toml](pyproject.toml) and installed automatically by pip. Blender includes the Python and NumPy modules used for rendering.

Clone this repository, or download and extract it using **Code → Download ZIP**. Open a terminal in the project folder and install into the Python environment you want to use:

```bash
python -m pip install .
moon-phase-render
```

Use `python3` instead of `python` if that is how Python is named on your system, or `py -3.14` on Windows. You can also run the tool as `python -m moon_phase_render` if the installed command is not on your PATH.

After updating the project files, reinstall into the same Python environment that runs your script:

```bash
python -m pip install --upgrade .
python -m moon_phase_render --version
```

If an example raises `TypeError: render_moon() got an unexpected keyword argument 'offline'`, Python is importing an older installed copy. Reinstall using your script's Python interpreter, then restart any running Python session or notebook. Check the imported copy with `python -c "import moon_phase_render; print(moon_phase_render.__file__)"`.

A new virtual environment is optional. You can install directly into a Python environment that allows pip installs, or use an existing environment. If pip reports `externally-managed-environment`, use an isolated environment such as the optional one below.

<details>
<summary>Optional: create a virtual environment</summary>

The environment folder is called `.moon-env`. You can choose another folder name; `venv` in `python3 -m venv` is Python's module name and stays the same.

On Linux or macOS, create and activate it from the project folder, then install and run the tool:

```bash
python3 -m venv .moon-env
source .moon-env/bin/activate
python -m pip install .
moon-phase-render
```

Only run the activation command if creation succeeds. If Debian or Ubuntu reports that `ensurepip is not available` and asks for `python3.14-venv`, install that support package first:

```bash
sudo apt install python3.14-venv
python3 -m venv .moon-env
source .moon-env/bin/activate
python -m pip install .
moon-phase-render
```

Use the package name printed in your error if it differs. A failed creation can leave a partial folder without `bin/activate`; retry creation after installing the support package.

Activation applies to the current terminal. In a new terminal, run `source .moon-env/bin/activate` again from the project folder. Use `deactivate` to leave the environment.

On Windows, you can use the environment directly without activating it:

```powershell
py -3.14 -m venv .moon-env
.\.moon-env\Scripts\python.exe -m pip install .
.\.moon-env\Scripts\moon-phase-render.exe
```

</details>

The first render downloads the default 2k map set, which uses **4.4 MiB**. Later renders reuse verified cached maps without accessing the network. Missing or damaged files are downloaded automatically. `setup-assets` is optional if you want to download maps ahead of time. Add `--offline` to use local maps only and fail if any are missing. If Blender cannot be found, provide its path with `--blender /path/to/blender`, or save it with `config --blender`.

The launcher keeps the CLI's virtual environment out of Blender's Python lookup so Blender can find its own NumPy. If an older installation fails with `ModuleNotFoundError: No module named 'numpy'` inside `_blender.py` after activation, reinstall from the updated project folder with `python -m pip install .`. You can also leave the environment with `deactivate` and run `.moon-env/bin/moon-phase-render` directly.

Rendering has been tested on Linux with Blender 5.0.1. Windows cache paths, configuration and Blender discovery are covered by tests, but native Windows and macOS rendering still need a full Blender check.

## Progress while you wait

Both the CLI and Python rendering API show progress on standard error by default. You will see the Moon calculation, selected map cache, cache verification, files being downloaded, Blender startup, map loading, terrain construction, rendering and final PNG validation. Download bars show percent, transferred/total MiB, average speed and an estimated time remaining. Cached-file verification also shows byte progress. Small operations may finish before an intermediate update is needed.

During a connection wait or a long Blender operation, an elapsed-time message appears after about five seconds without output, and repeats while waiting. Blender's own render updates are streamed as they arrive. Percentages describe each file's bytes; the overall render has no reliable percentage or ETA.

Use the API normally to see progress:

```python
from moon_phase_render import render_moon

result = render_moon(date="2024-02-13", width=1024)
```

Pass `log=None` (or `False`) to either render function or `setup_assets` for silence. Pass an open text stream, such as a log file or `io.StringIO()`, to collect the same messages elsewhere. `log=True` uses the current `sys.stderr`.

For quiet CLI operation, use `moon-phase-render --quiet` or `moon-phase-render setup-assets --quiet`. Errors are still reported, and `--state-only` keeps standard output as JSON. Ctrl+C cancels the operation, stops Blender and removes temporary download files.

## Map detail and image size

You can select the map resolution with `--map-size` and set the image dimensions separately with `--width`:

```bash
moon-phase-render --date 2024-02-13T00:00:00Z --map-size 8k --width 1024
```

| Map set | Color map | Automatic elevation | Download / cached files |
|---|---|---|---:|
| `2k` — default | 2048 × 1024 JPEG | 4 pixels/degree | 4.4 MiB |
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

Image widths from **4 to 65,536 pixels** are accepted, following Blender's render-dimension limits. The default is 512.

| Square output | Raw image size before PNG compression |
|---|---:|
| 512 × 512 — default | 1 MiB |
| 2048 × 2048 | 16 MiB |
| 8192 × 8192 | 256 MiB |
| 16384 × 16384 | 1 GiB |
| 32768 × 32768 | 4 GiB |
| 65536 × 65536 | 16 GiB |

Very large renders need substantial additional working memory. Maximum-size renders have not been benchmarked here; the useful detail still depends on the selected maps and terrain mesh.

PNG files are compressed, so their size varies with phase and surface detail. You will also need space for the Blender installation and memory for rendering. Higher-resolution maps add detail, but the terrain mesh remains unchanged.

## Cache and saved settings

Maps stay outside the repository and Python installation. The default locations are:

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
moon-phase-render --temporary-maps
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

The date input is named `date` in both `calculate_state` and `render_moon`, matching the CLI's `--date` option. Both accept an aware `datetime`, an ISO date, an ISO timestamp with seconds, or `None` for now. Date-only strings use noon UTC; timestamps without a timezone use UTC and retain their supplied time. Naive `datetime` objects and leap-second notation are rejected.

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
    threads=2,
)
```

Use the same map selections for setup and rendering. For a one-off download that is removed after the attempt, use `render_moon(date="2024-02-13T00:00:00Z", temporary_maps=True)`. It cannot be combined with `assets_dir` or `offline=True`.

## How the images are created

We calculate the Earth and Sun directions in coordinates attached to the Moon, then use them to set the view and lighting around its mapped surface. This geometry determines the phase, libration and tilt of the disk. We use [Astronomy Engine by Don Cross](https://github.com/cosinekitty/astronomy) for the starting positions and lunar orientation, and render with elevation and color maps from [NASA/GSFC SVS and the LRO, LROC and LOLA teams](https://science.nasa.gov/svs/cgi-moon-kit/).

[How it works](How-it-works.md) explains the calculation and rendering process, the Python API and the accuracy limits in more detail. The project code is available under the [MIT license](LICENSE).

## Python API reference

Import the public functions directly from `moon_phase_render`. All seven are listed here; the parameter table below covers every argument they accept. In the two render functions, all arguments after `date` or `state` are keyword-only. In `setup_assets` and `clear_assets`, all arguments after `assets_dir` are keyword-only.

| Function | Parameters | Purpose and return value |
|---|---|---|
| `calculate_state` | `date=None` | Calculate geometry without an image, maps or Blender; return a JSON-compatible `dict` |
| `write_state` | `path, state` | Save a dictionary as indented JSON, create parent directories and replace an existing file; return `None` |
| `render_moon` | `date=None`, plus all shared render options below | Calculate geometry and render a PNG; return `RenderResult` |
| `render_state` | Required `state`, plus all shared render options below | Render a supplied state dictionary; return `RenderResult` |
| `setup_assets` | `assets_dir=None, map_size="2k", elevation_size="auto", force=False, log=True` | Download a map set, reusing verified cached files; return its directory as a `Path` |
| `cache_info` | `assets_dir=None` | Return a `dict` with the directory, cached bytes, partial-download bytes and map availability; report availability using file sizes, without checksum verification |
| `clear_assets` | `assets_dir=None, map_size="all", elevation_size="auto"` | Remove recognized maps and download fragments, preserving unrelated files and shared elevation when clearing one set; return the number of bytes removed |

### All API parameters

“Both render functions” means `render_moon` and `render_state`. Their shared render options are every row from `width` through `log`. Defaults shown as `None` are the actual Python defaults; the description explains how they are resolved.

| Parameter | Used by | Default | Accepted values and behavior |
|---|---|---|---|
| `date` | `calculate_state`, `render_moon` | `None` | A timezone-aware `datetime`, ISO date (noon UTC), or ISO timestamp with seconds (UTC if no timezone is given); `None` uses now |
| `state` | `render_state`, `write_state` | Required | State dictionary, normally from `calculate_state` or `json.load`; `render_state` validates its schema and geometry, while `write_state` serializes it without geometry validation |
| `path` | `write_state` | Required | String or path-like JSON destination; parent directories are created and an existing file is replaced |
| `width` | Both render functions | `512` | Integer side length of the square PNG, 4–65,536 pixels, subject to the installed Blender's limits and available memory |
| `output` | Both render functions | `None` | String or path-like PNG destination with a `.png` extension; `None` selects a dated filename in `renders/` under the current working directory |
| `state_output` | Both render functions | `None` | String or path-like JSON destination; `None` uses the image path with a `.json` suffix; must differ from `output` |
| `assets_dir` | Both render functions, `setup_assets`, `cache_info`, `clear_assets` | `None` | String or path-like map directory; `None` resolves the environment variable, saved setting or user cache; rendering downloads missing or damaged maps unless `offline=True` |
| `map_size` | Both render functions, `setup_assets`, `clear_assets` | `"2k"`; `"all"` for `clear_assets` | Color-map set: `"2k"`, `"4k"`, `"8k"`, `"16k"`, `"full"`; `clear_assets` uses `"all"` to remove all recognized sets and also accepts `None` for compatibility |
| `elevation_size` | Both render functions, `setup_assets`, `clear_assets` | `"auto"` | `4`, `16` or `64` pixels per degree, as integers or strings; `"auto"` selects 4 for 2k/4k, 16 for 8k and 64 for 16k/full; ignored when clearing all sets |
| `temporary_maps` | Both render functions | `False` | Boolean; download into a private temporary directory and remove it after success or failure; cannot be combined with `assets_dir` or `offline=True` |
| `offline` | Both render functions | `False` | Boolean; `True` uses local maps without downloading and raises `FileNotFoundError` if any are missing; checks presence rather than checksums; cannot be combined with `temporary_maps=True` |
| `blender` | Both render functions | `None` | Executable name or path; `None` resolves `MOON_PHASE_RENDER_BLENDER`, saved configuration or automatic discovery |
| `threads` | Both render functions | `None` | Positive integer CPU thread limit; `None` keeps Blender's default |
| `transparent_background` | Both render functions | `True` | Boolean; transparent space when `True`, opaque black when `False`; the lunar disk remains opaque |
| `log` | Both render functions, `setup_assets` | `True` | `True` reports live progress to the current `sys.stderr`; an open text stream redirects it; `None` or `False` silences progress |
| `force` | `setup_assets` | `False` | Boolean; `True` downloads the selected files again even when cached files pass verification |

### Results and errors

| Public type | Meaning |
|---|---|
| `RenderResult` | Render result with `image_path` and `state_path` (`Path`), `state` (`dict`), `elapsed_seconds` (`float`), `map_size` (`str`) and the resolved `elevation_size` (`"4"`, `"16"` or `"64"`) |
| `RenderError` | `RuntimeError` subclass for missing Blender, failed renders or invalid PNG output |
| `AssetDownloadError` | `RuntimeError` subclass for download, verification or download-space failures |

Invalid arguments or state data raise `ValueError`; local file failures raise `OSError` subclasses. JSON-only output can also raise the usual JSON serialization errors for values that cannot be serialized. `write_state` returns `None` and writes only the supplied dictionary; it does not calculate geometry or render an image. Writes replace the destination atomically, preserving an existing JSON file if serialization or writing fails.

We validate a freshly rendered PNG's chunk checksums and complete image data before replacing an existing image. A Blender failure preserves the previous PNG and leaves the new state sidecar available for diagnosis. Repeating the same date and image size uses the same default output paths, so keep separate filenames when you want to retain multiple versions.

## Development

From the project folder, install an editable copy with the development tools into your Python environment:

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

For a manual Blender check, render a small image with `moon-phase-render --date 2024-02-13 --width 128`. This downloads the default maps if needed and saves the PNG and JSON under `renders/`.
