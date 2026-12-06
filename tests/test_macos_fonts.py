from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from talkies import macos_fonts


def test_the_bundled_fonts_ship_in_the_package() -> None:
    for name in macos_fonts.FONT_FILES:
        assert (macos_fonts.FONT_DIR / name).is_file()


def test_css_weights_map_to_appkit_weights() -> None:
    assert macos_fonts.appkit_weight(400) == 0.0
    assert macos_fonts.appkit_weight(600) == pytest.approx(0.3)
    assert 0.3 < macos_fonts.appkit_weight(650) < 0.4
    assert macos_fonts.appkit_weight(50) == -0.8
    assert macos_fonts.appkit_weight(1000) == 0.62


class _Error:
    def __init__(self, code: int) -> None:
        self._code = code

    def code(self) -> int:
        return self._code


def _fake_coretext(monkeypatch, results: list[tuple[bool, object]]) -> list[str]:
    registered: list[str] = []
    coretext = types.ModuleType("CoreText")
    coretext.kCTFontManagerScopeProcess = 1

    def register(url, scope, _error):
        assert scope == 1
        registered.append(url)
        return results.pop(0)

    coretext.CTFontManagerRegisterFontsForURL = register
    foundation = types.ModuleType("Foundation")
    foundation.NSURL = types.SimpleNamespace(fileURLWithPath_=lambda path: path)
    monkeypatch.setitem(sys.modules, "CoreText", coretext)
    monkeypatch.setitem(sys.modules, "Foundation", foundation)
    monkeypatch.setattr(macos_fonts, "_registered", {})
    return registered


def test_fonts_register_once_per_process(monkeypatch) -> None:
    registered = _fake_coretext(monkeypatch, [(True, None), (False, _Error(105))])

    assert macos_fonts.register_fonts() is True
    assert macos_fonts.register_fonts() is True
    assert [Path(url).name for url in registered] == list(macos_fonts.FONT_FILES)


def test_a_font_that_will_not_register_falls_back(monkeypatch, tmp_path) -> None:
    for name in macos_fonts.FONT_FILES:
        (tmp_path / name).write_bytes(b"not a font")
    _fake_coretext(monkeypatch, [(False, _Error(301)), (False, _Error(301))])

    assert macos_fonts.register_fonts(tmp_path) is False


def test_missing_fonts_and_missing_coretext_never_raise(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(macos_fonts, "_registered", {})
    assert macos_fonts.register_fonts(tmp_path) is False  # no files there
    monkeypatch.setitem(sys.modules, "CoreText", None)  # import fails
    monkeypatch.setattr(macos_fonts, "_registered", {})
    assert macos_fonts.register_fonts() is False


@pytest.mark.skipif(sys.platform != "darwin", reason="needs AppKit")
def test_ui_font_is_atkinson_at_the_weight_asked() -> None:
    pytest.importorskip("AppKit")
    font = macos_fonts.ui_font(11.5, 600, tabular=True)

    assert font.familyName() == macos_fonts.UI_FAMILY
    assert font.pointSize() == 11.5
    variation = font.fontDescriptor().objectForKey_("NSCTFontVariationAttribute")
    assert variation[macos_fonts.WEIGHT_AXIS] == 600
