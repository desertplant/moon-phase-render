"""Numerical checks that run without Blender or a network connection.

Synthetic states exercise geometry without pretending to be an ephemeris.
The optional model regression uses the actual installed Astronomy Engine.
"""

import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import math
import socket
import sys
import unittest
from unittest.mock import patch

import moon_phase_render.lunar_state as lunar


AU_KM = 149597870.7


def synthetic_state(cycle_degrees=90.0):
    """Use a known identity rotation and a north-up observer on the +X axis."""
    cycle = math.radians(cycle_degrees)
    moon = (-0.00257, 0.0, 0.0)
    sun = (-math.cos(cycle), math.sin(cycle), 0.0)
    # Moon->Sun = -Earth(heliocentric) - Moon(geocentric), in AU.
    earth = tuple(-s - m for s, m in zip(sun, moon))
    return lunar.build_state(
        date=datetime(2023, 1, 28, tzinfo=timezone.utc),
        moon_eqj_au=moon,
        earth_helio_eqj_au=earth,
        pole_ra_hours=18.0,
        pole_dec_deg=90.0,
        spin_deg=0.0,
        provider_version="synthetic-test-input",
    )


class VectorAssertions(unittest.TestCase):
    def assertVectorAlmostEqual(self, actual, expected, delta=1e-12):
        self.assertEqual(len(actual), len(expected))
        for observed, reference in zip(actual, expected):
            self.assertAlmostEqual(observed, reference, delta=delta)


