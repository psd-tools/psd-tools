"""Fit a rendering rule from twin cells: solve a factor, then bin it by its input."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

_MIN_SPAN = 0.05  # below this a channel cannot tell the effect from the base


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
