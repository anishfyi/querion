"""The fonts we ship, measured without a font library.

Drawing needs to know how wide a word is before it can place it, and which of our
fonts holds each letter. Both answers are in the font files, so we read them there.
"""

from __future__ import annotations

import re
import struct
import unicodedata
from functools import cache, lru_cache
from pathlib import Path

FOLDER = Path(__file__).with_name("fonts")
HEAD, TEXT = "Sofia Sans Extra Condensed", "Schibsted Grotesk"
CODE = "Commit Mono"

# family -> weight -> file. The second family in each chain has the scripts and signs that the first one lacks.
_FILES = {
    HEAD: {600: "SofiaSansExtraCondensed-SemiBold.ttf"},
    "Noto Sans ExtraCondensed": {600: "NotoSansExtraCondensed-SemiBold.ttf"},
    TEXT: {400: "SchibstedGrotesk-Regular.ttf", 600: "SchibstedGrotesk-SemiBold.ttf"},
    "Noto Sans": {400: "NotoSans-Regular.ttf", 600: "NotoSans-SemiBold.ttf"},
}
_CHAINS = {HEAD: (HEAD, "Noto Sans ExtraCondensed"), TEXT: (TEXT, "Noto Sans")}
FILES = [str(FOLDER / name) for weights in _FILES.values() for name in weights.values()]


class Face:
    """The width of every letter in one font file, in thousandths of its size."""

    def __init__(self, path: Path) -> None:
        data = path.read_bytes()
        count = struct.unpack(">H", data[4:6])[0]
        tables = {}
        for i in range(count):
            tag, _, start, length = struct.unpack(">4sLLL", data[12 + i * 16 : 28 + i * 16])
            tables[tag] = (start, length)
        head, hhea, hmtx, cmap = (tables[t][0] for t in (b"head", b"hhea", b"hmtx", b"cmap"))
        em = struct.unpack(">H", data[head + 18 : head + 20])[0]
        wide = struct.unpack(">H", data[hhea + 34 : hhea + 36])[0]
        advances = [struct.unpack(">H", data[hmtx + i * 4 : hmtx + i * 4 + 2])[0] for i in range(wide)]
        self.widths = {code: advances[min(glyph, wide - 1)] / em for code, glyph in _letters(data, cmap).items() if glyph}


def _letters(data: bytes, start: int) -> dict[int, int]:
    """The font's map from letters to glyphs (formats 4 and 12)."""
    out: dict[int, int] = {}
    for i in range(struct.unpack(">H", data[start + 2 : start + 4])[0]):
        at = start + struct.unpack(">HHL", data[start + 4 + i * 8 : start + 12 + i * 8])[2]
        form = struct.unpack(">H", data[at : at + 2])[0]
        if form == 12:
            for g in range(struct.unpack(">L", data[at + 12 : at + 16])[0]):
                first, last, glyph = struct.unpack(">LLL", data[at + 16 + g * 12 : at + 28 + g * 12])
                out.update((code, glyph + code - first) for code in range(first, last + 1))
        elif form == 4:
            half = struct.unpack(">H", data[at + 6 : at + 8])[0] // 2
            row = lambda k, sign="H", at=at, half=half: struct.unpack(f">{half}{sign}", data[at + k : at + k + half * 2])  # noqa: E731
            ends, starts, deltas, offsets = row(14), row(16 + half * 2), row(16 + half * 4, "h"), row(16 + half * 6)
            for s in range(half):
                for code in range(starts[s], min(ends[s], 0xFFFE) + 1):
                    if offsets[s]:
                        spot = at + 16 + half * 6 + s * 2 + offsets[s] + (code - starts[s]) * 2
                        glyph = struct.unpack(">H", data[spot : spot + 2])[0]
                        glyph = (glyph + deltas[s]) & 0xFFFF if glyph else 0
                    else:
                        glyph = (code + deltas[s]) & 0xFFFF
                    out.setdefault(code, glyph)
    return out


@cache
def face(family: str, weight: int) -> Face:
    weights = _FILES[family]
    return Face(FOLDER / weights[min(weights, key=lambda w: abs(w - weight))])


def width(text: str, size: float = 1.0, family: str = TEXT, weight: int = 400) -> float:
    """How wide the text is at this size. Slightly generous for joined scripts, which is the safe side."""
    return size * _wide(text, family, weight)


@lru_cache(maxsize=8192)
def _wide(text: str, family: str, weight: int) -> float:
    return sum(run_width(part, name, weight) for name, part in runs(text, family, weight))


def run_width(text: str, name: str, weight: int) -> float:
    known = face(name, weight).widths
    return sum(known.get(ord(c), 1.0 if ord(c) >= 0x1100 else 0.6) for c in text)


@lru_cache(maxsize=8192)
def runs(text: str, family: str = TEXT, weight: int = 400) -> tuple[tuple[str, str], ...]:
    """The text cut into pieces that one family can set, so that no letter is left to chance.

    A lone sign such as the rupee is borrowed. Words in another script take the whole
    line with them, because a line set in two fonts looks like a mistake.
    """
    main, spare = _CHAINS[family]
    first, second = face(main, weight).widths, face(spare, weight).widths
    if any(ord(c) not in first and ord(c) in second and unicodedata.category(c)[0] in "LM" for c in text):
        return ((spare, text),)
    out: list[tuple[str, str]] = []
    for letter in text:
        code = ord(letter)
        if code in first or (code not in second and code < 0x20):
            name = main
        else:
            name = spare
        if letter == " " and out:  # a space never starts a new piece
            name = out[-1][0]
        if out and out[-1][0] == name:
            out[-1] = (name, out[-1][1] + letter)
        else:
            out.append((name, letter))
    return tuple(out)


@lru_cache(maxsize=1)
def _known() -> frozenset[str]:
    return frozenset(chr(c) for c in set(face(TEXT, 400).widths) | set(face("Noto Sans", 400).widths)) | {"\n", "\t", "\r"}


def ours(text: str) -> bool:
    """Do the shipped fonts hold every letter? If not, the machine's own fonts have to help."""
    return set(text) <= _known()


def fit(text: str, room: float, size: float, family: str = TEXT, weight: int = 400) -> str:
    """The text, cut with an ellipsis when it is wider than the room."""
    if width(text, size, family, weight) <= room:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if width(text[:middle].rstrip() + "…", size, family, weight) <= room:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip(" ,.;:-") + "…" if low else "…"


def wrap(text: str, room: float, size: float, lines: int, family: str = TEXT, weight: int = 400) -> list[str]:
    """Break into at most `lines` lines. A last line that is still too long ends in an ellipsis."""
    out: list[str] = []
    line = ""
    words = re.split(r"\s+", text.strip())
    for i, item in enumerate(words):
        longer = f"{line} {item}" if line else item
        if not line or width(longer, size, family, weight) <= room:
            line = longer
            continue
        if len(out) == lines - 1:
            line = " ".join([line, *words[i:]])
            break
        out.append(line)
        line = item
    if line:
        out.append(line)
    return [fit(part, room, size, family, weight) for part in out]


def even(text: str, room: float, size: float, lines: int, family: str = TEXT, weight: int = 400) -> list[str]:
    """Like wrap, but with lines of about the same length, so that no word is left alone."""
    best = wrap(text, room, size, lines, family, weight)
    if len(best) < 2 or best[-1].endswith("…"):
        return best
    low, high = room / 2, room
    for _ in range(12):
        middle = (low + high) / 2
        tried = wrap(text, middle, size, lines, family, weight)
        if len(tried) == len(best) and not any(part.endswith("…") for part in tried):
            best, high = tried, middle
        else:
            low = middle
    return best
