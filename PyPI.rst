Moon Phase Render
=================

This command-line tool and Python API can be used to generate rendered images
of the Moon and astronomical information, including its phase, position and
distance from Earth. The images are created by calculating the Moon's position
for a given date and time and rendering its surface in Blender using elevation
and color maps provided by NASA.

The package requires Python 3.14 or newer and a separate Blender 5.x installation.
When updating from source, run ``python -m pip install --upgrade .`` using the
same interpreter as your script. Restart an existing Python session afterward.
An unexpected ``offline`` keyword error indicates an older installed copy.

Quick start
-----------

After installing the package, render an image with::

    moon-phase-render --date 2024-02-13T00:00:00Z --width 1024

You can also pass just a date, such as ``--date 2024-02-13``, to use noon UTC.
Timestamps without a timezone use UTC and keep the supplied time. Omitting
``--date`` uses the current time.

Missing or damaged maps are downloaded automatically and verified cached files
are reused without network access. ``setup-assets`` is optional for downloading
ahead of time. Add ``--offline`` to use local maps only and fail if any are missing.

The CLI and Python API report progress on standard error by default: cache
verification, download bars with byte counts, speed and ETA, map loading, terrain
construction, Blender rendering and PNG validation. Long operations emit elapsed
time updates after about five seconds without output. Use ``--quiet`` on the CLI
or ``log=None`` in Python to hide progress. A text stream passed as ``log`` collects
the messages instead.

You can choose map detail and image dimensions independently. The available map
sets are 2k (4.4 MiB), 4k (63.0 MiB), 8k (295.3 MiB), 16k (1.88 GiB) and full (3.43 GiB). The 2k
set is used by default, and image widths from 4 to 65,536 pixels are supported.
Images are saved as PNG files with a transparent background unless you choose
an opaque black background.

All three global elevation resolutions (4, 16 and 64 pixels per degree) can be
selected independently with --elevation-size. The full color map is 27360 by
13680 pixels. Very large renders need substantial additional working memory.

Maps are stored in ``~/.cache/moon-phase-render/maps`` on Linux, respecting
XDG_CACHE_HOME, ``~/Library/Caches/moon-phase-render/maps`` on macOS, or
``%LOCALAPPDATA%\moon-phase-render\maps`` on Windows. The optional ``config``
command remembers a different cache directory and Blender executable.
You can inspect the cache and remove downloaded maps with these commands::

    moon-phase-render assets-info
    moon-phase-render clear-assets

If you only need one image, you can download the maps into a temporary directory
and remove them after the render attempt::

    moon-phase-render --temporary-maps --output moon.png

Once the maps have been cached, rendering works offline. Temporary mode requires
an internet connection, keeps any existing cached maps and cannot be combined with
``--offline`` or ``--assets-dir``. The Python API accepts ``offline=True`` to prevent
downloads and provides
``render_moon``, ``render_state``, ``calculate_state`` and ``setup_assets`` through
the ``moon_phase_render`` package.

Both ``calculate_state`` and ``render_moon`` use the ``date`` argument::

    from moon_phase_render import calculate_state, render_moon

    state = calculate_state(date="2024-02-13")
    result = render_moon(date="2024-02-13", map_size="4k")

How it works
------------

The astronomical calculations are provided by
`Astronomy Engine <https://github.com/cosinekitty/astronomy>`_, an open-source
library by Don Cross. We use these calculations to set the viewing and lighting
directions for rendering in Blender. The elevation and color maps come from the
`NASA CGI Moon Kit <https://science.nasa.gov/svs/cgi-moon-kit/>`_.

The fitted orthographic view keeps a constant disk diameter. Earth distance is
calculated and saved, but it does not yet change the projection. Topocentric
viewing and eclipses are not modeled. The tool has been tested on Linux, while native
Blender rendering on Windows and macOS still needs verification. The project code is MIT licensed.
