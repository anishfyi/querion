"""Every kind of chart, drawn by the real code at the sizes the apps get."""

from __future__ import annotations

import sys

import pytest

from querion.channels.kit import describe, picture
from querion.channels.teams import native
from querion.types import Chart, Series

KINDS = ["bar", "column", "line", "area", "stacked", "pie", "scatter", "number", "waterfall", "heatmap"]


@pytest.mark.parametrize("kind", KINDS)
async def test_every_kind_can_be_sent(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "querion.outputs.draw")                  # the other tests use a small stand-in
    x = [1, 2, 3] if kind == "scatter" else ["North", "South", "East"]
    chart = Chart(kind, "Sales by region", x, [Series("This year", [120, 80, 45]), Series("Last year", [100, 90, 30])], unit="₹")  # type: ignore[arg-type]
    for width, height, most in ((1200, 675, 5_000_000), (1024, 576, 700_000)):
        data = await picture(chart, width, height)
        assert data and data.startswith(b"\x89PNG") and len(data) < most
        assert (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")) == (width, height)
    assert "Sales by region" in describe(chart)
    if native(chart):
        assert native(chart)["fallback"]["text"]                              # type: ignore[index]
