"""The Mac pill's chips for what is copied while talking (while_talking.py): "[1] client.py", in a
row above the pill, as it happens. A click on one leaves that copy out.

A window of its own in the pill's process, in the pill's glass, colours and type. It follows the
pill, is there only while something is recorded, and never takes the keyboard."""

from __future__ import annotations

from typing import Any

import Quartz
from AppKit import (
    NSAnimationContext,
    NSBackingStoreBuffered,
    NSColor,
    NSImageView,
    NSMakeRect,
    NSPanel,
    NSStatusWindowLevel,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)

from . import macos_fonts
from . import macos_overlay as pill
from .overlay import LIVE_KINDS
from .while_talking import DROP, chip_rows, marker

CHIP_H = 22.0
PAD = 9.0
GAP = 6.0  # between chips, between rows, and to the pill
PART_GAP = 5.0  # between a chip's number, name and cross
CROSS = 8.0
NAME_MAX = 150.0  # a longer name is cut in the middle: how it ends tells files apart
ROW_MAX = 460.0  # as wide as the pill gets
APPEAR_S = 0.12


class _ChipsView(NSView):
    """The chips' window; redrawn when the system changes between light and dark."""

    chips = None

    def viewDidChangeEffectiveAppearance(self):  # noqa: N802
        if self.chips is not None:
            self.chips.restyle()


class _Chip:
    """One copy: its number, where it is from, what was cut, and a cross."""

    def __init__(self, item: dict[str, Any], fonts: tuple[Any, Any], action_queue: Any) -> None:
        name, detail = str(item.get("text") or ""), str(item.get("detail") or "")
        number = marker(int(item.get("number") or 0))
        self.view = pill._layer_view(NSMakeRect(0, 0, CHIP_H, CHIP_H))
        self.glass = NSVisualEffectView.alloc().initWithFrame_(self.view.bounds())
        self.glass.setMaterial_(6)  # as the pill's, where there is no Liquid Glass
        self.glass.setBlendingMode_(0)
        self.glass.setState_(1)
        self.glass.setWantsLayer_(True)
        self.body = pill._layer_view(self.view.bounds())
        for layer in (self.glass.layer(), self.body.layer()):
            layer.setCornerRadius_(CHIP_H / 2)
            layer.setMasksToBounds_(True)
        self.body.layer().setBorderWidth_(0.5)
        self.number, self.name, self.detail = (
            pill._label(font) for font in (fonts[0], fonts[1], fonts[1])
        )
        self.number.setStringValue_(number)
        self.name.setStringValue_(name)
        self.name.setLineBreakMode_(5)  # NSLineBreakByTruncatingMiddle
        self.detail.setStringValue_(detail)
        self.cross = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, CROSS, CHIP_H))
        self.cross.setImageScaling_(2)  # as large as the symbol is
        target = pill._ActionTarget.alloc().initWithQueue_(action_queue)
        target.pending = f"{DROP}:{int(item.get('key') or 0)}"
        button = pill._ActionButton.alloc().initWithFrame_(self.view.bounds())
        button.setBordered_(False)
        button.setTitle_("")
        button.setTransparent_(True)
        button.setTarget_(target)
        button.setAction_("act:")
        button.setToolTip_("Leave this copy out")
        button.setAccessibilityLabel_(", ".join(filter(None, (f"Leave out {name}", detail))))
        self.target, self.button = target, button  # a button doesn't keep its target
        for view in (
            self.glass,
            self.body,
            self.number,
            self.name,
            self.detail,
            self.cross,
            button,
        ):
            self.view.addSubview_(view)
        self.width = self._lay_out(bool(detail))

    def _lay_out(self, detailed: bool) -> float:
        x = PAD
        for label, shown, most in (
            (self.number, True, 40.0),
            (self.name, True, NAME_MAX),
            (self.detail, detailed, 120.0),
        ):
            label.setHidden_(not shown)
            if not shown:
                continue
            width = min(most, pill._text_width(label))
            height = float(label.fittingSize().height)
            y = round((CHIP_H - height) / 2 * 2) / 2
            inset = pill.TEXT_INSET
            label.setFrame_(NSMakeRect(x - inset, y, width + 2 * inset, height))
            x += width + PART_GAP
        self.cross.setFrameOrigin_((x + 1, 0))
        width = float(round(x + 1 + CROSS + PAD))
        whole = NSMakeRect(0, 0, width, CHIP_H)
        for view in (self.view, self.glass, self.body, self.button):
            view.setFrame_(whole)
        return width

    def restyle(self, tokens: dict[str, Any], *, dark: bool, opaque: bool, contrast: bool) -> None:
        self.glass.setHidden_(opaque)
        layer = self.body.layer()
        layer.setBackgroundColor_(pill._cg(tokens["opaque"] if opaque else tokens["fill_top"]))
        # One line where the pill has two: the one that shows against what is behind it.
        edge = "edge_contrast" if contrast else "rim" if dark else "edge"
        layer.setBorderColor_(pill._cg(tokens[edge]))
        self.number.setTextColor_(pill._colour(tokens["mic"]))
        self.name.setTextColor_(pill._colour(tokens["ink"]))
        quiet = pill._colour(tokens["ink"], pill.QUIET_ALPHA)
        self.detail.setTextColor_(quiet)
        self.cross.setImage_(pill._symbol(("xmark",), 7.5, quiet))


