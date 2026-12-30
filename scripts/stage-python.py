"""Stage a relocatable Python before installing wheels, trimming and signing it."""

import shutil
import sys
from pathlib import Path


def stage(source: Path, destination: Path) -> None:
    # uv's minor-version directory can itself be a symlink. Copying the link would
    # let every packaging operation modify the builder's shared Python installation.
    source = source.resolve(strict=True)
    if destination.resolve().is_relative_to(source):
        raise SystemExit("The staging directory must be outside the Python installation")
    shutil.copytree(source, destination, symlinks=True)
    root = destination.resolve(strict=True)
    for path in root.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(root):
            raise SystemExit(f"Python link points outside the staged copy: {path}")


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
