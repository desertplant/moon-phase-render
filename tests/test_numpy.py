"""Real, offline image tests. No Blender executable or user map cache required."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import moon_phase_render as moon
from moon_phase_render import _numpy, api, assets, cli


class NumPyTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="moon numpy "))).resolve()
        self.out = self.root / "example.png"
        stack.enter_context(patch.dict(os.environ, {assets.ASSET_ENV: "", "MOON_PHASE_RENDER_BLENDER": "invalid"}))
        stack.enter_context(patch.object(assets, "read_settings", return_value={}))
        stack.enter_context(patch.object(assets, "urlopen", side_effect=AssertionError("unexpected network")))
        stack.enter_context(patch.object(api, "resolve_blender", side_effect=AssertionError("Blender lookup")))
        stack.enter_context(patch.object(api, "_run_blender", side_effect=AssertionError("Blender process")))
        self.date = "2026-12-17T12:00:00Z"

    def test_default_cli_png_json_and_quiet_mode(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(cli.main(["--date", self.date, "--output", str(self.out),
                                       "--width", "129", "--quiet"]), 0)
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ("", ""))
        self.assertEqual(json.loads(self.out.with_suffix(".json").read_text()), moon.calculate_state(self.date))
        with Image.open(self.out) as im:
            self.assertEqual((im.size, im.mode), ((129, 129), "RGBA"))
            self.assertEqual(im.getpixel((0, 0))[3], 0)
            self.assertEqual(im.getpixel((64, 64))[3], 255)
            self.assertGreater(im.getpixel((96, 64))[1], im.getpixel((32, 64))[1])

    def test_in_memory_and_saved_state_match_default_file_api(self):
        state = moon.calculate_state(self.date)
        with patch.object(api, "write_state", side_effect=AssertionError("unexpected sidecar")), \
                patch.object(Image.Image, "save", side_effect=AssertionError("unexpected image file")), \
                patch.object(api, "setup_assets", side_effect=AssertionError("unnecessary cache")):
            image = moon.render_image(self.date, width=128, log=None)
            with patch.object(api, "calculate_state", side_effect=AssertionError("recalculated")):
                replay = moon.render_image(state=state, width=128, offline=True, log=None)
        self.assertEqual(image.tobytes(), replay.tobytes())
        log = io.StringIO()
        result = moon.render_state(state, width=128, output=self.out, offline=True, log=log)
        self.assertEqual(result.backend, "numpy")
        self.assertIn("NumPy", log.getvalue())
        self.assertIn("bundled", log.getvalue())
        self.assertIsNot(result.state, state)
        with Image.open(result.image_path) as saved:
            self.assertEqual(image.tobytes(), saved.tobytes())
        self.assertEqual(moon.render_moon(self.date, width=4, output=self.out, log=None).backend, "numpy")

    def test_black_is_transparent_version_composited_over_black(self):
        image = moon.render_image(self.date, width=97, log=False)
        expected = Image.alpha_composite(Image.new("RGBA", image.size, (0, 0, 0, 255)), image)
        moon.render_moon(self.date, width=97, backend="numpy", output=self.out,
                         transparent_background=False, log=False)
        with Image.open(self.out) as black:
            self.assertEqual(black.mode, "RGBA")
            self.assertEqual(black.tobytes(), expected.tobytes())

    def test_location_image_and_saved_state_round_trip(self):
        location = (-33.87, 151.21)
        state = moon.calculate_state(self.date, location=location)
        before = json.dumps(state, sort_keys=True)
        image = moon.render_image(self.date, location=location, width=97, offline=True, log=None)
        replay = moon.render_image(state=state, width=97, offline=True, log=None)
        self.assertEqual(image.tobytes(), replay.tobytes())
        self.assertEqual(json.dumps(state, sort_keys=True), before)
        geocentric = moon.render_image(self.date, width=97, offline=True, log=None)
        self.assertNotEqual(image.tobytes(), geocentric.tobytes())
        result = moon.render_moon(self.date, location=location, width=97, output=self.out, offline=True, log=None)
        self.assertEqual(result.state, state)
        self.assertEqual(json.loads(result.state_path.read_text()), state)
        with Image.open(result.image_path) as saved:
            self.assertEqual(saved.tobytes(), image.tobytes())
        moon.render_state(json.loads(result.state_path.read_text()), width=97, output=self.out, offline=True, log=None)
        with Image.open(self.out) as saved:
            self.assertEqual(saved.tobytes(), image.tobytes())

    def test_previous_local_schema_replays_with_the_same_camera(self):
        state = moon.calculate_state(self.date, location=(52.52, 13.405))
        legacy = json.loads(json.dumps(state))
        legacy["schema_version"] = 2
        for old, new in (("earth_direction", "observer_direction"),
                         ("earth_distance_km", "observer_distance_km"),
                         ("sub_earth", "sub_observer"),
                         ("axis_position_angle_deg", "axis_image_angle_deg")):
            legacy[old] = legacy.pop(new)
        expected = moon.render_image(state=state, width=97, offline=True, log=None)
        image = moon.render_image(state=legacy, width=97, offline=True, log=None)
        self.assertEqual(image.tobytes(), expected.tobytes())

    def test_invalid_location_or_state_combination_fails_before_maps(self):
        state = moon.calculate_state(self.date)
        invalid = [dict(location=v) for v in (1, "Berlin", [], [1], [91, 0], [0, -181],
                   [True, 0], [float("nan"), 0], [0, float("inf")])]
        invalid += [dict(state=state, location=(52.52, 13.405))]
        with patch.object(api, "_render_maps", side_effect=AssertionError("map access")):
            for options in invalid:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    moon.render_image(log=None, **options)

    def test_real_phases_and_orientation(self):
        def brightness(day):
            image = moon.render_image(f"2026-12-{day}", width=96, log=None)
            return np.asarray(image.convert("L"), dtype=float)

        new, waxing, full, waning = map(brightness, ("09", "17", "24", "30"))
        self.assertLess(new.mean(), waxing.mean())
        self.assertLess(waxing.mean(), full.mean())
        self.assertGreater(waxing[:, 48:].mean(), waxing[:, :48].mean())
        self.assertGreater(waning[:, :48].mean(), waning[:, 48:].mean())

    def test_sampling_wraps_longitude_and_clamps_poles(self):
        texture = np.array([[0, 2], [4, 6]], dtype=np.float32)
        u = np.array([0, 1, .25, .25, -.25])
        v = np.array([0, 0, 1, .5, -1])
        np.testing.assert_allclose(_numpy.sample(texture, u, v), [1, 1, 4, 2, 2])

    def test_explicit_and_saved_locations_override_package(self):
        for config in ({"assets_dir": self.root}, {}):
            with patch.object(assets, "read_settings", return_value={"assets_dir": str(self.root / "other")}):
                directory = config.get("assets_dir", self.root / "other")
                with self.assertRaises(FileNotFoundError) as caught:
                    moon.render_image(self.date, offline=True, log=False, **config)
                self.assertIn(str(directory), str(caught.exception))
        with self.assertRaises(ValueError):
            moon.clear_assets(assets.BUNDLED_DIR)
        with self.assertRaises(ValueError):
            moon.setup_assets(assets.BUNDLED_DIR)

    def test_custom_map_and_elevation_selection(self):
        profile = assets.get_profile("4k", 16)
        Image.new("RGB", (64, 32), (180, 130, 120)).save(self.root / profile.color.name)
        Image.new("F", (32, 16)).save(self.root / profile.elevation.name)
        result = moon.render_moon(self.date, width=64, output=self.out, assets_dir=self.root,
                                  map_size="4k", elevation_size=16, offline=True, log=None)
        self.assertEqual((result.map_size, result.elevation_size), ("4k", "16"))
        with Image.open(self.out) as im:
            self.assertEqual(im.size, (64, 64))

    def test_failure_retains_json_and_previous_image(self):
        self.out.write_bytes(b"old image")
        for name in assets.MAP_NAMES:
            (self.root / name).write_bytes(b"not an image")
        with self.assertRaisesRegex(moon.RenderError, "NumPy"):
            moon.render_moon(self.date, output=self.out, assets_dir=self.root, offline=True, log=None)
        self.assertEqual(self.out.read_bytes(), b"old image")
        self.assertEqual(json.loads(self.out.with_suffix(".json").read_text())["timestamp_utc"], self.date)
        self.assertFalse(list(self.root.glob(".moon-phase-render-*")))

    def test_temporary_maps_removed_after_numpy_render_or_failure(self):
        for fail in (False, True):
            def populate(directory, **kwargs):
                directory = Path(directory)
                for name in assets.MAP_NAMES:
                    shutil.copyfile(assets.BUNDLED_DIR / name, directory / name)
                if fail:
                    (directory / assets.MAP_NAMES[0]).write_bytes(b"bad color map")
                return directory

            with self.subTest(fail=fail), patch.object(api, "setup_assets", side_effect=populate) as setup:
                if fail:
                    with self.assertRaises(moon.RenderError):
                        moon.render_image(self.date, width=32, temporary_maps=True, log=None)
                else:
                    image = moon.render_image(self.date, width=32, temporary_maps=True, log=None)
                    self.assertEqual(image.getpixel((16, 16))[3], 255)
                self.assertFalse(Path(setup.call_args.args[0]).exists())

    def test_invalid_staged_numpy_png_does_not_replace_target(self):
        self.out.write_bytes(b"previous")
        with patch.object(Image.Image, "save"), self.assertRaises(moon.RenderError):
            moon.render_moon(self.date, width=32, output=self.out, log=None)
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertFalse(list(self.root.glob(".moon-phase-render-*")))

    def test_invalid_options_and_states_are_rejected_before_io(self):
        state = moon.calculate_state(self.date)
        for kwargs in ({"backend": "invalid"}, {"backend": "numpy", "threads": 2},
                       {"backend": "numpy", "blender": "blender"}):
            with self.assertRaises(ValueError):
                moon.render_state(state, output=self.out, **kwargs)
        for kwargs in ({"state": {}}, {"state": state, "date": self.date},
                       {"width": 3}, {"offline": True, "temporary_maps": True}):
            with self.assertRaises(ValueError):
                moon.render_image(**kwargs)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_explicit_blender_options_are_legacy_opt_ins(self):
        with patch.object(api, "resolve_blender", return_value=None):
            for kwargs in ({"backend": "blender"}, {"blender": "/missing/blender"}, {"threads": 2}):
                with self.assertRaisesRegex(moon.RenderError, "Blender executable not found"):
                    moon.render_moon(self.date, output=self.out, log=False, **kwargs)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_large_map_limit_requires_verified_content_and_is_restored(self):
        path = self.root / "fixture.tif"
        Image.new("F", (32, 16)).save(path)
        data = path.read_bytes()
        asset = assets.Asset(path.name, "", len(data), hashlib.sha256(data).hexdigest())
        with patch.object(Image, "MAX_IMAGE_PIXELS", 100), \
                patch.dict(_numpy._LARGE_MAPS, {path.name: (asset, 32)}):
            with _numpy.open_map(path) as src:
                self.assertEqual(src.size, (32, 16))
                self.assertEqual(Image.MAX_IMAGE_PIXELS, 100)
            path.write_bytes(data[:-1] + b"X")
            with self.assertRaises(Image.DecompressionBombError), _numpy.open_map(path):
                pass
            self.assertEqual(Image.MAX_IMAGE_PIXELS, 100)

    def test_state_only_avoids_numpy_pillow_and_blender(self):
        code = ("import sys, moon_phase_render as m; m.calculate_state('2026-12-27'); "
                "assert all(name not in sys.modules for name in ('PIL', 'numpy', 'bpy'))")
        subprocess.run([sys.executable, "-c", code], check=True)


if __name__ == "__main__":
    unittest.main()
