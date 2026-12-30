"""Offline geocentric lunar geometry; no Blender or third-party imports at load time.

Vectors use a right-handed Moon-fixed frame: +X at (0° longitude, 0°
latitude), +Y at 90° east, +Z north. Geometry is evaluated at one instant;
light travel time, aberration, topocentric parallax and eclipses are omitted.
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


def calculate_state(date=None):
    """Calculate geometry for date without maps, Blender or network access.

    date accepts an aware datetime, ISO date (noon UTC), or ISO timestamp with
    seconds (UTC if no timezone is given). None uses the current time.
    """
    instant = parse_timestamp(date=date)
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
    return build_state(instant, (moon.x, moon.y, moon.z), (earth.x, earth.y, earth.z),
                       axis.ra, axis.dec, axis.spin, provider_version)


def validate_state(state):
    """Reject incompatible/nonfinite geometry before starting an expensive render."""
    if not isinstance(state, dict):
        raise ValueError("State must be a JSON object")
    schema_version = state.get("schema_version")
    if type(schema_version) is not int or schema_version != 1 or state.get("frame") != FRAME:
        raise ValueError("Unsupported state schema or Moon-fixed frame")
    if state.get("geometry") != "geometric_geocentric_common_instant":
        raise ValueError("Expected geometric geocentric vectors at a common instant")
    if (not isinstance(state.get("timestamp_utc"), str)
            or not _ISO_INSTANT.fullmatch(state["timestamp_utc"])):
        raise ValueError("timestamp_utc must be an explicit ISO 8601 timestamp")
    parse_timestamp(state["timestamp_utc"])
    if state.get("north_reference") != "J2000":
        raise ValueError("Expected J2000 celestial north")

    def number(x):
        if not isinstance(x, (int, float)) or isinstance(x, bool):
            return False
        try:
            return math.isfinite(x)
        except OverflowError:
            return False

    for key in ("provider", "provider_version"):
        if not isinstance(state.get(key), str) or not state[key]:
            raise ValueError(f"{key} must be a nonempty string")
    for key in ("sun_direction", "earth_direction", "camera_up"):
        v = state.get(key)
        if not isinstance(v, (list, tuple)) or len(v) != 3 or not all(number(x) for x in v):
            raise ValueError(f"{key} must be a finite three-dimensional vector")
        if not math.isclose(math.hypot(*v), 1, abs_tol=1e-6):
            raise ValueError(f"{key} must have unit length")
    if abs(dot(state["camera_up"], state["earth_direction"])) > 1e-6:
        raise ValueError("camera_up must be perpendicular to earth_direction")
    for key in ("earth_distance_km", "sun_distance_km"):
        value = state.get(key)
        if not number(value) or value <= 1737.4:
            raise ValueError(f"{key} must be a finite distance outside the Moon")
    fraction = state.get("illumination_fraction")
    if not number(fraction) or not 0 <= fraction <= 1:
        raise ValueError("illumination_fraction must be between zero and one")
    expected = (1 + max(-1, min(1, dot(state["sun_direction"], state["earth_direction"])))) / 2
    if not math.isclose(fraction, expected, abs_tol=1e-6):
        raise ValueError("Illumination does not agree with the supplied directions")
    if not number(state.get("axis_position_angle_deg")):
        raise ValueError("axis_position_angle_deg must be finite")
    for key in ("sub_earth", "sub_solar"):
        coordinates = state.get(key)
        if not isinstance(coordinates, dict):
            raise ValueError(f"{key} must contain longitude_deg and latitude_deg")
        for angle, bound in (("longitude_deg", 180), ("latitude_deg", 90)):
            value = coordinates.get(angle)
            if not number(value) or not -bound <= value <= bound:
                raise ValueError(f"{key}.{angle} must be finite and within ±{bound} degrees")
    return state
