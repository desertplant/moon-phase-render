"""Offline geocentric or location-based lunar geometry; no Blender or third-party imports at load time.

Vectors use a right-handed Moon-fixed frame: +X at (0° longitude, 0°
latitude), +Y at 90° east, +Z north. Geometry is evaluated at one instant;
light travel time, aberration, refraction and eclipses are omitted.
"""

from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import math
import re

AU_KM = 149597870.7
FRAME = "MOON_FIXED_IAU_EAST"
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_LOCAL_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?")
_ISO_INSTANT = re.compile(
    _ISO_LOCAL_TIME.pattern + r"(?:Z|[+-]\d{2}:\d{2})"
)


def parse_timestamp(date=None):
    """Accept an aware datetime, ISO date, or ISO timestamp with seconds.

    None means now. Date-only strings use noon UTC; timestamps without an
    offset use UTC. Naive datetime objects and leap seconds are rejected.
    Preserve microseconds.
    """
    if date is None:
        return datetime.now(timezone.utc)
    if isinstance(date, str):
        if _ISO_DATE.fullmatch(date):
            date += "T12:00:00Z"
        elif _ISO_LOCAL_TIME.fullmatch(date):
            date += "Z"
        if not _ISO_INSTANT.fullmatch(date):
            raise ValueError("Use an ISO date (2023-01-28, noon UTC) or timestamp (2023-01-28T12:00:00Z)")
        # datetime accepts an out-of-range offset minute by normalizing it.
        if date[-1] != "Z" and (int(date[-5:-3]) > 23 or int(date[-2:]) > 59):
            raise ValueError("Invalid UTC offset")
        # Python 3.10's fromisoformat only accepts three or six fractional digits.
        if "." in date:
            date = re.sub(r"\.([0-9]+)", lambda m: "." + m[1].ljust(6, "0"), date)
        date = datetime.fromisoformat(date.replace("Z", "+00:00"))
    if not isinstance(date, datetime) or date.tzinfo is None or date.utcoffset() is None:
        raise ValueError("date must be an ISO date, ISO timestamp or timezone-aware datetime")
    try:
        return date.astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError("UTC timestamp is outside Python's supported years 1–9999") from exc


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def normalize(vector):
    if len(vector) != 3 or not all(math.isfinite(x) for x in vector):
        raise ValueError("Expected a finite three-dimensional vector")
    length = math.hypot(*vector)
    if length <= 1e-15:
        raise ValueError("Cannot normalize a zero or degenerate vector")
    return tuple(x / length for x in vector)


def moon_fixed(vector, ra_hours, dec_deg, spin_deg):
    """Rotate equatorial J2000 into IAU Moon-fixed axes (angles from RotationAxis).

    First construct the pole's orthonormal equatorial basis, then rotate its
    equatorial plane by the prime meridian spin. This is a rotation, not an
    additional libration correction. RA is in hours; other angles are degrees.
    """
    r, d, w = map(math.radians, (15 * ra_hours, dec_deg, spin_deg % 360))
    x, y, z = vector
    q = math.cos(r)*x + math.sin(r)*y
    u = -math.sin(r)*x + math.cos(r)*y
    v = -math.sin(d)*q + math.cos(d)*z
    return (math.cos(w)*u + math.sin(w)*v,
            -math.sin(w)*u + math.cos(w)*v,
            math.cos(d)*q + math.sin(d)*z)


def _coordinates(direction):
    x, y, z = direction
    return {"longitude_deg": math.degrees(math.atan2(y, x)),
            "latitude_deg": math.degrees(math.asin(max(-1, min(1, z))))}


def build_state(date, moon_eqj_au, earth_helio_eqj_au,
                pole_ra_hours, pole_dec_deg, spin_deg, provider_version="unknown"):
    """Convert common-instant model outputs into the renderer's JSON contract.

    This pure function also allows numerical tests without Astronomy Engine.
    Moon is geocentric, Earth heliocentric, both equatorial J2000, in AU.
    """
    instant = parse_timestamp(date=date)
    earth = tuple(-x for x in moon_eqj_au)
    sun = tuple(-e - m for e, m in zip(earth_helio_eqj_au, moon_eqj_au))

    def rotate(v):
        return moon_fixed(v, pole_ra_hours, pole_dec_deg, spin_deg)

    e = normalize(rotate(earth))
    s = normalize(rotate(sun))
    north = rotate((0, 0, 1))
    projection = dot(north, e)
    up = normalize(tuple(n - projection*x for n, x in zip(north, e)))
    right = cross(up, e)
    state = {
        "schema_version": 1,
        "timestamp_utc": instant.isoformat().replace("+00:00", "Z"),
        "provider": "Astronomy Engine",
        "provider_version": provider_version,
        "frame": FRAME,
        "geometry": "geometric_geocentric_common_instant",
        "north_reference": "J2000",
        "sun_direction": list(s),
        "earth_direction": list(e),
        "camera_up": list(up),
        "earth_distance_km": math.hypot(*earth) * AU_KM,
        "sun_distance_km": math.hypot(*sun) * AU_KM,
        "illumination_fraction": (1 + max(-1, min(1, dot(s, e)))) / 2,
        "sub_earth": _coordinates(e),
        "sub_solar": _coordinates(s),
        # Position angle is measured toward celestial east (image left).
        "axis_position_angle_deg": math.degrees(math.atan2(-right[2], up[2])),
    }
    return validate_state(state)


