"""Talkies: private, local-first speech tools."""

import os
from pathlib import Path

__version__ = "0.1.0"

# Before anything imports huggingface_hub, which reads this once. Otherwise it fetches a list from
# its site once a day, for its own statistics, even when only looking for a model already on disk.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def build() -> str:
    """This build's identity: in a package, the version and the commit it was built from
    ("0.1.0+412.g1a2b3c4d5", written beside this file as BUILD by scripts/build-id.sh); in a
    checkout, the version."""

    try:
        built = Path(__file__).with_name("BUILD").read_text("utf-8").strip()
    except OSError:
        return __version__
    return built or __version__
