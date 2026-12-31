"""Python interface to the native Moon renderer. No external executable required."""
from dataclasses import dataclass, field
from functools import cached_property
from datetime import datetime
import json
from pathlib import Path
import sys
from time import monotonic

from . import _native

__version__ = _native.__version__


@dataclass(frozen=True)
class RenderResult:
    image_path: Path
    state_path: Path
    state: dict
    elapsed_seconds: float
    map_size: str
    elevation_size: str
    backend: str = "rust"


@dataclass(frozen=True)
class SceneResult:
    size: tuple[int, int]
    rgba: bytes = field(repr=False)
    image_path: Path | None
    state: dict
    constellation: str
    backend: str = "rust"
    state_path: Path | None = None

    @cached_property
    def image(self):
        """Return the scene as a Pillow RGB image on first access."""
        return _pillow().frombytes("RGBA", self.size, self.rgba).convert("RGB")


def _pillow():
    try:
        from PIL import Image
    except ModuleNotFoundError as exc:
        if exc.name != "PIL":
            raise
        raise ImportError("For Pillow images, install moon-phase-render[images]") from exc
    return Image


def main(argv=None):
    """Run the same argument parser and commands as the Rust executable."""
    return _native.cli(["moon-phase-render", *(sys.argv[1:] if argv is None else argv)])


def _date(value):
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("datetime must include a timezone")
        return value.isoformat()
    return value


def _json(value):
    return json.dumps(value, allow_nan=False, indent=2) + "\n"


def _rust(backend):
    if backend not in (None, "rust"):
        raise ValueError("Only the Rust backend is available; omit backend or use 'rust'")


def calculate_state(date=None, *, location=None, backend="rust"):
    """Return a JSON-compatible lunar state. No maps or downloads are needed."""
    _rust(backend)
    return json.loads(_native.state(_date(date), location))


def write_state(path, state):
    """Atomically save a state dictionary as JSON."""
    _native.write_state(path, _json(state))


def _disk(state, *, in_memory, output=None, state_output=None, width=512, transparent_background=True,
          assets_dir=None, map_size="2k", elevation_size="auto", temporary_maps=False,
          offline=False, log=None, backend="rust"):
    _rust(backend)
    options = dict(width=width, transparent_background=transparent_background,
                   map_size=map_size, elevation_size=str(elevation_size),
                   temporary_maps=temporary_maps, offline=offline)
    if in_memory:
        image_type = _pillow()
    start = monotonic()
    files = None if in_memory else (output, state_output)
    data, meta = _native.disk(_json(state), _json(options), assets_dir, files, not log)
    if in_memory:
        return image_type.frombytes("RGBA", (width, width), data)
    image, sidecar, elevation = json.loads(meta)
    return RenderResult(Path(image), Path(sidecar), state, monotonic() - start, map_size, elevation)


def render_image(date=None, *, state=None, location=None, **options):
    """Return a Pillow RGBA image in memory, without writing PNG or JSON."""
    if "output" in options or "state_output" in options:
        raise TypeError("Use render_moon or render_state for file output")
    if state is not None and (date is not None or location is not None):
        raise ValueError("Pass either state or date/location")
    if state is None:
        state = calculate_state(date, location=location)
    return _disk(state, in_memory=True, **options)


def render_moon(date=None, *, location=None, **options):
    """Calculate the state and save a PNG and JSON sidecar."""
    return render_state(calculate_state(date, location=location), **options)


def render_state(state, *, output=None, width=512, **options):
    """Render a saved lunar state, preserving any additional metadata."""
    return _disk(json.loads(_json(state)), in_memory=False, output=output, width=width, **options)


def write_scene_config(path):
    """Create the editable default TOML template without overwriting existing files."""
    return Path(_native.write_config(path))


def load_scene_config(config=None, *, size=None, sky=None, date=None, location=None,
                      features=None, highlight=None, details=None, no_caption=None,
                      map_size=None, elevation_size=None, offline=None):
    """Return the merged, validated design. Keywords override a TOML path or dictionary."""
    path = None if isinstance(config, dict) else config
    patch = {key: dict(values) for key, values in config.items()} if isinstance(config, dict) else {}
    if size is not None:
        width, height = size
        patch.setdefault("scene", {}).update(width=width, height=height)
    if details and no_caption:
        raise ValueError("details and no_caption cannot be combined")
    if details or no_caption:
        patch.setdefault("caption", {})["mode"] = "details" if details else "none"
    for section, key, value in (
        ("scene", "date", _date(date)), ("scene", "location", location), ("scene", "offline", offline),
        ("moon", "map_size", map_size), ("moon", "elevation_size", elevation_size),
        ("sky", "style", sky), ("features", "enabled", features), ("constellations", "highlight", highlight),
    ):
        if value is not None:
            patch.setdefault(section, {})[key] = value
    return json.loads(_native.settings(path, _json(patch)))


def render_scene(date=None, *, config=None, state=None, assets_dir=None, output=None,
                 state_output=None, backend="rust", log=None, **options):
    """Return scene pixels and metadata. Supply output to save the PNG and JSON."""
    _rust(backend)
    if state_output is not None and output is None:
        raise ValueError("state_output requires output")
    if output is not None and config is not None and not isinstance(config, dict):
        image = Path(output).expanduser()
        sidecar = Path(state_output).expanduser() if state_output is not None else image.with_suffix(".json")
        if Path(config).expanduser().resolve() in (image.resolve(), sidecar.resolve()):
            raise ValueError("Output would overwrite scene config")
    design = load_scene_config(config, date=date, **options)
    saved = None if state is None else _json(state)
    pixels, meta = _native.wallpaper(_json(design), saved, assets_dir, output, state_output, not log)
    lunar, name, paths = json.loads(meta)
    image_path, state_path = map(Path, paths) if paths else (None, None)
    canvas = design["scene"]
    size = canvas["width"], canvas["height"]
    return SceneResult(size, pixels, image_path, json.loads(lunar), name, state_path=state_path)


def setup_assets(assets_dir=None, *, map_size="2k", elevation_size="auto", force=False, log=True):
    """Download and verify the specified map pair, skipping valid cached files."""
    return Path(_native.setup_assets(assets_dir, map_size, str(elevation_size), force, not log))


def cache_info(assets_dir=None):
    return json.loads(_native.cache_info(assets_dir))


def clear_assets(assets_dir=None, *, map_size="all", elevation_size="auto"):
    """Remove only recognized cached files, returning the number of bytes removed."""
    return _native.clear_assets(assets_dir, map_size, str(elevation_size))
