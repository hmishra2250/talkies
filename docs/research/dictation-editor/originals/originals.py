"""Verify the offline reading copies. Use --restore to retrieve missing PDFs."""

import argparse
import csv
import hashlib
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent


def verify(path, row):
    if path.stat().st_size != int(row["bytes"]):
        raise ValueError("size differs from the archived edition")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != row["sha256"]:
        raise ValueError("SHA-256 differs from the archived edition")


def restore(path, row):
    request = Request(row["url"], headers={"User-Agent": "Talkies-Research-Archive/1"})
    with tempfile.TemporaryDirectory(dir=HERE) as directory:
        temporary = Path(directory) / path.name
        with urlopen(request, timeout=60) as response, temporary.open("wb") as output:
            shutil.copyfileobj(response, output)
        verify(temporary, row)
        # A concurrent restore may have already installed the verified edition.
        try:
            path.hardlink_to(temporary)
        except FileExistsError:
            verify(path, row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore", action="store_true", help="retrieve missing reading copies")
    args = parser.parse_args()
    with (HERE / "sources.tsv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    verified = 0
    for row in rows:
        path = HERE / (row["id"] + ".pdf")
        try:
            if args.restore and not path.exists():
                restore(path, row)
            verify(path, row)
            verified += 1
        except (OSError, URLError, ValueError) as error:
            print(f"{path.name}: {error}", file=sys.stderr)
    print(f"{verified}/{len(rows)} archived PDFs verified.")
    return int(verified != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
