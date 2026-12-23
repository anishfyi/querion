"""Our colours and type as a Power BI theme, so that a visual that people add looks the same."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from querion.outputs import look

NUMBERS = "'Segoe UI Semibold', wf_segoe-ui_semibold, helvetica, arial, sans-serif"


def theme(chosen: look.Theme) -> tuple[str, dict[str, Any]]:
    """The file name and the theme. Power BI keeps themes by name, so the name changes with the content."""

    def solid(colour: str) -> dict[str, Any]:
        return {"solid": {"color": colour}}

    axis = {"showAxisTitle": False, "labelColor": solid(chosen.faint), "gridlineColor": solid(chosen.grid), "fontSize": 11}
    pane = {"backgroundColor": solid(chosen.surface), "foregroundColor": solid(chosen.ink), "borderColor": solid(chosen.axis)}
    made: dict[str, Any] = {
        "dataColors": [*chosen.series, chosen.other],
        "good": chosen.up,
        "neutral": chosen.other,
        "bad": chosen.down,
        "maximum": chosen.heat[2],
        "center": chosen.heat[1],
        "minimum": chosen.heat[0],
        "null": chosen.rest,
        "foreground": chosen.ink,
        "foregroundNeutralSecondary": chosen.soft,
        "foregroundNeutralTertiary": chosen.faint,
        "background": chosen.surface,
        "backgroundLight": chosen.grid,
        "backgroundNeutral": chosen.axis,
        "tableAccent": chosen.one,
        "hyperlink": look.DEEP_GOLD if chosen.name == "light" else look.GOLD,
        "textClasses": {
            "callout": {"fontSize": 30, "fontFace": "Segoe UI Semibold", "color": chosen.ink},
            "title": {"fontSize": 13, "fontFace": "Segoe UI Semibold", "color": chosen.ink},
            "header": {"fontSize": 12, "fontFace": "Segoe UI Semibold", "color": chosen.ink},
            "label": {"fontSize": 11, "fontFace": "Segoe UI", "color": chosen.soft},
        },
        "visualStyles": {
            "*": {
                "*": {
                    "title": [{"show": True, "fontSize": 13, "fontColor": solid(chosen.ink), "titleWrap": True}],
                    "subTitle": [{"show": True, "fontSize": 11, "fontColor": solid(chosen.faint), "titleWrap": True}],
                    "background": [{"show": False}],
                    "border": [{"show": False}],
                    "padding": [{"top": 4, "bottom": 4, "left": 4, "right": 4}],
                    "categoryAxis": [axis],
                    "valueAxis": [axis],
                    "legend": [{"show": True, "position": "Top", "showTitle": False, "labelColor": solid(chosen.soft), "fontSize": 11}],
                }
            },
            "page": {
                "*": {
                    "background": [{"color": solid(chosen.surface), "transparency": 0}],
                    "outspace": [{"color": solid(chosen.surface)}],
                    "outspacePane": [pane],
                    "filterCard": [{"$id": "Applied", **pane}, {"$id": "Available", **pane}],
                }
            },
            "waterfallChart": {
                "*": {
                    "sentimentColors": [
                        {"increaseFill": solid(chosen.up), "decreaseFill": solid(chosen.down), "totalFill": solid(chosen.total)}
                    ]
                }
            },
        },
    }
    mark = hashlib.sha256(json.dumps(made, sort_keys=True).encode()).hexdigest()[:8]
    name = f"Querion{chosen.name.capitalize()}-{mark}.json"
    return name, {"name": name, **made}