def validate_location(location):
    """Validate latitude/longitude in degrees, without looking up a location."""
    if location is None:
        return None
    if not isinstance(location, (list, tuple)) or len(location) != 2:
        raise ValueError("location must be (latitude, longitude) in degrees")
    for value, bound in zip(location, (90, 180)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not -bound <= value <= bound or not math.isfinite(value)):
            raise ValueError("Latitude must be within ±90 and longitude within ±180 degrees")
    return [float(value) for value in location]


def _observer_view(state, moon, observer_vector, vertical, axis, location):
    """Use one J2000 camera basis for the Moon and any surrounding sky chart."""
    toward_observer = tuple(o-m for o, m in zip(observer_vector, moon))
    forward = normalize(tuple(-x for x in toward_observer))
    right = cross(forward, vertical)
    if math.hypot(*right) < 1e-8:
        # At the zenith/nadir there is no unique local up direction.
        vertical = (0, 0, 1) if abs(forward[2]) < 0.99 else (1, 0, 0)
        right = cross(forward, vertical)
        state["north_reference"] = "J2000_fallback"
    right = normalize(right)
    up = cross(right, forward)
    state["sky_basis"] = [list(v) for v in (right, up, forward)]
    state.update(observer_direction=list(state["earth_direction"]),
                 observer_distance_km=state["earth_distance_km"],
                 sub_observer=dict(state["sub_earth"]),
                 axis_image_angle_deg=state["axis_position_angle_deg"])
    if location is not None:
        state.update(schema_version=3, geometry="geometric_topocentric_common_instant",
                     location=location, observer_distance_km=math.hypot(*toward_observer) * AU_KM)
        def rotate(v):
            return moon_fixed(v, axis.ra, axis.dec, axis.spin)
        e, camera_up = normalize(rotate(toward_observer)), normalize(rotate(up))
        state.update(observer_direction=list(e), camera_up=list(camera_up), sub_observer=_coordinates(e),
                     illumination_fraction=(1 + max(-1, min(1, dot(state["sun_direction"], e)))) / 2)
        camera_right = cross(camera_up, e)
        state["axis_image_angle_deg"] = math.degrees(math.atan2(-camera_right[2], camera_up[2]))
    return validate_state(state)


def calculate_state(date=None, *, location=None, backend="python"):
    """Calculate geometry for date without maps, Blender or network access.

    date accepts an aware datetime, ISO date (noon UTC), or ISO timestamp with
    seconds (UTC if no timezone is given). None uses the current time.
    location=(latitude, longitude) uses a sea-level surface observer, with
    topocentric parallax and local zenith up. Coordinates are used only locally.
    Use backend="rust" for the optional native Astronomy Engine integration.
    """
    location = validate_location(location)
    instant = parse_timestamp(date=date)
    if backend == "rust":
        from ._rust import calculate
        return validate_state(calculate(instant, location))
    if backend != "python":
        raise ValueError("state backend must be 'python' or 'rust'")
    try:
        import astronomy
    except ModuleNotFoundError as exc:
        if exc.name != "astronomy":
            raise
        raise RuntimeError(
            "Astronomy Engine is unavailable in this Python environment. "
            "Install astronomy-engine==2.1.19 in the active environment. "
            "No network request was made."
        ) from exc
    try:
        provider_version = version("astronomy-engine")
    except PackageNotFoundError:
        provider_version = "unknown (local source)"
    # Make derives TT internally from the supplied UTC/UT instant.
    t = astronomy.Time.Make(instant.year, instant.month, instant.day, instant.hour,
                            instant.minute, instant.second + instant.microsecond/1e6)
    moon = astronomy.GeoMoon(t)
    earth = astronomy.HelioVector(astronomy.Body.Earth, t)
    axis = astronomy.RotationAxis(astronomy.Body.Moon, t)
    moon_vector = (moon.x, moon.y, moon.z)
    state = build_state(instant, moon_vector, (earth.x, earth.y, earth.z),
                        axis.ra, axis.dec, axis.spin, provider_version)
    observer_vector, vertical = (0, 0, 0), (0, 0, 1)
    if location is not None:
        observer = astronomy.Observer(*location, 0)
        vector = astronomy.ObserverVector(t, observer, ofdate=False)
        observer_vector = (vector.x, vector.y, vector.z)
        vertical = astronomy.Rotation_HOR_EQJ(t, observer).rot[2]
        state["north_reference"] = "local_zenith"
    return _observer_view(state, moon_vector, observer_vector, vertical, axis, location)


