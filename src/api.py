"""NumPy, Rust and Blender rendering from a common lunar state."""

from contextlib import contextmanager
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import zlib

from .assets import (
    DEFAULT_ELEVATION_SIZE, DEFAULT_MAP_SIZE, default_output_dir, get_profile,
    BUNDLED_DIR, resolve_assets_dir, setup_assets, use_bundled_maps,
)
from .lunar_state import calculate_state, validate_state
from .limits import DEFAULT_WIDTH, validate_width
from .settings import resolve_blender
from .progress import Activity, report, resolve_log
from . import _rust

RENDER_SCRIPT = Path(__file__).with_name("_blender.py")


def _blender_environment():
    """Keep an activated virtual environment out of Blender's Python lookup."""
    environment = os.environ.copy()
    roots = []
    active = environment.pop("VIRTUAL_ENV", None)
    if active:
        roots.append(Path(active))
    if sys.prefix != sys.base_prefix:
        roots.append(Path(sys.prefix))
    # Some distribution builds locate Python through PATH, even without
    # --python-use-system-env. VIRTUAL_ENV alone does not control that lookup.
    scripts = {str((root / folder).resolve())
               for root in roots for folder in ("bin", "Scripts")}
    if scripts and "PATH" in environment:
        environment["PATH"] = os.pathsep.join(
            entry for entry in environment["PATH"].split(os.pathsep)
            if not entry or str(Path(entry).resolve()) not in scripts
        )
    # OIIO reads this at startup; preserve explicit debug opt-in.
    environment.setdefault("OPENIMAGEIO_DEBUG", "0")
    return environment


class RenderError(RuntimeError):
    """The selected renderer failed or produced an invalid image."""


@dataclass(frozen=True)
class RenderResult:
    """Paths, astronomical inputs and wall time for a successful render."""

    image_path: Path
    state_path: Path
    state: dict
    elapsed_seconds: float
    map_size: str = DEFAULT_MAP_SIZE
    elevation_size: str = "auto"
    backend: str = "numpy"


def write_state(path, state):
    """Write JSON atomically, preserving an existing file if writing fails."""
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # Close before replacement for Windows; keep the rename on one filesystem.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".moon-phase-render-state-", suffix=".tmp",
                                         delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(state, handle, indent=2, allow_nan=False)
            handle.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _integer(value, name, minimum, maximum=None):
    if (isinstance(value, bool) or not isinstance(value, int) or value < minimum
            or (maximum is not None and value > maximum)):
        bounds = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{name} must be an integer {bounds}")


def _check_png(path, width):
    """Validate complete RGBA image data with bounded memory before replacement."""
    try:
        with path.open("rb") as handle:
            _validate_png_stream(handle, width)
    except (OSError, ValueError, zlib.error) as exc:
        raise RenderError("Renderer did not write a complete square 8-bit RGBA PNG") from exc


