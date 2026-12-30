"""Strip-based orthographic Moon rendering, adapted from moon-phase-background.

Original code copyright (c) 2024 desertplant, MIT license.
"""

from contextlib import ExitStack, contextmanager
from threading import Lock

import numpy as np
from PIL import Image, ImageFilter

from ._lighting import (
    MESH_RINGS, MESH_SEGMENTS, ORTHO_SCALE, RADIUS_KM, WORLD_STRENGTH, sunlight_energy,
)
from .assets import COLOR_16K, COLOR_FULL, HEIGHT_64, _valid_asset


# The three largest NASA TIFFs exceed Pillow's ordinary pixel limit. Only
# permit their exact, verified editions, even when opening an offline cache.
_LARGE_MAPS = {spec.name: (spec, width) for spec, width in (
    (COLOR_16K, 16384), (COLOR_FULL, 27360), (HEIGHT_64, 23040))}
_MAP_LOCK = Lock()


@contextmanager
def open_map(path):
    # Only the decode needs the larger limit. Restore it before shading and
    # keep the image open until the caller has extracted the texture array.
    with ExitStack() as stack:
        with _MAP_LOCK:
            limit = Image.MAX_IMAGE_PIXELS
            try:
                if path.name in _LARGE_MAPS:
                    asset, width = _LARGE_MAPS[path.name]
                    if limit is not None and width**2 // 2 > limit and _valid_asset(path, asset):
                        Image.MAX_IMAGE_PIXELS = width**2 // 2
                src = stack.enter_context(Image.open(path))
                if src.width != 2 * src.height:
                    raise ValueError(f"Expected a 2:1 global map: {path}")
                src.load()
            finally:
                Image.MAX_IMAGE_PIXELS = limit
        yield src


def sample(texture, u, v):
    """Bilinear lookup, wrapping longitude and clamping latitude at the poles."""
    h, w = texture.shape[:2]
    x, y = u * w - 0.5, np.clip(v * h - 0.5, 0, h - 1)
    i, j = np.floor(x).astype(np.int32), y.astype(np.int32)
    a, b = x - i.astype(np.float32), y - j.astype(np.float32)
    if texture.ndim == 3:
        a, b = a[:, None], b[:, None]
    i %= w
    right = (i + 1) % w

    def row(k):
        return (1 - a) * texture[k, i] + a * texture[k, right]

    return (1 - b) * row(j) + b * row(np.minimum(j + 1, h - 1))


def uv(x, y, z):
    # Pillow rows start at the north pole.
    return 0.5 + np.arctan2(y, x) / (2 * np.pi), 0.5 - np.arcsin(z.clip(-1, 1)) / np.pi


def light(dem, relief, n, sun, u, v, width):
    """Perturb the sphere normal by terrain slopes along local east and north."""
    x, y, z = n
    c = np.maximum(np.hypot(x, y), 1e-5)
    # A pixel spans more longitude near the poles. Don't differentiate detail
    # finer than the projected pixel or the source texel.
    step = max(1 / dem.shape[1], 1.35 * ORTHO_SCALE / (2 * np.pi * width))
    km = 2 * np.pi * RADIUS_KM * step
    du = step / (2 * c)
    east = (sample(dem, u + du, v) - sample(dem, u - du, v)) / km
    north = (sample(dem, u, v - step) - sample(dem, u, v + step)) / km
    mu = x * sun[0] + y * sun[1] + z * sun[2]
    along_east = (x * sun[1] - y * sun[0]) / c
    along_north = (sun[2] - z * mu) / c
    incidence = (mu - east * along_east - north * along_north) / np.sqrt(1 + east**2 + north**2)
    # Only near sunrise/sunset can mountains on the coarse terrain hide the Sun.
    # Trace a few distances along each grazing ray, allowing for lunar curvature.
    grazing = (abs(mu) < 0.1) & (incidence > 0)
    base = sample(relief, u[grazing], v[grazing])
    horizon = np.full_like(base, -0.1)
    direction = np.array(n)[:, grazing]
    for d in (15, 30, 50, 80, 120, 180):
        p = direction + sun[:, None] * (d / RADIUS_KM)
        p /= np.linalg.norm(p, axis=0)
        rise = sample(relief, *uv(*p)) - base
        horizon = np.maximum(horizon, rise / d - d / (2 * RADIUS_KM))
    incidence[grazing] *= ((mu[grazing] - horizon) / 0.012 + 0.5).clip(0, 1)
    incidence[mu < -0.1] = 0
    return incidence.clip(0, 1)