class TimestampTests(unittest.TestCase):
    def test_equivalent_offsets_normalize_to_utc(self):
        expected = datetime(2023, 1, 28, tzinfo=timezone.utc)
        for value in (
            "2023-01-28T00:00:00Z",
            "2023-01-28T01:00:00+01:00",
            "2023-01-27T18:30:00-05:30",
            datetime(2023, 1, 28, 2, tzinfo=timezone(timedelta(hours=2))),
        ):
            with self.subTest(value=value):
                result = lunar.parse_timestamp(date=value)
                self.assertEqual(result, expected)
                self.assertEqual(result.utcoffset(), timedelta(0))

    def test_current_time_is_aware_utc(self):
        before = datetime.now(timezone.utc)
        result = lunar.parse_timestamp(None)
        after = datetime.now(timezone.utc)
        self.assertLessEqual(before, result)
        self.assertLessEqual(result, after)
        self.assertEqual(result.utcoffset(), timedelta(0))

    def test_fractional_seconds_survive_normalization(self):
        result = lunar.parse_timestamp("2023-01-28T01:00:00.123456+01:00")
        self.assertEqual(result, datetime(2023, 1, 28, microsecond=123456, tzinfo=timezone.utc))
        self.assertEqual(lunar.parse_timestamp("2023-01-28T00:00:00.1Z").microsecond, 100000)

    def test_date_only_uses_noon_utc(self):
        for value in ("2024-02-13", "2024-02-29", "0001-01-01", "9999-12-31"):
            with self.subTest(value=value):
                result = lunar.parse_timestamp(value)
                self.assertEqual(result, datetime.fromisoformat(value + "T12:00:00+00:00"))

    def test_timestamp_without_timezone_uses_utc_and_preserves_time(self):
        for value in ("2024-02-13T00:00:00", "2024-02-13T17:25:30.123456"):
            with self.subTest(value=value):
                self.assertEqual(lunar.parse_timestamp(value), lunar.parse_timestamp(value + "Z"))

    def test_naive_datetime_objects_and_invalid_values_are_rejected(self):
        for value in (
            datetime(2023, 1, 28),
            "2023-02-29",
            "2024-13-01",
            "2024-02-13T25:00:00",
            "2024-02-13T12:00:60",
            "2023-02-29T00:00:00Z",
            "2023-01-28T25:00:00Z",
            "not a timestamp",
            "",
            "0001-01-01T00:00:00+01:00",
            "9999-12-31T23:59:59-01:00",
            "2023-01-28T00:00:00+00:60",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                lunar.parse_timestamp(value)


class GeometryTests(VectorAssertions):
    def test_normalization_and_degenerate_vectors(self):
        self.assertVectorAlmostEqual(lunar.normalize((3.0, 4.0, 0.0)), (0.6, 0.8, 0.0))
        for vector in ((0.0, 0.0, 0.0), (math.nan, 0.0, 1.0), (math.inf, 0.0, 1.0)):
            with self.subTest(vector=vector), self.assertRaises(ValueError):
                lunar.normalize(vector)

    def test_rotation_preserves_lengths_dot_products_and_handedness(self):
        for ra, dec, spin in ((0, 0, 0), (18, 90, 0), (4.2, 66.5, 328.7), (19.8, -27.1, 721.3)):
            with self.subTest(ra=ra, dec=dec, spin=spin):
                axes = [lunar.moon_fixed(axis, ra, dec, spin) for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
                for i, first in enumerate(axes):
                    for j, second in enumerate(axes):
                        self.assertAlmostEqual(lunar.dot(first, second), float(i == j), delta=1e-12)
                self.assertAlmostEqual(lunar.dot(lunar.cross(axes[0], axes[1]), axes[2]), 1.0, delta=1e-12)
                first, second = (1.3, -2.7, 0.4), (-3.0, 0.5, 2.1)
                self.assertAlmostEqual(
                    lunar.dot(lunar.moon_fixed(first, ra, dec, spin), lunar.moon_fixed(second, ra, dec, spin)),
                    lunar.dot(first, second),
                    delta=1e-12,
                )

    def test_pole_maps_to_lunar_north(self):
        ra, dec, spin = 4.2, 66.5, 328.7
        r, d = math.radians(ra * 15), math.radians(dec)
        pole = (math.cos(d) * math.cos(r), math.cos(d) * math.sin(r), math.sin(d))
        self.assertVectorAlmostEqual(lunar.moon_fixed(pole, ra, dec, spin), (0, 0, 1))

    def test_positive_spin_has_the_expected_longitude_sign(self):
        self.assertVectorAlmostEqual(lunar.moon_fixed((0, 1, 0), 0, 0, 90), (0, -1, 0))
        self.assertVectorAlmostEqual(lunar.moon_fixed((0, 0, 1), 0, 0, 90), (1, 0, 0))

    def test_synthetic_new_quarter_and_full_illumination(self):
        for cycle, expected in ((0, 0.0), (90, 0.5), (180, 1.0), (270, 0.5)):
            with self.subTest(cycle=cycle):
                state = synthetic_state(cycle)
                self.assertAlmostEqual(state["illumination_fraction"], expected, delta=1e-12)

    def test_waxing_and_waning_are_on_opposite_screen_sides(self):
        for cycle, side in ((45, 1), (90, 1), (270, -1), (315, -1)):
            with self.subTest(cycle=cycle):
                state = synthetic_state(cycle)
                right = lunar.cross(state["camera_up"], state["earth_direction"])
                self.assertGreater(side * lunar.dot(state["sun_direction"], right), 0.0)

    def test_camera_basis_is_orthonormal_and_right_handed(self):
        state = lunar.build_state(
            datetime(2023, 1, 28, tzinfo=timezone.utc),
            (0.0015, -0.0018, 0.0010),
            (0.7, 0.6, 0.2),
            4.2,
            66.5,
            328.7,
        )
        earth, sun, up = (state[key] for key in ("earth_direction", "sun_direction", "camera_up"))
        right = lunar.cross(up, earth)
        for vector in (earth, sun, up, right):
            self.assertAlmostEqual(lunar.dot(vector, vector), 1.0, delta=1e-12)
        self.assertAlmostEqual(lunar.dot(up, earth), 0.0, delta=1e-12)
        self.assertVectorAlmostEqual(lunar.cross(right, up), earth)
        self.assertAlmostEqual(lunar.dot(lunar.cross(right, up), earth), 1.0, delta=1e-12)

    def test_degenerate_observer_geometry_is_rejected(self):
        # A camera exactly on the celestial pole has no defined north-up roll.
        for moon in ((0.0, 0.0, 0.0), (0.0, 0.0, -0.00257)):
            with self.subTest(moon=moon), self.assertRaises(ValueError):
                lunar.build_state(
                    datetime(2023, 1, 28, tzinfo=timezone.utc),
                    moon,
                    (1.0, 0.0, 0.0),
                    18.0,
                    90.0,
                    0.0,
                )

    def test_distances_units_and_state_metadata(self):
        state = synthetic_state()
        self.assertAlmostEqual(state["earth_distance_km"], 0.00257 * AU_KM, delta=1e-7)
        self.assertAlmostEqual(state["sun_distance_km"], AU_KM, delta=1e-7)
        self.assertEqual(state["schema_version"], 1)
        self.assertEqual(state["frame"], "MOON_FIXED_IAU_EAST")
        self.assertEqual(state["north_reference"], "J2000")
        self.assertEqual(state["provider"], "Astronomy Engine")
        self.assertEqual(state["provider_version"], "synthetic-test-input")
        self.assertTrue(state["timestamp_utc"].endswith("Z"))
        self.assertAlmostEqual(state["sub_earth"]["longitude_deg"], 0.0, delta=1e-10)
        self.assertAlmostEqual(state["sub_earth"]["latitude_deg"], 0.0, delta=1e-10)
        self.assertAlmostEqual(state["sub_solar"]["longitude_deg"], 90.0, delta=1e-10)
        self.assertAlmostEqual(state["sub_solar"]["latitude_deg"], 0.0, delta=1e-10)
        self.assertAlmostEqual(state["axis_position_angle_deg"], 0.0, delta=1e-10)


class StateValidationTests(unittest.TestCase):
    def test_valid_state_is_returned_unchanged(self):
        state = synthetic_state()
        self.assertIs(lunar.validate_state(state), state)

    def test_invalid_states_are_rejected(self):
        changes = (
            ("schema_version", 2),
            ("schema_version", True),
            ("schema_version", 1.0),
            ("frame", "ECLIPTIC"),
            ("geometry", "apparent_topocentric"),
            ("earth_direction", [2.0, 0.0, 0.0]),
            ("earth_direction", [10**400, 0.0, 0.0]),
            ("sun_direction", [math.nan, 0.0, 1.0]),
            ("camera_up", [1.0, 0.0, 0.0]),
            ("earth_distance_km", -1.0),
            ("earth_distance_km", 10**400),
            ("sun_distance_km", math.inf),
            ("illumination_fraction", 1.1),
            ("illumination_fraction", 0.75),
            ("timestamp_utc", "2023-01-28T00:00:00"),
            ("timestamp_utc", "2023-01-28"),
            ("timestamp_utc", None),
            ("axis_position_angle_deg", math.nan),
            ("sub_earth", {"longitude_deg": math.nan, "latitude_deg": 0.0}),
        )
        for key, value in changes:
            with self.subTest(key=key, value=value):
                state = copy.deepcopy(synthetic_state())
                state[key] = value
                with self.assertRaises(ValueError):
                    lunar.validate_state(state)
        state = synthetic_state()
        del state["camera_up"]
        with self.assertRaises(ValueError):
            lunar.validate_state(state)

    def test_missing_engine_has_actionable_error(self):
        # Simulate an unavailable dependency, never an astronomical calculation.
        with patch.dict(sys.modules, {"astronomy": None}):
            with self.assertRaisesRegex(RuntimeError, "astronomy-engine"):
                lunar.calculate_state("2023-01-28T00:00:00Z")


@unittest.skipUnless(importlib.util.find_spec("astronomy") is not None, "Astronomy Engine is not installed")
class AstronomyEngineRegressionTests(VectorAssertions):
    def test_state_calculation_does_not_open_network_sockets(self):
        with patch.object(socket, "socket", side_effect=AssertionError("Network access forbidden")):
            with patch.object(socket, "create_connection", side_effect=AssertionError("Network access forbidden")):
                state = lunar.calculate_state("2023-01-28T00:00:00Z")
        self.assertAlmostEqual(state["illumination_fraction"], 0.434943, delta=2e-6)

    def test_model_reference_at_2023_01_28(self):
        state = lunar.calculate_state("2023-01-28T00:00:00Z")
        self.assertVectorAlmostEqual(state["earth_direction"], (0.990683, 0.135157, 0.016734), delta=1e-6)
        self.assertVectorAlmostEqual(state["sun_direction"], (-0.262479, 0.964566, -0.026773), delta=1e-6)
        self.assertAlmostEqual(state["earth_distance_km"], 383638.27, delta=0.1)
        self.assertAlmostEqual(state["sun_distance_km"], 147267746.56, delta=10.0)
        self.assertAlmostEqual(state["illumination_fraction"], 0.434943, delta=2e-6)
        # Rounded NASA reference comparison, within 0.02 percentage points.
        self.assertAlmostEqual(100 * state["illumination_fraction"], 43.50, delta=0.02)
        self.assertIs(lunar.validate_state(state), state)

    def test_offset_input_produces_the_same_state(self):
        first = lunar.calculate_state("2023-01-28T00:00:00Z")
        second = lunar.calculate_state("2023-01-28T01:00:00+01:00")
        self.assertEqual(first, second)

    def test_date_only_produces_the_same_state_as_noon_utc(self):
        self.assertEqual(lunar.calculate_state(date="2024-02-13"),
                         lunar.calculate_state("2024-02-13T12:00:00Z"))


@unittest.skipUnless(importlib.util.find_spec("astronomy") is not None, "Astronomy Engine is not installed")
class LocationTests(VectorAssertions):
    def test_local_view_matches_astronomy_engine_topocentric_direction(self):
        import astronomy as astro
        instant = "2026-12-28T17:00:00Z"
        time = astro.Time.Parse(instant)
        for location in ((52.52, 13.405), (-33.87, 151.21), (90, 0), (-90, 180)):
            with self.subTest(location=location):
                state = lunar.calculate_state(instant, location=location)
                observer = astro.Observer(*location, 0)
                vector = astro.Equator(astro.Body.Moon, time, observer, False, False).vec
                forward = lunar.normalize((vector.x, vector.y, vector.z))
                self.assertVectorAlmostEqual(state["sky_basis"][2], forward, delta=1e-12)
                self.assertAlmostEqual(state["observer_distance_km"], vector.Length() * AU_KM, delta=1e-7)
                zenith = astro.RotateVector(astro.Rotation_HOR_EQJ(time, observer), astro.Vector(0, 0, 1, time))
                self.assertGreater(lunar.dot(state["sky_basis"][1], (zenith.x, zenith.y, zenith.z)), 0)
                self.assertEqual(state["schema_version"], 3)
                self.assertEqual(state["geometry"], "geometric_topocentric_common_instant")
                self.assertEqual(state["north_reference"], "local_zenith")
                self.assertEqual(state["location"], list(location))
                self.assertIs(lunar.validate_state(state), state)

    def test_location_is_offline_and_changes_view_not_solar_geometry(self):
        with patch.object(socket, "socket", side_effect=AssertionError("network")):
            default = lunar.calculate_state("2026-12-28")
            local = lunar.calculate_state("2026-12-28", location=(52.52, 13.405))
        self.assertEqual(default["schema_version"], 1)
        self.assertNotIn("location", default)
        self.assertEqual(default["sun_direction"], local["sun_direction"])
        for field in ("earth_direction", "earth_distance_km", "sub_earth", "axis_position_angle_deg"):
            self.assertEqual(default[field], local[field])
        self.assertNotEqual(default["observer_direction"], local["observer_direction"])
        self.assertNotEqual(default["observer_distance_km"], local["observer_distance_km"])
        self.assertNotEqual(default["sub_observer"], local["sub_observer"])
        self.assertNotEqual(default["axis_image_angle_deg"], local["axis_image_angle_deg"])
        self.assertNotEqual(default["camera_up"], local["camera_up"])

    def test_invalid_locations_and_tampered_states_are_rejected(self):
        for value in (True, "52,13", (), (1,), (1, 2, 3), (91, 0), (0, 181),
                      (float("nan"), 0), (0, float("inf")), (True, 0), (10**400, 0)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                lunar.calculate_state("2026-12-28", location=value)
        state = lunar.calculate_state("2026-12-28", location=(52.52, 13.405))
        for key, value in (("schema_version", 1), ("geometry", "geometric_geocentric_common_instant"),
                           ("location", None), ("location", [91, 0]), ("north_reference", "J2000"),
                           ("sky_basis", [[1, 0, 0]] * 3), ("observer_direction", [0, 0, 0]),
                           ("observer_distance_km", -1), ("sub_observer", None),
                           ("axis_image_angle_deg", float("nan"))):
            changed = copy.deepcopy(state)
            changed[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                lunar.validate_state(changed)
        del state["sky_basis"]
        with self.assertRaises(ValueError):
            lunar.validate_state(state)

    def test_zenith_degeneracy_uses_stable_documented_fallback(self):
        from types import SimpleNamespace
        state = synthetic_state()
        state["north_reference"] = "local_zenith"
        local = lunar._observer_view(state, (-.00257, 0, 0), (0, 0, 0), (-1, 0, 0),
                                    SimpleNamespace(ra=18, dec=90, spin=0), [0, 0])
        self.assertEqual(local["north_reference"], "J2000_fallback")
        self.assertIs(lunar.validate_state(local), local)


if __name__ == "__main__":
    unittest.main()
