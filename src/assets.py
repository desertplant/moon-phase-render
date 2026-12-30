"""Download pinned NASA maps as needed and reuse verified cached files."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen

from .settings import format_command, read_settings
from .progress import Activity, report, resolve_log


@dataclass(frozen=True)
class Asset:
    """An exact source file, including its expected download size and digest."""

    name: str
    url: str
    size: int
    sha256: str


# Pin each map edition so upstream replacements cannot silently change renders.
NASA_BASE = "https://assets.science.nasa.gov/content/dam/science/cds/svs/a000000/a004700/a004720"


def _asset(name, size, digest):
    return Asset(name, f"{NASA_BASE}/{name}", size, digest)


COLOR_2K = _asset("lroc_color_2k.jpg", 457942,
                  "f7130a1822681fa7512d7dcfd40db8c10b9ba4f06777910348698260ed7a2170")
COLOR_4K = _asset("lroc_color_16bit_srgb_4k.tif", 61891324,
                  "9731fa8af425b6c2f88f277ecca82bf8c603f3743894f64ed7b25c5bfefa22ff")
COLOR_8K = _asset("lroc_color_16bit_srgb_8k.tif", 243289792,
                  "db7808e878b6a55eb409bb231eab8deb477f84b5c9d7396d76ff73e5d54992d9")
COLOR_16K = _asset("lroc_color_16bit_srgb_16k.tif", 953573340,
                   "b98fdc430a210018dbeb0da708af186b8e55bfe70d0275f1e901d92837999746")
HEIGHT_4 = _asset("ldem_4.tif", 4153352,
                  "330afa2556a86fd05ac6ba2f912f246600fdade35de2a0d90593d50d07b01b65")
HEIGHT_16 = _asset("ldem_16.tif", 66378634,
                   "1ea42bf44f7e9d694f79c3afa7145f97fbf06cc67372067d9fe73dce43bad796")

COLOR_FULL = _asset("lroc_color_16bit_srgb.tif", 2618490100,
                    "4be1ed002f72c2a96ab245af64cf8a84c560d5498a2a7e7e3b568d38e2833752")
HEIGHT_64 = _asset("ldem_64.tif", 1061775722,
                   "af55ea2ed9173d1744b98ac4205501bd0bb0dcfc6ac49a11473a411dc64afd90")
ELEVATIONS = {"4": HEIGHT_4, "16": HEIGHT_16, "64": HEIGHT_64}


@dataclass(frozen=True)
class MapProfile:
    """A color map and compatible signed, floating-point elevation map."""

    name: str
    color: Asset
    elevation: Asset
    elevation_size: str = "auto"

    @property
    def assets(self):
        return self.color, self.elevation

    @property
    def size(self):
        return sum(asset.size for asset in self.assets)


# Small output does not require the largest textures. These presets let callers
# choose download/detail independently of the final image's pixel dimensions.
PROFILES = {
    "2k": MapProfile("2k", COLOR_2K, HEIGHT_4, "4"),
    "4k": MapProfile("4k", COLOR_4K, HEIGHT_4, "4"),
    "8k": MapProfile("8k", COLOR_8K, HEIGHT_16, "16"),
    "16k": MapProfile("16k", COLOR_16K, HEIGHT_64, "64"),
    "full": MapProfile("full", COLOR_FULL, HEIGHT_64, "64"),
}
DEFAULT_MAP_SIZE = "2k"
BUNDLED_DIR = Path(__file__).resolve().with_name("data")
DEFAULT_ELEVATION_SIZE = "auto"
MAP_NAMES = tuple(asset.name for asset in PROFILES[DEFAULT_MAP_SIZE].assets)
DISK_RESERVE = 16 * 1024**2


def get_profile(map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE):
    if not isinstance(map_size, str) or map_size not in PROFILES:
        raise ValueError(f"map_size must be one of {', '.join(PROFILES)}")
    profile = PROFILES[map_size]
    if isinstance(elevation_size, int) and not isinstance(elevation_size, bool):
        elevation_size = str(elevation_size)
    if elevation_size == "auto":
        return profile
    if not isinstance(elevation_size, str) or elevation_size not in ELEVATIONS:
        raise ValueError("elevation_size must be auto, 4, 16 or 64 (pixels per degree)")
    return MapProfile(map_size, profile.color, ELEVATIONS[elevation_size], elevation_size)


def _all_assets():
    # Elevation files are shared between presets, so store/count them only once.
    return {asset.name: asset for profile in PROFILES.values() for asset in profile.assets}


def _partial_files(directory, names):
    # A process killed outside Python can leave an atomic-download fragment.
    # Recognize only our reserved names, never arbitrary files in the directory.
    return [path for name in names for path in directory.glob(f".{name}-*.part")
            if path.is_file() or path.is_symlink()]


CHUNK_SIZE = 1024 * 1024
ASSET_ENV = "MOON_PHASE_RENDER_ASSETS_DIR"


class AssetDownloadError(RuntimeError):
    """A map could not be downloaded or failed its integrity check."""


def default_cache_dir():
    """Use the platform's user cache without writing into an installed package."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "moon-phase-render" / "maps"


