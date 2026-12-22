"""Moving a layer with ``left``, ``top`` and ``offset``."""

import warnings
from typing import Any

import pytest

from psd_tools import PSDImage
from psd_tools.api.layers import Artboard, FillLayer, Group, Layer, ShapeLayer
from psd_tools.constants import Tag
from psd_tools.psd.tagged_blocks import TaggedBlock
from psd_tools.psd.vector import ClipboardRecord, Subpath

from ..utils import full_name

VECTOR_MASKED = ("clipping-mask2.psd", "Rounded Rectangle 1")
SMART_OBJECT = ("artboard-duplicate.psd", "smart")
TYPE = ("adjustment-fillers.psd", "TEXT")
MOVABLE = [VECTOR_MASKED, SMART_OBJECT, TYPE]


def _pick(fixture: tuple[str, str]) -> tuple[PSDImage, Layer]:
    psd = PSDImage.open(full_name(fixture[0]))
    return psd, next(layer for layer in psd.descendants() if layer.name == fixture[1])


def _knots(layer: Layer) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for key in (Tag.VECTOR_MASK_SETTING1, Tag.VECTOR_MASK_SETTING2):
        setting = layer.tagged_blocks.get_data(key)
        for subpath in setting.path if setting is not None and setting.path else ():
            if isinstance(subpath, Subpath):
                for knot in subpath:
                    points.extend((knot.preceding, knot.anchor, knot.leaving))
    return points


def _geometry(layer: Layer) -> list[Any]:
    """Everything a move shifts, except the record bounds."""
    blocks = layer.tagged_blocks
    mask = layer.low_level.mask_data
    geometry: list[Any] = [
        _knots(layer),
        list(blocks.get_data(Tag.REFERENCE_POINT) or ()),
        mask and [mask.left, mask.top, mask.right, mask.bottom],
        mask and [mask.real_left, mask.real_top, mask.real_right, mask.real_bottom],
    ]
    for key in (Tag.PLACED_LAYER1, Tag.PLACED_LAYER2):
        placed = blocks.get_data(key)
        geometry.append(placed and tuple(placed.transform))
    text = blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
    geometry.append(text and tuple(text.transform))
    return geometry


@pytest.mark.parametrize("fixture", MOVABLE, ids=[f[1] for f in MOVABLE])
def test_setters_move_what_duplicate_offset_moves(fixture: tuple[str, str]) -> None:
    _, source = _pick(fixture)
    _, moved = _pick(fixture)
    expected = _geometry(_pick(fixture)[1])
    copy = source.duplicate(offset=(37, -23))
    moved.offset = (moved.left + 37, moved.top + -23)

    assert _geometry(moved) == _geometry(copy)
    assert _geometry(moved) != expected
    assert moved.bbox == copy.bbox


def test_moving_a_layer_moves_the_vector_mask_seen_through_a_cached_wrapper() -> None:
    psd, layer = _pick(VECTOR_MASKED)
    vector_mask = layer.vector_mask
    assert vector_mask is not None
    left, top, right, bottom = vector_mask.bbox

    layer.left += psd.width // 2
    layer.top += psd.height // 4

    assert layer.vector_mask is vector_mask
    assert vector_mask.bbox == pytest.approx(
        (left + 0.5, top + 0.25, right + 0.5, bottom + 0.25), abs=0.01
    )


def test_moving_a_layer_follows_through_a_save(tmp_path: Any) -> None:
    psd, layer = _pick(VECTOR_MASKED)
    original = _knots(layer)
    layer.offset = (layer.left + 12, layer.top + 7)
    assert _knots(layer) != original
    psd.save(tmp_path / "moved.psd")
    reopened = next(
        other
        for other in PSDImage.open(tmp_path / "moved.psd").descendants()
        if other.name == layer.name
    )
    assert reopened.offset == layer.offset
    assert [v for point in _knots(reopened) for v in point] == pytest.approx(
        [v for point in _knots(layer) for v in point]
    )


def test_offset_moves_in_one_step() -> None:
    psd, layer = _pick(VECTOR_MASKED)
    before = psd.revision
    layer.offset = (layer.left + 5, layer.top + 6)
    assert psd.revision == before + 1


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_assigning_the_current_position_is_not_a_move(name: str) -> None:
    psd, layer = _pick(VECTOR_MASKED)
    layer.tagged_blocks[Tag.TYPE_TOOL_INFO] = TaggedBlock(
        key=Tag.TYPE_TOOL_INFO, data=b"opaque"
    )
    before, revision = _geometry(layer), psd.revision
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        setattr(layer, name, getattr(layer, name))
    assert _geometry(layer) == before
    assert psd.revision == revision


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_a_move_the_vector_path_cannot_store_changes_nothing(name: str) -> None:
    psd, layer = _pick(VECTOR_MASKED)
    before = (_geometry(layer), layer.offset, layer.bbox, psd.revision)
    far = psd.width * 129
    value: Any = (far, far) if name == "offset" else far

    with pytest.raises(ValueError, match="vector path"):
        setattr(layer, name, value)

    assert (_geometry(layer), layer.offset, layer.bbox, psd.revision) == before


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_a_huge_move_of_a_vector_path_is_a_value_error(name: str) -> None:
    _, layer = _pick(VECTOR_MASKED)
    before = _geometry(layer)
    value: Any = (10**400, 0) if name == "offset" else 10**400
    with pytest.raises(ValueError, match="vector path"):
        setattr(layer, name, value)
    assert _geometry(layer) == before


