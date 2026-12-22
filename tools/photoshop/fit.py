"""Fit a rendering rule from twin cells: solve a factor, then bin it by its input."""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from tools.photoshop import spec
from tools.photoshop.pair import Pair

if TYPE_CHECKING:
    from tools.photoshop.candidates import Candidate

_MIN_SPAN = 0.05  # below this a channel cannot tell the effect from the base
_MIN_BIN = 8  # a smaller bin says nothing about spread


class Bin(NamedTuple):
    """Solved values that share one input level."""

    level: float
    size: int
    low: float
    median: float
    high: float

    @property
    def spread(self) -> float:
        """``high - low``: near zero when the input alone determines the factor."""
        return self.high - self.low


def solve_factor(
    on: NDArray[np.floating],
    off: NDArray[np.floating],
    color: tuple[float, float, float],
    channel: int,
) -> NDArray[np.floating]:
    """Solve ``on = off + factor * (color - off)`` for ``factor`` in one channel.

    ``on`` and ``off`` are the twin cells' ``(H, W, C)`` pixels in 0..1. A pixel
    whose ``off`` is within ``_MIN_SPAN`` of ``color`` has no signal and is NaN.
    """
    base = off[..., channel].astype(np.float64)
    span = color[channel] - base
    delta = on[..., channel].astype(np.float64) - base
    solved = np.full(base.shape, np.nan)
    usable = np.abs(span) >= _MIN_SPAN
    solved[usable] = delta[usable] / span[usable]
    return solved


def bin_by_input(
    inputs: NDArray[np.floating],
    solved: NDArray[np.floating],
    step: float,
) -> list[Bin]:
    """Group ``solved`` by ``inputs`` rounded to ``step``, skipping NaN, ascending."""
    if not (np.isfinite(step) and step > 0):
        raise ValueError(f"step must be finite and positive, got {step}")
    keep = ~np.isnan(solved) & ~np.isnan(inputs)
    levels = np.rint(inputs[keep] / step) * step
    values = solved[keep]
    return [
        Bin(
            float(level),
            int(group.size),
            float(group.min()),
            float(np.median(group)),
            float(group.max()),
        )
        for level in np.unique(levels)
        for group in [values[levels == level]]
    ]


@dataclass(frozen=True)
class Fit:
    """One candidate scored against a pair.

    ``spread`` is the mean spread of the bins with at least ``_MIN_BIN`` pixels,
    the ranking score; it is infinite when no bin qualifies.
    ``mean_levels`` and ``max_levels`` are the 8-bit error of rebuilding ``on``
    from the median curve.
    """

    candidate: Candidate
    bins: list[Bin]
    spread: float
    mean_levels: float
    max_levels: float


def fit(
    pair: Pair,
    candidates: Iterable[Candidate],
    step: float = 0.01,
    channel: int | None = None,
) -> list[Fit]:
    """Score each candidate on the pixels the effect can reach; best first.

    Only pixels outside the matte count, since the effect draws nowhere else.
    Each input is shifted and scaled so its range there is 0..1, and ``step`` is a
    fraction of that range; the curve's levels are in the same unit.
    ``channel`` defaults to the one with the most usable pixels. Only ``normal``
    blend mode is solved; any other raises ``ValueError``.
    """
    mode = pair.effect.get("mode", "normal")
    if mode != "normal":
        raise ValueError(f"fit solves normal blend mode only, not {mode!r}")
    _color(pair)
    if channel is None:
        channel = max(
            range(3), key=lambda c: np.count_nonzero(_usable(pair, c) & _outside(pair))
        )
    solved = solve_factor(pair.on, pair.off, _color(pair), channel)
    solved[~_outside(pair)] = np.nan
    scored = [
        _score(pair, candidate, solved, step, channel) for candidate in candidates
    ]
    return sorted(scored, key=lambda result: result.spread)


def _color(pair: Pair) -> tuple[float, float, float]:
    if pair.color is None:
        raise ValueError(f"{pair.effect_kind} has no single colour to solve against")
    return pair.color


def _outside(pair: Pair) -> NDArray[np.bool_]:
    return np.asarray(pair.matte == 0)


def _usable(pair: Pair, channel: int) -> NDArray[np.bool_]:
    return np.asarray(
        np.abs(_color(pair)[channel] - pair.off[..., channel]) >= _MIN_SPAN
    )