def _configured_dir(assets_dir):
    return assets_dir if assets_dir is not None else os.environ.get(ASSET_ENV) or read_settings().get("assets_dir")


def asset_directory(assets_dir=None):
    """Resolve the writable cache, never the default package resources."""
    return Path(_configured_dir(assets_dir) or default_cache_dir()).expanduser().resolve()


def use_bundled_maps(assets_dir, profile):
    """The compressed 2K pair is read-only. Explicit map locations still win."""
    return profile.assets == (COLOR_2K, HEIGHT_4) and _configured_dir(assets_dir) is None


def default_output_dir():
    return Path.cwd() / "renders"


def resolve_assets_dir(assets_dir=None, *, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE):
    """Check local file presence only; this function never opens a network URL."""
    directory = asset_directory(assets_dir)
    profile = get_profile(map_size, elevation_size)
    missing = [asset.name for asset in profile.assets if not (directory / asset.name).is_file()]
    if missing:
        command = format_command(["moon-phase-render", "setup-assets", "--map-size", map_size, "--elevation-size", str(elevation_size), "--assets-dir", str(directory)])
        raise FileNotFoundError(
            f"Missing Moon maps in {directory}: {', '.join(missing)}. "
            f"Run {command}. No download was attempted during rendering."
        )
    return directory


def _valid_asset(path, asset, log=None):
    """Hash cached files before reusing them, including after an interrupted setup."""
    if not path.is_file() or path.stat().st_size != asset.size:
        return False
    digest = hashlib.sha256()
    with Activity(log, f"Verifying cached map {asset.name}") as progress:
        checked = 0
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(CHUNK_SIZE), b""):
                digest.update(block)
                checked += len(block)
                progress.advance(checked, asset.size)
    return digest.hexdigest() == asset.sha256


