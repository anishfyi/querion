"""The invented company on a fixed day, made once for all tests that need it."""

import datetime as dt
import functools
import tempfile
from pathlib import Path

from evals import bank
from querion import demo

TODAY = dt.date(2026, 12, 23)
_KEEP = []


@functools.cache
def folder() -> Path:
    _KEEP.append(tempfile.TemporaryDirectory(prefix="querion-demo-"))
    where = Path(_KEEP[0].name)
    demo.create(where, TODAY)
    return where


@functools.cache
def questions():
    """The questions with their right answers, and the faults that were found."""
    return bank.load(folder(), TODAY)


def turn(name, number=0):
    return next(i for i in questions()[0] if i.id == name).turns[number]
