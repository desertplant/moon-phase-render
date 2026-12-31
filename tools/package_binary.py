"""Package and smoke-test a standalone release using only Python's standard library."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def smoke_test(folder, executable):
    # Absolute executable, unrelated working directory, and no runtimes/build tools
    # on PATH: all maps, fonts and catalogs must come from the packaged binary.
    with tempfile.TemporaryDirectory(prefix="moon runtime ") as work:
        work = Path(work)
        env = dict(os.environ, PATH="", MOON_PHASE_RENDER_ASSETS_DIR="",
                   XDG_CONFIG_HOME=str(work), XDG_CACHE_HOME=str(work))

        def run(*args):
            subprocess.run([str(folder / executable), *args], cwd=work, env=env,
                           check=True, timeout=120)

        run("--version")
        run("--date", "2026-12-27T15:46:00Z", "--offline", "--width", "64",
            "--output", "moon.png")
        run("scene", "--date", "2027-12-06", "--offline", "--map-size", "2k",
            "--size", "320", "180", "--sky", "labeled", "--features", "--details",
            "--output", "sky.png")
        for name, size in (("moon", (64, 64)), ("sky", (320, 180))):
            header = (work / f"{name}.png").read_bytes()[:24]
            if header[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", header[16:24]) != size:
                raise RuntimeError(f"Invalid {name} PNG")
            state = json.loads((work / f"{name}.json").read_text())
            if state["schema_version"] != 1 or not 0 <= state["illumination_fraction"] <= 1:
                raise RuntimeError(f"Invalid {name} state")


def package(binary, platform, output):
    binary = binary.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=True)
    windows = platform.startswith("windows-")
    executable = "moon-phase-render.exe" if windows else "moon-phase-render"
    suffix = ".zip" if windows else ".tar.gz"
    archive = output.resolve() / f"moon-phase-render-{platform}{suffix}"
    with tempfile.TemporaryDirectory(prefix="moon package ") as stage:
        stage = Path(stage)
        shutil.copy2(binary, stage / executable)
        shutil.copy2(ROOT / "src/data/README.md", stage / "DATA-CREDITS.md")
        for source in [ROOT / "LICENSE", ROOT / "Readme.md", *(ROOT / "src/data").glob("*.LICENSE")]:
            shutil.copy2(source, stage / source.name)
        files = sorted(stage.iterdir())
        if windows:
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                for file in files:
                    bundle.write(file, file.name)
        else:
            with tarfile.open(archive, "w:gz") as bundle:
                for file in files:
                    bundle.add(file, arcname=file.name)

    # Test the archive users download, not the original build directory.
    with tempfile.TemporaryDirectory(prefix="moon extracted ") as extracted:
        extracted = Path(extracted)
        if windows:
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(extracted)
        else:
            with tarfile.open(archive) as bundle:
                bundle.extractall(extracted, filter="data")
        smoke_test(extracted, executable)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n")
    print(f"Packaged and verified {archive}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--platform", required=True, choices=(
        "linux-x86_64", "linux-arm64", "macos-x86_64", "macos-arm64", "windows-x86_64"))
    parser.add_argument("--output", type=Path, default=ROOT / "packages")
    args = parser.parse_args()
    package(args.binary, args.platform, args.output)
