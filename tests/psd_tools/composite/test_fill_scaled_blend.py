"""Fill scale of the Dodge/Burn family against Photoshop 27.4.0 renders."""

import importlib

import numpy as np
import pytest
from PIL import Image

from psd_tools import PSDImage
from psd_tools.constants import BlendMode, ColorMode, Knockout, Tag

from ..utils import full_name
from .test_color_dodge_fill import make_document

composite_module = importlib.import_module("psd_tools.composite.composite")

MODES = {
    "lineardodge": BlendMode.LINEAR_DODGE,
    "colorburn": BlendMode.COLOR_BURN,
    "vivid": BlendMode.VIVID_LIGHT,
    "linearburn": BlendMode.LINEAR_BURN,
}


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("fill", [2, 128, 204, 255])
@pytest.mark.parametrize("flag", [0, 1])
@pytest.mark.parametrize("mode", MODES)
def test_fill_scales_source_like_photoshop(
    mode: str, flag: int, fill: int, force: bool
) -> None:
    doc = make_document(fill=fill, flag=bool(flag))
    doc[-1].blend_mode = MODES[mode]
    with Image.open(
        full_name(f"fill-scaled-blend/{mode}-flag{flag}-fill{fill}-reference.png")
    ) as image:
        expected = np.asarray(image.convert("RGBA"), dtype=np.float32)
    rendered = doc.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    covered = (expected[:, :, 3] > 0) & (actual[:, :, 3] > 0)
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])[covered]) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    "name, depth, color_mode",
    [
        (f"{mode}-flag{flag}-fill{fill}-16bit", 16, ColorMode.RGB)
        for mode in (*MODES, "colordodge")
        for flag, fill in ((0, 128), (1, 204))
    ]
    # Photoshop offers only Linear Dodge of these modes in 32-bit.
    + [("lineardodge-flag0-fill128-32bit", 32, ColorMode.RGB)]
    + [
        (f"{mode}-flag{flag}-fill128-{space}{suffix}", depth, color_mode)
        for mode in (*MODES, "colordodge")
        for flag in (0, 1)
        for space, color_mode in (
            ("cmyk", ColorMode.CMYK),
            ("gray", ColorMode.GRAYSCALE),
        )
        for suffix, depth in (("", 8), ("-16bit", 16))
        if depth == 8 or flag == 0
    ]
    + [
        (f"{mode}-deep-flag1-fill{fill}-knockout", 8, ColorMode.RGB)
        for mode in (*MODES, "colordodge")
        for fill in (128, 204)
    ]
    + [
        (f"{mode}-{knockout}-flag1-fill128-knockout-group", 8, ColorMode.RGB)
        for mode in ("lineardodge", "colorburn", "vivid")
        for knockout in ("shallow", "deep")
    ]
    + [
        (name, 8, ColorMode.RGB)
        for mode in (*MODES, "colordodge")
        for name in (
            f"{mode}-flag0-fill128-vmask",
            f"{mode}-flag1-fill204-vmask",
            f"{mode}-flag0-fill128-vmask-feather",
        )
    ],
)
def test_deep_documents_match_photoshop_preview(
    name: str, depth: int, color_mode: ColorMode, force: bool
) -> None:
    psd = PSDImage.open(full_name(f"fill-scaled-blend/{name}.psd"))
    assert psd.depth == depth
    assert psd.color_mode == color_mode
    assert any(layer.blend_mode != BlendMode.NORMAL for layer in psd)
    assert ("vmask" in name) == any(layer.has_vector_mask() for layer in psd)
    assert ("knockout" in name) == any(
        layer.tagged_blocks.get_data(Tag.KNOCKOUT_SETTING, 0)
        for layer in psd.descendants()
    )
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGBA"), dtype=np.float32)
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    covered = (expected[:, :, 3] > 0) & (actual[:, :, 3] > 0)
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])[covered]) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1


CLIP_CASES = [
    f"{mode}-flag{flag}-fill{fill}-clip-{base}{grouping}"
    for mode in (*MODES, "colordodge")
    for flag, fill, base, grouping in (
        (0, 204, "a128", ""),
        (0, 204, "grad", ""),
        (1, 128, "a128", ""),
        (1, 128, "grad", ""),
        (1, 204, "a192", ""),
        (1, 128, "a128", "-ungrouped"),
        (1, 128, "grad", "-ungrouped"),
    )
]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", CLIP_CASES)
def test_partially_transparent_clipping_base_matches_photoshop_preview(
    name: str, force: bool
) -> None:
    psd = PSDImage.open(full_name(f"fill-scaled-blend/{name}.psd"))
    assert psd[-1].clipping
    assert psd[-1].blend_mode != BlendMode.NORMAL
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGBA"), dtype=np.float32)
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    # Photoshop stores colour at low alpha coarsely, in Normal mode too.
    covered = expected[:, :, 3] >= 128
    assert covered.any()
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])[covered]) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1


@pytest.mark.parametrize("knockout", [Knockout.SHALLOW, Knockout.DEEP])
@pytest.mark.parametrize("mode", MODES.values())
def test_knockout_without_transparency_shapes_keeps_the_coverage_fallback(
    mode: BlendMode, knockout: Knockout
) -> None:
    doc = make_document(flag=False)
    layer = doc[-1]
    layer.blend_mode = mode
    layer.tagged_blocks.set_data(Tag.KNOCKOUT_SETTING, int(knockout))
    alpha = np.ones((32, 32, 1), dtype=np.float32)
    assert composite_module._fill_scale(layer, alpha) is None
    layer.tagged_blocks.set_data(Tag.TRANSPARENCY_SHAPES_LAYER, 1)
    assert composite_module._fill_scale(layer, alpha) == 204 / 255


BASE_CLIP_CASES = [
    f"{mode}-flag{flag}-fill{fill}-baseclip-{clip}-{grouping}"
    for mode in (*MODES, "colordodge")
    for flag, fill, clip, grouping in (
        (1, 128, "ca255", "g"),
        (1, 128, "ca128", "g"),
        (0, 128, "ca255", "g"),
        (0, 128, "ca128", "g"),
        (1, 204, "ca255", "u"),
        (1, 128, "ca128", "u"),
        (1, 128, "multiply", "g"),
        (1, 128, "multiply", "u"),
        (1, 128, "ldodge", "g"),
        (1, 128, "ldodge", "u"),
    )
]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("name", BASE_CLIP_CASES)
def test_fill_scaled_base_with_clip_layers_matches_photoshop_preview(
    name: str, force: bool
) -> None:
    psd = PSDImage.open(full_name(f"fill-scaled-blend/{name}.psd"))
    assert psd[-1].clipping
    assert psd[-2].blend_mode != BlendMode.NORMAL
    preview = psd.topil()
    assert preview is not None
    expected = np.asarray(preview.convert("RGBA"), dtype=np.float32)
    rendered = psd.composite(ignore_preview=True, force=force, apply_icc=False)
    assert rendered is not None
    actual = np.asarray(rendered.convert("RGBA"), dtype=np.float32)
    assert np.max(np.abs(actual[:, :, :3] - expected[:, :, :3])) <= 2
    assert np.max(np.abs(actual[:, :, 3] - expected[:, :, 3])) <= 1
