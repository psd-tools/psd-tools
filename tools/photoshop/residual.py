"""Compare psd-tools' render of a twin pair's cell with Photoshop's own pixels."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from psd_tools import PSDImage
from tools.photoshop import spec
from tools.photoshop.pair import Pair


@dataclass(frozen=True)
class Residual:
    """Per-pixel error, in 8-bit levels, of the renderer against Photoshop.

    ``error`` is ``(H, W)``: the largest absolute channel difference between the
    renderer's cell and ``pair.on``. ``effect`` selects the pixels the effect
    changes in Photoshop's own render (``on`` differs from ``off``).
    """

    error: NDArray[np.floating]
    effect: NDArray[np.bool_]

    @property
    def mean_levels(self) -> float:
        """Mean error over the whole cell."""
        return float(self.error.mean())

    @property
    def max_levels(self) -> float:
        """Largest error in the cell."""
        return float(self.error.max())

    @property
    def effect_mean_levels(self) -> float:
        """Mean error over the pixels the effect changes; 0 when there are none."""
        return float(self.error[self.effect].mean()) if self.effect.any() else 0.0


def residual_vs_renderer(pair: Pair, psd: PSDImage | Path) -> Residual:
    """Composite ``psd`` with ``force=True`` and diff the cell against ``pair.on``."""
    if not isinstance(psd, PSDImage):
        psd = PSDImage.open(psd)
    rendered = psd.composite(viewport=pair.cell, force=True, apply_icc=False)
    pixels = np.asarray(rendered.convert("RGB"), dtype=np.float64) / 255
    error = np.abs(pixels - pair.on).max(axis=2) * 255
    effect = np.abs(pair.on - pair.off).max(axis=2) > 0
    return Residual(error=error, effect=effect)


def save_heatmap(result: Residual, path: Path) -> None:
    """Write the error as a greyscale PNG, the cell's largest error at full white."""
    peak = max(result.max_levels, 1.0)
    Image.fromarray((result.error / peak * 255).round().astype(np.uint8)).save(path)


def main(argv: list[str] | None = None) -> int:
    """Print how far the renderer is from Photoshop for one twin case."""
    parser = argparse.ArgumentParser(description="Renderer residual for a twin pair")
    parser.add_argument("spec", type=Path)
    parser.add_argument("psd", type=Path)
    parser.add_argument("case")
    parser.add_argument("--png", type=Path)
    args = parser.parse_args(argv)
    psd = PSDImage.open(args.psd)
    pair = Pair.load(psd, spec.load(args.spec), args.case)
    result = residual_vs_renderer(pair, psd)
    print(
        f"cell: mean {result.mean_levels:.3f} max {result.max_levels:.1f} levels; "
        f"effect pixels ({int(result.effect.sum())}): "
        f"mean {result.effect_mean_levels:.3f} levels"
    )
    if args.png:
        save_heatmap(result, args.png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
