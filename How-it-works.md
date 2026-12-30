# How it works

A Moon image is a view of a moving, rotating landscape lit from one direction. For a given instant, we need to know where Earth and the Sun are relative to that landscape. The Earth direction determines which craters we see; the Sun direction determines which slopes receive light. Their angle determines the phase. One more direction, celestial north or the observer's local zenith, determines how the disk is turned in the image.

We calculate those directions, express them in coordinates attached to the Moon, and use them to place a camera and sunlight around a surface built from color and elevation maps. The crescent, the tilt of the poles and the changing view around the edges all follow from that geometry.

## From positions to directions

We start with a timestamp and evaluate positions and lunar orientation at that same instant. The initial coordinates use the J2000 equatorial frame: a fixed reference with its equator and north pole defined at the J2000 epoch. Using one frame lets us subtract positions without mixing coordinate systems.

Let **m** be the vector from Earth's center to the Moon, and **h** the vector from the Sun to Earth's center. Then, starting at the Moon:

```text
Moon → Earth = −m
Moon → Sun   = −h − m
```

With `location=(latitude, longitude)`, Astronomy Engine also supplies the sea-level observer position `o` relative to Earth's center. The viewing vector becomes `Moon → observer = o − m`; the Sun vector is unchanged. This adds topocentric parallax without changing the map orientation a second time.

The second expression follows the route Moon → Earth → Sun. Both input positions are in astronomical units; multiplying their resulting lengths by 149,597,870.7 converts them to kilometres.

For viewing and lighting, we need directions independently of distance. We normalize each vector by dividing it by its length:

```text
normalize(v) = v / |v|
```

We retain the distances in the saved state. The image uses a fitted view, explained below, so a more distant Moon does not occupy fewer pixels.

## Coordinates attached to the surface

The surface maps identify places by lunar longitude and latitude. To connect a direction in space to a place on those maps, we rotate it into a frame that turns with the Moon:

- **+X** points to longitude 0°, latitude 0°.
- **+Y** points to longitude 90° east, latitude 0°.
- **+Z** points to the lunar north pole.

The rotation depends on the lunar pole's right ascension and declination, plus the angle of the prime meridian. The pole establishes the equator; the prime meridian establishes longitude zero within it.

More explicitly, let `α` be pole right ascension, `δ` pole declination and `W` the prime-meridian rotation angle. In the original J2000 coordinates, we construct three perpendicular unit vectors:

```text
a = (−sin α,         cos α,        0)
b = (−sin δ cos α,  −sin δ sin α,  cos δ)
k = ( cos δ cos α,   cos δ sin α,  sin δ)

X =  cos W · a + sin W · b
Y = −sin W · a + cos W · b
Z = k
```

Here `k` points along the lunar pole. The vectors `a` and `b` span its equator, and `W` turns them into the surface's X and Y axes. A vector `v` then has Moon-fixed components `(v·X, v·Y, v·Z)`, where `·` denotes a dot product. Right ascension arrives in hours, so we multiply it by 15 to obtain degrees before converting all angles to radians for trigonometry.

We apply this same rotation to the Earth direction, Sun direction and celestial north. Rotating all of them together preserves their relative angles.

