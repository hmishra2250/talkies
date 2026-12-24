"""Notes as a PDF, drawn with the Mac's own text system: A4 or US Letter, as the region has it.

Nothing is printed and no page is loaded, so it can be made on any thread. AppKit is imported only
when called: Linux never loads this.
"""

from __future__ import annotations

from typing import Any

from . import share

# US Letter's, by region: everywhere else it is A4.
LETTER = frozenset({"US", "CA", "MX", "PH", "CO", "CL", "VE", "GT", "CR", "PA", "DO", "PR"})
SIDE, TOP, BOTTOM = 76.0, 72.0, 76.0
INK, QUIET, LINK = (0.09, 0.14, 0.14), (0.36, 0.40, 0.39), (0.06, 0.36, 0.38)
BODY = 11.0


def draw(made: share.Paper) -> bytes:
    import Quartz
    from CoreText import (
        CTFrameDraw,
        CTFrameGetVisibleStringRange,
        CTFramesetterCreateFrame,
        CTFramesetterCreateWithAttributedString,
        CTLineCreateWithAttributedString,
        CTLineDraw,
        CTLineGetTypographicBounds,
    )
    from Foundation import NSMutableData

    width, height = _paper_size()
    text, heads = _text(made)
    setter = CTFramesetterCreateWithAttributedString(text)
    area = Quartz.CGPathCreateWithRect(
        Quartz.CGRectMake(SIDE, BOTTOM, width - 2 * SIDE, height - TOP - BOTTOM), None
    )
    # The pages first, so that each can say how many there are.
    pages = []
    start, length = 0, text.length()
    while start < length:
        frame = CTFramesetterCreateFrame(setter, (start, 0), area, None)
        shown = CTFrameGetVisibleStringRange(frame)
        end = shown.location + shown.length
        if end <= start:
            break  # a single line that no page holds
        # A heading goes with what is under it.
        cut = next((at for at, stop in heads if start < at < end <= stop), end)
        if cut < end < length:
            frame = CTFramesetterCreateFrame(setter, (start, cut - start), area, None)
            end = cut
        pages.append(frame)
        start = end
    data = NSMutableData.data()
    about = {Quartz.kCGPDFContextTitle: made.subject, Quartz.kCGPDFContextCreator: "Talkies"}
    page = Quartz.CGRectMake(0, 0, width, height)
    context = Quartz.CGPDFContextCreate(Quartz.CGDataConsumerCreateWithCFData(data), page, about)
    for number, frame in enumerate(pages, start=1):
        Quartz.CGPDFContextBeginPage(context, None)
        CTFrameDraw(frame, context)
        if len(pages) > 1:
            foot = CTLineCreateWithAttributedString(
                _styled(f"{number} of {len(pages)}", _font(9), QUIET)
            )
            wide = CTLineGetTypographicBounds(foot, None, None, None)
            wide = wide[0] if isinstance(wide, tuple) else wide
            Quartz.CGContextSetTextPosition(context, (width - wide) / 2, BOTTOM / 2)
            CTLineDraw(foot, context)
        Quartz.CGPDFContextEndPage(context)
    Quartz.CGPDFContextClose(context)
    return bytes(data)


def _paper_size() -> tuple[float, float]:
    from Foundation import NSLocale

    region = str(NSLocale.currentLocale().countryCode() or "")
    return (612.0, 792.0) if region in LETTER else (595.0, 842.0)


def _font(size: float, *, bold: bool = False, italic: bool = False, code: bool = False) -> Any:
    from AppKit import NSFont, NSFontManager, NSItalicFontMask

    weight = 0.3 if bold else 0.0  # semibold, regular
    if code:
        return NSFont.monospacedSystemFontOfSize_weight_(size - 0.5, weight)
    font = NSFont.systemFontOfSize_weight_(size, weight)
    if italic:
        return NSFontManager.sharedFontManager().convertFont_toHaveTrait_(font, NSItalicFontMask)
    return font


def _styled(words: str, font: Any, colour: tuple[float, float, float], style: Any = None) -> Any:
    import Quartz
    from AppKit import NSFontAttributeName, NSParagraphStyleAttributeName
    from CoreText import kCTForegroundColorAttributeName
    from Foundation import NSAttributedString

    look = {
        NSFontAttributeName: font,
        kCTForegroundColorAttributeName: Quartz.CGColorCreateGenericRGB(*colour, 1.0),
    }
    if style is not None:
        look[NSParagraphStyleAttributeName] = style
    return NSAttributedString.alloc().initWithString_attributes_(words, look)


def _style(*, before: float = 0, after: float = 0, first: float = 0, rest: float = 0) -> Any:
    from AppKit import NSMutableParagraphStyle, NSTextTab

    style = NSMutableParagraphStyle.alloc().init()
    style.setParagraphSpacingBefore_(before)
    style.setParagraphSpacing_(after)
    style.setLineSpacing_(3.5)
    style.setFirstLineHeadIndent_(first)
    style.setHeadIndent_(rest)
    if rest:
        stop = NSTextTab.alloc().initWithTextAlignment_location_options_(0, rest, {})
        style.setTabStops_([stop])
    return style


def _text(made: share.Paper) -> tuple[Any, list[tuple[int, int]]]:
    """The whole of it, and from where to where each heading and what must follow it is."""

    from Foundation import NSMutableAttributedString

    whole = NSMutableAttributedString.alloc().init()

    def add(runs: list[share.Run], style: Any, size: float = BODY, **look: Any) -> None:
        colour = look.get("colour", INK)
        for run in [*runs, share.Run("\n")]:
            font = _font(
                size, bold=run.bold or look.get("bold", False), italic=run.italic, code=run.code
            )
            # U+2028 and a tab in the words would break the line or jump in it.
            words = run.text if run.text == "\n" else " ".join(run.text.splitlines())
            whole.appendAttributedString_(_styled(words, font, LINK if run.link else colour, style))

    for line in made.top.split("\n") if made.top else []:
        add([share.Run(line)], _style(after=2 if line else 0))
    add([share.Run(made.title)], _style(before=16 if made.top else 0, after=4), 21, bold=True)
    add([share.Run(made.facts)], _style(after=14), 10, colour=QUIET)
    heads: list[tuple[int, int]] = []
    numbers: dict[int, int] = {}
    before = ""
    for block in made.blocks:
        runs: list[share.Run] = []
        for at, part in enumerate(block.parts):
            gap = "   " if block.kind == "row" else " "
            runs += [*([share.Run(gap)] if at else []), *share.runs(part.text)]
        if block.kind == "head":
            start = whole.length()
            add(runs, _style(before=12, after=4), 12.5, bold=True)
            # As far as the first line under it.
            heads.append((start, whole.length() + 1))
        elif block.kind in {"item", "step"}:
            if before != block.kind:
                numbers = {}
            numbers = {depth: at for depth, at in numbers.items() if depth <= block.depth}
            numbers[block.depth] = numbers.get(block.depth, 0) + 1
            sign = "•" if block.kind == "item" else f"{numbers[block.depth]}."
            first = 16.0 * block.depth
            add(
                [share.Run(f"{sign}\t"), *runs],
                _style(after=4, first=first, rest=first + (14 if block.kind == "item" else 20)),
            )
        elif block.kind == "row":
            if not block.depth:
                runs = [share.replace(run, bold=True) for run in runs]
            add(runs, _style(after=3))
        else:
            who = [share.Run(f"{block.who}: ", bold=True)] if block.who else []
            add([*who, *runs], _style(after=8))
        before = block.kind
    return whole, heads