def validate_state(state):
    """Reject incompatible/nonfinite geometry before starting an expensive render."""
    if not isinstance(state, dict):
        raise ValueError("State must be a JSON object")
    schema_version = state.get("schema_version")
    if type(schema_version) is not int or schema_version not in (1, 2, 3) or state.get("frame") != FRAME:
        raise ValueError("Unsupported state schema or Moon-fixed frame")
    if schema_version == 1:
        if state.get("geometry") != "geometric_geocentric_common_instant" or state.get("location") is not None:
            raise ValueError("Expected geocentric vectors for schema version 1")
        if state.get("north_reference") != "J2000":
            raise ValueError("Expected J2000 celestial north")
    else:
        if state.get("geometry") != "geometric_topocentric_common_instant":
            raise ValueError("Expected topocentric vectors for schema version 2 or 3")
        if validate_location(state.get("location")) is None:
            raise ValueError("Topocentric state requires a location")
        if state.get("north_reference") not in ("local_zenith", "J2000_fallback"):
            raise ValueError("Expected local zenith or its documented fallback")
        if "sky_basis" not in state:
            raise ValueError("Topocentric state requires its J2000 camera basis")
    if (not isinstance(state.get("timestamp_utc"), str)
            or not _ISO_INSTANT.fullmatch(state["timestamp_utc"])):
        raise ValueError("timestamp_utc must be an explicit ISO 8601 timestamp")
    parse_timestamp(state["timestamp_utc"])

    def number(x):
        if not isinstance(x, (int, float)) or isinstance(x, bool):
            return False
        try:
            return math.isfinite(x)
        except OverflowError:
            return False

    if "sky_basis" in state:
        basis = state["sky_basis"]
        if (not isinstance(basis, (list, tuple)) or len(basis) != 3
                or any(not isinstance(v, (list, tuple)) or len(v) != 3
                       or not all(number(x) for x in v) for v in basis)):
            raise ValueError("sky_basis must contain three finite J2000 vectors")
        for i, first in enumerate(basis):
            for j, second in enumerate(basis):
                if abs(dot(first, second) - float(i == j)) > 1e-6:
                    raise ValueError("sky_basis must be orthonormal")
        if abs(dot(cross(basis[0], basis[1]), basis[2]) + 1) > 1e-6:
            raise ValueError("sky_basis must be image-right, up, toward-Moon")
    for key in ("provider", "provider_version"):
        if not isinstance(state.get(key), str) or not state[key]:
            raise ValueError(f"{key} must be a nonempty string")
    observer_keys = ("observer_direction", "observer_distance_km", "sub_observer", "axis_image_angle_deg")
    has_observer = any(key in state for key in observer_keys)
    if (schema_version == 3 or has_observer) and not all(key in state for key in observer_keys):
        raise ValueError("Observer geometry requires direction, distance, sub-observer point and image angle")
    view = "observer_direction" if has_observer else "earth_direction"
    vectors = ("sun_direction", "earth_direction", "camera_up") + (("observer_direction",) if has_observer else ())
    for key in vectors:
        v = state.get(key)
        if not isinstance(v, (list, tuple)) or len(v) != 3 or not all(number(x) for x in v):
            raise ValueError(f"{key} must be a finite three-dimensional vector")
        if not math.isclose(math.hypot(*v), 1, abs_tol=1e-6):
            raise ValueError(f"{key} must have unit length")
    if abs(dot(state["camera_up"], state[view])) > 1e-6:
        raise ValueError("camera_up must be perpendicular to the observer direction")
    distances = ("earth_distance_km", "sun_distance_km") + (("observer_distance_km",) if has_observer else ())
    for key in distances:
        value = state.get(key)
        if not number(value) or value <= 1737.4:
            raise ValueError(f"{key} must be a finite distance outside the Moon")
    fraction = state.get("illumination_fraction")
    if not number(fraction) or not 0 <= fraction <= 1:
        raise ValueError("illumination_fraction must be between zero and one")
    expected = (1 + max(-1, min(1, dot(state["sun_direction"], state[view])))) / 2
    if not math.isclose(fraction, expected, abs_tol=1e-6):
        raise ValueError("Illumination does not agree with the supplied directions")
    if not number(state.get("axis_position_angle_deg")):
        raise ValueError("axis_position_angle_deg must be finite")
    if has_observer and not number(state["axis_image_angle_deg"]):
        raise ValueError("axis_image_angle_deg must be finite")
    if schema_version == 1 and has_observer:
        if (any(abs(a-b) > 1e-6 for a, b in zip(state["observer_direction"], state["earth_direction"]))
                or not math.isclose(state["observer_distance_km"], state["earth_distance_km"])):
            raise ValueError("Geocentric observer geometry must match Earth's center")
    coordinates_keys = ("sub_earth", "sub_solar") + (("sub_observer",) if has_observer else ())
    for key in coordinates_keys:
        coordinates = state.get(key)
        if not isinstance(coordinates, dict):
            raise ValueError(f"{key} must contain longitude_deg and latitude_deg")
        for angle, bound in (("longitude_deg", 180), ("latitude_deg", 90)):
            value = coordinates.get(angle)
            if not number(value) or not -bound <= value <= bound:
                raise ValueError(f"{key}.{angle} must be finite and within ±{bound} degrees")
    return state
