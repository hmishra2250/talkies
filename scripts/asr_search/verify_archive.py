"""Validate completed ASR evidence with its original source after later app merges."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REVISION = "f10e84261385932f87a0934e471d36e52fbccc1b"
CHECKS = {
    "offset": ("offset_score.py", "--check"),
    "search": ("validate.py",),
}


def export_snapshot(repo: Path, destination: Path) -> None:
    """Export the fixed commit, retaining access to pinned historical Git objects."""
    actual = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "--verify", REVISION + "^{commit}"], text=True
    ).strip()
    if actual != REVISION:
        raise ValueError("Original evidence commit is unavailable")
    archive = subprocess.check_output(["git", "-C", str(repo), "archive", REVISION])
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(destination, filter="data")
    gitdir = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"], text=True
    ).strip()
    (destination / ".git").write_text("gitdir: " + gitdir + "\n")


def verify(repo: Path, names: tuple[str, ...]) -> bool:
    # A sibling keeps the frozen scripts' experiments-directory resolution intact.
    # This export is not registered as a worktree and never changes the app checkout.
    with tempfile.TemporaryDirectory(prefix=".talkies-evidence-", dir=repo.parent) as temporary:
        snapshot = Path(temporary)
        export_snapshot(repo, snapshot)
        environment = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        for name in names:
            script, *arguments = CHECKS[name]
            result = subprocess.run(
                [sys.executable, "-B", str(snapshot / "scripts/asr_search" / script), *arguments],
                cwd=snapshot,
                env=environment,
                capture_output=True,
                check=False,
            )
            # Failures can mention private file paths. Keep subprocess output private.
            message = " archive validation passed"
            if result.returncode:
                message = " archive validation failed; local evidence may be missing or changed"
            print(name + message)
            if result.returncode:
                return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("offset", "search", "all"), default="all", nargs="?")
    args = parser.parse_args()
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[2]
    names = tuple(CHECKS) if args.check == "all" else (args.check,)
    return 0 if verify(repo, names) else 1


if __name__ == "__main__":
    raise SystemExit(main())