def _validate_png_stream(handle, width):
    """Check chunk CRCs, ordering and noninterlaced scanlines in 64 KiB blocks."""
    def read_exact(size):
        data = handle.read(size)
        if len(data) != size:
            raise ValueError("Truncated PNG chunk")
        return data

    if read_exact(8) != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG signature")
    block_size = 64 * 1024
    row_size = 1 + width * 4  # Filter byte plus 8-bit RGBA pixels.
    expected_bytes = row_size * width
    decoded_bytes = 0
    decoder = zlib.decompressobj()
    saw_header = saw_palette = saw_data = ended_data = False

    def decode(data):
        nonlocal decoded_bytes
        while True:
            pixels = decoder.decompress(data, block_size)
            if decoder.unused_data:
                raise ValueError("Trailing compressed image data")
            # Validate filter bytes without retaining or reconstructing a row.
            first_filter = (-decoded_bytes) % row_size
            if any(value > 4 for value in pixels[first_filter::row_size]):
                raise ValueError("Invalid PNG scanline filter")
            decoded_bytes += len(pixels)
            if decoded_bytes > expected_bytes:
                raise ValueError("PNG contains too many image bytes")
            data = decoder.unconsumed_tail
            if not data and len(pixels) < block_size:
                break

    while True:
        length, kind = struct.unpack(">I4s", read_exact(8))
        if (length > 0x7fffffff or any(not (65 <= char <= 90 or 97 <= char <= 122) for char in kind)
                or kind[2] & 32):
            raise ValueError("Invalid PNG chunk")
        if not saw_header:
            if kind != b"IHDR" or length != 13:
                raise ValueError("PNG must start with IHDR")
        elif kind == b"IHDR":
            raise ValueError("Duplicate PNG header")
        if kind == b"PLTE":
            if saw_palette or saw_data or not length or length > 768 or length % 3:
                raise ValueError("Invalid PNG palette")
            saw_palette = True
        elif kind == b"IDAT":
            if ended_data:
                raise ValueError("PNG image chunks must be consecutive")
            saw_data = True
        elif saw_data:
            ended_data = True
        if kind == b"IEND" and length:
            raise ValueError("Invalid PNG end chunk")
        if not kind[0] & 32 and kind not in (b"IHDR", b"PLTE", b"IDAT", b"IEND"):
            raise ValueError("Unsupported critical PNG chunk")
        checksum = zlib.crc32(kind)
        remaining = length
        while remaining:
            data = read_exact(min(remaining, block_size))
            checksum = zlib.crc32(data, checksum)
            if kind == b"IHDR":
                if data != struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0):
                    raise ValueError("Unexpected PNG dimensions or format")
                saw_header = True
            elif kind == b"IDAT":
                decode(data)
            remaining -= len(data)
        if struct.unpack(">I", read_exact(4))[0] != checksum:
            raise ValueError("PNG chunk checksum mismatch")
        if kind == b"IEND":
            if not saw_data or not decoder.eof or decoded_bytes != expected_bytes or handle.read(1):
                raise ValueError("Incomplete PNG image")
            return


def _run_blender(command, *, log, env):
    """Stream child output to any text stream and retain a bounded error tail."""
    tail = deque(maxlen=80)
    with Activity(log, "Blender: starting and rendering") as progress:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", env=env)
        try:
            for line in process.stdout:
                tail.append(line[-3000:])
                progress.message(line.rstrip())
            returncode = process.wait()
        except BaseException:
            # Ctrl+C or a broken log stream must not leave Blender rendering.
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            raise
        finally:
            process.stdout.close()
        if returncode:
            raise subprocess.CalledProcessError(returncode, command, output="".join(tail)[-3000:])


def select_backend(backend, blender, threads):
    """Keep calls explicitly specifying a Blender executable or threads working."""
    blender_options = blender is not None or threads is not None
    if backend is None:
        return "blender" if blender_options else "numpy"
    if backend not in ("numpy", "rust", "blender"):
        raise ValueError("backend must be 'numpy', 'rust' or 'blender'")
    if backend != "blender" and blender_options:
        raise ValueError("blender and threads are only supported by the Blender backend")
    return backend


def _validate_options(width, transparent_background, temporary_maps, offline, assets_dir):
    validate_width(width)
    for name, value in (("transparent_background", transparent_background),
                        ("temporary_maps", temporary_maps), ("offline", offline)):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a bool")
    if offline and temporary_maps:
        raise ValueError("offline cannot be combined with temporary_maps")
    if temporary_maps and assets_dir is not None:
        raise ValueError("temporary_maps cannot be combined with assets_dir")


@contextmanager
def _render_maps(profile, assets_dir, temporary_maps, offline, log):
    """Keep temporary downloads alive until the selected renderer is finished."""
    options = dict(map_size=profile.name, elevation_size=profile.elevation_size)
    if temporary_maps:
        report(log, "Using temporary maps; they will be removed after this attempt")
        try:
            with tempfile.TemporaryDirectory(prefix="moon-phase-render-maps-") as directory:
                yield setup_assets(directory, **options, log=log)
        finally:
            report(log, "Temporary map cleanup finished")
    elif use_bundled_maps(assets_dir, profile):
        report(log, "Using bundled 2k maps (no download)")
        yield resolve_assets_dir(BUNDLED_DIR, **options)
    elif offline:
        report(log, "Offline: checking local maps (no downloads)")
        directory = resolve_assets_dir(assets_dir, **options)
        report(log, f"Local maps ready: {directory}")
        yield directory
    else:
        yield setup_assets(assets_dir, **options, log=log)


