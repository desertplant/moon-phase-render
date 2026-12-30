Moon Phase Render
=================

Create a picture of the Moon for a date and time. The default renderer uses
NumPy and Pillow with NASA color and elevation maps. The 2k maps are included,
so you can render offline after installation without Blender.

The package requires Python 3.10 or newer. When updating from source, run ``python -m pip install --upgrade .`` using the
same interpreter as your script. Restart an existing Python session afterward.

Quick start
-----------

Install the package and render an image with::

    python -m pip install moon-phase-render

    moon-phase-render --offline --date 2024-02-13T00:00:00Z --width 1024

You can also pass just a date, such as ``--date 2024-02-13``, to use noon UTC.
Timestamps without a timezone use UTC and keep the supplied time. Omitting
``--date`` uses the current time.

To use Blender Cycles, install Blender 5.x separately and select it explicitly::

    moon-phase-render --backend blender --output cycles.png

For compatibility, specifying an executable with ``--blender`` or a CPU
thread count with ``--threads`` also selects Blender when the backend is
omitted. A saved Blender path does not change the default.

For larger maps or an explicit map directory, missing or damaged files
are downloaded automatically and verified cached files
are reused without network access. ``setup-assets`` is optional for downloading
ahead of time. Add ``--offline`` to use local maps only and fail if any are missing.

The CLI and Python API report progress on standard error by default: cache
verification, download bars with byte counts, speed and ETA, map loading, terrain
construction, rendering and PNG validation. Long operations emit elapsed
time updates after about five seconds without output. Use ``--quiet`` on the CLI
or ``log=None`` in Python to hide progress. A text stream passed as ``log`` collects
the messages instead.

You can choose map detail and image dimensions independently. The available map
sets are 2k (3.3 MiB bundled, 4.4 MiB if downloaded), 4k (63.0 MiB),
8k (295.3 MiB), 16k (1.88 GiB) and full (3.43 GiB). The 2k
set is used by default, and image widths from 4 to 65,536 pixels are supported.
Images are saved as PNG files with a transparent background unless you choose
an opaque black background.

All three global elevation resolutions (4, 16 and 64 pixels per degree) can be
selected independently with --elevation-size. The full color map is 27360 by
13680 pixels. Very large renders need substantial additional working memory.

Downloaded maps are stored in ``~/.cache/moon-phase-render/maps`` on Linux, respecting
XDG_CACHE_HOME, ``~/Library/Caches/moon-phase-render/maps`` on macOS, or
``%LOCALAPPDATA%\moon-phase-render\maps`` on Windows. The optional ``config``
command remembers a different cache directory and Blender executable.
You can inspect the cache and remove downloaded maps with these commands::

    moon-phase-render assets-info
    moon-phase-render clear-assets

If you only need one image, you can download the maps into a temporary directory
and remove them after the render attempt::

    moon-phase-render --map-size 4k --temporary-maps --output moon.png

The default 2k maps need no download or writable cache. Temporary mode requires
an internet connection, keeps any existing cached maps and cannot be combined with
``--offline`` or ``--assets-dir``. The Python API accepts ``offline=True`` to prevent
downloads and provides
``render_moon``, ``render_state``, ``calculate_state`` and ``setup_assets`` through
the ``moon_phase_render`` package.

To get a Pillow image in memory, without writing a PNG or JSON file::

    from moon_phase_render import calculate_state, render_image

    state = calculate_state("2026-12-27T15:46:00Z")
    image = render_image(state=state, width=1024, offline=True, log=None)
    print(image.size, state["illumination_fraction"])

For a surface-observer view, pass latitude and longitude in degrees, with south
and west negative::

    moon-phase-render --location 52.52 13.405 --offline --output berlin.png

    state = calculate_state("2026-12-27T15:46:00Z", location=(52.52, 13.405))
    image = render_image(state=state, width=1024, offline=True, log=None)

``calculate_state``, ``render_image`` and ``render_moon`` accept ``location``.
The observer is at sea level, with topocentric parallax and local zenith up.
Do not combine ``location`` with a supplied ``state``. Coordinates are used
locally and included in exported JSON; no GPS device or geolocation service is
accessed. New local states use schema version 3; geocentric version-1 and
experimental local version-2 states remain accepted for replay. New states
include ``observer_direction``, ``observer_distance_km``, ``sub_observer`` and
``axis_image_angle_deg``. Earth-centered fields keep their geocentric meaning.
Both modes include a J2000 ``sky_basis`` for surrounding charts.
The square view spans 2.1 lunar radii.

To save files, use ``render_moon`` or ``render_state``. Both accept
``backend="blender"`` for optional Cycles rendering::

    from moon_phase_render import render_moon, render_state

    result = render_moon(date="2024-02-13")
    render_state(result.state, width=1024, output="larger.png")

How it works
------------

The astronomical calculations are provided by
`Astronomy Engine <https://github.com/cosinekitty/astronomy>`_, an open-source
library by Don Cross. We use these calculations to set the viewing and lighting
directions for both backends. NumPy approximates terrain shadows, so fine
detail near the terminator can differ from Cycles. The elevation and color maps come from the
`NASA CGI Moon Kit <https://science.nasa.gov/svs/cgi-moon-kit/>`_.

The fitted orthographic view keeps a constant disk diameter. Earth distance is
calculated and saved, but it does not yet change the projection. Without a
location, the observer is Earth's center with J2000 north up. With a location,
the camera uses the observer's direction and local zenith. The Moon remains
visible in the output below the horizon or during daylight. Refraction,
light-time corrections and eclipses are not modeled.
The tool has been tested on Linux, while native
Blender rendering on Windows and macOS still needs verification. The project code is MIT licensed.
