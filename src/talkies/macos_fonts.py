"""The bundled typefaces for the native macOS surfaces (the pill and the menu-bar menu).

The fonts ship in the package (src/talkies/web/fonts, SIL OFL 1.1). They are registered with
CoreText for this process only, once, straight from the package; nothing is installed and nothing
is fetched. If a font cannot be registered, every caller gets the system font instead.

AppKit and CoreText are imported inside the functions, so this module imports on any host.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent / "web" / "fonts"
FONT_FILES = ("AtkinsonHyperlegibleNext.ttf", "FunnelDisplay.ttf")
UI_FAMILY = "Atkinson Hyperlegible Next"
DISPLAY_FAMILY = "Funnel Display"
WEIGHT_AXIS = 0x77676874  # 'wght'
_ALREADY_REGISTERED = 105  # kCTFontManagerErrorAlreadyRegistered

# CSS weights to AppKit's NSFontWeight values, for the system font fallback.
_APPKIT_WEIGHTS = (
    (100, -0.8),
    (200, -0.6),
    (300, -0.4),
    (400, 0.0),
    (500, 0.23),
    (600, 0.3),
    (700, 0.4),
    (800, 0.56),
    (900, 0.62),
)

_lock = threading.Lock()
_registered: dict[str, bool] = {}


def appkit_weight(weight: float) -> float:
    """The NSFontWeight closest to a CSS weight (100..900), interpolated between the stops."""

    points = _APPKIT_WEIGHTS
    if weight <= points[0][0]:
        return points[0][1]
    for (low, low_value), (high, high_value) in zip(points, points[1:], strict=False):
        if weight <= high:
            return low_value + (high_value - low_value) * (weight - low) / (high - low)
    return points[-1][1]


def register_fonts(font_dir: Path | None = None) -> bool:
    """Register the bundled fonts for this process; True when the UI face is available.

    Safe to call from anywhere, any number of times: the work happens once per file.
    """

    folder = font_dir or FONT_DIR
    with _lock:
        for name in FONT_FILES:
            path = folder / name
            key = str(path)
            if key not in _registered:
                _registered[key] = _register(path)
        return _registered.get(str(folder / FONT_FILES[0]), False)


def _register(path: Path) -> bool:
    if not path.is_file():
        LOG.info("Bundled font missing: %s", path)
        return False
    try:
        import CoreText
        from Foundation import NSURL

        ok, error = CoreText.CTFontManagerRegisterFontsForURL(
            NSURL.fileURLWithPath_(str(path)), CoreText.kCTFontManagerScopeProcess, None
        )
        if ok:
            return True
        code = int(error.code()) if error is not None else 0
        if code == _ALREADY_REGISTERED:
            return True
        LOG.info("Could not register %s: %s", path.name, error)
    except Exception:
        LOG.info("Could not register %s", path.name, exc_info=True)
    return False


def ui_font(size: float, weight: float = 400, *, tabular: bool = False) -> Any:
    """Atkinson Hyperlegible Next at a size and CSS weight, else the system font."""

    return _font(UI_FAMILY, size, weight, tabular=tabular)


def display_font(size: float, weight: float = 600) -> Any:
    """Funnel Display, for the one big line of a page, else the system font."""

    return _font(DISPLAY_FAMILY, size, weight, tabular=False)


def _font(family: str, size: float, weight: float, *, tabular: bool) -> Any:
    from AppKit import NSFont

    font = None
    if register_fonts():
        try:
            font = _variable_font(family, size, weight, tabular=tabular)
        except Exception:
            LOG.debug("Could not make %s %s", family, weight, exc_info=True)
            font = None
    if font is None:
        if tabular:
            font = NSFont.monospacedDigitSystemFontOfSize_weight_(size, appkit_weight(weight))
        else:
            font = NSFont.systemFontOfSize_weight_(size, appkit_weight(weight))
    return font


def _variable_font(family: str, size: float, weight: float, *, tabular: bool) -> Any:
    from AppKit import (
        NSFont,
        NSFontDescriptor,
        NSFontFamilyAttribute,
        NSFontFeatureSelectorIdentifierKey,
        NSFontFeatureSettingsAttribute,
        NSFontFeatureTypeIdentifierKey,
        NSFontVariationAttribute,
    )

    attributes: dict[Any, Any] = {
        NSFontFamilyAttribute: family,
        NSFontVariationAttribute: {WEIGHT_AXIS: float(weight)},
    }
    if tabular:
        # Number Spacing (6): Monospaced Numbers (0), so a running clock does not jitter.
        attributes[NSFontFeatureSettingsAttribute] = [
            {NSFontFeatureTypeIdentifierKey: 6, NSFontFeatureSelectorIdentifierKey: 0}
        ]
    descriptor = NSFontDescriptor.fontDescriptorWithFontAttributes_(attributes)
    font = NSFont.fontWithDescriptor_size_(descriptor, size)
    if font is None or str(font.familyName()) != family:
        return None
    return font
