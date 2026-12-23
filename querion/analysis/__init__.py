"""Calculations on Tables that need no model: the same input always gives the same answer.

Each function takes a Table and returns a small result with the numbers, a `text` in plain
words, and a `table()` so that every figure in an answer can be traced to a calculation.
"""

from __future__ import annotations

from querion.analysis.cohorts import Cohorts, cohorts, retention
from querion.analysis.compare import Comparison, compare
from querion.analysis.describe import Description, describe
from querion.analysis.drivers import Drivers, drivers
from querion.analysis.forecast import Forecast, forecast
from querion.analysis.outliers import Outliers, outliers, unusual
from querion.analysis.values import AnalysisError

__all__ = [
    "AnalysisError", "Cohorts", "Comparison", "Description", "Drivers", "Forecast", "Outliers",
    "cohorts", "compare", "describe", "drivers", "forecast", "outliers", "retention", "unusual",
]