class CopyChips:
    def __init__(
        self,
        action_queue: Any,
        *,
        appearance: str | None = None,
        reduce_transparency: bool | None = None,
        increase_contrast: bool | None = None,
    ) -> None:
        macos_fonts.register_fonts()
        self.queue = action_queue
        self.forced_appearance = appearance
        self.forced_transparency = reduce_transparency
        self.forced_contrast = increase_contrast
        self.fonts = (
            macos_fonts.ui_font(pill.TEXT_PT, pill.TEXT_WEIGHT),
            macos_fonts.ui_font(pill.TEXT_PT, pill.QUIET_WEIGHT),
        )
        self.items: list[dict[str, Any]] = []
        self.chips: list[_Chip] = []
        self.size = (0.0, 0.0)
        self.visible = False
        rect = NSMakeRect(0, 0, 10, 10)
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setMovable_(False)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        panel.setTitle_("Talkies")
        self.panel = panel
        root = _ChipsView.alloc().initWithFrame_(rect)
        root.setWantsLayer_(True)
        root.chips = self
        panel.setContentView_(root)
        self.root = root

    _is_dark = pill.OverlayController._is_dark

    def restyle(self) -> None:
        flag, forced = pill._workspace_flag, self.forced_contrast
        contrast = flag("accessibilityDisplayShouldIncreaseContrast") if forced is None else forced
        forced = self.forced_transparency
        reduce = flag("accessibilityDisplayShouldReduceTransparency") if forced is None else forced
        dark = self._is_dark()
        tokens = pill.PALETTE["dark" if dark else "light"]
        pill._no_actions()
        for chip in self.chips:
            chip.restyle(tokens, dark=dark, opaque=reduce or contrast, contrast=contrast)
        Quartz.CATransaction.commit()

    def render(self, items: list[dict[str, Any]]) -> tuple[float, float]:
        """Make the chips, without showing the window; how large they are together."""

        for chip in self.chips:
            chip.view.removeFromSuperview()
        self.items = items
        self.chips = [_Chip(item, self.fonts, self.queue) for item in items]
        spots, self.size = chip_rows([chip.width for chip in self.chips], CHIP_H, GAP, ROW_MAX)
        self.root.setFrameSize_(self.size)
        for chip, (x, y) in zip(self.chips, spots, strict=True):
            chip.view.setFrameOrigin_((x, y))
            self.root.addSubview_(chip.view)
        self.restyle()
        return self.size

    def show(self, items: list[dict[str, Any]], controller: Any) -> None:
        more = len(items) > len(self.items)
        self.render(items)
        self.follow(controller)
        if more and self.visible:
            controller._announce(f"Copied from {items[-1].get('text')}")

    def follow(self, controller: Any) -> None:
        """Beside the pill, wherever that is now; away when it shows no recording."""

        kind = str((controller.state or {}).get("kind") or "")
        recording = controller.visible and controller.anchor is not None
        if not (self.chips and recording and (kind in LIVE_KINDS or kind == "paused")):
            self._hide()
            return
        (left, bottom, wide, tall), centre, y = controller.anchor
        width, height = self.size
        x = min(max(centre - width / 2, left), left + wide - width)
        above = y + pill.HEIGHT + GAP
        # Under a pill that was dragged to the top of the screen.
        spot = above if above + height <= bottom + tall else y - GAP - height
        self.panel.setFrame_display_(NSMakeRect(round(x), round(spot), width, height), True)
        self.panel.invalidateShadow()
        if self.visible:
            return
        self.visible = True
        self.panel.setAlphaValue_(1.0 if controller.reduce_motion else 0.0)
        self.panel.orderFrontRegardless()

        def appear(context: Any) -> None:
            context.setDuration_(APPEAR_S)
            self.panel.animator().setAlphaValue_(1.0)

        if not controller.reduce_motion:
            NSAnimationContext.runAnimationGroup_completionHandler_(appear, None)

    def _hide(self) -> None:
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)