def _download(asset, directory, log):
    """Stream to a temporary file; replace the cache entry only after verification."""
    temporary = None
    try:
        # A unique temporary name allows independent setup processes to coexist.
        # Keeping it on the target filesystem makes the final rename atomic.
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=f".{asset.name}-", suffix=".part", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            request = Request(asset.url, headers={
                "User-Agent": "moon-phase-render/0.4.0", "Accept-Encoding": "identity",
            })
            digest = hashlib.sha256()
            received = 0
            with Activity(log, f"Downloading {asset.name} ({asset.size / 1024**2:.2f} MiB)") as progress:
                progress.message(f"Connecting to {asset.url} (network timeout: 60s)")
                with urlopen(request, timeout=60) as response:
                    advertised = response.headers.get("Content-Length")
                    if advertised is not None and int(advertised) != asset.size:
                        raise AssetDownloadError(f"Unexpected source size for {asset.name}; the source may have changed")
                    while block := response.read(CHUNK_SIZE):
                        received += len(block)
                        if received > asset.size:
                            raise AssetDownloadError(f"Download is larger than expected: {asset.name}")
                        handle.write(block)
                        digest.update(block)
                        progress.advance(received, asset.size, transfer=True)
                progress.message(f"Checking downloaded size and SHA-256: {asset.name}")
                if received != asset.size or digest.hexdigest() != asset.sha256:
                    raise AssetDownloadError(f"Integrity check failed for {asset.name}; rerun setup-assets")
        # A failed download never replaces a previously usable map.
        temporary.replace(directory / asset.name)
    except (OSError, URLError, ValueError) as exc:
        raise AssetDownloadError(f"Could not download {asset.name}: {exc}") from exc
    finally:
        # Also remove partial files on Ctrl+C; they must never look like maps.
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def setup_assets(assets_dir=None, *, map_size=DEFAULT_MAP_SIZE, elevation_size=DEFAULT_ELEVATION_SIZE, force=False, log=True):
    """Download one selected map set, reusing verified files shared by presets.

    Used by rendering and the optional setup-assets command. The smallest set
    is the default to keep storage bounded. Progress goes to stderr by default;
    pass log=None for silence or a text stream to redirect it.
    """
    if not isinstance(force, bool):
        raise ValueError("force must be a bool")
    profile = get_profile(map_size, elevation_size)
    log = resolve_log(log)
    directory = asset_directory(assets_dir)
    if directory == BUNDLED_DIR:
        raise ValueError("Cannot download maps into the bundled map directory")
    directory.mkdir(parents=True, exist_ok=True)
    report(log, f"Maps: {directory} (color {map_size}, elevation {profile.elevation_size}, {profile.size / 1024**2:.1f} MiB)")
    pending = [asset for asset in profile.assets
               if force or not _valid_asset(directory / asset.name, asset, log)]
    # Reserve room for all requested new files before downloading anything. This
    # is conservative during replacement, when an old file remains until verified.
    required = sum(asset.size for asset in pending) + DISK_RESERVE
    if pending and shutil.disk_usage(directory).free < required:
        raise AssetDownloadError(f"Not enough free space: need {required / 1024**2:.1f} MiB in {directory}")
    report(log, f"Maps to download: {len(pending)}/{len(profile.assets)} ({sum(asset.size for asset in pending) / 1024**2:.2f} MiB)")
    for asset in profile.assets:
        if asset not in pending:
            report(log, f"Ready: {asset.name} (cached, verified)")
            continue
        _download(asset, directory, log)
        report(log, f"Ready: {asset.name} (download verified)")
    return directory


def cache_info(assets_dir=None):
    """Report location, actual cached bytes and preset availability without hashing."""
    directory = asset_directory(assets_dir)
    cached = {name: (directory / name).stat().st_size
              for name in _all_assets() if (directory / name).is_file()}
    return {
        "directory": str(directory),
        "cached_bytes": sum(cached.values()),
        "partial_bytes": sum(0 if path.is_symlink() else path.stat().st_size
                             for path in _partial_files(directory, _all_assets())),
        "elevations": {name: {"download_bytes": asset.size, "ready": cached.get(asset.name) == asset.size}
                       for name, asset in ELEVATIONS.items()},
        "profiles": {name: {"download_bytes": profile.size,
                             "color_ready": cached.get(profile.color.name) == profile.color.size,
                             "ready": all(cached.get(asset.name) == asset.size for asset in profile.assets)}
                     for name, profile in PROFILES.items()},
    }


def clear_assets(assets_dir=None, *, map_size="all", elevation_size=DEFAULT_ELEVATION_SIZE):
    """Remove known map files only; preserve unrelated files and shared dependencies.

    "all" (the default) or None removes all presets. Selecting one preset keeps its elevation
    file if another cached preset still uses it. No directory tree is removed.
    """
    directory = asset_directory(assets_dir)
    if directory == BUNDLED_DIR:
        raise ValueError("Cannot clear bundled maps")
    known = _all_assets()
    if map_size is None or map_size == "all":
        selected = set(known)
        protected = set()
    else:
        profile = get_profile(map_size, elevation_size)
        selected = {asset.name for asset in profile.assets}
        # Another color set may use an explicitly chosen elevation size. Keep
        # shared height files conservatively; clear-assets without a set removes all.
        protected = {asset.name for asset in ELEVATIONS.values()} if any(
            name != map_size and other.color.name not in selected
            and (directory / other.color.name).is_file() for name, other in PROFILES.items()
        ) else set()
        protected.update(other.elevation.name for name, other in PROFILES.items()
                         if name != map_size and (directory / other.color.name).is_file())
    removed = 0
    names = selected - protected
    paths = [directory / name for name in names] + _partial_files(directory, names)
    for path in paths:
        if path.is_file() or path.is_symlink():
            # Unlink a symlink itself, never follow it to delete an external map.
            removed += 0 if path.is_symlink() else path.stat().st_size
            path.unlink()
    try:
        directory.rmdir()  # Succeeds only when empty; never delete user content.
    except OSError:
        pass
    return removed
