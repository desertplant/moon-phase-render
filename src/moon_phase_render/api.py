"""Python rendering API with cached maps. Blender runs in a separate process."""

from contextlib import ExitStack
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
    resolve_assets_dir, setup_assets,
)
from .lunar_state import calculate_state, validate_state
from .limits import DEFAULT_WIDTH, validate_width
from .settings import resolve_blender
from .progress import Activity, report, resolve_log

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
    """Blender failed or did not produce the requested PNG."""


@dataclass(frozen=True)
class RenderResult:
    """Paths, astronomical inputs and wall time for a successful render."""

    image_path: Path
    state_path: Path
    state: dict
    elapsed_seconds: float
    map_size: str = DEFAULT_MAP_SIZE
    elevation_size: str = "auto"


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
        raise RenderError("Blender did not write a complete square 8-bit RGBA PNG") from exc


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


def render_moon(date=None, *, width=DEFAULT_WIDTH, output=None, state_output=None,
                assets_dir=None, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE, temporary_maps=False,
                offline=False, blender=None, threads=None,
                transparent_background=True, log=True):
    """Calculate an instant (None = now) and render it; see render_state for options.

    date accepts an aware datetime, ISO date (noon UTC), or ISO timestamp with
    seconds (UTC if no timezone is given).
    No Blender, NumPy or astronomy package is imported until needed.
    """
    start = time.monotonic()
    log = resolve_log(log)
    with Activity(log, "Calculating Moon position, phase and illumination"):
        state = calculate_state(date=date)
    result = render_state(state, width=width, output=output,
                          state_output=state_output, assets_dir=assets_dir,
                          map_size=map_size, elevation_size=elevation_size, temporary_maps=temporary_maps,
                          offline=offline, blender=blender, threads=threads,
                          transparent_background=transparent_background, log=log)
    return replace(result, elapsed_seconds=time.monotonic() - start)


def render_state(state, *, width=DEFAULT_WIDTH, output=None, state_output=None,
                 assets_dir=None, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE, temporary_maps=False,
                 offline=False, blender=None, threads=None,
                 transparent_background=True, log=True):
    """Render a validated saved state and return a RenderResult.

    width sets both dimensions (4–65536, subject to available memory). output defaults to a deterministic
    dated name in renders/; repeated renders replace it. state_output defaults
    to the PNG path with a .json suffix. assets_dir selects the map cache.
    Missing or invalid maps are downloaded; verified files are reused.
    offline=True uses local files only and fails if any are missing.
    map_size selects source detail independently of width. temporary_maps=True
    downloads into a private directory and removes it after the attempt.
    log=True (default) reports progress on stderr; pass a text stream to redirect
    it or log=None/False for silence. Long operations report elapsed time every
    five seconds without output. Errors raise ValueError, OSError, AssetDownloadError or RenderError. A failed render
    retains its state JSON and preserves an existing target image.

    The fitted orthographic view preserves libration/roll and a constant image
    diameter. Earth distance is saved but does not yet affect projection/size.
    """
    start = time.monotonic()
    log = resolve_log(log)
    profile = get_profile(map_size, elevation_size)
    elevation_size = profile.elevation_size
    if not isinstance(temporary_maps, bool):
        raise ValueError("temporary_maps must be a bool")
    if not isinstance(offline, bool):
        raise ValueError("offline must be a bool")
    if offline and temporary_maps:
        raise ValueError("offline cannot be combined with temporary_maps")
    if temporary_maps and assets_dir is not None:
        raise ValueError("temporary_maps cannot be combined with assets_dir")
    state = deepcopy(validate_state(state))
    validate_width(width)
    if threads is not None:
        _integer(threads, "threads", 1)
    if not isinstance(transparent_background, bool):
        raise ValueError("transparent_background must be a bool")
    stamp = state["timestamp_utc"].replace("-", "").replace(":", "").replace(".", "")
    output = Path(output if output is not None else default_output_dir() / f"moon-{stamp}-{width}.png")
    output = output.expanduser().resolve()
    if output.suffix.lower() != ".png":
        raise ValueError("Output must have a .png extension")
    state_path = Path(state_output if state_output is not None else output.with_suffix(".json"))
    state_path = state_path.expanduser().resolve()
    if state_path == output:
        raise ValueError("State JSON and PNG must have different paths")
    report(log, f"Render: {state['timestamp_utc']}, {width} x {width} pixels, color {map_size}, elevation {elevation_size}")
    report(log, "Locating Blender executable")
    executable = resolve_blender(blender)
    if executable is None:
        raise RenderError(f"Blender executable not found: {blender or 'blender'}. Use --blender or config --blender to select it.")
    with ExitStack() as resources:
        if temporary_maps:
            report(log, "Using temporary maps; they will be removed after this attempt")
            # Registered first so the message follows map-directory cleanup.
            resources.callback(report, log, "Temporary map cleanup finished")
        if temporary_maps:
            # This explicit one-off mode owns its downloads. It never removes an
            # existing cache or caller-provided map, and also cleans up on failure.
            map_workspace = resources.enter_context(tempfile.TemporaryDirectory(prefix="moon-phase-render-maps-"))
            assets = setup_assets(map_workspace, map_size=map_size, elevation_size=elevation_size, log=log)
        elif offline:
            report(log, "Offline: checking local maps (no downloads or checksum verification)")
            assets = resolve_assets_dir(assets_dir, map_size=map_size, elevation_size=elevation_size)
            report(log, f"Local maps ready: {assets}")
        else:
            assets = setup_assets(assets_dir, map_size=map_size, elevation_size=elevation_size, log=log)
        write_state(state_path, state)
        report(log, f"State: {state_path}")
        output.parent.mkdir(parents=True, exist_ok=True)
        # A fresh staging path prevents accepting a stale image after child success.
        # Rename only after validation; interrupted/failed renders preserve the target.
        with tempfile.TemporaryDirectory(prefix=".moon-phase-render-", dir=output.parent) as work:
            staged = Path(work) / "moon.png"
            command = [executable, "-b", "--factory-startup", "--python-exit-code", "1"]
            if threads is not None:
                command += ["-t", str(threads)]
            command += ["-P", str(RENDER_SCRIPT), "--", "--state", str(state_path),
                        "--width", str(width), "--output", str(staged),
                        "--assets-dir", str(assets), "--map-size", map_size, "--elevation-size", elevation_size, "--transparent-background",
                        str(transparent_background).lower()]
            environment = _blender_environment()
            report(log, f"Starting Blender: {executable} (CPU threads: {threads or 'automatic'})")
            try:
                _run_blender(command, log=log, env=environment)
            except subprocess.CalledProcessError as exc:
                detail = (exc.stdout or "")[-3000:].strip()
                raise RenderError(f"Blender exited with code {exc.returncode}" +
                                  (f":\n{detail}" if detail else "")) from exc
            with Activity(log, "Validating PNG and saving image"):
                _check_png(staged, width)
                staged.replace(output)
    result = RenderResult(output, state_path, state, time.monotonic() - start, map_size, profile.elevation_size)
    report(log, f"Image ready: {output} ({result.elapsed_seconds:.2f}s total)")
    return result
