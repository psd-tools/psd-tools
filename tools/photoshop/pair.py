"""Load a twin pair: one case's cell with its effect on and the same cell with it off."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from psd_tools import PSDImage

from .effects import EFFECTS

EFFECT_KEYS = tuple(EFFECTS)


@dataclass(frozen=True)
class Pair:
    """A case's cell rendered with (``on``) and without (``off``) its effect.

    ``on`` and ``off`` are ``(H, W, 3)`` floats in 0..1, cropped to the cell in the document's own colour space, as ``color`` is. ``matte``
    is the layer's raw pixel alpha in cell coordinates, before fill, opacity and effect.
    ``effect`` is the resolved effect dict and ``color`` its colour in 0..1, or ``None``
    for an effect with no single colour, such as a pattern overlay.
    ``cell`` is the ``on`` cell's ``(left, top, right, bottom)`` in the document.
    """

    name: str
    on: NDArray[np.floating]
    off: NDArray[np.floating]
    matte: NDArray[np.floating]
    effect_kind: str
    effect: dict[str, Any]
    color: tuple[float, float, float] | None
    cell: tuple[int, int, int, int]

    @classmethod
    def load(cls, psd: PSDImage | Path, resolved: dict[str, Any], name: str) -> Pair:
        """Read case ``name`` and its twin from ``psd``, laid out by ``resolved``."""
        if not isinstance(psd, PSDImage):
            psd = PSDImage.open(psd)
        case = next((c for c in resolved["cases"] if c["name"] == name), None)
        if case is None or case.get("twin") is None:
            raise KeyError(f"{name!r} is not a case with a twin")
        twin = next(c for c in resolved["cases"] if c["name"] == case["twin"])
        image = psd.topil(apply_icc=False)
        if image is None:
            raise ValueError("the PSD has no composite")
        canvas = np.asarray(image.convert("RGB"), dtype=np.float64) / 255
        left, top, right, bottom = case["cell"]
        kind = next(k for k in EFFECT_KEYS if case[k] is not None)
        effect = case[kind]
        layer = next(layer for layer in psd.descendants() if layer.name == name)
        return cls(
            name=name,
            on=_crop(canvas, case["cell"]),
            off=_crop(canvas, twin["cell"]),
            matte=_matte(layer, case["cell"]),
            effect_kind=kind,
            effect=effect,
            color=(
                None
                if "color" not in effect
                else (
                    effect["color"][0] / 255,
                    effect["color"][1] / 255,
                    effect["color"][2] / 255,
                )
            ),
            cell=(left, top, right, bottom),
        )


def _crop(canvas: NDArray[np.floating], cell: list[int]) -> NDArray[np.floating]:
    left, top, right, bottom = cell
    return canvas[top:bottom, left:right].copy()


def _matte(layer: Any, cell: list[int]) -> NDArray[np.floating]:
    """Place the layer's pixel alpha in the cell frame, clipped to the cell."""
    left, top, right, bottom = cell
    matte = np.zeros((bottom - top, right - left))
    pixels = layer.numpy()
    if pixels is None:
        return matte
    bleft, btop, bright, bbottom = layer.bbox
    x0, y0 = max(bleft, left), max(btop, top)
    x1, y1 = min(bright, right), min(bbottom, bottom)
    if x0 < x1 and y0 < y1:
        matte[y0 - top : y1 - top, x0 - left : x1 - left] = pixels[
            y0 - btop : y1 - btop, x0 - bleft : x1 - bleft, 3
        ]
    return matte
