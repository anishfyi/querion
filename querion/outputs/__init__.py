"""What Querion hands over: charts, slides, spreadsheets, web pages and Power BI projects."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    PROOF: dict[str, str]

_MADE_BY = {"slides": "slides", "excel": "excel", "dashboard": "dashboard", "powerbi": "powerbi", "chart": "draw"}


def __getattr__(name: str) -> Any:
    """`PROOF` says how far each kind of file was tested. It is put together when asked for,
    because the writers of slides and spreadsheets are slow to load and most answers need neither."""
    if name == "PROOF":
        return {kind: import_module(f"querion.outputs.{module}").proof for kind, module in _MADE_BY.items()}
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
