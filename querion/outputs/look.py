"""Querion's colours, in one place for charts, pages, slides, spreadsheets and Power BI.

SERIES has one order that never changes, and it passes the colour checks for normal
and colour-blind sight on both backgrounds (tests/outputs/test_look.py keeps it so).
A colour belongs to a series, never to its rank. A ninth series is never given a
colour of its own: it goes into "Other", which is grey.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields

BLACK, CREAM, PAPER, GOLD, DEEP_GOLD = "#0d0c0a", "#f7f0e2", "#faf9f5", "#dcb670", "#7a5a2b"


@dataclass(frozen=True)
class Theme:
    name: str
    surface: str
    ink: str  # titles and numbers
    soft: str  # labels
    faint: str  # axis figures and notes
    grid: str
    axis: str
    one: str  # the colour of a chart with a single series, and of what is pointed at
    rest: str  # what stands back when something is pointed at
    other: str  # "Other", and series kept only for context
    up: str
    down: str
    total: str
    heat: tuple[str, str, str]  # least, half way and most
    on_heat: tuple[str, str, str]  # text on each of them
    on_pole: str  # text on a full "up" or "down"
    middle: str  # the calm centre when values run both ways
    series: tuple[str, ...] = field(default=())
    on_series: tuple[str, ...] = field(default=())


LIGHT = Theme(
    "light",
    surface=PAPER,
    ink=BLACK,
    soft="#4f4a40",
    faint="#716a5c",
    grid="#e9e4d8",
    axis="#b9b1a0",
    one="#a8752a",
    rest="#d8cdb6",
    other="#a39c8d",
    up="#0b8a7e",
    down="#b3402b",
    total="#3b362c",
    heat=("#f6eedc", "#cb9a4d", "#5c3a0c"),
    on_heat=(BLACK, BLACK, "#fdf9ef"),
    on_pole="#ffffff",
    middle="#ece7dc",
    series=("#a8752a", "#0aa294", "#942e56", "#648b41", "#b172ad", "#914b18", "#654f9f", "#dc6e62"),
    on_series=("#ffffff", BLACK, "#ffffff", BLACK, BLACK, "#ffffff", "#ffffff", BLACK),
)
DARK = Theme(
    "dark",
    surface=BLACK,
    ink=CREAM,
    soft="#c3baa7",
    faint="#978e7c",
    grid="#282520",
    axis="#575044",
    one=GOLD,
    rest="#54492f",
    other="#6f685b",
    up="#35b3a4",
    down="#dd6b55",
    total="#d8cfba",
    heat=("#2a2418", "#9c7737", "#ecc987"),
    on_heat=(CREAM, BLACK, BLACK),
    on_pole=BLACK,
    middle="#322f29",
    series=("#c59238", "#1faa9b", "#ad456b", "#6b9d3b", "#b67db3", "#a15a29", "#7360a9", "#cd6c60"),
    on_series=(BLACK, BLACK, "#ffffff", BLACK, BLACK, "#ffffff", "#ffffff", BLACK),
)
THEMES = {"light": LIGHT, "dark": DARK}


def theme(name: str) -> Theme:
    try:
        return THEMES[name]
    except KeyError:
        raise ValueError(f"There is no theme called {name}. Use light or dark.") from None


def variables(chosen: Theme) -> dict[str, str]:
    """The theme as CSS variables, so that a page can change its colours without drawing again."""
    out: dict[str, str] = {}
    for item in fields(Theme):
        value = getattr(chosen, item.name)
        if item.name == "name":
            continue
        if isinstance(value, tuple):
            out.update({f"--q-{item.name.replace('_', '-')}-{i}": part for i, part in enumerate(value)})
        else:
            out[f"--q-{item.name}"] = value
    return out


def _page() -> Theme:
    """A theme whose colours are those variables."""
    values = {}
    for item in fields(Theme):
        value = getattr(LIGHT, item.name)
        name = item.name.replace("_", "-")
        values[item.name] = tuple(f"var(--q-{name}-{i})" for i in range(len(value))) if isinstance(value, tuple) else f"var(--q-{name})"
    return Theme(**{**values, "name": "page"})


PAGE = _page()


def rgb(colour: str) -> tuple[int, int, int]:
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def _line(part: float) -> float:
    part /= 255
    return part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4


def _oklab(colour: str) -> tuple[float, float, float]:
    r, g, b = (_line(p) for p in rgb(colour))
    long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    middle = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    small = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * long + 0.7936177850 * middle - 0.0040720468 * small,
        1.9779984951 * long - 2.4285922050 * middle + 0.4505937099 * small,
        0.0259040371 * long + 0.7827717662 * middle - 0.8086757660 * small,
    )


def mix(a: str, b: str, share: float) -> str:
    """A colour between two others, the way the eye sees it. Works on CSS variables too."""
    if a.startswith("var(") or b.startswith("var("):
        return f"color-mix(in oklab, {b} {share * 100:.0f}%, {a})"
    first, second = _oklab(a), _oklab(b)
    light, green, blue = (p + (q - p) * share for p, q in zip(first, second))
    long = (light + 0.3963377774 * green + 0.2158037573 * blue) ** 3
    middle = (light - 0.1055613458 * green - 0.0638541728 * blue) ** 3
    small = (light - 0.0894841775 * green - 1.2914855480 * blue) ** 3
    parts = (
        4.0767416621 * long - 3.3077115913 * middle + 0.2309699292 * small,
        -1.2684380046 * long + 2.6097574011 * middle - 0.3413193965 * small,
        -0.0041960863 * long - 0.7034186147 * middle + 1.7076147010 * small,
    )
    out = []
    for part in parts:
        part = min(1.0, max(0.0, part))
        out.append(round(255 * (12.92 * part if part <= 0.0031308 else 1.055 * part ** (1 / 2.4) - 0.055)))
    return "#{:02x}{:02x}{:02x}".format(*out)


def contrast(a: str, b: str) -> float:
    """The WCAG contrast of two colours."""
    light = [0.2126 * _line(r) + 0.7152 * _line(g) + 0.0722 * _line(bl) for r, g, bl in (rgb(a), rgb(b))]
    return (max(light) + 0.05) / (min(light) + 0.05)