def render(state, width, color_path, elevation_path, transparent_background):
    """Render a validated state to an RGBA Pillow image, without a scene or mesh."""
    with open_map(color_path) as src:
        if src.mode != "RGB":
            raise ValueError(f"Expected an RGB color map: {color_path}")
        color = np.asarray(src)
    with open_map(elevation_path) as src:
        if src.mode != "F":
            raise ValueError(f"Expected floating-point elevation in kilometres: {elevation_path}")
        dem = np.asarray(src)
        if not (-15 < dem.min() <= dem.max() < 15):
            raise ValueError(f"Invalid lunar elevation range: {elevation_path}")
        relief = np.asarray(src.resize((MESH_SEGMENTS, MESH_RINGS), Image.Resampling.BOX))

    # Version 1/2 saved states predate explicit observer fields.
    earth = np.array(state.get("observer_direction", state["earth_direction"]), np.float32)
    up, sun = (np.array(state[k], np.float32) for k in ("camera_up", "sun_direction"))
    right = np.cross(up, earth)
    energy = sunlight_energy(state["illumination_fraction"]) / np.pi
    rgba = np.zeros((width, width, 4), np.uint8)
    axis = (np.arange(width, dtype=np.float32) + 0.5 - width / 2) * (ORTHO_SCALE / width)
    # Limit the size of intermediate coordinate and lighting arrays at large widths.
    rows_per_strip = min(96, 262144 // width)
    for start in range(0, width, rows_per_strip):
        r2 = axis[None, :]**2 + axis[start:start+rows_per_strip, None]**2
        rows, cols = np.nonzero(r2 < (1.007 + ORTHO_SCALE / width)**2)
        x, y = axis[cols], -axis[start + rows]

        def surface(radius):
            z = np.sqrt(np.maximum(radius**2 - x*x - y*y, 0))
            return tuple((a*x + b*y + c*z) / radius for a, b, c in zip(right, up, earth))

        # A first intersection estimates broad terrain displacement at the limb.
        radius = 1 + sample(relief, *uv(*surface(1))) / RADIUS_KM
        n = surface(radius)
        u, v = uv(*n)
        power = light(dem, relief, n, sun, u, v, width) * energy + 0.05 * WORLD_STRENGTH
        # The color map is sRGB. Apply illumination in linear light.
        rgb = sample(color, u, v) / 255
        linear = ((rgb + 0.055) / 1.055)**2.4 * power[:, None]
        srgb = np.where(linear < 0.0031308, 12.92 * linear, 1.055 * linear**(1/2.4) - 0.055)
        alpha = (radius - np.hypot(x, y)) * (width / ORTHO_SCALE) + 0.5
        rgba[start + rows, cols, :3] = np.rint(255 * srgb.clip(0, 1))
        rgba[start + rows, cols, 3] = np.rint(255 * alpha.clip(0, 1))
    # A narrow reconstruction filter softens subpixel craters and limb aliasing.
    image = (Image.fromarray(rgba).convert("RGBa")
             .filter(ImageFilter.GaussianBlur(0.48)).convert("RGBA"))
    if transparent_background:
        return image
    return Image.alpha_composite(Image.new("RGBA", image.size, (0, 0, 0, 255)), image)
