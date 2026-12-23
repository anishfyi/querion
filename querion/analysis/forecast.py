"""What comes next, with a range that is as wide as past mistakes say it should be.

The method is damped exponential smoothing with a rhythm (weekday, month of the year). Its
settings are chosen on the history itself. How far off it would have been is measured by
going back in time: at many past points it forecasts with only what was known then, and the
size of those errors sets both the range and the stated error. The simple guess "the same as
last week" is measured in the same way, and it is used when nothing beats it.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import numpy as np

from querion.analysis.series import SEASONS, Regular, regular, step
from querion.analysis.values import percent, show, t_ppf
from querion.types import Chart, Series, Table

LEAST = 8                # points below which no forecast is honest
LONGEST = 750            # older history says little about next month


@dataclass
class Point:
    time: dt.datetime
    value: float
    low: float
    high: float


@dataclass
class Forecast:
    enough: bool
    points: list[Point] = field(default_factory=list)
    level: float = 0.8              # share of real values that should land in the range
    error: float | None = None      # average miss as a share of the value, in the back-test
    guess_error: float | None = None       # the same for "the same as last time"
    method: str = ""
    grain: str = "day"
    tests: int = 0                  # past points it was tried from
    text: str = ""
    notes: list[str] = field(default_factory=list)
    history: Regular | None = None
    name: str = ""
    unit: str = ""

    @property
    def total(self) -> float:
        return math.fsum(p.value for p in self.points)

    def table(self) -> Table:
        rows = [[_when(p.time, self.grain), p.value, p.low, p.high] for p in self.points]
        return Table([self.grain, "forecast", "low", "high"], rows, source="calculation", title=f"Forecast of {self.name}")

    def chart(self, past: int = 26) -> Chart:
        times, values = self.history.times[-past:], self.history.values[-past:]
        known, ahead = len(times), len(self.points)
        x = [_when(t, self.grain) for t in [*times, *[p.time for p in self.points]]]
        gap = [None] * (known - 1)
        joint = values[-1:]

        def line(pick: str) -> list[float | None]:
            return [*gap, *joint, *[getattr(p, pick) for p in self.points]]

        lines = [Series(self.name or "Actual", [*values, *[None] * ahead])]
        lines += [Series(title, line(pick)) for title, pick in (("Forecast", "value"), ("Low", "low"), ("High", "high"))]
        note = f"The range should hold {percent(self.level)} of the time"
        return Chart("line", f"Forecast of {self.name}", x, lines, unit=self.unit, note=note, highlight=x[known:])


def forecast(
    table: Table, value: str = "", time: str = "", *, steps: int = 0, level: float = 0.8, missing: str = "zero",
    drop_last: bool = False, name: str = "", unit: str = "",
) -> Forecast:
    """Look `steps` ahead.

    drop_last   True when the last row is a period that isn't over yet. It would look like a sudden fall.
    missing     "zero" for totals and counts, "line" for rates and prices (see series.regular)
    """
    data = regular(table, value, time, missing=missing, drop_last=drop_last)
    name = name or data.name or "the value"
    out = Forecast(False, level=level, grain=data.grain, history=data, name=name, unit=unit, notes=list(data.notes))
    y = np.array(data.values[-LONGEST:], dtype=float)
    n = len(y)
    if n < LEAST:
        have = f"{n} {data.grain}{'' if n == 1 else 's'}, and it takes at least {LEAST}"
        out.text = f"There is too little history to forecast {name}: {have}." if n else f"There is no history to forecast {name} from."
        return out
    steps = steps or {"hour": 24, "day": 14, "week": 8, "month": 6, "quarter": 4, "year": 2}[data.grain]
    if steps > n // 2:
        out.notes.append(f"With {n} {data.grain}s of history it can look {n // 2} ahead, not {steps}.")
        steps = n // 2
    if np.ptp(y) == 0:
        out.enough = True
        out.method = "constant"
        out.points = [Point(step(data.times[-1], data.grain, h + 1), float(y[0]), float(y[0]), float(y[0])) for h in range(steps)]
        out.notes.append(f"Every {data.grain} so far had the same value, so this only repeats it.")
        out.text = f"{_title(name)} has been {show(_whole(y[0]), unit)} every {data.grain}, and the forecast repeats that."
        return out
    season = SEASONS[data.grain]
    if season > 1 and n < 2 * season + 2:
        if season > 1 and data.grain in ("month", "quarter", "week"):
            out.notes.append("There are fewer than two full years of history, so it can't know the time of year yet.")
        season = 1
    best = _choose(y, season, steps)
    guess = _choose(y, season, steps, only_guess=True)
    if guess.miss <= best.miss:
        best = guess
    df = max(3.0, best.tests / max(1.0, steps / 2) if best.tests > 6 else best.tests - 1.0)
    wide = t_ppf(0.5 + level / 2, df)
    positive = bool(y.min() >= 0)
    for h in range(steps):
        middle, half = float(best.ahead[h]), float(wide * best.spread[h])
        low, high = middle - half, middle + half
        if best.log:
            middle, low, high = (math.expm1(min(700.0, v)) for v in (middle, low, high))
        if positive:
            middle, low = max(0.0, middle), max(0.0, low)
        out.points.append(Point(step(data.times[-1], data.grain, h + 1), middle, low, max(high, middle)))
    out.enough, out.method, out.tests = True, best.name, best.tests
    out.error, out.guess_error = (float(f.miss) if math.isfinite(f.miss) else None for f in (best, guess))
    if out.error is not None and out.error > 0.4:
        out.notes.append("It was far off in the back-test, so treat it as a rough idea only.")
    out.text = _words(out)
    return out


# Smoothing ---------------------------------------------------------------------------------------

def _grid(season: int) -> tuple[np.ndarray, ...]:
    """Every combination of settings, tried side by side. A damping of 0 means no trend."""
    combos = []
    for a in (0.03, 0.1, 0.2, 0.35, 0.55, 0.85):
        for share, damp in ((0.0, 0.0), (0.05, 0.9), (0.2, 0.9), (0.05, 0.98), (0.2, 0.98)):
            for g in (0.0, 0.05, 0.15, 0.35) if season > 1 else (0.0,):
                combos.append((a, a * share, g * (1 - a), damp))
    return tuple(np.array(c) for c in zip(*combos))


@dataclass
class _Fit:
    name: str
    ahead: np.ndarray            # forecasts from the end of the history
    spread: np.ndarray           # typical error at each step ahead
    miss: float                  # average error as a share of the average value, on the original scale
    tests: int
    log: bool = False


def _choose(y: np.ndarray, season: int, steps: int, *, only_guess: bool = False) -> _Fit:
    if only_guess:
        return _tested(y, y, _repeat(y, season, steps), steps, "the same as last time", first=max(season, 4), log=False)
    fits = []
    for rhythm in {1, season}:
        for log in (False, True) if y.min() > 0 else (False,):
            shape = np.log1p(y) if log else y
            words = ("smoothing with a rhythm" if rhythm > 1 else "smoothing") + (" on growth rates" if log else "")
            first = max(2 * rhythm if rhythm > 1 else 4, min(len(y) - 4, 4))
            fits.append(_tested(y, shape, _smooth(shape, rhythm, steps), steps, words, first=first, log=log))
    return min(fits, key=lambda f: f.miss)


def _repeat(y: np.ndarray, season: int, steps: int) -> np.ndarray:
    """From each point: the value of the same weekday or month one round ago."""
    n = len(y)
    out = np.full((n + 1, steps), np.nan)
    for t in range(season, n + 1):
        out[t] = [y[t - season + h % season] for h in range(steps)]
    return out


def _smooth(y: np.ndarray, m: int, steps: int) -> np.ndarray:
    """Forecasts made from every point in time with the settings that had done best until then."""
    a, b, g, damp = _grid(m)
    n, combos = len(y), len(a)
    first = y[:m] if m > 1 else y[:min(4, n)]
    level = np.full(combos, first.mean())
    if m > 1:                                                # start from the first two rounds, with their climb taken out of the rhythm
        rounds = [y[k * m:(k + 1) * m] for k in range(min(2, n // m))]
        climb = (rounds[1].mean() - rounds[0].mean()) / m if len(rounds) > 1 else 0.0
        middle = np.arange(m) - (m - 1) / 2
        shape = np.mean([r - r.mean() - climb * middle for r in rounds], axis=0)
        slope = np.where(damp > 0, climb, 0.0)
        level = level - slope * (m + 1) / 2
    else:
        shape, slope = np.zeros(1), np.zeros(combos)
    rhythm = np.repeat(shape[None, :], combos, axis=0)
    cost, out = np.zeros(combos), np.full((n + 1, steps), np.nan)
    powers = np.cumsum(np.stack([damp ** (h + 1) for h in range(steps)]), axis=0)          # damped trend, summed up
    skip = 2 * m if m > 1 and n > 3 * m else m if m > 1 else 2
    for t in range(n + 1):
        if t >= max(skip, 3):
            k = int(cost.argmin())
            out[t] = level[k] + powers[:, k] * slope[k] + rhythm[k, (t + np.arange(steps)) % m]
        if t == n:
            break
        place = t % m
        error = y[t] - (level + damp * slope + rhythm[:, place])
        if t >= skip:
            cost = cost * 0.995 + error * error
        level = level + damp * slope + a * error
        slope = damp * slope + b * error
        rhythm[:, place] += g * error
    return out


def _tested(y: np.ndarray, shape: np.ndarray, made: np.ndarray, steps: int, name: str, *, first: int, log: bool) -> _Fit:
    """Compare what was said from each past point with what came."""
    n = len(y)
    origins = [t for t in range(max(first, n - 120), n) if np.isfinite(made[t, 0])]
    if not origins:
        return _Fit(name, made[n], np.full(steps, np.nan), math.inf, 0, log)
    squares, counts, weights, misses, sizes = np.zeros(steps), np.zeros(steps), np.zeros(steps), 0.0, 0.0
    for t in origins:
        recent = 0.985 ** (n - 1 - t)                        # a business that grew makes larger errors now than last year
        for h in range(min(steps, n - t)):
            off = shape[t + h] - made[t, h]
            squares[h] += recent * off * off
            weights[h] += recent
            counts[h] += 1
            said = math.expm1(min(700.0, made[t, h])) if log else made[t, h]
            misses += abs(y[t + h] - said)
            sizes += abs(y[t + h])
    known = counts >= min(4, len(origins))
    if not known.any():
        known = counts > 0
    h = np.arange(1, steps + 1)[known]
    variance = squares[known] / weights[known]
    # Errors grow with the distance. A straight line through their squares keeps the range smooth and never shrinking.
    weight = np.sqrt(counts[known])
    if len(h) > 2:
        slope, base = np.polyfit(h, variance, 1, w=weight)
        if slope < 0:
            slope, base = 0.0, float(np.average(variance, weights=counts[known]))
        elif base < 0:
            slope, base = float((variance * h * counts[known]).sum() / (h * h * counts[known]).sum()), 0.0
    else:
        slope, base = 0.0, float(variance.max())
    spread = np.sqrt(np.maximum(base + slope * np.arange(1, steps + 1), variance.min() * 0.25))
    return _Fit(name, made[n], spread, misses / sizes if sizes else math.inf, len(origins), log)


# Words -------------------------------------------------------------------------------------------

def _words(out: Forecast) -> str:
    unit, first, last = out.unit, out.points[0], out.points[-1]
    digits = 0 if abs(first.value) >= 100 else None

    def said(value: float) -> str:
        return show(value, unit, digits=digits)

    text = [f"The next {out.grain} should bring about {said(first.value)}, likely between {said(first.low)} and {said(first.high)}."]
    if len(out.points) > 1:
        when = _said(last.time, out.grain)
        text.append(f"{when[:1].upper()}{when[1:]} it is about {said(last.value)}, between {said(last.low)} and {said(last.high)}.")
    if out.error is not None:
        text.append(f"Tried on the past, it was off by {percent(out.error)} on average.")
    return " ".join(text + out.notes)


def _when(time: dt.datetime, grain: str) -> dt.date | dt.datetime:
    return time if grain == "hour" else time.date()


def _said(time: dt.datetime, grain: str) -> str:
    if grain == "hour":
        return f"at {time:%H:%M} on {time.day} {time:%B %Y}"
    if grain == "month":
        return f"in {time:%B %Y}"
    if grain == "year":
        return f"in {time.year}"
    return f"{'on' if grain == 'day' else f'in the {grain} from'} {time.day} {time:%B %Y}"


def _whole(value: float) -> float | int:
    return int(value) if float(value).is_integer() else float(value)


def _title(name: str) -> str:
    return name[:1].upper() + name[1:].replace("_", " ")
