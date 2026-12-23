"""The series colours must stay apart for normal and for colour-blind eyes, on both backgrounds."""

import math

import pytest

from querion.outputs import look

# Machado, Oliveira and Fernandes (2009), full strength, on linear RGB
SIGHT = {
    "normal": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
}


def lab(colour: str, sight: str) -> tuple[float, float, float]:
    line = [look._line(p) for p in look.rgb(colour)]
    r, g, b = (min(1.0, max(0.0, sum(k * v for k, v in zip(row, line)))) for row in SIGHT[sight])
    long, middle, small = (
        (a * r + d * g + e * b) ** (1 / 3)
        for a, d, e in (
            (0.4122214708, 0.5363325363, 0.0514459929),
            (0.2119034982, 0.6806995451, 0.1073969566),
            (0.0883024619, 0.2817188376, 0.6299787005),
        )
    )
    return (
        0.2104542553 * long + 0.7936177850 * middle - 0.0040720468 * small,
        1.9779984951 * long - 2.4285922050 * middle + 0.4505937099 * small,
        0.0259040371 * long + 0.7827717662 * middle - 0.8086757660 * small,
    )


def apart(a: str, b: str, sight: str) -> float:
    return 100 * math.dist(lab(a, sight), lab(b, sight))


@pytest.mark.parametrize("theme, band", [(look.LIGHT, (0.43, 0.78)), (look.DARK, (0.48, 0.70))])
def test_series_colours(theme, band):
    colours = theme.series
    for colour in colours:
        light, a, b = lab(colour, "normal")
        assert band[0] <= light <= band[1] and math.hypot(a, b) >= 0.10
        assert look.contrast(colour, theme.surface) >= 3
    side_by_side = list(zip(colours, colours[1:])) + [(colours[0], colours[2])]  # three may meet anywhere, as in a scatter
    for a, b in side_by_side:
        assert apart(a, b, "normal") >= 15
        assert min(apart(a, b, "protan"), apart(a, b, "deutan")) >= 8
    assert min(apart(theme.up, theme.down, s) for s in ("protan", "deutan")) >= 8


@pytest.mark.parametrize("theme", [look.LIGHT, look.DARK])
def test_words_can_be_read(theme):
    for ink in (theme.ink, theme.soft, theme.faint):
        assert look.contrast(ink, theme.surface) >= 4.5
    for fill, ink in zip(theme.series, theme.on_series):
        assert look.contrast(fill, ink) >= 3.4
    for i in range(9):
        step = i / 8
        fill = look.mix(theme.heat[0], theme.heat[1], step * 2) if step <= 0.5 else look.mix(theme.heat[1], theme.heat[2], step * 2 - 1)
        assert look.contrast(fill, theme.on_heat[0 if step <= 0.45 else 1 if step < 0.7 else 2]) >= 4.5, (theme.name, step, fill)


def test_mixing_ends_at_both_colours():
    assert look.mix("#a8752a", "#0d0c0a", 0) == "#a8752a" and look.mix("#a8752a", "#0d0c0a", 1) == "#0d0c0a"
