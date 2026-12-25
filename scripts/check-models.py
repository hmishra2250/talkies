"""Whether every model Talkies downloads is still published at the commit it is pinned to.

    python3 scripts/check-models.py

A pin protects from a changed model, not from one that is taken away: in December 2026 the history
of both ONNX Parakeet repositories was written anew, and a new Linux install found no speech model.
Run each week and before a release (.github/workflows). Asks huggingface.co; nothing is downloaded.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "src/talkies"
_NAMES = re.compile(r'"(?P<repo>[\w.-]+/[\w.-]+)"|"(?P<commit>[0-9a-f]{40})"')


def pins(source: Path = SOURCE) -> dict[str, list[str]]:
    """Each repository's commits as the code has them: the pinned one, then earlier ones."""

    found: dict[str, list[str]] = {}
    for path in sorted(source.glob("*.py")):
        repo = None
        for match in _NAMES.finditer(path.read_text(encoding="utf-8")):
            if match["repo"]:
                repo = match["repo"]
            elif repo is None:
                raise ValueError(f"{path.name}: no repository before the commit {match['commit']}")
            elif match["commit"] not in found.setdefault(repo, []):
                found[repo].append(match["commit"])
    return found


def published(repo: str, commit: str) -> bool:
    """Whether the repository still has that commit; an error of the network is raised."""

    address = f"https://huggingface.co/api/models/{repo}/revision/{commit}"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(address, timeout=30) as answer:
                return json.load(answer).get("sha") == commit
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 404):  # gone, or no longer for everybody
                return False
            if attempt == 3:
                raise
        except OSError:
            if attempt == 3:
                raise
        time.sleep(5 * (attempt + 1))
    raise AssertionError("not reached")


def main() -> int:
    gone = 0
    for repo, (pinned, *earlier) in pins().items():
        here = published(repo, pinned)
        gone += not here
        print(f"{'ok  ' if here else 'GONE'} {repo} {pinned[:10]}")
        for commit in earlier:
            print(f"       earlier {commit[:10]}: {'there' if published(repo, commit) else 'gone'}")
    if gone:
        print(f"\n{gone} pinned models can't be downloaded: pin a commit that is published")
    return 1 if gone else 0


if __name__ == "__main__":
    sys.exit(main())