We obtain the starting positions and pole/meridian angles locally using [Astronomy Engine by Don Cross](https://github.com/cosinekitty/astronomy). We then construct the Moon-centered vectors, surface-frame rotation and camera orientation described here. These are geometric positions evaluated at a common instant, without corrections for light travel time or aberration.

## Why the same face still seems to move

The Moon turns roughly once per orbit, so approximately the same hemisphere faces Earth. But its orbital speed varies while its rotation is more uniform, and the viewing direction moves above and below its equator. Those changes let us see a little farther around different edges over time. This apparent rocking is **libration**.

Once the Earth direction is in Moon-fixed coordinates, libration is already present. If the unit vector toward Earth is `e = (x, y, z)`, the point directly beneath Earth is:

```text
longitude = atan2(y, x)
latitude  = asin(z)
```

We save these angles in degrees as `sub_earth` for Earth's center. `sub_observer` applies the same equations to the selected observer, including a surface location when supplied. Applying the same equations to the Sun direction gives `sub_solar`, the location where the Sun is directly overhead.

The terrain stays fixed in the scene. We move the camera around it according to `e`. Turning the texture again by the sub-Earth angles would apply the same viewing change twice.

## Phase and the boundary between day and night

Let `s` be the unit direction from the Moon toward the Sun, and `e` the unit direction toward Earth. Their dot product is the cosine of the angle between them. The illuminated fraction of the projected disk, for a smooth sphere with parallel viewing and lighting rays, is:

```text
f = (1 + s·e) / 2
```

If the directions coincide, `s·e = 1`: we see the sunlit hemisphere, a full Moon. At right angles, `s·e = 0`: half the disk is lit. With opposite directions, `s·e = −1`: the lit hemisphere faces away from us, a new Moon. We clamp the dot product to [−1, 1] to handle floating-point rounding.

The fraction alone cannot distinguish waxing from waning: both can have the same illuminated area. The full Sun direction also tells us which side receives light.

For a smooth surface point with outward unit normal `n`, direct diffuse illumination is proportional to:

```text
max(0, n·s)
```

A surface facing the Sun receives the most light; a slope facing away receives none directly. On a sphere, `n·s = 0` describes the **terminator**, the boundary between day and night. Its projection produces the curved edge of the crescent. Terrain changes the local normals and can block sunlight, so crater rims and mountains break up that smooth boundary.

The saved `illumination_fraction` describes the ideal spherical geometry. It is not a count of bright pixels: terrain, surface color and the faint night-side fill all affect pixel brightness.

## Which way is up?

Lunar north and celestial north are different directions. Holding the Moon's pole vertically would lose the changing tilt we see against the sky.

By default we take J2000 celestial north, rotate it into the Moon-fixed frame, and call it `N`. With a location, `N` is the observer's local zenith instead. To find its direction in the image, we remove the component pointing toward the observer:

```text
up    = normalize(N − (N·e)e)
right = up × e
```

The subtraction projects north onto the image plane; `×` denotes a cross product. Together, `right`, `up` and `e` form the camera basis. The camera looks toward the Moon along `−e`, with celestial north upward. This also fixes which screen side contains the bright limb.

We save the lunar pole's celestial-north position angle as `axis_position_angle_deg`, measured toward celestial east, which is image left for the default view. `axis_image_angle_deg` records the angle relative to the selected image-up direction. Because lunar north is `(0, 0, 1)` in this frame, the calculation is `atan2(−right.z, up.z)`, converted to degrees. The camera uses the observer direction and camera-up vectors directly; the image angle is another way to describe the orientation. Earth-centered position and distance fields remain geocentric when a local observer is selected.

The state also includes `sky_basis`: J2000 unit vectors in image-right, up, toward-Moon order. This lets a wallpaper or chart use exactly the same camera. Local states record `location`, `north_reference="local_zenith"` and schema version 3. Explicit `observer_direction`, `observer_distance_km` and `sub_observer` fields describe that view; old geocentric version-1 and experimental local version-2 states remain accepted for replay. At a degenerate zenith/nadir the stable celestial-axis fallback is recorded as `north_reference="J2000_fallback"`.

## Turning maps into terrain

We use the global color and elevation maps from the [NASA CGI Moon Kit](https://science.nasa.gov/svs/cgi-moon-kit/). Both cover the whole Moon in a 2:1 longitude/latitude layout. For east-positive longitude `λ` and latitude `φ` in radians, the normalized sampling coordinates, measured from the lower-left of the loaded image, are:

```text
u = 1/2 + λ / (2π)
v = 1/2 + φ / π
```

Longitude wraps at the map seam; latitude stops at the poles. We interpret the color map as sRGB and the elevation map as numeric data, without a color-space conversion. Elevations are signed kilometres above or below a reference radius of **1737.4 km**.

The scene uses one lunar radius as its unit of length. For elevation `h`, the displaced radius is therefore:

```text
r = 1 + h / 1737.4
```

### NumPy and Pillow (default)

We compute the visible hemisphere directly in horizontal strips. For a point
`(x, y)` on the image plane, its depth is `sqrt(max(0, r² − x² − y²))`.
A first pass on the unit sphere looks up broad relief from a 256 × 128
average of the height map. A second intersection uses that radius to refine
the position and silhouette. The camera basis transforms the result into
Moon-fixed coordinates. Pillow counts rows from the top, so its vertical
texture coordinate is `1/2 − φ/π`.

We interpolate the color and elevation maps and estimate the east and north
slopes of the terrain from nearby heights. These slopes tilt the local normal
used for diffuse lighting. Near the terminator we check six distances toward
the Sun, from 15 to 180 km, against the coarse relief and lunar curvature.
This approximates cast shadows rather than tracing a mesh. Fine features at
the limb or in grazing light can differ from Cycles.

Pillow decodes the color map into 8-bit RGB, even for the 16-bit TIFFs.
The elevations remain floating point. We shade in linear light, convert back
to sRGB and apply a narrow filter with premultiplied alpha to smooth the edge.

### Blender Cycles (optional)

We build a 256-segment, 128-ring sphere and move its vertices radially using averaged elevation samples. Bilinear interpolation blends neighboring map pixels, and a nine-sample average keeps this relatively coarse mesh focused on broad relief. The averaging offsets cover the same angular distance at every elevation-map resolution.

Finer detail comes from **bump mapping**: we use elevation changes to adjust the normals used for lighting between vertices. A small crater can therefore catch light without requiring a vertex at every map pixel. Only displaced geometry changes the silhouette or casts terrain shadows; bump normals affect shading.

Map resolution, mesh resolution and image resolution control different things. Larger maps provide finer source information. A larger image gives that information more pixels. Neither increases the fixed mesh density or render sample count.

## Framing, light and brightness

We render a square, orthographic view with a scale of 2.1 lunar radii across. The reference sphere has diameter 2, so the disk occupies about `2 / 2.1 = 95.2%` of the image width. Parallel camera rays keep that framing constant at every Earth distance. This omits the small perspective differences a real observer at Earth's center would see.

In Blender, we use a directional source with an angular diameter of 0.53°. Rays travel along `−s`, toward the Moon. The source's finite angular width softens terrain shadows. We render on the CPU using Cycles with 16 samples and no denoising.

A weak, uniform environment light keeps the unlit terrain visible. Its strength stays at 0.38 across phases. It is an artistic fill; it does not calculate reflected light from Earth.

Sunlight strength adjusts with the illuminated fraction to keep thin crescents bright and preserve detail at fuller phases. It stays at 10.0 up to 20% illumination, then falls smoothly to 3.5 at full illumination. For illuminated fraction `f`, the blend is:

```text
t = clamp((f − 0.2) / 0.8, 0, 1)
s = t²(3 − 2t)
sunlight strength = 10.0 + (3.5 − 10.0)s
```

The smoothstep curve avoids abrupt changes between frames and gives waxing and waning phases the same brightness adjustment at equal illumination. Blender uses its Standard display transform. Both backends save an 8-bit RGBA PNG. These brightness choices are intended for readable images; they are not calibrated lunar photometry or changes in the physical solar flux.

The lunar disk stays opaque, including its night side. With transparency enabled, only the surrounding space is transparent. With transparency disabled, NumPy composites the image over black, while Blender sets the background to black for camera rays only.

## Accuracy and scope

The default calculated state uses Earth's center. An optional latitude/longitude selects a sea-level surface observer and local zenith-up camera, including parallax. Coordinates are used locally and included in exported JSON; no GPS-device access or geolocation service is used. We omit refraction, light-time corrections, aberration, eclipses and occultations. The Moon is rendered even below the horizon or during daylight. In particular, the phase equation alone does not model Earth's shadow during a lunar eclipse. We also use a fixed solar angular size and a fitted orthographic camera.

Development comparisons against 8,785 hourly rows of a locally saved 2024 NASA reference table found maximum differences of 52.04 km in Earth distance, 0.0041° in sub-Earth coordinates, 0.0023° in lunar-axis angle and 0.0098 percentage points in illumination. The numerical tests retain representative reference rows. These measurements establish agreement over that reference period; they do not establish accuracy at every accepted date or identical pixels to another renderer. Timestamp support for years 1–9999 is an input-handling range, not a validated astronomical range.

For usage examples and the complete function and parameter tables, see the [README API reference](Readme.md#python-api-reference).