def _score(
    pair: Pair,
    candidate: Candidate,
    solved: NDArray[np.floating],
    step: float,
    channel: int,
) -> Fit:
    inputs = candidate(pair)
    scored = inputs[~np.isnan(solved) & ~np.isnan(inputs)]
    if scored.size:
        low, span = scored.min(), np.ptp(scored)
        inputs = (inputs - low) / span if span > 0 else inputs - low
    bins = bin_by_input(inputs, solved, step)
    reliable = [b.spread for b in bins if b.size >= _MIN_BIN]
    if not reliable:
        return Fit(candidate, bins, float("inf"), float("nan"), float("nan"))
    spread = float(np.mean(reliable))
    keep = ~np.isnan(solved) & ~np.isnan(inputs)
    curve = np.interp(inputs[keep], [b.level for b in bins], [b.median for b in bins])
    base = pair.off[..., channel][keep]
    rebuilt = base + curve * (_color(pair)[channel] - base)
    error = np.abs(rebuilt - pair.on[..., channel][keep]) * 255
    return Fit(candidate, bins, spread, float(error.mean()), float(error.max()))


def format_curve(result: Fit) -> str:
    """The transfer curve as an aligned table."""
    rows = ["level     size      low   median     high"]
    rows += [
        f"{b.level:5.2f}  {b.size:7d}  {b.low:7.3f}  {b.median:7.3f}  {b.high:7.3f}"
        for b in result.bins
    ]
    return "\n".join(rows)


def plot_curve(result: Fit, path: Path, size: tuple[int, int] = (480, 320)) -> None:
    """Draw the median curve over its low..high band as a PNG."""
    width, height = size
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    if result.bins:
        top = max(1.0, *(b.high for b in result.bins))
        xmax = max(b.level for b in result.bins) or 1.0

        def point(level: float, value: float) -> tuple[float, float]:
            return level / xmax * (width - 1), (1 - value / top) * (height - 1)

        for b in result.bins:
            draw.line([point(b.level, b.low), point(b.level, b.high)], fill="#bbbbbb")
        draw.line([point(b.level, b.median) for b in result.bins], fill="#d62728")
    image.save(path)


def _grid(text: str) -> list[float]:
    parts = [float(p) for p in text.split(":")]
    if not all(np.isfinite(parts)):
        raise ValueError(f"grid values must be finite, got {text!r}")
    if len(parts) == 1:
        return parts
    if len(parts) != 3 or parts[2] <= 0 or parts[1] < parts[0]:
        raise ValueError(f"expected VALUE or START:STOP:STEP, got {text!r}")
    start, stop, increment = parts
    count = int(np.floor((stop - start) / increment + 1e-9)) + 1
    return [round(start + i * increment, 10) for i in range(count)]


def parse_candidate(text: str) -> list[Candidate]:
    """Parse ``name`` or ``name:key=VALUE|START:STOP:STEP[,key=...]`` into candidates."""
    from tools.photoshop.candidates import expand  # noqa: PLC0415  # needs scipy

    name, _, rest = text.partition(":")
    grid: dict[str, list[float]] = {}
    for item in filter(None, rest.split(",")):
        key, sep, value = item.partition("=")
        if not sep:
            raise ValueError(f"expected key=value in {item!r}")
        grid[key] = _grid(value)
    return expand(name, grid)


def main(argv: list[str] | None = None) -> int:
    """Rank candidates for one case and print the best one's transfer curve."""
    parser = argparse.ArgumentParser(
        description="Fit a rendering rule from a twin pair"
    )
    parser.add_argument("spec", type=Path)
    parser.add_argument("psd", type=Path)
    parser.add_argument("case")
    parser.add_argument("--candidate", action="append", required=True)
    parser.add_argument("--step", type=float, default=0.01)
    parser.add_argument("--channel", type=int, choices=range(3))
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--png", type=Path)
    args = parser.parse_args(argv)
    pair = Pair.load(args.psd, spec.load(args.spec), args.case)
    candidates = [c for text in args.candidate for c in parse_candidate(text)]
    ranked = fit(pair, candidates, args.step, args.channel)
    if not ranked:
        parser.error("no candidates to fit")
    for result in ranked[: args.top]:
        print(
            f"{result.candidate.name} {result.candidate.params}: "
            f"spread {result.spread:.4f}, error mean {result.mean_levels:.2f} "
            f"max {result.max_levels:.1f} levels"
        )
    print()
    print(format_curve(ranked[0]))
    if args.png:
        plot_curve(ranked[0], args.png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