def _numpy_image(state, width, directory, profile, transparent, log):
    # Blender loads this package using its own Python; keep Pillow out of that path.
    try:
        from PIL import Image
        from . import _numpy
    except ImportError as exc:
        raise RenderError("The NumPy backend requires numpy and Pillow. Reinstall moon-phase-render.") from exc
    with Activity(log, f"NumPy: rendering {width} x {width} pixels"):
        try:
            return _numpy.render(state, width, directory / profile.color.name,
                                 directory / profile.elevation.name, transparent)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise RenderError(f"NumPy render failed: {exc}") from exc
        except MemoryError as exc:
            raise RenderError("Not enough memory. Try a smaller width or map size.") from exc


def _calculate_view(date, location, backend):
    if backend == "rust":
        return calculate_state(date=date, location=location, backend="rust")
    return calculate_state(date=date, location=location)


def render_image(date=None, *, state=None, width=DEFAULT_WIDTH, assets_dir=None,
                 map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE,
                 temporary_maps=False, offline=False, transparent_background=True, log=True,
                 location=None, backend="numpy"):
    """Return an RGBA Pillow image using NumPy or Rust without writing any files.

    Supply a date (default: now) or a state returned by calculate_state, not both.
    Map selection and caching work just as in render_moon.

    location=(latitude, longitude) selects a sea-level surface observer and
    local zenith-up orientation. Do not combine location with a supplied state;
    a saved state already records its observer and camera.
    """
    if state is not None and (date is not None or location is not None):
        raise ValueError("Pass a state, or date/location, not both")
    if backend not in ("numpy", "rust"):
        raise ValueError("render_image backend must be 'numpy' or 'rust'")
    log = resolve_log(log)
    _validate_options(width, transparent_background, temporary_maps, offline, assets_dir)
    profile = get_profile(map_size, elevation_size)
    state = _calculate_view(date, location, backend) if state is None else deepcopy(validate_state(state))
    if backend == "rust":
        _rust.native()
    with _render_maps(profile, assets_dir, temporary_maps, offline, log) as directory:
        render = _rust.render if backend == "rust" else _numpy_image
        return render(state, width, directory, profile, transparent_background, log)


def _blender_png(executable, threads, state_path, width, output, directory, profile, transparent, log):
    command = [executable, "-b", "--factory-startup", "--python-exit-code", "1"]
    if threads is not None:
        command += ["-t", str(threads)]
    command += ["-P", str(RENDER_SCRIPT), "--", "--state", str(state_path),
                "--width", str(width), "--output", str(output),
                "--assets-dir", str(directory), "--map-size", profile.name,
                "--elevation-size", profile.elevation_size,
                "--transparent-background", str(transparent).lower()]
    report(log, f"Starting Blender: {executable} (CPU threads: {threads or 'automatic'})")
    try:
        _run_blender(command, log=log, env=_blender_environment())
    except subprocess.CalledProcessError as exc:
        detail = (exc.stdout or "")[-3000:].strip()
        raise RenderError(f"Blender exited with code {exc.returncode}" +
                          (f":\n{detail}" if detail else "")) from exc


