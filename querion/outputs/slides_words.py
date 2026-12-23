"""Words on a slide: sizes that fit, plain paragraphs and lists."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from lxml import etree
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from querion.outputs import look, prose

CODE = "Courier New"
EDGE, WIDE, FOOT = 0.7, 11.93, 6.62  # inches: the margin, the room across, and where content ends
L, D = look.LIGHT, look.DARK


def _colour(value: str) -> RGBColor:
    return RGBColor(*look.rgb(value))


# Arial, regular and bold, from the space to the tilde, in thousandths of the size
_THIN = """278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556
556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778
667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556
556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584"""
_THICK = """278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556
556 556 333 333 584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778
667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 333 556 611 556 611 556 333 611
611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 280 389 584"""
_WIDTHS = {False: [int(v) for v in _THIN.split()], True: [int(v) for v in _THICK.split()]}


def _roomy(text: str, size: float, bold: bool = False) -> float:
    """How wide the text is in points."""
    known = _WIDTHS[bold]
    return size * sum(known[ord(c) - 32] if 32 <= ord(c) < 127 else 700 for c in text) / 1000


def _cut(text: str, room: float, size: float, bold: bool = False) -> str:
    """The text, with an ellipsis when it is too long for one line."""
    if _roomy(text, size, bold) <= room:
        return text
    while text and _roomy(text + "…", size, bold) > room:
        text = text[:-1]
    return text.rstrip(" ,.;:-") + "…"


def _size(text: str, room: float, lines: int, most: float, least: float, bold: bool = True) -> float:
    """The largest size at which the text fits into `lines` lines of `room` points."""
    size = most
    while size > least and _roomy(text, size, bold) > room * lines * (0.9 if lines > 1 else 0.95):
        size -= 1
    return size


class Words:
    @staticmethod
    def _place(item: Any, x: float, y: float, w: float, h: float) -> None:
        item.left, item.top, item.width, item.height = Inches(x), Inches(y), Inches(w), Inches(h)

    @staticmethod
    def _tight(frame: Any) -> None:
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        frame.word_wrap = True

    def _text(self, slide: Any, x: float, y: float, w: float, h: float, *, anchor: Any = MSO_ANCHOR.TOP, wrap: bool = True) -> Any:
        frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
        self._tight(frame)
        frame.word_wrap = wrap
        frame.vertical_anchor = anchor
        return frame

    def _line(
        self,
        frame: Any,
        words: str | Sequence[prose.Span],
        size: float,
        colour: str,
        *,
        bold: bool = False,
        font: str = "",
        align: Any = None,
        first: bool = False,
        after: float = 0,
        spacing: float = 0,
    ) -> Any:
        paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
        for span in [prose.Span(words)] if isinstance(words, str) else words:
            run = paragraph.add_run()
            run.text = prose.clean(span.text).replace("\n", " ") if font != CODE else prose.clean(span.text)
            run.font.size, run.font.color.rgb = Pt(size), _colour(colour)
            run.font.bold = bold or span.style == "bold"
            run.font.italic = True if span.style == "italic" else None
            if font or span.style == "code":
                run.font.name = font or CODE
        if align is not None:
            paragraph.alignment = align
        if after:
            paragraph.space_after = Pt(after)
        if spacing:
            paragraph.line_spacing = spacing
        return paragraph

    @staticmethod
    def _pieces(blocks: list[prose.Block], room: float, height: float, size: float) -> list[prose.Block]:
        """Cut a paragraph that is longer than a slide where a sentence ends."""
        most = int(room / (size * 0.52) * (height / (size * 1.32) - 1) * 0.9)
        out: list[prose.Block] = []
        for block in blocks:
            now: list[prose.Span] = []
            used = 0
            for span in block.spans:
                text = span.text
                while used + len(text) > most:
                    cut = max(text.rfind(end, 0, most - used) for end in (". ", "? ", "! ", "।")) + 1
                    cut = cut or max(text.rfind(" ", 0, most - used), 0) or (0 if used else most)
                    if cut:
                        now.append(prose.Span(text[:cut].rstrip(), span.style))
                    out.append(prose.Block(block.kind, now))
                    text, now, used = text[cut:].lstrip(), [], 0
                if text:
                    now.append(prose.Span(text, span.style))
                    used += len(text)
            if now:
                out.append(prose.Block(block.kind, now))
        return out

    def _blocks(self, frame: Any, blocks: list[prose.Block], size: float, colour: str, *, start: bool, strong: str) -> None:
        number = 0
        for i, block in enumerate(blocks):
            number = number + 1 if block.kind == "ol" else 0
            paragraph = self._line(frame, block.spans, size, colour, first=start and i == 0, after=8, spacing=1.12)
            for run in paragraph.runs:
                if run.font.bold:
                    run.font.color.rgb = _colour(strong)
            if block.kind != "p":
                self._bullet(paragraph, block.kind, size)

    @staticmethod
    def _bullet(paragraph: Any, kind: str, size: float) -> None:
        style = paragraph._p.get_or_add_pPr()
        lead = Pt(round(size * (1.4 if kind == "ol" else 0.9)))
        style.set("marL", str(lead))
        style.set("indent", str(-lead))
        mark = etree.SubElement(style, qn("a:buAutoNum" if kind == "ol" else "a:buChar"))
        mark.set("type" if kind == "ol" else "char", "arabicPeriod" if kind == "ol" else "\u2022")

    def _fitting(self, blocks: list[prose.Block], room: float, height: float, size: float) -> list[prose.Block]:
        """The paragraphs that fit. The whole text is in the notes."""
        out: list[prose.Block] = []
        used = 0.0
        for block in self._pieces(blocks, room, height, size):
            lines = math.ceil(_roomy(block.text, size) * 1.04 / (room - (14 if block.kind != "p" else 0)))
            used += lines * size * 1.32 + 8
            if used > height and out:
                break
            out.append(block)
        return out
