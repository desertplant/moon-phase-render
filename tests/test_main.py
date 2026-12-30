"""Console behavior; astronomy/rendering transport is tested separately."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from moon_phase_render import RenderError, RenderResult
from moon_phase_render import cli


class MainTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="moon cli ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state = {"timestamp_utc": "2023-01-28T00:00:00Z"}
        self.stdout, self.stderr = io.StringIO(), io.StringIO()

    def invoke(self, arguments):
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            return cli.main(arguments)

    def test_state_only_prints_json_without_rendering(self):
        with patch.object(cli, "calculate_state", return_value=self.state) as calculate:
            with patch.object(cli, "render_moon") as render:
                self.assertEqual(self.invoke(["--state-only"]), 0)
        calculate.assert_called_once_with(date=None, location=None)
        render.assert_not_called()
        self.assertEqual(json.loads(self.stdout.getvalue()), self.state)

    def test_state_only_overwrites_requested_sidecar_and_forwards_date(self):
        path = self.root / "state.json"
        path.write_text("old state")
        date = "2023-01-28T01:00:00+01:00"
        with patch.object(cli, "calculate_state", return_value=self.state) as calculate:
            self.assertEqual(self.invoke(["--date", date, "--state-only",
                                          "--state-output", str(path)]), 0)
        calculate.assert_called_once_with(date=date, location=None)
        self.assertEqual(json.loads(path.read_text()), self.state)

    def test_render_defaults_and_stderr_progress(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1.25)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke([]), 0)
        render.assert_called_once_with(
            date=None, location=None, width=512, output=None, state_output=None, assets_dir=None,
            map_size="2k", elevation_size="auto", temporary_maps=False,
            offline=False, backend="numpy", blender=None, threads=None, transparent_background=True, log=self.stderr,
        )
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertIn(f"Image: {result.image_path}", self.stderr.getvalue())

    def test_render_options_are_forwarded_as_typed_values(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke([
                "--date", self.state["timestamp_utc"], "--width", "640", "--threads", "2",
                "--transparent-background", "FALSE", "--assets-dir", str(self.root / "maps"),
                "--output", str(result.image_path), "--state-output", str(result.state_path),
                "--blender", "/path with spaces/blender",
            ]), 0)
        options = render.call_args.kwargs
        self.assertEqual(options["width"], 640)
        self.assertEqual(options["threads"], 2)
        self.assertIs(options["transparent_background"], False)
        self.assertEqual(options["assets_dir"], self.root / "maps")
        self.assertEqual(options["output"], result.image_path)
        self.assertEqual(options["state_output"], result.state_path)
        self.assertEqual(options["blender"], "/path with spaces/blender")
        self.assertEqual(options["backend"], "blender")

    def test_location_is_forwarded_to_state_only_and_rendering(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke(["--location", "-33.87", "151.21"]), 0)
        self.assertEqual(render.call_args.kwargs["location"], [-33.87, 151.21])
        with patch.object(cli, "calculate_state", return_value=self.state) as calculate:
            self.assertEqual(self.invoke(["--location", "52.52", "13.405", "--state-only"]), 0)
        calculate.assert_called_once_with(date=None, location=[52.52, 13.405])
        for coords in (("91", "0"), ("0", "-181"), ("nan", "0"), ("0", "inf")):
            with self.subTest(coords=coords), patch.object(cli, "render_moon") as render:
                with self.assertRaises(SystemExit) as caught:
                    self.invoke(["--location", *coords])
                self.assertEqual(caught.exception.code, 2)
                render.assert_not_called()

    def test_explicit_backend(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        for backend in ("numpy", "blender"):
            with self.subTest(backend=backend), patch.object(cli, "render_moon", return_value=result) as render:
                self.assertEqual(self.invoke(["--backend", backend]), 0)
                self.assertEqual(render.call_args.kwargs["backend"], backend)

    def test_invalid_arguments_never_start_rendering(self):
        for args in (["--width", "3"], ["--threads", "0"], ["--backend", "other"],
                     ["--backend", "numpy", "--blender", "blender"], ["--backend", "numpy", "--threads", "1"],
                     ["--transparent-background", "yes"], ["--state-only", "--output", "x.png"],
                     ["--offline", "--temporary-maps"]):
            with self.subTest(args=args), patch.object(cli, "render_moon") as render:
                with self.assertRaises(SystemExit) as caught:
                    self.invoke(args)
                self.assertEqual(caught.exception.code, 2)
                render.assert_not_called()

    def test_render_error_is_reported_with_failure_status(self):
        with patch.object(cli, "render_moon", side_effect=RenderError("child failed")):
            self.assertEqual(self.invoke([]), 1)
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertIn("moon-phase-render: child failed", self.stderr.getvalue())

    def test_missing_dependency_is_reported_without_rendering(self):
        with patch.dict(sys.modules, {"astronomy": None}):
            with patch.object(cli, "render_moon") as render:
                self.assertEqual(self.invoke(["--state-only"]), 1)
        render.assert_not_called()
        self.assertIn("astronomy-engine", self.stderr.getvalue())
        self.assertIn("No network request was made", self.stderr.getvalue())

    def test_setup_command_forwards_directory_and_force(self):
        with patch.object(cli, "setup_assets", return_value=self.root) as setup:
            with patch.object(cli, "render_moon") as render:
                self.assertEqual(self.invoke(["setup-assets", "--assets-dir", str(self.root), "--force"]), 0)
        setup.assert_called_once_with(self.root, map_size="2k", elevation_size="auto", force=True, log=self.stderr)
        render.assert_not_called()
        self.assertIn(f"Maps: {self.root}", self.stderr.getvalue())

    def test_setup_failure_has_readable_error_and_failure_status(self):
        with patch.object(cli, "setup_assets", side_effect=RuntimeError("download failed")):
            self.assertEqual(self.invoke(["setup-assets"]), 1)
        self.assertIn("moon-phase-render: download failed", self.stderr.getvalue())

    def test_map_selection_is_consistent_across_commands(self):
        options = ["--assets-dir", str(self.root), "--map-size", "4K", "--elevation-size", "16"]
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        commands = (([], "render_moon", result),
                    (["setup-assets"], "setup_assets", self.root),
                    (["clear-assets"], "clear_assets", 0))
        for command, function, returned in commands:
            with self.subTest(command=command), patch.object(cli, function, return_value=returned) as action:
                self.assertEqual(self.invoke(command + options), 0)
            self.assertEqual(action.call_args.kwargs["map_size"], "4k")
            self.assertEqual(action.call_args.kwargs["elevation_size"], "16")

    def test_temporary_maps_and_map_size_are_forwarded(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke(["--map-size", "4k", "--width", "2048", "--temporary-maps"]), 0)
        self.assertEqual(render.call_args.kwargs["map_size"], "4k")
        self.assertEqual(render.call_args.kwargs["width"], 2048)
        self.assertIs(render.call_args.kwargs["temporary_maps"], True)

    def test_offline_is_forwarded(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke(["--offline", "--map-size", "8k"]), 0)
        self.assertIs(render.call_args.kwargs["offline"], True)
        self.assertEqual(render.call_args.kwargs["map_size"], "8k")

    def test_quiet_render_and_setup_hide_progress_but_preserve_errors(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        for arguments, function, returned in ((["--quiet"], "render_moon", result),
                                               (["setup-assets", "--quiet"], "setup_assets", self.root)):
            with self.subTest(arguments=arguments), patch.object(cli, function, return_value=returned) as action:
                self.assertEqual(self.invoke(arguments), 0)
                self.assertIsNone(action.call_args.kwargs["log"])
                self.assertEqual(self.stdout.getvalue(), "")
                self.assertEqual(self.stderr.getvalue(), "")
            with patch.object(cli, function, side_effect=RuntimeError("failure while quiet")):
                self.assertEqual(self.invoke(arguments), 1)
                self.assertIn("failure while quiet", self.stderr.getvalue())
            self.stderr.seek(0)
            self.stderr.truncate()

    def test_ctrl_c_reports_interruption_and_returns_130(self):
        for arguments, function in (([], "render_moon"), (["setup-assets"], "setup_assets")):
            with self.subTest(arguments=arguments), patch.object(cli, function, side_effect=KeyboardInterrupt):
                self.assertEqual(self.invoke(arguments), 130)
        self.assertIn("interrupted", self.stderr.getvalue())

    def test_clear_command_selects_maps_and_reports_removed_bytes(self):
        with patch.object(cli, "clear_assets", return_value=1024**2) as clear:
            self.assertEqual(self.invoke(["clear-assets", "--assets-dir", str(self.root), "--map-size", "4k"]), 0)
        clear.assert_called_once_with(self.root, map_size="4k", elevation_size="auto")
        self.assertIn("Removed 1.0 MiB", self.stdout.getvalue())

    def test_large_output_and_full_maps_are_accepted_independently(self):
        result = RenderResult(self.root / "moon.png", self.root / "moon.json", self.state, 1)
        with patch.object(cli, "render_moon", return_value=result) as render:
            self.assertEqual(self.invoke(["--width", "65536", "--map-size", "full",
                                          "--elevation-size", "64"]), 0)
        self.assertEqual(render.call_args.kwargs["width"], 65536)
        self.assertEqual(render.call_args.kwargs["map_size"], "full")
        self.assertEqual(render.call_args.kwargs["elevation_size"], "64")
        with self.assertRaises(SystemExit):
            self.invoke(["--width", "65537"])


if __name__ == "__main__":
    unittest.main()
