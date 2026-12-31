# Moon Phase Render

Lightweight rust application to render the Moon for a date and time. Save it as a transparent PNG or optionally add stars and constellation backgrounds. Works on Linux, Mac and Windows and as a Python package on pip.

<img src="examples/2026-12-27.png" width="240" alt="Waning gibbous Moon on 27 December 2026">

*27 December 2026 at 15:46 UTC.*

## Install the standalone renderer

The installer downloads the native executable from [GitHub Releases](https://github.com/desertplant/moon-phase-render/releases/latest).
It includes the 2K Moon maps, star catalog and font. No Rust or Python is required.

**Linux** (x86_64 or ARM64, glibc 2.35+) **and macOS** (Apple silicon or Intel):

```sh
curl -LsSf https://github.com/desertplant/moon-phase-render/releases/latest/download/moon-phase-render-installer.sh | sh
```

**Windows** (x86_64, PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://github.com/desertplant/moon-phase-render/releases/latest/download/moon-phase-render-installer.ps1 | iex"
```

Open a new terminal window to pick up the updated `PATH`. From any writable
folder, render the current Moon or a wallpaper offline:

```sh
moon-phase-render --offline --output moon.png
moon-phase-render scene --map-size 2k --offline --output wallpaper.png
```

Both commands also save a matching JSON file with illumination, orientation
and distance from Earth.

## Use in a Rust app

Link the renderer directly with `cargo add moon-phase-render`. The default
build has no Python dependency. This example uses the bundled maps:

```rust
use moon_phase_render::{calculate_state, Maps};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let state = calculate_state(Some("2027-12-06"), None)?;
    let maps = Maps::bundled()?;
    maps.render_png(&state, 512, true, std::fs::File::create("moon.png")?)?;
    Ok(())
}
```

## Use in a Python app (optional)

Install from [PyPI](https://pypi.org/project/moon-phase-render/) with Python 3.10 or newer:

```sh
pip install moon-phase-render
```

Use it in your Python app:

```python
import moon_phase_render as moon

result = moon.render_moon("2026-12-27T15:46:00Z", output="moon.png")
print(result.image_path)
```

This saves a transparent **moon.png** and a **moon.json** file with the
Moon’s illumination, orientation and distance from Earth. The starter maps
are included, so you can render offline.

To get the Moon’s illumination without creating any files:

```python
import moon_phase_render as moon

state = moon.calculate_state("2026-12-27T15:46:00Z")
print(f"Illuminated: {state['illumination_fraction']:.1%}")
```

For a wallpaper, use `render_scene`. Omit `output` to get pixels and
metadata without writing files:

```python
import moon_phase_render as moon

chart = moon.render_scene("2027-12-06", size=(1920, 1080), sky="stars",
                          map_size="2k", offline=True)
print(chart.constellation, chart.size, len(chart.rgba))
```

If your app uses [Pillow](https://python-pillow.org/), install the optional
extra with `python -m pip install "moon-phase-render[images]"`. Then
`moon.render_image("2027-12-06", offline=True)` returns a transparent Moon
in memory, and `chart.image` gives you the wallpaper as a Pillow image.

## Command line

To make a wallpaper with the included maps:

```sh
moon-phase-render scene --date 2027-12-06 --map-size 2k --offline --output sky.png
```

### Choose the date and location

Omit the date for the current time. A date alone means noon UTC. For an
exact time, use an ISO timestamp. For example, to see the Moon from Berlin:

```sh
moon-phase-render --date 2027-12-06T05:03:00Z --location 52.52 13.405 --output berlin.png
```

Enter latitude first, then longitude. Use negative values for south and west.
With a location, the top of the image points toward your local zenith. Without
one, you see the Moon from Earth’s center with celestial north up. Your
coordinates are included in the JSON file if you provide them.

### Make a sharper image

Choose the output dimensions with `--width` for the Moon or `--size` for a
wallpaper. For sharper craters, choose a larger surface map with `--map-size`.

```sh
moon-phase-render --date 2027-12-06 --width 2048 --map-size 8k --output moon.png
moon-phase-render scene --size 3840 2160 --output wallpaper.png
```

By default, you get a 512 × 512 Moon with the included 2K maps, or a
3200 × 2000 wallpaper with 8K maps. Allow **295 MiB** for the first 8K
download. You can reuse the same files offline afterward.

<details>
<summary>Map sizes and offline use</summary>

| Map | First download |
| --- | ---: |
| `2k` | Included |
| `4k` | 63 MiB for a Moon, 122 MiB for a wallpaper |
| `8k` | 295 MiB |
| `16k` | 1.88 GiB |
| `full` | 3.43 GiB |

Map resolution refers to the whole lunar globe. To download maps ahead of time,
check your cache and render offline:

```sh
moon-phase-render setup-assets --map-size 8k
moon-phase-render assets-info
moon-phase-render scene --offline --output wallpaper.png
```

Use `--assets-dir PATH` for a custom map directory. For the included 2K maps,
omit the custom directory. To remove cached maps, run `moon-phase-render clear-assets`.

</details>

### Customize a wallpaper

For constellation names, crater labels and rise/set times:

```sh
moon-phase-render scene --location 52.52 13.405 --sky labeled --highlight --features --details --output berlin.png
```

To save your preferences, create a settings file:

```sh
moon-phase-render scene --write-config moon.toml
```

Edit **moon.toml**, then run:

```sh
moon-phase-render scene --config moon.toml --output wallpaper.png
```

You can keep just the settings you want to change. For example, to get a
larger Moon on a starry background without a caption:

```toml
[moon]
diameter = 0.65

[sky]
style = "stars"

[caption]
mode = "none"
```

Choose `constellations`, `labeled`, `stars`, `random` or `black` for the sky.
See the [full template](src/data/scene.toml) for colors, fonts, positioning
and custom landmarks. For a one-off change, override the matching setting
on the command line.

## Data sources

We use [Astronomy Engine](https://github.com/cosinekitty/astronomy) to calculate
the Moon’s orientation and illumination, and [NASA’s CGI Moon Kit](https://science.nasa.gov/svs/cgi-moon-kit/)
for surface color and elevation. We approximate terrain shadows and add a
little light on the night side. We don’t simulate eclipses or atmospheric refraction.

[Data credits](src/data/README.md) · [MIT license](LICENSE) · [Star catalog license](src/data/sky.LICENSE) · [Font license](src/data/font.LICENSE)
