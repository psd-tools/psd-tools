"""Out-of-range values in otherwise well-formed records raise only ValueError or OSError.

``test_malformed`` flips bytes, which rarely leaves a file parseable; these
edit one field of a parsed fixture and write it back, so the value reaches the
renderer.
"""

import contextlib
import copy
import io
from collections.abc import Callable

import numpy as np
import pytest

from psd_tools import PSDImage
from psd_tools.constants import Tag
from psd_tools.psd import PSD
from psd_tools.psd.descriptor import String, UnitFloat
from tests.conftest import HAS_COMPOSITE
from tests.psd_tools.utils import full_name

pytestmark = pytest.mark.skipif(not HAS_COMPOSITE, reason="needs composite extra")


def edited(filename: str, edit: Callable[[PSD], int]) -> bytes:
    with open(full_name(filename), "rb") as f:
        psd = PSD.read(f)
    assert edit(psd) > 0, "the fixture no longer has the field this test edits"
    out = io.BytesIO()
    psd.write(out)
    return out.getvalue()


def composite(data: bytes) -> None:
    psd = PSDImage.open(io.BytesIO(data), max_alloc_bytes=64 << 20)
    with contextlib.suppress(ValueError, OSError):
        psd.composite(force=True)


def _records(psd: PSD):  # type: ignore[no-untyped-def]
    layer_info = psd.layer_and_mask_information.layer_info
    assert layer_info is not None
    return layer_info.layer_records


def leading_merge_subpath(psd: PSD) -> int:
    count = 0
    for record in _records(psd):
        for tag in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
            if tag in record.tagged_blocks:
                path = record.tagged_blocks.get_data(tag).path
                first = next(x for x in path if hasattr(x, "operation"))
                first.operation = -1
                count += 1
    return count


def infinite_origination_bbox(psd: PSD) -> int:
    count = 0
    for record in _records(psd):
        if Tag.VECTOR_ORIGINATION_DATA not in record.tagged_blocks:
            continue
        data = record.tagged_blocks.get_data(Tag.VECTOR_ORIGINATION_DATA)
        for item in data[b"keyDescriptorList"]:
            rect = item.get(b"keyOriginShapeBBox")
            if rect is not None:
                rect[b"Left"] = UnitFloat(unit=rect[b"Left"].unit, value=float("inf"))
                count += 1
    return count


def huge_fill_box(psd: PSD) -> int:
    count = 0
    for record in _records(psd):
        if Tag.SOLID_COLOR_SHEET_SETTING in record.tagged_blocks:
            record.right = 2**31 - 1
            count += 1
    return count


def within_limit_fill_box_in_psb(psd: PSD) -> int:
    # 40,000 px is inside the PSB axis limit, so only the budget stops it.
    psd.header.version = 2
    count = 0
    for record in _records(psd):
        if Tag.SOLID_COLOR_SHEET_SETTING in record.tagged_blocks:
            record.top, record.left, record.bottom, record.right = 0, 0, 40000, 40000
            count += 1
    return count


def missing_pattern_huge_box(psd: PSD) -> int:
    count = 0
    for record in _records(psd):
        if Tag.PATTERN_FILL_SETTING in record.tagged_blocks:
            desc = record.tagged_blocks.get_data(Tag.PATTERN_FILL_SETTING)
            desc[b"Ptrn"][b"Idnt"] = String("missing\x00")
            record.top, record.left, record.bottom, record.right = 0, 0, 10, 2**31 - 1
            count += 1
    return count


def _patterns(psd: PSD):  # type: ignore[no-untyped-def]
    for tag in (Tag.PATTERNS1, Tag.PATTERNS2, Tag.PATTERNS3):
        blocks = psd.layer_and_mask_information.tagged_blocks
        if blocks is not None and tag in blocks:
            yield from blocks.get_data(tag)


def pattern_missing_color_channel(psd: PSD) -> int:
    count = 0
    for pattern in _patterns(psd):
        pattern.data.channels[1].is_written = 0
        count += 1
    return count


def pattern_extra_color_channel(psd: PSD) -> int:
    count = 0
    for pattern in _patterns(psd):
        pattern.data.channels[3] = copy.deepcopy(pattern.data.channels[0])
        count += 1
    return count


@pytest.mark.parametrize(
    "filename, edit",
    [
        ("blend-modes/color-burn.psd", leading_merge_subpath),
        ("blend-and-clipping.psd", infinite_origination_bbox),
        ("layers-minimal/pattern-fill.psd", pattern_missing_color_channel),
        ("layers-minimal/pattern-fill.psd", pattern_extra_color_channel),
        ("layer_effects.psd", pattern_missing_color_channel),
    ],
    ids=lambda x: getattr(x, "__name__", x),
)
def test_composite_raises_only_value_or_os_error(
    filename: str, edit: Callable[[PSD], int]
) -> None:
    composite(edited(filename, edit))


def test_leading_merge_subpath_is_drawn_as_a_union() -> None:
    # Every subpath in the fixture is a union already, so the edit changes nothing.
    with open(full_name("blend-modes/color-burn.psd"), "rb") as f:
        original = PSDImage.open(f).composite(force=True)
    data = edited("blend-modes/color-burn.psd", leading_merge_subpath)
    patched = PSDImage.open(io.BytesIO(data)).composite(force=True)
    assert np.array_equal(np.asarray(original), np.asarray(patched))


@pytest.mark.parametrize(
    "filename, edit, message",
    [
        ("layers-minimal/solid-color-fill.psd", huge_fill_box, "per axis"),
        ("layers-minimal/solid-color-fill.psd", within_limit_fill_box_in_psb, "budget"),
        ("layers-minimal/pattern-fill.psd", missing_pattern_huge_box, "per axis"),
    ],
    ids=lambda x: getattr(x, "__name__", None),
)
def test_fill_box_is_checked_before_allocating(
    filename: str, edit: Callable[[PSD], int], message: str
) -> None:
    psd = PSDImage.open(io.BytesIO(edited(filename, edit)), max_alloc_bytes=64 << 20)
    with pytest.raises(ValueError, match=message):
        psd.composite(force=True)
