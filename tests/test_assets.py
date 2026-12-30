"""Small download fixtures: no network or full-size maps are needed here."""

import hashlib
import io
from itertools import count
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

from moon_phase_render import assets


class AssetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="moon download ")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve() / "maps"
        self.payloads = {assets.MAP_NAMES[0]: b"color fixture", assets.MAP_NAMES[1]: b"height fixture"}
        self.specs = tuple(assets.Asset(name, f"https://example.test/{name}", len(data),
                                       hashlib.sha256(data).hexdigest())
                           for name, data in self.payloads.items())
        manifest = patch.object(assets, "PROFILES", {"2k": assets.MapProfile("2k", *self.specs)})
        manifest.start()
        self.addCleanup(manifest.stop)

    def response(self, request, timeout):
        name = request.full_url.rsplit("/", 1)[-1]
        data = self.payloads[name]
        response = io.BytesIO(data)
        response.headers = {"Content-Length": str(len(data))}
        return response

    def test_setup_downloads_then_reuses_verified_maps_without_network(self):
        with patch.object(assets, "urlopen", side_effect=self.response) as fetch:
            self.assertEqual(assets.setup_assets(self.directory), self.directory)
        self.assertEqual(fetch.call_count, 2)
        for name, data in self.payloads.items():
            self.assertEqual((self.directory / name).read_bytes(), data)
        with patch.object(assets, "urlopen", side_effect=AssertionError("unexpected network")):
            assets.setup_assets(self.directory)
        self.assertEqual(assets.resolve_assets_dir(self.directory), self.directory)

    def test_force_downloads_even_when_cache_is_valid(self):
        with patch.object(assets, "urlopen", side_effect=self.response):
            assets.setup_assets(self.directory)
        with patch.object(assets, "urlopen", side_effect=self.response) as fetch:
            assets.setup_assets(self.directory, force=True)
        self.assertEqual(fetch.call_count, 2)

    def test_download_progress_and_cached_verification_are_visible(self):
        log = io.StringIO()
        # Tiny fixtures may finish within a single Windows clock tick.
        with patch("moon_phase_render.progress.time.monotonic", side_effect=count(step=.25)):
            with patch.object(assets, "urlopen", side_effect=self.response):
                assets.setup_assets(self.directory, log=log)
        for message in ("Maps to download: 2/2", "Connecting to", "Downloading", "[####################]",
                        "100.0%", "MiB/s", "ETA", "Checking downloaded size and SHA-256", "download verified"):
            self.assertIn(message, log.getvalue())
        log.seek(0)
        log.truncate()
        with patch.object(assets, "urlopen", side_effect=AssertionError("unexpected network")):
            assets.setup_assets(self.directory, log=log)
        for message in ("Verifying cached map", "Maps to download: 0/2", "cached, verified"):
            self.assertIn(message, log.getvalue())
        self.assertNotIn("Connecting", log.getvalue())

    def test_same_size_corruption_is_detected_and_repaired(self):
        with patch.object(assets, "urlopen", side_effect=self.response):
            assets.setup_assets(self.directory)
        first = self.specs[0]
        (self.directory / first.name).write_bytes(b"!" * first.size)
        with patch.object(assets, "urlopen", side_effect=self.response) as fetch:
            assets.setup_assets(self.directory)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual((self.directory / first.name).read_bytes(), self.payloads[first.name])

    def test_bad_length_truncation_and_checksum_leave_existing_file_untouched(self):
        self.directory.mkdir()
        first = self.specs[0]
        target = self.directory / first.name
        for payload, length in ((b"short", None), (b"!" * first.size, str(first.size)),
                                (b"extra" * first.size, None), (b"", "0")):
            target.write_bytes(b"previous map")
            response = io.BytesIO(payload)
            response.headers = {} if length is None else {"Content-Length": length}
            with self.subTest(payload=payload), patch.object(assets, "urlopen", return_value=response):
                with self.assertRaises(assets.AssetDownloadError):
                    assets.setup_assets(self.directory, force=True)
            self.assertEqual(target.read_bytes(), b"previous map")
            self.assertFalse(list(self.directory.glob("*.part")))

    def test_network_failure_cleans_partial_file(self):
        with patch.object(assets, "urlopen", side_effect=URLError("connection lost")):
            with self.assertRaisesRegex(assets.AssetDownloadError, "connection lost"):
                assets.setup_assets(self.directory)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_interruption_cleans_partial_file(self):
        response = io.BytesIO()
        response.headers = {}
        with patch.object(response, "read", side_effect=KeyboardInterrupt):
            with patch.object(assets, "urlopen", return_value=response):
                with self.assertRaises(KeyboardInterrupt):
                    assets.setup_assets(self.directory)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_render_discovery_never_downloads_and_gives_setup_command(self):
        with patch.object(assets, "urlopen") as fetch:
            with self.assertRaisesRegex(FileNotFoundError, "setup-assets"):
                assets.resolve_assets_dir(self.directory)
        fetch.assert_not_called()

    def test_explicit_directory_overrides_environment(self):
        configured = self.directory.parent / "configured"
        with patch.dict(os.environ, {assets.ASSET_ENV: str(configured)}):
            self.assertEqual(assets.asset_directory(self.directory), self.directory)
            self.assertEqual(assets.asset_directory(), configured)

    def test_platform_cache_paths(self):
        with patch.dict(os.environ, {"XDG_CACHE_HOME": "/custom-cache"}, clear=True):
            with patch.object(assets.sys, "platform", "linux"):
                self.assertEqual(assets.default_cache_dir(), Path("/custom-cache/moon-phase-render/maps"))
            with patch.object(assets.sys, "platform", "darwin"):
                with patch.object(assets.Path, "home", return_value=Path("/user")):
                    self.assertEqual(assets.default_cache_dir(),
                                     Path("/user/Library/Caches/moon-phase-render/maps"))

    def test_force_requires_boolean(self):
        with self.assertRaises(ValueError):
            assets.setup_assets(self.directory, force="false")

    def test_not_enough_disk_space_fails_before_download(self):
        from types import SimpleNamespace
        with patch.object(assets.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            with patch.object(assets, "urlopen") as fetch:
                with self.assertRaisesRegex(assets.AssetDownloadError, "Not enough free space"):
                    assets.setup_assets(self.directory)
        fetch.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_profile_selection_downloads_only_requested_files(self):
        data = b"larger color fixture"
        name = "different-color.tif"
        color = assets.Asset(name, f"https://example.test/{name}", len(data), hashlib.sha256(data).hexdigest())
        self.payloads[name] = data
        profiles = {**assets.PROFILES, "4k": assets.MapProfile("4k", color, self.specs[1])}
        with patch.object(assets, "PROFILES", profiles):
            with patch.object(assets, "urlopen", side_effect=self.response) as fetch:
                assets.setup_assets(self.directory, map_size="4k")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(set(p.name for p in self.directory.iterdir()), {name, self.specs[1].name})

    def test_clear_one_profile_preserves_shared_height_and_unrelated_files(self):
        self.directory.mkdir()
        extra_color = assets.Asset("other-color.tif", "https://example.test/other", 1, "unused")
        profiles = {**assets.PROFILES, "4k": assets.MapProfile("4k", extra_color, self.specs[1])}
        for asset in (*self.specs, extra_color):
            (self.directory / asset.name).write_bytes(b"map")
        unrelated = self.directory / "notes.txt"
        unrelated.write_text("keep this")
        with patch.object(assets, "PROFILES", profiles):
            self.assertEqual(assets.clear_assets(self.directory, map_size="2k"), 3)
            self.assertFalse((self.directory / self.specs[0].name).exists())
            self.assertTrue((self.directory / self.specs[1].name).exists())
            self.assertTrue((self.directory / extra_color.name).exists())
            assets.clear_assets(self.directory)
        self.assertEqual(list(self.directory.iterdir()), [unrelated])

    def test_clear_symlink_does_not_remove_external_file(self):
        self.directory.mkdir()
        original = self.directory.parent / "original.tif"
        original.write_bytes(b"user-owned map")
        try:
            (self.directory / self.specs[0].name).symlink_to(original)
        except OSError as exc:
            self.skipTest(f"Symlink creation is not available: {exc}")
        assets.clear_assets(self.directory)
        self.assertEqual(original.read_bytes(), b"user-owned map")

    def test_cache_info_is_read_only_and_counts_only_known_maps(self):
        info = assets.cache_info(self.directory)
        self.assertEqual(info["cached_bytes"], 0)
        self.assertFalse(self.directory.exists())
        with patch.object(assets, "urlopen", side_effect=self.response):
            assets.setup_assets(self.directory)
        (self.directory / "unrelated.txt").write_bytes(b"ignore")
        info = assets.cache_info(self.directory)
        self.assertEqual(info["cached_bytes"], sum(asset.size for asset in self.specs))
        self.assertTrue(info["profiles"]["2k"]["ready"])

    def test_invalid_profile_is_rejected_without_files_or_network(self):
        with patch.object(assets, "urlopen") as fetch:
            with self.assertRaises(ValueError):
                assets.setup_assets(self.directory, map_size="wrong")
        fetch.assert_not_called()
        self.assertFalse(self.directory.exists())

    def test_orphaned_download_is_reported_and_cleared_without_touching_other_files(self):
        self.directory.mkdir()
        fragment = self.directory / f".{self.specs[0].name}-interrupted.part"
        fragment.write_bytes(b"orphaned download")
        other = self.directory / ".unrelated.part"
        other.write_bytes(b"user file")
        self.assertEqual(assets.cache_info(self.directory)["partial_bytes"], len(b"orphaned download"))
        assets.clear_assets(self.directory)
        self.assertFalse(fragment.exists())
        self.assertEqual(other.read_bytes(), b"user file")

    def test_elevation_override_downloads_the_requested_height_only(self):
        data = b"higher resolution height"
        height = assets.Asset("ldem_64.tif", "https://example.test/ldem_64.tif", len(data),
                              hashlib.sha256(data).hexdigest())
        self.payloads[height.name] = data
        with patch.dict(assets.ELEVATIONS, {"64": height}):
            with patch.object(assets, "urlopen", side_effect=self.response):
                assets.setup_assets(self.directory, elevation_size="64")
        self.assertEqual(set(p.name for p in self.directory.iterdir()), {self.specs[0].name, height.name})


class MapRangeTests(unittest.TestCase):
    def test_full_color_and_all_global_elevation_resolutions_are_available(self):
        self.assertEqual(assets.get_profile("full").color.name, "lroc_color_16bit_srgb.tif")
        self.assertEqual(set(assets.ELEVATIONS), {"4", "16", "64"})
        self.assertEqual(assets.get_profile("16k").elevation, assets.HEIGHT_64)
        self.assertEqual(assets.get_profile("full").elevation, assets.HEIGHT_64)
        override = assets.get_profile("full", 4)
        self.assertEqual(override.color, assets.COLOR_FULL)
        self.assertEqual(override.elevation, assets.HEIGHT_4)
        for invalid in (True, "wrong"):
            with self.assertRaises(ValueError):
                assets.get_profile("full", invalid)


if __name__ == "__main__":
    unittest.main()
