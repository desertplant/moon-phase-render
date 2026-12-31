"""Public wheel, CLI and rendering contracts; no network or optional packages."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import moon_phase_render as moon


DATE = "2026-12-27T15:46:00Z"
SITE = (52.52, 13.405)


class RendererTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="moon test ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.image = self.root / "output" / "test.png"
        self.design = self.root / "design.toml"
        env = patch.dict(os.environ, {"MOON_PHASE_RENDER_ASSETS_DIR": "",
                                      "XDG_CONFIG_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_native_install(self):
        code = ("import sys, moon_phase_render as m; "
                "assert m.render_image('2027-12-27', width=32, offline=True).mode == 'RGBA'; "
                "assert not {'numpy','astronomy','bpy','moon_phase_render_rust'} & sys.modules.keys()")
        subprocess.run([sys.executable, "-c", code], check=True)

    def test_file_output_without_pillow(self):
        with patch.dict(sys.modules, {"PIL": None}):
            disk = moon.render_moon(DATE, width=64, offline=True, output=self.root / "disk.png")
            self.assertTrue(disk.image_path.is_file())
            scene = moon.render_scene(DATE, size=(320, 180), map_size="2k", offline=True, output=self.image)
            self.assertEqual(len(scene.rgba), 320 * 180 * 4)
            self.assertTrue(scene.state_path.is_file())
            self.assertTrue(self.image.is_file())
            with self.assertRaisesRegex(ImportError, "moon-phase-render"):
                _ = scene.image
            with self.assertRaisesRegex(ImportError, "moon-phase-render"):
                moon.render_image(DATE, offline=True)
        self.assertEqual(scene.image.size, scene.size)

    def test_date_location_and_invalid_input(self):
        state = moon.calculate_state(DATE)
        self.assertEqual(state, moon.calculate_state(datetime(2026, 12, 27, 15, 46, tzinfo=timezone.utc)))
        self.assertEqual(state, moon.calculate_state("2026-12-27T16:46:00+01:00"))
        self.assertEqual(moon.calculate_state("2027-12-27")["timestamp_utc"], "2027-12-27T12:00:00Z")
        local = moon.calculate_state(DATE, location=SITE)
        self.assertEqual(local["location"], list(SITE))
        self.assertEqual(local["schema_version"], 3)
        self.assertNotEqual(local["camera_up"], state["camera_up"])
        for args in (dict(date="2027-02-29"), dict(location=[91, 0]), dict(date=datetime.now())):
            with self.subTest(args=args), self.assertRaises(ValueError):
                moon.calculate_state(**args)

    def test_saved_disk_and_in_memory_replay(self):
        custom = self.root / "state" / "custom.json"
        result = moon.render_moon(DATE, location=SITE, width=129, output=self.image,
                                  state_output=custom, offline=True)
        self.assertEqual((result.backend, result.map_size, result.elevation_size), ("rust", "2k", "4"))
        self.assertEqual(result.state_path.resolve(), custom)
        self.assertEqual(json.loads(custom.read_text()), result.state)
        self.assertFalse(self.image.with_suffix(".json").exists())
        im = moon.render_image(state=result.state, width=129, offline=True)
        with Image.open(self.image) as disk:
            self.assertEqual(im.tobytes(), disk.tobytes())
        self.assertEqual(im.getpixel((0, 0))[3], 0)
        self.assertEqual(im.getpixel((64, 64))[3], 255)
        black = moon.render_image(state=result.state, width=129, transparent_background=False, offline=True)
        self.assertEqual(black.getpixel((0, 0)), (0, 0, 0, 255))
        self.assertEqual(black.tobytes(), Image.alpha_composite(Image.new("RGBA", im.size, "black"), im).tobytes())

    def test_replay_preserves_metadata_and_rejects_tampering(self):
        state = dict(moon.calculate_state(DATE), extra={"note": "reference"})
        result = moon.render_state(state, output=self.image, width=64, offline=True)
        self.assertEqual(json.loads(result.state_path.read_text()), state)
        before = self.image.read_bytes()
        for change in ({"illumination_fraction": -1}, {"camera_up": [0, 0, 0]}, {"schema_version": 4}):
            with self.assertRaises(ValueError):
                moon.render_state({**state, **change}, output=self.image, width=64, offline=True)
        self.assertEqual(self.image.read_bytes(), before)
        with self.assertRaises(ValueError):
            moon.render_image(DATE, state=state)

    def test_template_overrides_and_validation(self):
        moon.write_scene_config(self.design)
        with self.assertRaises(FileExistsError):
            moon.write_scene_config(self.design)
        cfg = moon.load_scene_config(self.design)
        self.assertEqual((cfg["scene"]["width"], cfg["scene"]["height"], cfg["moon"]["map_size"]),
                         (3200, 2000, "8k"))
        self.design.write_text('[scene]\nwidth=400\n[moon]\nmap_size="2k"\nelevation_size=4\n')
        cfg = moon.load_scene_config(self.design, size=(320, 180))
        self.assertEqual(cfg["scene"]["width"], 320)
        self.assertEqual(cfg["moon"]["elevation_size"], "4")
        for bad in ({"moon": {"diameter": -1}}, {"sky": {"colour": "red"}},
                    {"scene": {"width": 8193}}, {"moon": {"map_size": "unknown"}},
                    {"sky": {"style": "black"}, "constellations": {"highlight": True}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                moon.render_scene(config=bad, output=self.image, offline=True)
        self.assertFalse(self.image.exists())

    def test_scene_styles_replay_and_sidecar(self):
        cfg = {"moon": {"map_size": "2k", "diameter": .3, "tint": "#ff0000"}}
        for style in ("constellations", "labeled", "random", "black", "stars"):
            options = dict(config=cfg, sky=style, size=(480, 270), features=True, details=True,
                           highlight=style == "labeled", offline=True)
            result = moon.render_scene(DATE, location=SITE, output=self.image, **options)
            self.assertEqual(result.constellation, "Leo")
            self.assertEqual(result.image.mode, "RGB")
            self.assertEqual(result.image.getpixel((240, 135))[1:], (0, 0))
            with Image.open(self.image) as saved:
                self.assertEqual(result.image.tobytes(), saved.convert("RGB").tobytes())
            state = json.loads(result.state_path.read_text())
            self.assertEqual(state, result.state)
            replay = moon.render_scene(state=state, **options)
            self.assertIsNone(replay.state_path)
            self.assertIsNone(replay.image_path)
            self.assertEqual(result.image.tobytes(), replay.image.tobytes())
        self.assertNotIn("scene", cfg)

    def test_collisions_and_invalid_options(self):
        for render in (moon.render_moon, moon.render_scene):
            with self.assertRaises(ValueError):
                render(DATE, output=self.image, state_output=self.image, offline=True)
            with self.assertRaises(ValueError):
                render(DATE, output=self.image, backend="numpy")
        with self.assertRaises(ValueError):
            moon.render_scene(DATE, state_output=self.image)
        with self.assertRaises(ValueError):
            moon.render_moon(DATE, width=2, output=self.image)
        with self.assertRaises(ValueError):
            moon.render_moon(DATE, temporary_maps=True, offline=True)
        self.assertFalse(self.image.exists())

    def test_cache_and_local_maps(self):
        cache = self.root / "maps"
        with self.assertRaises((ValueError, FileNotFoundError)):
            moon.render_scene(DATE, assets_dir=cache, offline=True, size=(320, 180))
        self.assertFalse(cache.exists())
        cache.mkdir()
        (cache / "other").write_bytes(b"keep")
        Image.new("RGB", (64, 32), "white").save(cache / "lroc_color_16bit_srgb_4k.tif")
        Image.new("F", (32, 16)).save(cache / "ldem_16.tif")
        result = moon.render_scene(DATE, map_size="4k", offline=True, size=(320, 180), assets_dir=cache)
        self.assertEqual(result.image.size, (320, 180))
        info = moon.cache_info(cache)
        self.assertFalse(info["profiles"]["4k"]["ready"])
        self.assertGreater(info["cached_bytes"], 0)
        self.assertEqual(moon.clear_assets(cache), info["cached_bytes"])
        self.assertEqual(list(cache.iterdir()), [cache / "other"])

    def test_cli_and_api_produce_identical_files(self):
        commands = [[sys.executable, "-m", "moon_phase_render"]]
        if os.environ.get("MOON_PHASE_RENDER_BINARY"):
            commands.append([os.environ["MOON_PHASE_RENDER_BINARY"]])
        saved = self.root / "state.json"
        moon.write_state(saved, moon.calculate_state(DATE, location=SITE))
        for command in commands:
            for scene in (False, True):
                args = ["scene", "--date", DATE, "--location", *map(str, SITE), "--sky", "labeled",
                        "--size", "480", "270", "--features", "--details", "--highlight", "--map-size", "2k"] \
                    if scene else ["--state", str(saved), "--width", "129"]
                result = subprocess.run([*command, *args, "--quiet", "--offline", "--output", str(self.image)],
                                        capture_output=True, check=True)
                self.assertEqual((result.stdout, result.stderr), (b"", b""))
                path = self.root / "api.png"
                if scene:
                    moon.render_scene(DATE, size=(480, 270), location=SITE, sky="labeled", features=True,
                                      details=True, highlight=True, map_size="2k", output=path, offline=True)
                else:
                    moon.render_moon(DATE, location=SITE, width=129, output=path, offline=True)
                self.assertEqual(path.read_bytes(), self.image.read_bytes())
                self.assertEqual(json.loads(path.with_suffix(".json").read_text()),
                                 json.loads(self.image.with_suffix(".json").read_text()))
                self.image.unlink()
                self.image.with_suffix(".json").unlink()