def render_moon(date=None, *, location=None, width=DEFAULT_WIDTH, output=None, state_output=None,
                assets_dir=None, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE,
                temporary_maps=False, offline=False, backend=None, blender=None, threads=None,
                transparent_background=True, log=True):
    """Calculate an instant (None = now) and render it; see render_state for options.

    date accepts an aware datetime, ISO date (noon UTC), or ISO timestamp with
    seconds (UTC if no timezone is given). location=(latitude, longitude) uses
    a sea-level observer with local zenith up. The default renderer is NumPy.
    """
    start = time.monotonic()
    log = resolve_log(log)
    with Activity(log, "Calculating Moon position, phase and illumination"):
        state = _calculate_view(date, location, backend)
    result = render_state(state, width=width, output=output,
                          state_output=state_output, assets_dir=assets_dir,
                          map_size=map_size, elevation_size=elevation_size, temporary_maps=temporary_maps,
                          offline=offline, backend=backend, blender=blender, threads=threads,
                          transparent_background=transparent_background, log=log)
    return replace(result, elapsed_seconds=time.monotonic() - start)


def render_state(state, *, width=DEFAULT_WIDTH, output=None, state_output=None,
                 assets_dir=None, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE,
                 temporary_maps=False, offline=False, backend=None, blender=None, threads=None,
                 transparent_background=True, log=True):
    """Render a validated saved state to a PNG and JSON sidecar.

    NumPy is the default. Choose backend="rust" for native rendering or
    backend="blender" for Blender Cycles. An
    explicit blender path or threads argument also selects Blender when backend
    is omitted; saved Blender settings do not change the default.

    width sets both dimensions (4–65536, subject to available memory). output
    defaults to a dated name in renders/. state_output defaults to the PNG path
    with a .json suffix. Default 2k maps are bundled; explicit map directories
    and other profiles use the cache. offline=True forbids downloads;
    temporary_maps=True downloads into a temporary directory instead.
    Progress goes to stderr; pass a text stream to redirect it or None/False
    to silence it. A failed render retains its state JSON and preserves an
    existing target image.
    """
    start = time.monotonic()
    log = resolve_log(log)
    backend = select_backend(backend, blender, threads)
    profile = get_profile(map_size, elevation_size)
    _validate_options(width, transparent_background, temporary_maps, offline, assets_dir)
    if threads is not None:
        _integer(threads, "threads", 1)
    state = deepcopy(validate_state(state))
    stamp = state["timestamp_utc"].replace("-", "").replace(":", "").replace(".", "")
    output = Path(output if output is not None else default_output_dir() / f"moon-{stamp}-{width}.png")
    output = output.expanduser().resolve()
    if output.suffix.lower() != ".png":
        raise ValueError("Output must have a .png extension")
    state_path = Path(state_output if state_output is not None else output.with_suffix(".json"))
    state_path = state_path.expanduser().resolve()
    if state_path == output:
        raise ValueError("State JSON and PNG must have different paths")
    report(log, f"Render: {state['timestamp_utc']}, {width} x {width} pixels, color {map_size}, "
                f"elevation {profile.elevation_size}, backend {backend}")
    executable = None
    if backend == "rust":
        _rust.native()
    if backend == "blender":
        report(log, "Locating Blender executable")
        executable = resolve_blender(blender)
        if executable is None:
            raise RenderError(f"Blender executable not found: {blender or 'blender'}. "
                              "Use --blender PATH or --backend numpy.")

    with _render_maps(profile, assets_dir, temporary_maps, offline, log) as directory:
        write_state(state_path, state)
        report(log, f"State: {state_path}")
        output.parent.mkdir(parents=True, exist_ok=True)
        # All backends stage and validate the PNG before replacing an older image.
        with tempfile.TemporaryDirectory(prefix=".moon-phase-render-", dir=output.parent) as work:
            staged = Path(work) / "moon.png"
            if executable is not None:
                _blender_png(executable, threads, state_path, width, staged, directory, profile,
                             transparent_background, log)
            elif backend == "rust":
                _rust.render(state, width, directory, profile, transparent_background, log, staged)
            else:
                with _numpy_image(state, width, directory, profile, transparent_background, log) as image:
                    image.save(staged, format="PNG")
            with Activity(log, "Validating PNG and saving image"):
                _check_png(staged, width)
                staged.replace(output)
    result = RenderResult(output, state_path, state, time.monotonic() - start,
                          map_size, profile.elevation_size, backend)
    report(log, f"Image ready: {output} ({result.elapsed_seconds:.2f}s total)")
    return result
