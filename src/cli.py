"""Console commands for rendering with cached maps and managing assets."""

import argparse
import json
from pathlib import Path
import sys

from . import __version__
from .api import render_moon, select_backend, write_state
from .assets import (
    DEFAULT_ELEVATION_SIZE, DEFAULT_MAP_SIZE, ELEVATIONS, PROFILES,
    asset_directory, cache_info, clear_assets, setup_assets,
)
from .lunar_state import calculate_state, validate_location
from .limits import DEFAULT_WIDTH, MAX_WIDTH, MIN_WIDTH, validate_width
from .settings import config_path, read_settings, save_settings


def image_width(value):
    try:
        return validate_width(int(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _add_assets_dir(parser):
    parser.add_argument("--assets-dir", type=Path,
                        help="map directory; default: environment variable, saved setting or user cache")


def _add_map_options(parser, *, allow_all=False):
    choices = (*PROFILES, "all") if allow_all else tuple(PROFILES)
    default = "all" if allow_all else DEFAULT_MAP_SIZE
    help_text = ("remove one map set or all known maps (default: all)" if allow_all else
                 f"source map detail, independent of output size (default: {DEFAULT_MAP_SIZE})")
    parser.add_argument("--map-size", type=str.lower, choices=choices, default=default, help=help_text)
    parser.add_argument("--elevation-size", choices=(DEFAULT_ELEVATION_SIZE, *ELEVATIONS), default=DEFAULT_ELEVATION_SIZE,
                        help="elevation pixels per degree; auto pairs a suitable map with the color size")


def _setup_parser():
    parser = argparse.ArgumentParser(
        prog="moon-phase-render setup-assets",
        description="Download and verify a map set ahead of time; rendering also downloads maps as needed.",
    )
    _add_assets_dir(parser)
    _add_map_options(parser)
    parser.add_argument("--force", action="store_true", help="download again, including valid cached files")
    parser.add_argument("--quiet", action="store_true", help="hide progress; errors are still shown")
    return parser


def _render_parser():
    parser = argparse.ArgumentParser(
        prog="moon-phase-render", description="Render the Moon locally with NumPy, Rust or Blender.",
        epilog="Commands: setup-assets downloads maps; assets-info shows cache usage; clear-assets removes maps; config remembers locations.",
    )
    parser.add_argument("--version", action="version", version=f"moon-phase-render {__version__}")
    parser.add_argument("--date", help="ISO date (noon UTC) or timestamp with seconds (UTC if no timezone); default: now")
    parser.add_argument("--location", type=float, nargs=2, metavar=("LAT", "LON"),
                        help="latitude/longitude in degrees; sea-level observer, local zenith up")
    parser.add_argument("--width", type=image_width, default=DEFAULT_WIDTH,
                        help=f"square PNG side in pixels ({MIN_WIDTH}–{MAX_WIDTH}; default: {DEFAULT_WIDTH})")
    parser.add_argument("--transparent-background", type=str.lower, choices=("true", "false"), default="true",
                        help="false saves an opaque black background (default: true)")
    parser.add_argument("--output", type=Path, help="PNG path; default: renders/moon-DATE-WIDTH.png")
    _add_map_options(parser)
    storage = parser.add_mutually_exclusive_group()
    _add_assets_dir(storage)
    storage.add_argument("--temporary-maps", action="store_true",
                         help="download maps for this image, then remove them; leave the persistent cache untouched")
    parser.add_argument("--offline", action="store_true",
                        help="use local maps only; fail if missing; cannot be combined with --temporary-maps")
    parser.add_argument("--backend", type=str.lower, choices=("numpy", "rust", "blender"),
                        help="default: numpy; rust requires the native extension; blender requires Blender 5.x")
    parser.add_argument("--blender", help="Blender executable or path; implies --backend blender")
    parser.add_argument("--threads", type=positive_int, help="maximum Blender CPU threads; implies --backend blender")
    parser.add_argument("--state-only", action="store_true", help="print the astronomical state as JSON without rendering")
    parser.add_argument("--state-output", type=Path, help="JSON path; default: beside the rendered PNG")
    parser.add_argument("--quiet", action="store_true", help="hide progress and completion messages; errors are still shown")
    return parser


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Keep the everyday command short: rendering needs no subcommand.
    if arguments and arguments[0] == "config":
        parser = argparse.ArgumentParser(prog="moon-phase-render config")
        parser.add_argument("--assets-dir", type=Path, help="remember the map location")
        parser.add_argument("--blender", help="remember the Blender executable")
        parser.add_argument("--reset", action="store_true", help="remove saved settings; keep maps")
        args = parser.parse_args(arguments[1:])
        if args.reset and (args.assets_dir is not None or args.blender is not None):
            parser.error("--reset cannot be combined with settings")
        try:
            if args.reset or args.assets_dir is not None or args.blender is not None:
                values = save_settings(assets_dir=args.assets_dir, blender=args.blender, reset=args.reset)
            else:
                values = read_settings()
            print(f"Configuration: {config_path()}\nMaps: {asset_directory()}"
                  f"\nBlender: {values.get('blender', 'automatic detection')}")
            return 0
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"moon-phase-render: {exc}", file=sys.stderr)
            return 1

    if arguments and arguments[0] == "setup-assets":
        args = _setup_parser().parse_args(arguments[1:])
        try:
            directory = setup_assets(args.assets_dir, map_size=args.map_size, elevation_size=args.elevation_size,
                                     force=args.force, log=None if args.quiet else sys.stderr)
            if not args.quiet:
                print(f"Maps: {directory}", file=sys.stderr)
            return 0
        except KeyboardInterrupt:
            print("moon-phase-render: interrupted", file=sys.stderr)
            return 130
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"moon-phase-render: {exc}", file=sys.stderr)
            return 1

    if arguments and arguments[0] in ("assets-info", "clear-assets"):
        command = arguments[0]
        management = argparse.ArgumentParser(prog=f"moon-phase-render {command}")
        _add_assets_dir(management)
        if command == "clear-assets":
            _add_map_options(management, allow_all=True)
        args = management.parse_args(arguments[1:])
        try:
            if command == "assets-info":
                info = cache_info(args.assets_dir)
                print("The bundled 2k maps are separate from this writable cache.")
                print(f"Maps: {info['directory']}\nCached: {info['cached_bytes'] / 1024**2:.1f} MiB"
                      f"\nPartial downloads: {info['partial_bytes'] / 1024**2:.1f} MiB")
                for name, profile in info["profiles"].items():
                    status = "complete" if profile["ready"] else "incomplete"
                    color = "present" if profile["color_ready"] else "missing"
                    print(f"{name}: {profile['download_bytes'] / 1024**2:.1f} MiB (automatic set {status}; color {color})")
                for name, elevation in info["elevations"].items():
                    status = "present" if elevation["ready"] else "missing"
                    print(f"Elevation {name} px/degree: {elevation['download_bytes'] / 1024**2:.1f} MiB ({status})")
            else:
                removed = clear_assets(args.assets_dir, map_size=args.map_size, elevation_size=args.elevation_size)
                print(f"Removed {removed / 1024**2:.1f} MiB from {asset_directory(args.assets_dir)}")
            return 0
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"moon-phase-render: {exc}", file=sys.stderr)
            return 1

    parser = _render_parser()
    args = parser.parse_args(arguments)
    try:
        validate_location(args.location)
    except ValueError as exc:
        parser.error(str(exc))
    if args.offline and args.temporary_maps:
        parser.error("--offline cannot be combined with --temporary-maps")
    if args.state_only and (args.output is not None or args.temporary_maps):
        parser.error("--output and --temporary-maps are for rendering; use --state-output with --state-only")
    try:
        if args.state_only:
            options = {"backend": "rust"} if args.backend == "rust" else {}
            state = calculate_state(date=args.date, location=args.location, **options)
            if args.state_output:
                write_state(args.state_output, state)
            # Keep JSON alone on stdout so this mode can be piped into other apps.
            print(json.dumps(state, indent=2, allow_nan=False))
            return 0
        try:
            backend = select_backend(args.backend, args.blender, args.threads)
        except ValueError as exc:
            parser.error(str(exc))
        result = render_moon(
            date=args.date, location=args.location, width=args.width, output=args.output, state_output=args.state_output,
            assets_dir=args.assets_dir, map_size=args.map_size, elevation_size=args.elevation_size, temporary_maps=args.temporary_maps,
            offline=args.offline, backend=backend, blender=args.blender, threads=args.threads,
            transparent_background=args.transparent_background == "true", log=None if args.quiet else sys.stderr,
        )
        if not args.quiet:
            print(f"Image: {result.image_path}\nTotal wall time: {result.elapsed_seconds:.2f} s", file=sys.stderr)
        return 0
    except KeyboardInterrupt:
        print("moon-phase-render: interrupted", file=sys.stderr)
        return 130
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"moon-phase-render: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