def test_a_path_shared_by_two_subpaths_moves_once() -> None:
    psd, layer = _pick(VECTOR_MASKED)
    setting = layer.tagged_blocks.get_data(Tag.VECTOR_MASK_SETTING1)
    subpath = next(item for item in setting.path if isinstance(item, Subpath))
    setting.path.append(subpath)
    anchor = subpath[0].anchor

    layer.left += psd.width // 2

    assert subpath[0].anchor[1] == pytest.approx(anchor[1] + 0.5)


def test_moving_a_layer_warns_about_data_it_cannot_move() -> None:
    _, layer = _pick(VECTOR_MASKED)
    setting = layer.tagged_blocks.get_data(Tag.VECTOR_MASK_SETTING1)
    setting.path.append(ClipboardRecord())
    layer.tagged_blocks[Tag.TYPE_TOOL_INFO] = TaggedBlock(
        key=Tag.TYPE_TOOL_INFO, data=b"opaque"
    )
    with pytest.warns(UserWarning, match="clipboard path record") as record:
        layer.left += 3
    assert "legacy type data" in str(record[0].message)
    assert record[0].filename == __file__


@pytest.mark.parametrize("kind", [Group, Artboard])
def test_duplicating_a_container_attributes_warnings_to_the_caller(kind: type) -> None:
    container: Any = next(
        layer
        for fixture in ("artboard-duplicate.psd", "clipping-mask2.psd")
        for layer in PSDImage.open(full_name(fixture)).descendants()
        if type(layer) is kind and isinstance(layer, Group) and len(layer) > 0
    )
    flagged = [container, *container.descendants()]
    for layer in flagged:
        layer.tagged_blocks[Tag.TYPE_TOOL_INFO] = TaggedBlock(
            key=Tag.TYPE_TOOL_INFO, data=b"opaque"
        )
    with pytest.warns(UserWarning, match="legacy type data") as record:
        container.duplicate(offset=(5, 5))
    assert len(record) == len(flagged)
    assert {w.filename for w in record} == {__file__}


@pytest.mark.parametrize("name", ["left", "top", "offset"])
@pytest.mark.parametrize("kind", [Group, Artboard, ShapeLayer])
def test_layers_without_a_writable_position_refuse_to_move(
    kind: type, name: str
) -> None:
    layer = next(
        layer
        for fixture in (
            "artboard-duplicate.psd",
            "clipping-mask2.psd",
            "vector-mask.psd",
        )
        for layer in PSDImage.open(full_name(fixture)).descendants()
        if type(layer) is kind
    )
    value: Any = (1, 1) if name == "offset" else 1
    with pytest.raises(NotImplementedError):
        setattr(layer, name, value)


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_a_warning_raised_as_an_error_changes_nothing(name: str) -> None:
    psd, layer = _pick(VECTOR_MASKED)
    layer.tagged_blocks[Tag.TYPE_TOOL_INFO] = TaggedBlock(
        key=Tag.TYPE_TOOL_INFO, data=b"opaque"
    )
    before = (_geometry(layer), layer.offset, layer.bbox, psd.revision)
    value: Any = (layer.left + 3, layer.top + 3) if name == "offset" else 3

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(UserWarning, match="legacy type data"):
            setattr(layer, name, value)

    assert (_geometry(layer), layer.offset, layer.bbox, psd.revision) == before


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_moving_a_fill_layer_keeps_its_canvas_sized_extent(name: str) -> None:
    psd = PSDImage.open(full_name("gradient-fill.psd"))
    layer = next(
        layer for layer in psd.descendants() if layer.name == "Gradient Fill 1"
    )
    assert not layer.low_level.right
    size = layer.size

    setattr(layer, name, (5, 6) if name == "offset" else 5)

    assert layer.size == size


@pytest.mark.parametrize("name", ["left", "top"])
@pytest.mark.parametrize("filename", ["gradient-fill.psd", "opacity-fill.psd"])
def test_a_fill_layer_moved_just_off_the_canvas_keeps_its_size(
    filename: str, name: str
) -> None:
    psd = PSDImage.open(full_name(filename))
    layer = next(layer for layer in psd.descendants() if isinstance(layer, FillLayer))
    assert layer.bbox == psd.bbox
    size = layer.size

    setattr(layer, name, -(layer.width if name == "left" else layer.height))

    assert (layer.right if name == "left" else layer.bottom) == 0
    assert layer.size == size


@pytest.mark.parametrize("name", ["left", "top", "offset"])
def test_a_move_beyond_the_storable_range_changes_nothing(name: str) -> None:
    psd, layer = _pick(TYPE)
    assert layer.tagged_blocks.get_data(Tag.REFERENCE_POINT) is not None
    before = (_geometry(layer), layer.offset, layer.bbox, psd.revision)
    value: Any = (10**400, 0) if name == "offset" else 10**400

    with pytest.raises(ValueError, match="offset"):
        setattr(layer, name, value)

    assert (_geometry(layer), layer.offset, layer.bbox, psd.revision) == before
