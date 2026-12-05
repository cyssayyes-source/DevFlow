"""Create an additional immutable release inventory, never overwrite one."""

import argparse
import json
import re

from .check import check_released_baselines, check_schema_references, public_contract_paths
from .migrations import fingerprint
from .validation import ROOT, read_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", help="New baseline name, e.g. 1.0.0")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.release):
        parser.error("Release must have three numeric components")
    check_schema_references()
    directory = ROOT / "baselines"
    if directory.exists() and list(directory.glob("*.json")):
        check_released_baselines(require_all=False)
    paths = public_contract_paths()
    baseline = {
        "format_version": 1,
        "release": args.release,
        "files": {path.relative_to(ROOT).as_posix(): fingerprint(read_json(path)) for path in paths},
    }
    directory.mkdir(exist_ok=True)
    with (directory / f"{args.release}.json").open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(baseline, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
