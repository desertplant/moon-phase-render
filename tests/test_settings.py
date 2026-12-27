"""Portable settings and Windows discovery without requiring a Windows host."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from moon_phase_render import assets, settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="moon settings ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "config.ini"
        config = patch.object(settings, "config_path", return_value=self.path)
        config.start()
        self.addCleanup(config.stop)

    def test_saving_windows_path_and_cache_location_round_trips(self):
        executable = r"C:\Program Files\Blender Foundation\Blender 5.0\blender.exe"
        directory = self.root / "map cache"
        settings.save_settings(assets_dir=directory, blender=executable)
        saved = settings.read_settings()
        self.assertEqual(saved["blender"], executable)
        self.assertEqual(saved["assets_dir"], str(directory.resolve()))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(assets.asset_directory(), directory.resolve())

    def test_explicit_and_environment_paths_override_saved_settings(self):
        settings.save_settings(assets_dir=self.root / "configured")
        environment = self.root / "environment"
        explicit = self.root / "explicit"
        with patch.dict(os.environ, {assets.ASSET_ENV: str(environment)}):
            self.assertEqual(assets.asset_directory(), environment.resolve())
            self.assertEqual(assets.asset_directory(assets_dir=explicit), explicit.resolve())

    def test_reset_repairs_invalid_config_without_removing_maps(self):
        self.path.write_text("[invalid configuration")
        directory = self.root / "maps"
        directory.mkdir()
        marker = directory / "keep.txt"
        marker.write_text("maps stay")
        with self.assertRaises(ValueError):
            settings.read_settings()
        settings.save_settings(reset=True)
        self.assertEqual(settings.read_settings(), {})
        self.assertEqual(marker.read_text(), "maps stay")

    def test_windows_default_cache_uses_local_appdata(self):
        local = self.root / "Local AppData"
        with patch.object(assets.sys, "platform", "win32"):
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                self.assertEqual(assets.default_cache_dir(), local / "moon-phase-render" / "maps")

    def test_windows_blender_is_found_in_program_files_without_path_entry(self):
        foundation = self.root / "Blender Foundation"
        for version in ("4.3", "5.0"):
            directory = foundation / f"Blender {version}"
            directory.mkdir(parents=True)
            (directory / "blender.exe").touch()
        with patch.object(settings.sys, "platform", "win32"):
            with patch.dict(os.environ, {"ProgramFiles": str(self.root)}, clear=True):
                with patch.object(settings.shutil, "which", return_value=None):
                    result = settings.resolve_blender()
        self.assertEqual(result, str((foundation / "Blender 5.0" / "blender.exe").resolve()))

    def test_explicit_blender_overrides_saved_executable(self):
        settings.save_settings(blender="configured-blender")
        with patch.object(settings.shutil, "which", return_value="explicit-blender") as which:
            self.assertEqual(settings.resolve_blender(blender="chosen-blender"), "explicit-blender")
        which.assert_called_once_with("chosen-blender")


if __name__ == "__main__":
    unittest.main()
