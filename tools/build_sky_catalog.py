"""Rebuild the bundled star catalog from D3-Celestial; see Readme.md."""
import argparse
import gzip
import json
from pathlib import Path


def build(source):
    def features(name):
        return json.loads((source / name).read_bytes())["features"]

    stars = [[*f["geometry"]["coordinates"], f["properties"]["mag"], float(f["properties"]["bv"] or 0.6)]
             for f in features("stars.6.json")]
    lines = {}
    for feature in features("constellations.lines.json"):
        # Serpens comes in two parts.
        lines.setdefault(feature["id"], []).extend(feature["geometry"]["coordinates"])
    labels = [[f["id"], f["properties"]["name"], *f["geometry"]["coordinates"]]
              for f in features("constellations.json")]
    catalog = json.dumps([stars, lines, labels], separators=(",", ":")).encode()
    return gzip.compress(catalog, mtime=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory containing the original D3-Celestial JSON files")
    args = parser.parse_args()
    try:
        output = Path(__file__).resolve().parents[1] / "src/data/sky.json.gz"
        output.write_bytes(build(args.source))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Could not build star catalog: {error}\n")
    print(output)


if __name__ == "__main__":
    main()
