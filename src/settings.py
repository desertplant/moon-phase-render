"""Small per-user settings, independent of the repository and installed wheel."""

import configparser
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


def config_path():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "moon-phase-render" / "config.ini"


def read_settings():
    path = config_path()
    if not path.exists():
        return {}
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error) as exc:
        raise ValueError(f"Cannot read configuration {path}: {exc}. Use config --reset to remove it.") from exc
    if not parser.has_section("moon-phase-render"):
        return {}
    return {key: parser.get("moon-phase-render", key) for key in ("assets_dir", "blender")
            if parser.has_option("moon-phase-render", key)}


def save_settings(*, assets_dir=None, blender=None, reset=False):
    path = config_path()
    if reset:
        path.unlink(missing_ok=True)
        return {}
    values = read_settings()
    if assets_dir is not None:
        # ``resolve()`` canonicalizes Windows 8.3 path aliases (for example,
        # ``RUNNER~1``), which changes the value users passed and can make a
        # saved setting differ from the path used by the caller.  An absolute
        # path is sufficient here; preserve the spelling of the existing path.
        values["assets_dir"] = str(Path(assets_dir).expanduser().absolute())
    if blender is not None:
        values["blender"] = str(blender)
    if any(any(char in value for char in ("\n", "\r", "\0")) for value in values.values()):
        raise ValueError("Configuration paths cannot contain line breaks or null characters")
    parser = configparser.ConfigParser(interpolation=None)
    parser["moon-phase-render"] = values
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # Close before replacement so this also works with Windows file locking.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".config-", delete=False) as handle:
            temporary = Path(handle.name)
            parser.write(handle)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return values


def resolve_blender(blender=None):
    configured = blender or os.environ.get("MOON_PHASE_RENDER_BLENDER") or read_settings().get("blender")
    if configured:
        return shutil.which(str(configured))
    executable = shutil.which("blender")
    if executable is not None or sys.platform != "win32":
        return executable
    # Windows installers do not always put Blender on PATH. Prefer the newest
    # installed version in the standard installation directory.
    base = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
    candidates = [path for path in base.glob("Blender */blender.exe") if path.is_file()]
    if candidates:
        newest = max(candidates, key=lambda p: tuple(int(n) for n in re.findall(r"\d+", p.parent.name)))
        return str(newest.resolve())
    return None


def format_command(arguments):
    """Use quoting that can be pasted into the caller's platform shell."""
    return subprocess.list2cmdline(arguments) if sys.platform == "win32" else shlex.join(arguments)
