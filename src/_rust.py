"""Load the optional abi3 extension only for explicit Rust requests."""

import json

from .progress import Activity


def native():
    try:
        import moon_phase_render_rust
    except ImportError as exc:
        from .api import RenderError
        raise RenderError(
            "Rust backend unavailable. From the repository root run "
            "'python -m pip install ./rust/python', or choose backend='numpy'."
        ) from exc
    return moon_phase_render_rust


def calculate(instant, location):
    return json.loads(native().state_json(instant.isoformat(), location))


def render(state, width, directory, profile, transparent, log, output=None):
    from .api import RenderError

    extension = native()
    with Activity(log, f"Rust: rendering {width} x {width} pixels"):
        try:
            pixels = extension.render(
                json.dumps(state, allow_nan=False), width, directory / profile.color.name,
                directory / profile.elevation.name, transparent, output,
            )
            if output is None:
                from PIL import Image
                return Image.frombytes("RGBA", (width, width), pixels)
        except (RuntimeError, ValueError, OSError, MemoryError) as exc:
            raise RenderError(f"Rust render failed: {exc}") from exc
