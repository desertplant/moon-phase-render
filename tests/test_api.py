"""API boundary checks with real state validation and a mocked Blender process."""

from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from moon_phase_render import api, assets
from moon_phase_render.assets import MAP_NAMES
from moon_phase_render.lunar_state import build_state


def png_chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def png(width):
    return (b"\x89PNG\r\n\x1a\n"
            + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress((b"\0" * (1 + width * 4)) * width))
            + png_chunk(b"IEND", b""))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="moon api ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.maps = self.root / "surface maps"
        self.maps.mkdir()
        self.payloads = {name: name.encode() for name in MAP_NAMES}
        specs = tuple(assets.Asset(name, f"https://example.test/{name}", len(data),
                                  hashlib.sha256(data).hexdigest())
                      for name, data in self.payloads.items())
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.dict(assets.PROFILES, {"2k": assets.MapProfile("2k", *specs, "4")}))
        patches.enter_context(patch.dict(assets.ELEVATIONS, {"4": specs[1]}))
        patches.enter_context(patch.object(assets, "urlopen", side_effect=AssertionError("unexpected network")))
        for name, data in self.payloads.items():
            (self.maps / name).write_bytes(data)
        # A pure synthetic geometric state; no astronomy model or renderer runs.
        self.state = build_state("2023-01-28T00:00:00Z", (.00257, 0, 0),
                                 (0, 1, 0), 0, 90, 0, "synthetic API fixture")
        self.output = self.root / "render output" / "Moon image.png"

    def render(self, **options):
        options.setdefault("log", None)
        return api.render_state(self.state, backend="blender", output=self.output, assets_dir=self.maps, **options)

    def finish(self, command, **kwargs):
        target = Path(command[command.index("--output") + 1])
        width = int(command[command.index("--width") + 1])
        target.write_bytes(png(width))
        return subprocess.CompletedProcess(command, 0)

    def test_argument_transport_and_result_with_paths_containing_spaces(self):
        executable = "/local Blender/blender"
        sidecar = self.root / "state files" / "input.json"
        original = deepcopy(self.state)
        with patch.object(api, "resolve_blender", return_value=executable):
            with patch.object(api, "_run_blender", side_effect=self.finish) as run:
                result = self.render(width=640, threads=2, state_output=sidecar,
                                     transparent_background=False)
        command = run.call_args.args[0]
        self.assertEqual(command[:7], [executable, "-b", "--factory-startup",
                                      "--python-exit-code", "1", "-t", "2"])
        for flag, value in (("--state", sidecar), ("--assets-dir", self.maps),
                            ("-P", api.RENDER_SCRIPT)):
            transported = Path(command[command.index(flag)+1])
            self.assertTrue(transported.is_absolute())
            self.assertEqual(transported.resolve(), value.resolve())
        self.assertEqual(command[-2:], ["--transparent-background", "false"])
        self.assertIsInstance(command, list)
        self.assertEqual(result.image_path, self.output)
        self.assertEqual(result.state_path, sidecar)
        self.assertEqual(json.loads(sidecar.read_text()), self.state)
        self.assertEqual(self.state, original)
        self.assertIsNot(result.state, self.state)
        self.assertGreaterEqual(result.elapsed_seconds, 0)
        self.assertEqual(sorted(self.output.parent.iterdir()), [self.output])
        kwargs = dict(run.call_args.kwargs)
        environment = kwargs.pop("env")
        self.assertNotIn("VIRTUAL_ENV", environment)
        self.assertEqual(kwargs, {"log": None})

    def test_oiio_debug_default_preserves_caller_environment_and_opt_in(self):
        for debug in (None, "1"):
            environment = {"PATH": "/caller/bin"}
            if debug is not None:
                environment["OPENIMAGEIO_DEBUG"] = debug
            with self.subTest(debug=debug), patch.dict(api.os.environ, environment, clear=True):
                with patch.object(api, "resolve_blender", return_value="/local/blender"):
                    with patch.object(api, "_run_blender", side_effect=self.finish) as run:
                        self.render()
                self.assertEqual(run.call_args.kwargs["env"],
                                 dict(environment, OPENIMAGEIO_DEBUG=debug or "0"))
                self.assertEqual(dict(api.os.environ), environment)

    def test_blender_uses_its_own_python_with_or_without_activation(self):
        active = self.root / "active environment"
        current = self.root / "current environment"
        for activated in (False, True):
            environment = {
                "PATH": os.pathsep.join([str(active / "bin"), str(current / "bin"),
                                         str(current / "Scripts"), "/usr/bin", ""]),
                "KEEP_ME": "unchanged",
            }
            if activated:
                environment["VIRTUAL_ENV"] = str(active)
            with self.subTest(activated=activated), patch.dict(api.os.environ, environment, clear=True):
                with patch.object(api.sys, "prefix", str(current)), patch.object(api.sys, "base_prefix", "/usr"):
                    with patch.object(api, "resolve_blender", return_value="/usr/bin/blender"):
                        with patch.object(api, "_run_blender", side_effect=self.finish) as run:
                            self.render()
                child = run.call_args.kwargs["env"]
                expected_path = ["/usr/bin", ""]
                if not activated:
                    expected_path.insert(0, str(active / "bin"))
                self.assertEqual(child["PATH"], os.pathsep.join(expected_path))
                self.assertNotIn("VIRTUAL_ENV", child)
                self.assertEqual(child["KEEP_ME"], "unchanged")
                self.assertEqual(dict(api.os.environ), environment)

    def test_render_moon_accepts_aware_datetime_and_returns_saved_state(self):
        instant = datetime(2023, 1, 28, tzinfo=timezone.utc)
        with patch.object(api, "calculate_state", return_value=self.state) as calculate:
            with patch.object(api, "resolve_blender", return_value="/local/blender"):
                with patch.object(api, "_run_blender", side_effect=self.finish):
                    result = api.render_moon(date=instant, backend="blender", output=self.output, assets_dir=self.maps)
        calculate.assert_called_once_with(date=instant, location=None)
        self.assertEqual(result.state, self.state)

    def test_documented_offline_api_example_uses_setup_directory_without_network(self):
        log = io.StringIO()
        maps = assets.setup_assets(self.maps, log=log)
        with patch.object(api, "calculate_state", return_value=self.state):
            with patch.object(api, "resolve_blender", return_value="/local/blender"):
                with patch.object(api, "_run_blender", side_effect=self.finish):
                    result = api.render_moon(date="2024-02-13T00:00:00Z", assets_dir=maps,
                                             offline=True, width=1024, threads=2,
                                             output=self.output, log=log)
        self.assertEqual(result.image_path.read_bytes(), png(1024))
        for stage in ("Calculating Moon", "Offline: checking local maps", "Local maps ready",
                      "Starting Blender", "Validating PNG", "Image ready"):
            self.assertIn(stage, log.getvalue())

    def test_progress_defaults_to_current_stderr_and_can_be_silenced(self):
        for log in (True, None, False):
            captured = io.StringIO()
            options = {} if log is True else {"log": log}
            with self.subTest(log=log), patch.object(sys, "stderr", captured):
                with patch.object(api, "resolve_blender", return_value="/local/blender"):
                    with patch.object(api, "_run_blender", side_effect=self.finish):
                        api.render_state(self.state, backend="blender", output=self.output, assets_dir=self.maps, **options)
            self.assertEqual(bool(captured.getvalue()), log is True)

    def test_render_moon_elapsed_time_includes_astronomy_calculation(self):
        rendered = api.RenderResult(self.output, self.output.with_suffix(".json"), self.state, 4)
        with patch.object(api.time, "monotonic", return_value=10) as clock:
            def calculate(**options):
                clock.return_value = 13
                return self.state

            def render(*args, **options):
                clock.return_value = 17
                return rendered

            with patch.object(api, "calculate_state", side_effect=calculate):
                with patch.object(api, "render_state", side_effect=render):
                    result = api.render_moon(date="2024-02-13", log=None)
        self.assertEqual(result.elapsed_seconds, 7)
        self.assertEqual(rendered.elapsed_seconds, 4)
        self.assertEqual(result.image_path, rendered.image_path)

    def test_repeated_renders_overwrite_dated_image_and_sidecar(self):
        expected = self.root / "renders" / "moon-20230128T000000Z-512.png"
        with patch.object(api, "default_output_dir", return_value=expected.parent):
            with patch.object(api, "resolve_blender", return_value="/local/blender"):
                with patch.object(api, "_run_blender", side_effect=self.finish):
                    first = api.render_state(self.state, backend="blender", assets_dir=self.maps)
                    first.image_path.write_bytes(b"old image")
                    first.state_path.write_text("old state")
                    second = api.render_state(self.state, backend="blender", assets_dir=self.maps)
        self.assertEqual(second.image_path, expected)
        self.assertEqual(expected.read_bytes(), png(512))
        self.assertEqual(json.loads(second.state_path.read_text()), self.state)

    def test_failure_retains_state_and_preserves_existing_image(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"existing image")
        failure = subprocess.CalledProcessError(7, ["blender"], output="renderer diagnostic")
        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(api, "_run_blender", side_effect=failure):
                with self.assertRaisesRegex(api.RenderError, "code 7") as caught:
                    self.render()
        self.assertIn("renderer diagnostic", str(caught.exception))
        self.assertEqual(self.output.read_bytes(), b"existing image")
        self.assertEqual(json.loads(self.output.with_suffix(".json").read_text()), self.state)
        self.assertFalse(list(self.output.parent.glob(".moon-phase-render-*")))

    def test_success_without_new_png_does_not_accept_stale_target(self):
        self.output.parent.mkdir()
        self.output.write_bytes(png(512))
        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(api, "_run_blender", return_value=subprocess.CompletedProcess([], 0)):
                with self.assertRaises(api.RenderError):
                    self.render()
        self.assertEqual(self.output.read_bytes(), png(512))

    def test_wrong_size_or_truncated_png_is_rejected(self):
        for data in (png(320), png(512)[:-12], b"not an image"):
            def finish(command, **kwargs):
                Path(command[command.index("--output")+1]).write_bytes(data)
            with self.subTest(data_length=len(data)):
                with patch.object(api, "resolve_blender", return_value="/local/blender"):
                    with patch.object(api, "_run_blender", side_effect=finish):
                        with self.assertRaises(api.RenderError):
                            self.render()
                self.assertFalse(self.output.exists())

    def test_incomplete_or_corrupt_png_never_replaces_existing_image(self):
        width = 4
        signature = b"\x89PNG\r\n\x1a\n"
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0))
        end = png_chunk(b"IEND", b"")
        raw = bytes((1 + width * 4) * width)
        compressed = zlib.compress(raw)
        image = png_chunk(b"IDAT", compressed)
        bad_crc = image[:-1] + bytes([image[-1] ^ 1])
        malformed = {
            "no image data": header + end,
            "empty image data": header + png_chunk(b"IDAT", b"") + end,
            "bad checksum": header + bad_crc + end,
            "invalid zlib data": header + png_chunk(b"IDAT", b"invalid") + end,
            "truncated zlib data": header + png_chunk(b"IDAT", compressed[:-2]) + end,
            "missing pixels": header + png_chunk(b"IDAT", zlib.compress(raw[:-1])) + end,
            "extra pixels": header + png_chunk(b"IDAT", zlib.compress(raw + b"\0")) + end,
            "invalid filter": header + png_chunk(b"IDAT", zlib.compress(b"\5" + raw[1:])) + end,
            "extra zlib stream": header + png_chunk(b"IDAT", compressed + zlib.compress(b"")) + end,
            "separated image chunks": (header + png_chunk(b"IDAT", compressed[:5])
                                       + png_chunk(b"tEXt", b"note\0metadata")
                                       + png_chunk(b"IDAT", compressed[5:]) + end),
            "duplicate header": header + header + image + end,
            "misplaced header": image + header + end,
            "unsupported critical chunk": header + png_chunk(b"ABCD", b"") + image + end,
            "missing end": header + image,
            "trailing data": header + image + end + b"trailing",
            "interlaced format": (png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 1))
                                  + image + end),
        }
        self.output.parent.mkdir()
        original = png(width)
        self.output.write_bytes(original)
        for reason, data in malformed.items():
            def finish(command, **kwargs):
                Path(command[command.index("--output") + 1]).write_bytes(signature + data)

            with self.subTest(reason=reason), patch.object(api, "resolve_blender", return_value="/local/blender"):
                with patch.object(api, "_run_blender", side_effect=finish):
                    with self.assertRaises(api.RenderError):
                        self.render(width=width)
            self.assertEqual(self.output.read_bytes(), original)
            self.assertFalse(list(self.output.parent.glob(".moon-phase-render-*")))

    def test_valid_png_with_metadata_and_split_image_chunks_is_accepted(self):
        width = 4
        compressed = zlib.compress(bytes((1 + width * 4) * width))
        data = (b"\x89PNG\r\n\x1a\n"
                + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0))
                + png_chunk(b"tEXt", b"note\0metadata")
                + png_chunk(b"IDAT", compressed[:5])
                + png_chunk(b"IDAT", b"")
                + png_chunk(b"IDAT", compressed[5:])
                + png_chunk(b"IEND", b""))

        def finish(command, **kwargs):
            Path(command[command.index("--output") + 1]).write_bytes(data)

        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(api, "_run_blender", side_effect=finish):
                result = self.render(width=width)
        self.assertEqual(result.image_path.read_bytes(), data)

    def test_png_validation_streams_highly_compressed_image_in_bounded_blocks(self):
        class Reader(io.BytesIO):
            def read(self, size=-1):
                if not 0 <= size <= 64 * 1024:
                    raise AssertionError(f"Unbounded PNG read: {size}")
                return super().read(size)

        # A few compressed KiB expand into four MiB of complete scanlines.
        api._validate_png_stream(Reader(png(1024)), 1024)

    def test_failed_or_interrupted_state_write_preserves_previous_json(self):
        destination = self.root / "state.json"
        previous = '{"previous": true}\n'
        for state, error in (({"bad": float("nan")}, ValueError), ({"bad": object()}, TypeError)):
            destination.write_text(previous)
            with self.subTest(error=error), self.assertRaises(error):
                api.write_state(destination, state)
            self.assertEqual(destination.read_text(), previous)
            self.assertFalse(list(self.root.glob(".moon-phase-render-state-*")))

        def interrupted_dump(state, handle, **kwargs):
            handle.write('{"partial":')
            raise KeyboardInterrupt

        with patch.object(api.json, "dump", side_effect=interrupted_dump):
            with self.assertRaises(KeyboardInterrupt):
                api.write_state(destination, self.state)
        self.assertEqual(destination.read_text(), previous)
        self.assertFalse(list(self.root.glob(".moon-phase-render-state-*")))

    def test_state_replace_failure_preserves_previous_json_and_removes_temporary(self):
        destination = self.root / "state.json"
        previous = '{"previous": true}\n'
        destination.write_text(previous)
        with patch.object(api.Path, "replace", side_effect=OSError("replacement failed")):
            with self.assertRaisesRegex(OSError, "replacement failed"):
                api.write_state(destination, self.state)
        self.assertEqual(destination.read_text(), previous)
        self.assertFalse(list(self.root.glob(".moon-phase-render-state-*")))

    def test_invalid_options_fail_before_sidecar_or_child_creation(self):
        for options in ({"width": True}, {"width": 3}, {"width": 65537}, {"width": 512.0},
                        {"threads": 0}, {"threads": False}, {"transparent_background": "false"},
                        {"state_output": self.output}, {"offline": "false"},
                        {"offline": True, "temporary_maps": True}, {"log": "not a stream"}):
            with self.subTest(options=options), patch.object(api, "_run_blender") as run:
                with self.assertRaises(ValueError):
                    self.render(**options)
                run.assert_not_called()
                self.assertFalse(self.output.with_suffix(".json").exists())

    def test_missing_assets_or_blender_never_starts_child(self):
        with patch.object(api, "_run_blender") as run:
            with patch.object(api, "resolve_blender", return_value="/local/blender"):
                with self.assertRaisesRegex(FileNotFoundError, "setup-assets"):
                    api.render_state(self.state, backend="blender", output=self.output, assets_dir=self.root / "missing", offline=True)
            with patch.object(api, "resolve_blender", return_value=None):
                with self.assertRaisesRegex(api.RenderError, "Blender executable not found"):
                    self.render()
        run.assert_not_called()
        self.assertFalse(self.output.with_suffix(".json").exists())

    def test_invalid_saved_state_is_rejected_before_rendering(self):
        self.state["earth_direction"] = [0, 0, 0]
        with patch.object(api, "_run_blender") as run:
            with self.assertRaises(ValueError):
                self.render()
        run.assert_not_called()

    def test_map_size_is_independent_of_image_width(self):
        for asset in api.get_profile("8k").assets:
            (self.maps / asset.name).touch()
        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(api, "_run_blender", side_effect=self.finish) as run:
                result = self.render(width=640, map_size="8k", offline=True)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--width") + 1], "640")
        self.assertEqual(command[command.index("--map-size") + 1], "8k")
        self.assertEqual(result.map_size, "8k")
        self.assertEqual(result.backend, "blender")

    def test_render_downloads_missing_maps_and_reuses_cache_without_network(self):
        def response(request, timeout):
            name = request.full_url.rsplit("/", 1)[-1]
            data = self.payloads[name]
            result = io.BytesIO(data)
            result.headers = {"Content-Length": str(len(data))}
            return result

        # Exercise default cache discovery, a partially populated cache and a
        # fully populated cache through the actual render/download boundary.
        directory = self.root / "new cache"
        with patch.object(assets, "default_cache_dir", return_value=directory):
            with patch.dict(os.environ, {}, clear=True), patch.object(assets, "read_settings", return_value={}):
                with patch.object(api, "resolve_blender", return_value="/local/blender"):
                    with patch.object(api, "_run_blender", side_effect=self.finish):
                        with patch.object(assets, "urlopen", side_effect=response) as fetch:
                            api.render_state(self.state, backend="blender", output=self.output)
                        self.assertEqual(fetch.call_count, 2)
                        (directory / MAP_NAMES[0]).unlink()
                        with patch.object(assets, "urlopen", side_effect=response) as fetch:
                            api.render_state(self.state, backend="blender", output=self.output)
                        self.assertEqual(fetch.call_count, 1)
                        api.render_state(self.state, backend="blender", output=self.output)
        for name, data in self.payloads.items():
            self.assertEqual((directory / name).read_bytes(), data)

    def test_download_failure_preserves_existing_image_and_never_starts_blender(self):
        (self.maps / MAP_NAMES[0]).unlink()
        self.output.parent.mkdir()
        self.output.write_bytes(b"existing image")
        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(assets, "urlopen", side_effect=OSError("connection lost")):
                with patch.object(api, "_run_blender") as run:
                    with self.assertRaisesRegex(assets.AssetDownloadError, "connection lost"):
                        self.render()
        run.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"existing image")
        self.assertFalse(list(self.maps.glob("*.part")))

    def test_offline_render_uses_local_maps_without_setup(self):
        with patch.object(api, "resolve_blender", return_value="/local/blender"):
            with patch.object(api, "setup_assets") as setup:
                with patch.object(api, "_run_blender", side_effect=self.finish):
                    self.render(offline=True)
        setup.assert_not_called()

    def test_temporary_downloads_are_removed_after_success_or_failure(self):
        for fail in (False, True):
            locations = []

            def setup(directory, **kwargs):
                directory = Path(directory)
                locations.append(directory)
                for name in MAP_NAMES:
                    (directory / name).write_bytes(b"temporary map")
                return directory

            def render(command, **kwargs):
                if fail:
                    raise subprocess.CalledProcessError(1, command)
                return self.finish(command, **kwargs)

            with self.subTest(fail=fail), patch.object(api, "setup_assets", side_effect=setup):
                with patch.object(api, "resolve_blender", return_value="/local/blender"):
                    with patch.object(api, "_run_blender", side_effect=render):
                        if fail:
                            with self.assertRaises(api.RenderError):
                                api.render_state(self.state, backend="blender", output=self.output, temporary_maps=True)
                        else:
                            api.render_state(self.state, backend="blender", output=self.output, temporary_maps=True)
            self.assertEqual(len(locations), 1)
            self.assertFalse(locations[0].exists())
            self.assertTrue(all((self.maps / name).exists() for name in MAP_NAMES))

    def test_temporary_mode_rejects_external_directory_and_checks_blender_first(self):
        with self.assertRaises(ValueError):
            self.render(temporary_maps=True)
        for temporary_maps in (False, True):
            with patch.object(api, "resolve_blender", return_value=None):
                with patch.object(api, "setup_assets") as setup:
                    with self.assertRaises(api.RenderError):
                        api.render_state(self.state, backend="blender", output=self.output, temporary_maps=temporary_maps)
            setup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
