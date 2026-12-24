"""Wispr Flow's reader, under the name it had before there were others (importers/wispr.py):
``python -m talkies.wispr`` and ``from talkies import wispr`` go on working, and are the same
module, so what is set on one is set on both."""

from __future__ import annotations

import sys

from .importers import wispr as _reader

if __name__ == "__main__":
    raise SystemExit(_reader.main())

sys.modules[__name__] = _reader
