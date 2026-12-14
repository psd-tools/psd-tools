"""Candidate inputs for a fit: each maps a pair's matte to one value per pixel."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage  # type: ignore[import-untyped]

from tools.photoshop.pair import Pair


class Candidate(Protocol):
    """A named, parameterised map from a pair to a per-pixel input."""

    @property
    def name(self) -> str:
        """The candidate's registered name."""
        ...

    @property
    def params(self) -> dict[str, float]:
        """The parameter values that distinguish this instance."""
        ...

    def __call__(self, pair: Pair) -> NDArray[np.floating]:
        """The input value at every pixel of the pair's cell."""
        ...


@dataclass(frozen=True)
class Distance:
    """Euclidean distance in pixels to the nearest pixel with matte of 0.5 or more."""

    name: ClassVar[str] = "distance"

    @property
    def params(self) -> dict[str, float]:
        """The parameter values that distinguish this instance."""
        return {}

    def __call__(self, pair: Pair) -> NDArray[np.floating]:
        """The input value at every pixel of the pair's cell."""
        return np.asarray(ndimage.distance_transform_edt(pair.matte < 0.5))


@dataclass(frozen=True)
class Gaussian:
    """The matte blurred with a Gaussian of standard deviation ``sigma`` pixels."""

    sigma: float
    name: ClassVar[str] = "gaussian"

    @property
    def params(self) -> dict[str, float]:
        """The parameter values that distinguish this instance."""
        return {"sigma": self.sigma}

    def __call__(self, pair: Pair) -> NDArray[np.floating]:
        """The input value at every pixel of the pair's cell."""
        return ndimage.gaussian_filter(pair.matte, self.sigma, mode="constant")


@dataclass(frozen=True)
class Box:
    """The matte averaged over a square window ``width`` pixels wide (a whole number)."""

    width: float
    name: ClassVar[str] = "box"

    def __post_init__(self) -> None:
        if self.width < 1 or self.width != int(self.width):
            raise ValueError(
                f"width must be a whole number of pixels, got {self.width}"
            )

    @property
    def params(self) -> dict[str, float]:
        """The parameter values that distinguish this instance."""
        return {"width": self.width}

    def __call__(self, pair: Pair) -> NDArray[np.floating]:
        """The input value at every pixel of the pair's cell."""
        size = int(self.width)
        return ndimage.uniform_filter(pair.matte, size, mode="constant")


@dataclass(frozen=True)
class Intermediate:
    """Any per-pixel array ``fn(pair)`` computes, such as a renderer stage."""

    name: str
    fn: Callable[[Pair], NDArray[np.floating]]

    @property
    def params(self) -> dict[str, float]:
        """The parameter values that distinguish this instance."""
        return {}

    def __call__(self, pair: Pair) -> NDArray[np.floating]:
        """The input value at every pixel of the pair's cell."""
        return self.fn(pair)


REGISTRY: dict[str, Callable[..., Any]] = {
    Distance.name: Distance,
    Gaussian.name: Gaussian,
    Box.name: Box,
}


def expand(name: str, grid: dict[str, list[float]]) -> list[Candidate]:
    """One candidate per combination of ``grid`` values, for the registered ``name``."""
    if name not in REGISTRY:
        raise ValueError(f"unknown candidate {name!r}; choose from {sorted(REGISTRY)}")
    combos: list[dict[str, Any]] = [{}]
    for key, values in grid.items():
        combos = [{**combo, key: value} for combo in combos for value in values]
    try:
        return [REGISTRY[name](**combo) for combo in combos]
    except TypeError as error:
        raise ValueError(f"bad parameters for {name!r}: {error}") from error
