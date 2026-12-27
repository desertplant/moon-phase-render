"""Independent checks against a small subset of locally saved NASA data.

Source: NASA Goddard Scientific Visualization Studio, Dial-A-Moon 2024,
https://svs.gsfc.nasa.gov/5187/ . These eight rows retain the published
precision from a locally archived copy of the reference table:
    https://svs.gsfc.nasa.gov/vis/a000000/a005100/a005187/mooninfo_2024.txt
No network access is needed to run the tests.

These are independent reference checks, not exact ephemeris regressions. The
renderer uses common-instant geometric vectors and J2000 north; differences
in ephemeris, time conventions, lunar orientation and reference rounding
remain. Tolerances bound the measured 2024 differences with margin; they do
not establish comparable accuracy at arbitrary epochs or image pixel parity.

A local scan of all 8,785 table rows using Astronomy Engine 2.1.19 found
maximum absolute differences of 0.009772 percentage points in phase,
52.037 km in distance, 0.009264 degrees in subsolar longitude, 0.003351
degrees in subsolar latitude, 0.003924 degrees in sub-Earth longitude,
0.004010 degrees in sub-Earth latitude and 0.002291 degrees in axis angle.
"""

import importlib.util
import unittest

from moon_phase_render.lunar_state import calculate_state, cross, dot


# UTC timestamp, phase %, distance km, subsolar lon/lat degrees,
# sub-Earth lon/lat degrees, axis position angle degrees, waxing flag.
# Includes waxing/waning, near-full illumination, and the 2024 extrema of
# tabulated sub-Earth longitude and latitude.
NASA_2024 = (
    ("2024-01-01T00:00:00Z", 78.03, 404634, -55.867, -1.554, 0.041, -4.685, 20.699, False),
    ("2024-01-08T00:00:00Z", 15.14, 382151, -140.994, -1.527, -6.770, 4.275, 10.873, False),
    ("2024-01-14T00:00:00Z", 8.96, 362520, 145.883, -1.508, 0.594, 5.153, 340.499, True),
    ("2024-01-27T00:00:00Z", 98.41, 403568, -12.063, -1.517, 1.874, -5.607, 17.991, False),
    ("2024-03-04T01:00:00Z", 45.94, 384170, -102.625, -0.855, -8.030, 5.978, 4.400, False),
    ("2024-04-14T22:00:00Z", 41.29, 391178, 106.809, 0.276, 6.736, -6.847, 6.613, True),
    ("2024-10-09T21:00:00Z", 40.63, 388562, 93.624, -0.259, -7.229, 6.833, 357.397, True),
    ("2024-10-23T03:00:00Z", 62.53, 384018, -67.532, -0.687, 7.940, -6.698, 6.557, False),
)


def angular_difference(first, second):
    """Signed shortest angular distance, including the 0/360-degree seam."""
    return (first - second + 180) % 360 - 180


@unittest.skipUnless(importlib.util.find_spec("astronomy") is not None, "Astronomy Engine is not installed")
class NasaReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.states = [(row, calculate_state(row[0])) for row in NASA_2024]

    def test_phase_and_distance(self):
        for row, state in self.states:
            with self.subTest(timestamp=row[0]):
                self.assertAlmostEqual(100 * state["illumination_fraction"], row[1], delta=0.02)
                self.assertAlmostEqual(state["earth_distance_km"], row[2], delta=100.0)

    def test_subsolar_and_subearth_coordinates(self):
        for row, state in self.states:
            with self.subTest(timestamp=row[0]):
                for key, longitude, latitude in (
                    ("sub_solar", row[3], row[4]),
                    ("sub_earth", row[5], row[6]),
                ):
                    self.assertAlmostEqual(
                        angular_difference(state[key]["longitude_deg"], longitude),
                        0.0,
                        delta=0.02,
                    )
                    self.assertAlmostEqual(state[key]["latitude_deg"], latitude, delta=0.02)

    def test_celestial_axis_position_angle(self):
        for row, state in self.states:
            with self.subTest(timestamp=row[0]):
                self.assertAlmostEqual(
                    angular_difference(state["axis_position_angle_deg"], row[7]),
                    0.0,
                    delta=0.02,
                )

    def test_waxing_and_waning_screen_sides(self):
        for row, state in self.states:
            with self.subTest(timestamp=row[0]):
                right = cross(state["camera_up"], state["earth_direction"])
                side = dot(state["sun_direction"], right)
                self.assertGreater(side if row[8] else -side, 0.0)


if __name__ == "__main__":
    unittest.main()
