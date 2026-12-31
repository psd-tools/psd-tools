import io
import logging
import pprint
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

import psd_tools.composite as composite_module
from psd_tools.api.layers import Group
from psd_tools.api.psd_image import PSDImage
from psd_tools.api.utils import get_transparency_index, has_transparency
from psd_tools.constants import BlendMode, ColorMode, Compression, Resource, Tag
from psd_tools.psd import PSD
from psd_tools.psd.descriptor import Double
from psd_tools.psd.image_resources import AlphaIdentifiers, ImageResource
from psd_tools.psd.layer_and_mask import LayerInfo
from psd_tools.psd.parse_limits import ParseLimitError, ParseLimits
from psd_tools.terminology import Key

from ..utils import full_name

logger = logging.getLogger(__name__)


@pytest.fixture
def fixture() -> PSDImage:
    return PSDImage.open(full_name("colormodes/4x4_8bit_rgb.psd"))


@pytest.mark.parametrize(
    "args",
    [
        ("L", (16, 24), (0,)),
        ("LA", (16, 24), (0, 255)),
        ("RGB", (16, 24), (255, 128, 64)),
        ("RGBA", (16, 24), (255, 128, 64, 255)),
        ("CMYK", (16, 24), (255, 128, 64, 128)),
    ],
)
def test_new(args: tuple[str, tuple[int, int], tuple[int, ...]]) -> None:
    PSDImage.new(*args)  # type: ignore[arg-type]


def test_frompil_psb() -> None:
    image = Image.new("RGB", (30001, 24))
    psb = PSDImage.frompil(image)
    assert psb.version == 2


@pytest.mark.parametrize("mode", ["RGBA", "LA"])
@pytest.mark.parametrize(
    "factory, depth",
    [
        ("new", 8),
        ("new", 16),
        ("new", 32),
        ("frompil", 8),
        ("fromarray", 8),
        ("fromarray", 16),
        ("fromarray", 32),
    ],
)
@pytest.mark.parametrize("reopen", [False, True])
def test_layerless_alpha_survives_adding_layers(
    mode: str, factory: str, depth: Literal[8, 16, 32], reopen: bool
) -> None:
    """Created documents retain their transparency when their first layer is added."""
    initial = Image.new(mode, (6, 4))
    if factory == "new":
        psd = PSDImage.new(mode, initial.size, depth=depth)
    elif factory == "frompil":
        psd = PSDImage.frompil(initial)
    else:
        psd = PSDImage.fromarray(np.asarray(initial), mode=mode, depth=depth)
    if reopen:
        buffer = io.BytesIO()
        psd.save(buffer)
        buffer.seek(0)
        psd = PSDImage.open(buffer)

    # new() sets an opaque compositing backdrop by default.
    psd.background_color = None
    alpha = np.tile(np.array([0, 0, 128, 128, 255, 255], dtype=np.uint8), (4, 1))
    pixels = Image.new(mode, initial.size, 255)
    pixels.putalpha(Image.fromarray(alpha))
    psd.create_pixel_layer(pixels, name="alpha")
    assert has_transparency(psd)

    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    loaded = PSDImage.open(buffer)
    expected = alpha.astype(np.float32) / 255
    np.testing.assert_allclose(loaded.toarray()[:, :, -1], expected, atol=1 / 255)
    np.testing.assert_allclose(loaded.toarray("shape")[:, :, 0], expected, atol=1 / 255)
    for force in (False, True):
        rendered = loaded.composite(force=force)
        np.testing.assert_allclose(np.asarray(rendered.getchannel("A")), alpha, atol=1)


def test_layerless_spot_channel_is_not_promoted_to_transparency() -> None:
    """Positive alpha identifiers distinguish a stored spot channel from alpha."""
    psd = PSDImage.new("RGBA", (6, 4), color=(0, 0, 0, 64))
    psd.image_resources[Resource.ALPHA_IDENTIFIERS] = ImageResource(
        key=Resource.ALPHA_IDENTIFIERS,
        data=AlphaIdentifiers([1]),  # type: ignore[arg-type,list-item]
    )
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    loaded = PSDImage.open(buffer)
    assert not has_transparency(loaded)
    loaded.create_pixel_layer(Image.new("RGBA", (6, 4), (255, 0, 0, 128)))
    assert not has_transparency(loaded)
    buffer = io.BytesIO()
    loaded.save(buffer)
    buffer.seek(0)
    reopened = PSDImage.open(buffer)
    assert not has_transparency(reopened)
    spot = reopened.topil(channel=3)
    assert spot is not None
    assert spot.getextrema() == (64, 64)


def _plane(value: int) -> bytes:
    return np.full(24, value, np.uint8).tobytes()


def test_layerless_spot_channel_before_transparency_survives_first_layer() -> None:
    """Identifiers [1, 0] put transparency after a spot plane the layer count cannot name."""
    psd = PSDImage.new("RGBA", (6, 4), color=(0, 0, 0, 200))
    header = psd.low_level.header
    header.channels = 5
    psd.low_level.image_data.set_data(
        [_plane(0)] * 3 + [_plane(77), _plane(200)], header
    )
    psd.image_resources[Resource.ALPHA_IDENTIFIERS] = ImageResource(
        key=Resource.ALPHA_IDENTIFIERS,
        data=AlphaIdentifiers([1, 0]),  # type: ignore[arg-type,list-item]
    )
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    loaded = PSDImage.open(buffer)
    assert get_transparency_index(loaded) == 4

    loaded.create_pixel_layer(Image.new("RGBA", (6, 4), (255, 0, 0, 128)))
    buffer = io.BytesIO()
    loaded.save(buffer)
    buffer.seek(0)
    spot = PSDImage.open(buffer).topil(channel=3)
    assert spot is not None
    assert spot.getextrema() == (77, 77)


def test_layerless_unnamed_extra_channels_survive_first_layer() -> None:
    """Two extra planes without identifiers name no transparency for a layer count."""
    psd = PSDImage.new("RGBA", (6, 4), color=(0, 0, 0, 200))
    header = psd.low_level.header
    header.channels = 5
    psd.low_level.image_data.set_data(
        [_plane(0)] * 3 + [_plane(77), _plane(200)], header
    )
    psd.image_resources.pop(Resource.ALPHA_IDENTIFIERS, None)
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    loaded = PSDImage.open(buffer)

    loaded.create_pixel_layer(Image.new("RGBA", (6, 4), (255, 0, 0, 128)))
    buffer = io.BytesIO()
    loaded.save(buffer)
    buffer.seek(0)
    spot = PSDImage.open(buffer).topil(channel=3)
    assert spot is not None
    assert spot.getextrema() == (77, 77)


@pytest.mark.parametrize("depth", [8, 16, 32])
@pytest.mark.parametrize(
    "mode, color",
    [
        ("RGBA", (1.0, 0.0, 0.0, 0.5)),
        ("RGBA", (1.0, 0.0, 0.0, 0.0)),
        ("LA", (0.0, 0.5)),
    ],
)
def test_new_stores_a_translucent_color_over_white(
    mode: str, color: tuple[float, ...], depth: Literal[8, 16, 32]
) -> None:
    psd = PSDImage.new(mode, (2, 2), color=color, depth=depth)
    np.testing.assert_allclose(psd.numpy()[0, 0], color, atol=2 / 255)


@pytest.mark.parametrize("color", [(255, 0, 0), (255, 0, 0, 128, 0)])
def test_new_rejects_a_wrong_number_of_values(color: tuple[int, ...]) -> None:
    with pytest.raises(ValueError, match="Invalid color"):
        PSDImage.new("RGBA", (2, 2), color=color)


def test_lab_scalar_background_widens_to_neutral_chroma_on_save() -> None:
    """A scalar background is one lightness component, as it is when compositing."""
    pytest.importorskip("scipy")
    psd = PSDImage.new("RGB", (4, 2))
    psd.low_level.header.color_mode = ColorMode.LAB
    psd.background_color = 1.0
    psd.create_pixel_layer(Image.new("RGBA", (2, 2), (0, 0, 0, 255)))
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    uncovered = PSDImage.open(buffer).toarray("color")[:, 3]
    neutral = 128 / 255
    np.testing.assert_allclose(uncovered, [[1.0, neutral, neutral]] * 2, atol=1 / 255)


@pytest.mark.parametrize(
    "filename",
    [
        "colormodes/4x4_8bit_rgb.psd",
        Path("colormodes/4x4_8bit_rgb.psd"),
    ],
)
def test_open(filename: str | Path) -> None:
    input_path = full_name(str(filename))
    PSDImage.open(input_path)
    with open(input_path, "rb") as f:
        PSDImage.open(f)


def test_save(fixture: PSDImage, tmp_path: Path) -> None:
    output_path = tmp_path / "output.psd"
    fixture.save(str(output_path))
    fixture.save(output_path)
    with open(output_path, "wb") as f:
        fixture.save(f)


def test_pilio(fixture: PSDImage) -> None:
    image = fixture.topil()
    for i in range(fixture.channels):
        fixture.topil(channel=i)
    assert image is not None
    psd = PSDImage.frompil(image, compression=Compression.RAW)
    assert psd.low_level.header == fixture.low_level.header
    assert psd.low_level.image_data == fixture.low_level.image_data


@pytest.mark.parametrize(
    "mode, pixel, tolerance",
    [
        ("RGBA", (200, 100, 50, 128), 1),
        ("LA", (100, 128), 1),
        ("RGBA", (200, 100, 50, 255), 0),
        ("LA", (100, 255), 0),
    ],
)
def test_frompil_round_trip(
    mode: str, pixel: tuple[int, ...], tolerance: int, tmp_path: Path
) -> None:
    path = tmp_path / "frompil.psd"
    PSDImage.frompil(Image.new(mode, (4, 4), pixel)).save(path)
    image = PSDImage.open(path).topil(apply_icc=False)
    assert image is not None
    assert image.mode == mode
    np.testing.assert_allclose(np.asarray(image)[0, 0], pixel, rtol=0, atol=tolerance)


@pytest.mark.parametrize("mode", ["RGBA", "LA"])
def test_frompil_matte_matches_fromarray(mode: str) -> None:
    """Every color and alpha pair is stored as fromarray() stores it."""
    color, alpha = np.meshgrid(*[np.arange(256, dtype=np.uint8)] * 2)
    bands = [color, 255 - color, color][: len(mode) - 1]
    array = np.dstack([*bands, alpha])
    actual = PSDImage.frompil(Image.fromarray(array, mode)).low_level
    expected = PSDImage.fromarray(array, mode).low_level
    assert actual.image_data.get_data(actual.header) == expected.image_data.get_data(
        expected.header
    )


def test_properties(fixture: PSDImage) -> None:
    assert fixture.name == "Root"
    assert fixture.kind == "psdimage"
    assert fixture.visible is True
    assert fixture.parent is None
    assert fixture.left == 0
    assert fixture.top == 0
    assert fixture.right == 4
    assert fixture.bottom == 4
    assert fixture.width == 4
    assert fixture.height == 4
    assert fixture.size == (4, 4)
    assert fixture.bbox == (0, 0, 4, 4)
    assert fixture.viewbox == (0, 0, 4, 4)
    assert fixture.image_resources
    assert fixture.tagged_blocks
    assert fixture.color_mode == ColorMode.RGB
    assert fixture.version == 1


def test_version() -> None:
    assert PSDImage.open(full_name("gray0.psb")).version == 2


def test_is_visible(fixture: PSDImage) -> None:
    assert fixture.is_visible() is True


def test_is_group(fixture: PSDImage) -> None:
    assert fixture.is_group() is True


def test_has_preview(fixture: PSDImage) -> None:
    assert fixture.has_preview() is True


def test_thumnail(fixture: PSDImage) -> None:
    assert fixture.has_thumbnail() is True
    assert fixture.thumbnail()


def test_repr_pretty(fixture: PSDImage) -> None:
    fixture.__repr__()
    pprint.pprint(fixture)


def test_repr_names_color_mode() -> None:
    psdimage = PSDImage.new("CMYK", (4, 2))
    assert repr(psdimage) == "PSDImage(mode=CMYK size=4x2 depth=8 channels=4)"


@pytest.mark.parametrize(
    "filename",
    [str(Path("third-party-psds") / "cactus_top.psd")],
)
def test_open2(filename: str) -> None:
    assert isinstance(PSDImage.open(full_name(filename)), PSDImage)


def test_create_pixel_layer() -> None:
    psdimage = PSDImage.new(mode="RGB", size=(100, 100))
    layer = psdimage.create_pixel_layer(
        Image.new("RGB", (50, 50), (255, 0, 0)),
        name="Red Layer",
        top=10,
        left=20,
        compression=Compression.RLE,
        opacity=128,
        blend_mode=BlendMode.MULTIPLY,
    )
    assert layer.name == "Red Layer"
    assert layer.top == 10
    assert layer.left == 20
    assert layer.opacity == 128
    assert layer.blend_mode == BlendMode.MULTIPLY
    assert len(psdimage) == 1
    assert psdimage[0] is layer


def test_create_group() -> None:
    psdimage = PSDImage.new(mode="RGB", size=(100, 100))
    layer_list = [
        psdimage.create_pixel_layer(
            Image.new("RGB", (50, 50), (0, 255, 0)),
            name="Green Layer",
        ),
    ]
    group = psdimage.create_group(
        layer_list,
        name="My Group",
        open_folder=False,
        opacity=128,
        blend_mode=BlendMode.SCREEN,
    )
    assert group.name == "My Group"
    assert group.open_folder is False
    assert len(psdimage) == 1
    assert psdimage[0] is group
    assert len(group) == 1
    assert group[0] is layer_list[0]
    assert group.opacity == 128
    assert group.blend_mode == BlendMode.SCREEN


def test_create_group_does_not_truth_test_its_iterable() -> None:
    """``layer_list`` is any iterable, so its truth value is not ours to read.

    A multi-element NumPy array raises ``ValueError`` when tested for truth, so
    truth-testing would reject a perfectly good ``Iterable[Layer]`` one frame
    before ``extend()`` accepts it (#820).
    """
    psdimage = PSDImage.new(mode="RGB", size=(100, 100))
    layer_list = np.array(
        [
            psdimage.create_pixel_layer(
                Image.new("RGB", (50, 50), (0, 255, 0)), name="Green"
            ),
            psdimage.create_pixel_layer(
                Image.new("RGB", (50, 50), (255, 0, 0)), name="Red"
            ),
        ],
        dtype=object,
    )
    with pytest.raises(ValueError):
        bool(layer_list)  # Guards the premise: a truth test raises here.

    group = psdimage.create_group(layer_list, name="My Group")

    assert [layer.name for layer in group] == ["Green", "Red"]


def test_update_record(fixture: PSDImage) -> None:
    def local(name: str) -> Any:
        return PSDImage.open(full_name(name))[0].copy_to(fixture)

    pixel_layer = local("layers/pixel-layer.psd")
    fill_layer = local("layers/solid-color-fill.psd")
    shape_layer = local("layers/shape-layer.psd")
    smart_layer = local("layers/smartobject-layer.psd")
    type_layer = local("layers/type-layer.psd")
    group_layer = local("layers/group.psd")
    assert isinstance(group_layer, Group)

    group_layer.extend([pixel_layer, fill_layer, shape_layer, smart_layer, type_layer])
    fixture.append(group_layer)
    layer_info = fixture.low_level.layer_and_mask_information.layer_info
    assert layer_info is not None

    assert layer_info.layer_count == 9

    assert layer_info.layer_records[0] is fixture[0].low_level
    assert layer_info.layer_records[1] is fixture[1].low_level

    assert layer_info.layer_records[2] is group_layer._bounding_record
    assert layer_info.layer_records[3] is pixel_layer.low_level
    assert layer_info.layer_records[4] is fill_layer.low_level
    assert layer_info.layer_records[5] is shape_layer.low_level
    assert layer_info.layer_records[6] is smart_layer.low_level
    assert layer_info.layer_records[7] is type_layer.low_level
    assert layer_info.layer_records[8] is group_layer.low_level

    assert layer_info.channel_image_data[0] is fixture[0]._channels
    assert layer_info.channel_image_data[1] is fixture[1]._channels

    assert layer_info.channel_image_data[2] is group_layer._bounding_channels
    assert layer_info.channel_image_data[3] is pixel_layer._channels
    assert layer_info.channel_image_data[4] is fill_layer._channels
    assert layer_info.channel_image_data[5] is shape_layer._channels
    assert layer_info.channel_image_data[6] is smart_layer._channels
    assert layer_info.channel_image_data[7] is type_layer._channels
    assert layer_info.channel_image_data[8] is group_layer._channels


def test_is_updated() -> None:
    psd = PSDImage.open(full_name("hidden-groups.psd"))
    assert not psd.is_updated()
    psd[0].visible = False
    assert psd.is_updated()

    psd = PSDImage.open(full_name("clipping-mask.psd"))
    assert not psd.is_updated()
    layer_1 = psd[1]
    assert isinstance(layer_1, Group)
    layer_1[2].clipping = False
    assert psd.is_updated()


def test_revision_counts_every_edit_but_only_visual_ones_stale_the_preview() -> None:
    psd = PSDImage.open(full_name("hidden-groups.psd"))
    assert psd.revision == 0

    psd[0].name = "renamed"
    assert psd.revision == 1
    assert not psd.is_updated()

    psd[0].visible = not psd[0].visible
    assert psd.revision == 2
    assert psd.is_updated()

    psd[0].name = "renamed"  # no change, no count
    assert psd.revision == 2


def test_save_clears_preview_staleness_but_not_the_revision(tmp_path: Path) -> None:
    pytest.importorskip("aggdraw")
    psd = PSDImage.open(full_name("hidden-groups.psd"))
    psd[0].visible = False
    revision = psd.revision
    assert psd.is_updated()

    psd.save(tmp_path / "out.psd")

    assert not psd.is_updated()
    assert psd.revision == revision
    psd[0].visible = True
    assert psd.is_updated()


def test_composite_still_renders_after_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("aggdraw")
    calls: list[Any] = []

    def spy(*args: Any, **kwargs: Any) -> Image.Image:
        calls.append((args, kwargs))
        return Image.new("RGBA", (1, 1))

    monkeypatch.setattr("psd_tools.composite.composite_pil", spy)
    psd = PSDImage.open(full_name("hidden-groups.psd"))
    layer = next(layer for layer in psd.descendants() if not layer.is_group())
    psd[0].visible = False
    psd.save(tmp_path / "out.psd")
    assert not psd.is_updated()

    layer.composite()
    assert calls[-1][0][5] is True  # force

    calls.clear()
    psd.composite()
    assert len(calls) == 1


def test_mark_updated_after_an_out_of_contract_edit() -> None:
    """``mark_updated()`` is how an edit the API cannot see gets counted.

    The effects proxy is read-only, so a colour change goes through the
    ``descriptor`` escape hatch, which sets no flag. Without a public way to
    set it afterwards the document goes on believing a preview that no longer
    matches its layers (#831).
    """
    psd = PSDImage.open(full_name("layer_effects.psd"))
    psd[6].effects[0].low_level[Key.Color][Key.Red] = Double(255.0)
    assert not psd.is_updated()

    psd.mark_updated()
    assert psd.is_updated()


def test_save_without_composite_dependencies(tmp_path: Path, caplog: Any) -> None:
    """Test that save works gracefully without composite dependencies."""
    # Create a simple PSD and modify it
    psdimage = PSDImage.new(mode="RGB", size=(100, 100))
    psdimage.create_pixel_layer(
        Image.new("RGB", (50, 50), (255, 0, 0)),
        name="Test Layer",
    )

    # Mark as updated
    assert psdimage.is_updated()

    output_path = tmp_path / "test_no_composite.psd"

    # Mock the compositor to raise ImportError (simulating missing
    # dependencies). `save()` reaches the array form directly, not the
    # `composite()` method, so the module function is what has to be patched.
    def mock_composite(*args: Any, **kwargs: Any) -> None:
        raise ImportError("No module named 'scipy'")

    with patch("psd_tools.composite.composite", side_effect=mock_composite):
        # Should not raise, should log warning
        with caplog.at_level(logging.WARNING):
            psdimage.save(str(output_path))

    # Verify file was saved
    assert output_path.exists()

    # Verify warning was logged
    assert "Failed to update preview image" in caplog.text
    assert "pip install 'psd-tools[composite]'" in caplog.text

    # Verify saved file can be read back
    loaded = PSDImage.open(output_path)
    assert len(loaded) == 1
    assert loaded[0].name == "Test Layer"


def test_save_rgba_pixel_layer(tmp_path: Path):
    # create an RGBA PSD with a layer
    psd = PSDImage.new("RGBA", (32, 48))
    psd.create_pixel_layer(Image.linear_gradient("L").resize(psd.size), "layer1")
    psd.save(tmp_path / "tmp.psd")

    # check that the updated preview image has the expected number of channels
    assert len(psd.low_level.image_data.get_data(psd.low_level.header)) == 4


# --- background_color tests ---


def test_background_color_default() -> None:
    """background_color defaults to 0.0 (black) matching the default color=0."""
    psdimage = PSDImage.new("RGB", (16, 16))
    assert psdimage.background_color == 0.0


def test_background_color_setter() -> None:
    """background_color setter accepts float, tuple, int, and None."""
    psdimage = PSDImage.new("RGB", (16, 16))

    psdimage.background_color = 1.0
    assert psdimage.background_color == 1.0

    psdimage.background_color = (1.0, 0.5, 0.0)
    assert psdimage.background_color == (1.0, 0.5, 0.0)

    psdimage.background_color = None
    assert psdimage.background_color is None

    # int is normalized as pixel value via document depth (8-bit: /255)
    psdimage.background_color = 255
    assert psdimage.background_color == 1.0

    psdimage.background_color = 0
    assert psdimage.background_color == 0.0

    psdimage.background_color = 128
    assert abs(psdimage.background_color - 128 / 255) < 1e-9  # type: ignore[operator]

    # Mixed int/float sequence: each element dispatched by type
    psdimage.background_color = (1.0, 128, 0.5)
    expected = (1.0, 128 / 255, 0.5)
    assert psdimage.background_color is not None
    for a, b in zip(psdimage.background_color, expected, strict=True):  # type: ignore[arg-type]
        assert abs(a - b) < 1e-9

    # list input accepted (any Sequence works)
    psdimage.background_color = [1.0, 0.5, 0.0]
    assert psdimage.background_color == (1.0, 0.5, 0.0)


def test_background_color_setter_invalid() -> None:
    """background_color setter rejects invalid types and out-of-range values."""
    psdimage = PSDImage.new("RGB", (16, 16))
    with pytest.raises(TypeError):
        psdimage.background_color = "white"  # type: ignore[assignment]
    # Out-of-range float
    with pytest.raises(ValueError):
        psdimage.background_color = 2.0
    # Out-of-range int for 8-bit depth
    with pytest.raises(ValueError):
        psdimage.background_color = 256  # type: ignore[assignment]
    # Out-of-range tuple component
    with pytest.raises(ValueError):
        psdimage.background_color = (1.0, 1.5, 0.0)


def test_background_color_setter_invalid_channel_count() -> None:
    """background_color setter rejects sequences with wrong channel count."""
    rgb = PSDImage.new("RGB", (16, 16))
    # Too few channels for RGB (expects 3)
    with pytest.raises(ValueError, match="Expected 3 color channel"):
        rgb.background_color = (1.0, 0.5)
    # Too many channels for RGB
    with pytest.raises(ValueError, match="Expected 3 color channel"):
        rgb.background_color = (1.0, 0.5, 0.3, 0.2)

    cmyk = PSDImage.new("CMYK", (16, 16))
    # Wrong count for CMYK (expects 4)
    with pytest.raises(ValueError, match="Expected 4 color channel"):
        cmyk.background_color = (0.0, 0.0, 0.0)

    gray = PSDImage.new("L", (16, 16))
    # Wrong count for Grayscale (expects 1)
    with pytest.raises(ValueError, match="Expected 1 color channel"):
        gray.background_color = (0.5, 0.5)

    # Duotone stores one grayscale channel, so it expects 1 like grayscale --
    # not one per ink. A second component would have no channel to be written
    # to (#733).
    duotone = PSDImage.new("DUOTONE", (16, 16))
    with pytest.raises(ValueError, match="Expected 1 color channel"):
        duotone.background_color = (0.5, 0.5)

    # Scalar input is always valid regardless of color mode
    rgb.background_color = 1.0
    assert rgb.background_color == 1.0

    # Correct channel counts are accepted
    rgb.background_color = (1.0, 0.5, 0.0)
    assert rgb.background_color == (1.0, 0.5, 0.0)
    cmyk.background_color = (0.0, 0.0, 0.0, 0.0)
    assert cmyk.background_color == (0.0, 0.0, 0.0, 0.0)
    gray.background_color = (0.5,)
    assert gray.background_color == (0.5,)
    duotone.background_color = (0.5,)
    assert duotone.background_color == (0.5,)


def test_new_with_float_color() -> None:
    """new() with float color fills ImageData and sets background_color."""
    psdimage = PSDImage.new("RGB", (4, 4), color=1.0)
    assert psdimage.background_color == 1.0
    channels = psdimage.low_level.image_data.get_data(psdimage.low_level.header)
    assert isinstance(channels, list)
    # All 3 RGB channels should be filled with 255 (white)
    for ch in channels:
        assert all(b == 255 for b in ch)


def test_new_with_float_color_tuple() -> None:
    """new() with float tuple color fills per-channel and sets background_color."""
    psdimage = PSDImage.new("RGB", (4, 4), color=(1.0, 0.0, 0.0))
    assert psdimage.background_color == (1.0, 0.0, 0.0)
    channels = psdimage.low_level.image_data.get_data(psdimage.low_level.header)
    assert isinstance(channels, list)
    assert all(b == 255 for b in channels[0])  # R = 255
    assert all(b == 0 for b in channels[1])  # G = 0
    assert all(b == 0 for b in channels[2])  # B = 0


def test_new_with_int_color() -> None:
    """new() with int color sets background_color (normalized to float)."""
    psdimage = PSDImage.new("RGB", (4, 4), color=128)
    assert abs(psdimage.background_color - 128 / 255) < 1e-9  # type: ignore[operator]
    channels = psdimage.low_level.image_data.get_data(psdimage.low_level.header)
    assert isinstance(channels, list)
    for ch in channels:
        assert all(b == 128 for b in ch)


def test_frompil_with_color(tmp_path: Path) -> None:
    """frompil() with color stores background_color and affects save() composite."""
    image = Image.new("RGB", (16, 16), (128, 128, 128))
    psdimage = PSDImage.frompil(image, color=0.5)
    assert psdimage.background_color == 0.5

    # Round-trip: fully transparent RGBA image with white backdrop.
    rgba = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    psdimage = PSDImage.frompil(rgba, color=1.0)
    output = tmp_path / "frompil_bg.psd"
    psdimage.save(str(output))
    reloaded = PSDImage.open(output)
    channels = reloaded.low_level.image_data.get_data(reloaded.low_level.header)
    assert len(channels) == 4  # RGBA
    # Transparent pixels blended over white backdrop -> all white, fully opaque.
    for ch in channels:
        assert isinstance(ch, bytes)
        assert ch[0] == 255


def test_save_with_float_color_rgb(tmp_path: Path) -> None:
    """Save RGB PSD with white float color produces correct output."""
    psdimage = PSDImage.new("RGB", (32, 32), color=1.0)
    psdimage.create_pixel_layer(
        Image.new("RGBA", (16, 16), (255, 0, 0, 128)),
        name="Red Layer",
    )

    output = tmp_path / "bg_white_rgb.psd"
    psdimage.save(str(output))

    loaded = PSDImage.open(output)
    assert loaded.channels == 3
    channels = loaded.low_level.image_data.get_data(loaded.low_level.header)
    assert isinstance(channels, list)
    assert len(channels) == 3
    # Corner pixel (31,31) is outside the 16x16 layer → pure white background
    corner = 31 * 32 + 31
    for ch in channels:
        assert isinstance(ch, bytes)
        assert ch[corner] == 255


def test_save_with_float_color_grayscale(tmp_path: Path) -> None:
    """Save Grayscale PSD with white float color."""
    psdimage = PSDImage.new("L", (32, 32), color=1.0)
    psdimage.create_pixel_layer(
        Image.new("LA", (16, 16), (0, 128)),
        name="Dark Layer",
    )

    output = tmp_path / "bg_white_gray.psd"
    psdimage.save(str(output))

    loaded = PSDImage.open(output)
    assert loaded.channels == 1
    channels = loaded.low_level.image_data.get_data(loaded.low_level.header)
    assert isinstance(channels, list)
    assert len(channels) == 1
    # Corner pixel (31,31) is outside the 16x16 layer → pure white background
    corner = 31 * 32 + 31
    assert isinstance(channels[0], bytes)
    assert channels[0][corner] == 255


def test_frompil_cmyk(tmp_path: Path) -> None:
    """The stored channels are the complement of PIL's ink values."""
    image = Image.new("CMYK", (4, 2), (10, 20, 30, 40))
    psdimage = PSDImage.frompil(image)
    channels = psdimage.low_level.image_data.get_data(psdimage.low_level.header)
    assert channels == [bytes([value]) * 8 for value in (245, 235, 225, 215)]

    output = tmp_path / "frompil_cmyk.psd"
    psdimage.save(output)
    for document in (psdimage, PSDImage.open(output)):
        result = document.topil()
        assert result is not None
        assert result.mode == "CMYK"
        assert result.getpixel((0, 0)) == (10, 20, 30, 40)


def test_save_with_float_color_cmyk(tmp_path: Path) -> None:
    """Save CMYK PSD with white background (no ink).

    1.0 is *no* ink, the convention :py:attr:`PSDImage.background_color`
    documents and the one the stored bytes use -- a Photoshop CMYK fixture
    stores 255 where nothing is printed. ``color=(0, 0, 0, 0)`` would also
    read back as 255 whenever the preview goes through a PIL ``CMYK`` image,
    because ``pil_io.post_process()`` inverts one (#866).
    """
    psdimage = PSDImage.new("CMYK", (32, 32), color=(1.0, 1.0, 1.0, 1.0))
    psdimage.create_pixel_layer(
        Image.new("CMYK", (16, 16), (255, 0, 0, 0)),
        name="Cyan Layer",
    )

    output = tmp_path / "bg_white_cmyk.psd"
    psdimage.save(str(output))

    loaded = PSDImage.open(output)
    assert loaded.channels == 4
    assert loaded.color_mode == ColorMode.CMYK
    channels = loaded.low_level.image_data.get_data(loaded.low_level.header)
    assert isinstance(channels, list)
    assert len(channels) == 4
    # Corner pixel (31,31) is outside the 16x16 layer → white backdrop.
    # PSD stores CMYK inverted: 255 = no ink = white.
    corner = 31 * 32 + 31
    for ch in channels:
        assert isinstance(ch, bytes)
        assert ch[corner] == 255


def test_save_with_float_color_rgba(tmp_path: Path) -> None:
    """Save RGBA PSD with float color produces all-opaque alpha."""
    psdimage = PSDImage.new("RGBA", (32, 32), color=1.0)
    psdimage.create_pixel_layer(
        Image.new("RGBA", (16, 16), (255, 0, 0, 128)),
        name="Red Layer",
    )

    output = tmp_path / "bg_white_rgba.psd"
    psdimage.save(str(output))

    loaded = PSDImage.open(output)
    assert loaded.channels == 4
    channels = loaded.low_level.image_data.get_data(loaded.low_level.header)
    assert isinstance(channels, list)
    assert len(channels) == 4
    # Alpha channel (index 3) should be all 255 (fully opaque)
    assert all(b == 255 for b in channels[3])
    assert [ch[0] for ch in channels] == [255, 127, 127, 255]
    assert [ch[-1] for ch in channels] == [255, 255, 255, 255]


def test_composite_preserves_alpha_for_transparent_psd(tmp_path: Path) -> None:
    """composite() should return RGBA when re-compositing a transparent PSD.

    Regression test for https://github.com/psd-tools/psd-tools/issues/592
    """
    psd = PSDImage.new("RGBA", (16, 16))
    psd.create_pixel_layer(
        Image.new("RGBA", (16, 16), (255, 0, 0, 128)),
        name="Red Semi-transparent",
    )
    output = tmp_path / "transparent.psd"
    psd.save(str(output))

    loaded = PSDImage.open(output)
    # ignore_preview forces compositing from layers instead of using the
    # stored merged preview, which may lack alpha.
    result = loaded.composite(ignore_preview=True)
    assert result.mode == "RGBA"

    # force=True should also produce RGBA
    result_forced = loaded.composite(force=True)
    assert result_forced.mode == "RGBA"


def _save_psd_with_negative_layer_count(
    tmp_path: Path,
    size: tuple[int, int] = (16, 16),
) -> Path:
    """Create an RGBA PSD with negative layer_count (Photoshop transparency signal).

    Per the PSD spec, a negative layer_count means the first alpha channel
    in the merged image data contains transparency for the composite.
    """
    psd = PSDImage.new("RGBA", size)
    layer_img = Image.new("RGBA", (8, 8), (255, 0, 0, 128))
    psd.create_pixel_layer(layer_img, name="partial", top=4, left=4)
    li = psd.low_level.layer_and_mask_information.layer_info
    assert li is not None
    li.layer_count = -abs(li.layer_count)
    output = tmp_path / "negative_layer_count.psd"
    psd.save(str(output))
    return output


def test_has_transparency_negative_layer_count(tmp_path: Path) -> None:
    """has_transparency() returns True when layer_count is negative."""
    output = _save_psd_with_negative_layer_count(tmp_path)
    loaded = PSDImage.open(output)
    assert has_transparency(loaded) is True


def test_has_transparency_positive_layer_count(tmp_path: Path) -> None:
    """has_transparency() returns False for a normal PSD without transparency tags."""
    psd = PSDImage.new("RGBA", (16, 16))
    psd.create_pixel_layer(Image.new("RGBA", (16, 16), (255, 0, 0, 255)), name="opaque")
    li = psd.low_level.layer_and_mask_information.layer_info
    assert li is not None
    li.layer_count = abs(li.layer_count)
    output = tmp_path / "positive_layer_count.psd"
    psd.save(str(output))

    loaded = PSDImage.open(output)
    li = loaded.low_level.layer_and_mask_information.layer_info
    assert li is not None and li.layer_count > 0
    assert has_transparency(loaded) is False


def test_get_transparency_index_negative_layer_count(tmp_path: Path) -> None:
    """get_transparency_index() finds the first alpha channel index.

    It has to do so even when layer_count is negative.
    """
    output = _save_psd_with_negative_layer_count(tmp_path)
    loaded = PSDImage.open(output)
    # RGB has 3 expected channels, so the transparency channel is at index 3
    assert get_transparency_index(loaded) == 3


def test_composite_preview_rgba_with_negative_layer_count(tmp_path: Path) -> None:
    """Default composite() returns RGBA when layer_count is negative.

    The user-facing symptom of #592: a composite taken from the stored preview
    drops the alpha channel wherever has_transparency() reads False.
    """
    output = _save_psd_with_negative_layer_count(tmp_path)
    loaded = PSDImage.open(output)

    # Default path (uses stored preview)
    result = loaded.composite()
    assert result.mode == "RGBA"

    # ignore_preview path (re-composites from layers)
    result_recomp = loaded.composite(ignore_preview=True)
    assert result_recomp.mode == "RGBA"


def test_a_structural_edit_keeps_the_negative_layer_count(tmp_path: Path) -> None:
    """An edited document must not lose its merged transparency flag (#861).

    A negative ``layer_count`` means the first alpha channel of the merged
    image data holds the composite's transparency, which is what lets
    ``topil()`` give the composite its alpha (#595). Rewriting the field with
    a plain ``len()`` in ``_update_record()`` drops that sign on any container
    edit, and the reopened document comes back opaque.

    The count is the discriminating assertion; the alpha channel is read as
    well because the mode alone would pass on a document whose alpha is
    uniform. The extrema are the unedited fixture's, so they pin that the
    alpha survived the round trip, not that the preview was regenerated.
    """
    psd = PSDImage.open(full_name("transparency/fill-opacity.psd"))
    layer_info = psd.low_level.layer_and_mask_information.layer_info
    assert layer_info is not None and layer_info.layer_count == -1

    psd.create_group()
    assert layer_info.layer_count == -3

    output = tmp_path / "edited.psd"
    psd.save(output)
    reopened = PSDImage.open(output)

    reloaded = reopened.low_level.layer_and_mask_information.layer_info
    assert reloaded is not None and reloaded.layer_count == -3
    assert has_transparency(reopened) is True
    preview = reopened.topil()
    assert preview is not None
    assert preview.getchannel("A").getextrema() == (0, 204)


@pytest.mark.parametrize("route", ["reorder", "pop_then_add", "clear_then_add"])
def test_the_transparency_flag_survives_an_empty_tree(
    tmp_path: Path, route: str
) -> None:
    """A rebuild that sees no layers must not lose the flag for good (#861).

    The negative ``layer_count`` cannot be carried across a rebuild of an
    empty tree, because zero has no sign. Reading the sign straight back off
    the field would therefore drop it whenever the tree empties even for an
    instant, leaving every later edit to write a positive count.

    ``reorder`` is the case that makes this more than a corner: ``move_up()``
    and ``move_down()`` are implemented as a ``remove()`` followed by an
    ``insert()`` (``api/layers.py:1084``), so a document holding a single
    top-level entry passes through empty on an ordinary reorder, and
    ``group.psd`` reaches it with two records still in the file.

    An emptied document written to disk has no sign to restore on reopening.
    Its transparency must be recognized from its channels and resources,
    as covered by the layerless-document tests.
    """
    name = "layers/group.psd" if route == "reorder" else "transparency/fill-opacity.psd"
    psd = PSDImage.open(full_name(name))
    layer_info = psd.low_level.layer_and_mask_information.layer_info
    assert layer_info is not None and layer_info.layer_count < 0

    if route == "reorder":
        psd[0].move_up(0)
    else:
        if route == "pop_then_add":
            psd.pop(0)
        else:
            psd.clear()
        assert layer_info.layer_count == 0  # The transit the sign cannot hold.
        psd.create_pixel_layer(
            Image.new("RGBA", (4, 4), (255, 0, 0, 128)), name="added"
        )

    output = tmp_path / "edited.psd"
    psd.save(output)
    reopened = PSDImage.open(output)

    reloaded = reopened.low_level.layer_and_mask_information.layer_info
    assert reloaded is not None and reloaded.layer_count < 0
    assert has_transparency(reopened) is True
    preview = reopened.topil()
    assert preview is not None and preview.mode == "RGBA"
    # getextrema() is typed per-band for a multiband image, so narrow the
    # single band's floor before comparing it.
    darkest = preview.getchannel("A").getextrema()[0]
    assert isinstance(darkest, (int, float)) and darkest < 255  # Alpha is real.


def test_a_structural_edit_empties_the_shadowed_layer_info(tmp_path: Path) -> None:
    """Editing a document that has both lists populated leaves one (#861).

    Every Photoshop-authored 16- or 32-bit file leaves the layer info section
    empty beside its ``Lr16``/``Lr32`` block, so on a shipped fixture there is
    nothing to clean up and the cleanup is invisible. The case that needs it
    is a file carrying a rebuilt list in the ignored section *and* the real
    one in the block, which is forged here.

    Without the cleanup the stale duplicate is copied forward on every
    subsequent edit, at a cost proportional to the layer data.
    """
    psd = PSDImage.open(full_name("16bit5x5.psd"))
    lmi = psd.low_level.layer_and_mask_information
    assert lmi.tagged_blocks is not None
    block = lmi.tagged_blocks.get_data(Tag.LAYER_16)
    lmi.layer_info = LayerInfo(
        layer_count=len(block.layer_records),
        layer_records=block.layer_records,
        channel_image_data=block.channel_image_data,
    )
    legacy = tmp_path / "legacy.psd"
    psd.save(legacy)

    # The premise: the forged file really does carry the list twice.
    stale = PSDImage.open(legacy)
    stale_info = stale.low_level.layer_and_mask_information.layer_info
    assert stale_info is not None and len(stale_info.layer_records) == 3

    stale.pop(0)
    output = tmp_path / "cleaned.psd"
    stale.save(output)

    reopened = PSDImage.open(output)
    assert [child.name for child in reopened] == [
        "Background copy",
        "Background copy 2",
    ]
    cleaned = reopened.low_level.layer_and_mask_information.layer_info
    assert cleaned is not None
    assert cleaned.layer_count == 0
    assert len(cleaned.layer_records) == 0


def test_composite_preview_rgb_with_positive_layer_count(tmp_path: Path) -> None:
    """Default composite() returns RGB for a normal PSD without transparency."""
    psd = PSDImage.new("RGBA", (16, 16))
    psd.create_pixel_layer(Image.new("RGBA", (16, 16), (255, 0, 0, 255)), name="opaque")
    li = psd.low_level.layer_and_mask_information.layer_info
    assert li is not None
    li.layer_count = abs(li.layer_count)
    output = tmp_path / "positive_layer_count.psd"
    psd.save(str(output))

    loaded = PSDImage.open(output)
    result = loaded.composite()
    assert result.mode == "RGB"


def test_background_color_accepts_a_sequence_on_multichannel() -> None:
    """A per-channel background is expressible on a multichannel document.

    A multichannel document's width has to come from the file, not from
    ``EXPECTED_CHANNELS``, whose multichannel entry is 64 -- the format's
    maximum rather than this file's three. Validating against the table
    rejects every sequence and leaves only a scalar settable (#731), and
    ``background_color`` is what ``save()`` composites the merged preview
    against.
    """
    psd = PSDImage.open(full_name("colormodes/4x4_16bit_multichannel.psd"))
    assert psd.channels == 3

    psd.background_color = (0.1, 0.2, 0.3)
    assert psd.background_color == (0.1, 0.2, 0.3)

    # A scalar is valid on any colour mode.
    psd.background_color = 0.5
    assert psd.background_color == 0.5

    # A wrong width is rejected against the document's own count.
    with pytest.raises(ValueError, match="Expected 3 color channel"):
        psd.background_color = (0.1, 0.2)


def test_new_multichannel_accepts_a_sequence() -> None:
    """``new()`` and the validator agree on a multichannel document's width.

    ``_make_header()`` builds a one-channel multichannel file, so a validator
    demanding the table's 64 leaves no sequence that satisfies both. Duotone's
    counterpart is fixable by correcting the table (#734); multichannel is
    not, because its count is per-file (#731).
    """
    psd = PSDImage.new("MULTICHANNEL", (4, 4), color=(0.5,))
    assert psd.channels == 1
    assert psd.background_color == (0.5,)

    # A scalar keeps working.
    assert PSDImage.new("MULTICHANNEL", (4, 4), color=0.5).background_color == 0.5


@pytest.mark.parametrize("mode", ["I", "F"])
def test_frompil_rejects_unsupported_numeric_modes(mode: str) -> None:
    with pytest.raises(ValueError, match=f"Unsupported PIL mode: {mode}"):
        PSDImage.frompil(Image.new(mode, (1, 1)))


@pytest.mark.parametrize("compression", list(Compression))
@pytest.mark.parametrize("mode", ["I;16", "I;16B", "I;16N"])
def test_frompil_keeps_16bit_grayscale(mode: str, compression: Compression) -> None:
    values = np.array([[0, 100, 300], [20000, 40001, 65535]], dtype=np.uint16)
    dtype = {"I;16": "<u2", "I;16B": ">u2", "I;16N": "=u2"}[mode]
    image = Image.frombytes(mode, (3, 2), values.astype(dtype).tobytes())

    stream = io.BytesIO()
    PSDImage.frompil(image, compression=compression).save(stream)
    stream.seek(0)
    psd = PSDImage.open(stream)

    assert (psd.color_mode, psd.depth) == (ColorMode.GRAYSCALE, 16)
    stored = np.rint(psd.toarray()[:, :, 0] * 65535).astype(np.uint16)
    assert stored.tolist() == values.tolist()
    preview = psd.topil()
    assert preview is not None
    assert np.array(preview).tolist() == (values >> 8).tolist()


@pytest.mark.parametrize("colors", [5, 256])
def test_frompil_keeps_the_palette(colors: int) -> None:
    """A mode "P" image keeps its indices and colors, also with a short palette."""
    image = Image.radial_gradient("L").convert("RGB").quantize(colors)
    buffer = io.BytesIO()
    PSDImage.frompil(image).save(buffer)
    buffer.seek(0)
    result = PSDImage.open(buffer).topil()
    assert result is not None
    assert result.mode == "P"
    assert result.tobytes() == image.tobytes()
    assert result.convert("RGB").tobytes() == image.convert("RGB").tobytes()


def test_frompil_round_trips_an_indexed_document() -> None:
    psd = PSDImage.open(full_name("colormodes/4x4_8bit_index_color.psd"))
    image = psd.topil()
    assert image is not None
    created = PSDImage.frompil(image)
    assert created.low_level.color_mode_data == psd.low_level.color_mode_data
    assert np.array_equal(created.numpy(), psd.numpy())


@pytest.mark.parametrize("color", [1, (1,), [1]])
def test_new_indexed_takes_an_index_as_color(color: int | Sequence[int]) -> None:
    psd = PSDImage.new("P", (4, 4), color=color, palette=[255, 0, 0, 0, 51, 255])
    assert psd.background_color == (0.0, 0.2, 1.0)

    # save() then renders the image data again, from the background color.
    psd.mark_updated()
    buffer = io.BytesIO()
    psd.save(buffer)
    buffer.seek(0)
    image = PSDImage.open(buffer).topil()
    assert image is not None
    assert image.convert("RGB").getpixel((0, 0)) == (0, 51, 255)


@pytest.mark.parametrize("color", [1, (1,)])
def test_frompil_indexed_takes_an_index_as_color(color: int | Sequence[int]) -> None:
    image = Image.new("P", (4, 4))
    image.putpalette([255, 0, 0, 0, 51, 255])
    assert PSDImage.frompil(image, color=color).background_color == (0.0, 0.2, 1.0)


def test_new_indexed_defaults_to_a_gray_ramp() -> None:
    image = PSDImage.new("INDEXED", (4, 4), color=128).topil()
    assert image is not None
    assert image.convert("RGB").getpixel((0, 0)) == (128, 128, 128)


@pytest.mark.parametrize(
    "mode, kwargs, match",
    [
        ("P", {"depth": 16}, "Must be 8"),
        ("INDEXED", {"depth": 32}, "Must be 8"),
        ("PA", {}, "no transparency channel"),
        ("RGB", {"palette": [0, 0, 0]}, "no palette"),
    ],
)
def test_new_rejects_invalid_indexed_options(
    mode: str, kwargs: dict, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        PSDImage.new(mode, (4, 4), **kwargs)


@pytest.mark.parametrize("depth, hdrt", [(8, False), (16, False), (32, True)])
def test_new_writes_hdrt_only_at_depth_32(
    depth: Literal[8, 16, 32], hdrt: bool
) -> None:
    psdimage = PSDImage.new("RGB", (8, 8), depth=depth)
    value = psdimage.low_level.color_mode_data.value
    if hdrt:
        reference = PSDImage.open(full_name("32bit5x5.psd"))
        assert value == reference.low_level.color_mode_data.value
    else:
        assert value == b""
    buffer = io.BytesIO()
    psdimage.save(buffer)
    buffer.seek(0)
    reopened = PSDImage.open(buffer)
    assert reopened.low_level.color_mode_data.value == value


@pytest.mark.parametrize(
    "kwargs",
    [
        {"viewport": (0, 0, 10, 10)},
        {"color": (1.0, 0.0, 0.0)},
        {"alpha": 1.0},
        {"color": 0.0},
    ],
)
def test_composite_options_skip_preview(
    kwargs: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    psd = PSDImage.open(full_name("layers/smartobject-layer.psd"))
    assert psd.has_preview()
    rendered: list[bool] = []
    real = composite_module.composite_pil

    def spy(*args: Any, **kw: Any) -> Any:
        rendered.append(True)
        return real(*args, **kw)

    monkeypatch.setattr(composite_module, "composite_pil", spy)
    actual = np.asarray(psd.composite(**kwargs))
    assert rendered
    expected = np.asarray(psd.composite(ignore_preview=True, **kwargs))
    assert np.array_equal(actual, expected)


def test_composite_default_backdrop_keeps_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    psd = PSDImage.open(full_name("layers/smartobject-layer.psd"))
    monkeypatch.setattr(
        composite_module, "composite_pil", lambda *a, **k: pytest.fail("rendered")
    )
    psd.composite()
    psd.composite(color=1.0, alpha=0.0)


def _nested_groups(depth: int) -> bytes:
    psd = PSDImage.new("RGB", (8, 8))
    parent: PSDImage | Group = psd
    for _ in range(depth):
        parent = Group.new(parent=parent)
    parent.append(psd.create_pixel_layer(Image.new("RGB", (8, 8), "red")))
    buffer = io.BytesIO()
    psd.save(buffer)
    return buffer.getvalue()


def test_open_groups_at_the_nesting_limit() -> None:
    depth = ParseLimits().max_nesting_depth
    assert depth is not None
    psd = PSDImage.open(io.BytesIO(_nested_groups(depth)))
    assert len(list(psd.descendants())) == depth + 1
    assert psd[0].bbox == (0, 0, 8, 8)
    image = psd.composite(force=True)
    assert image.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
    psd.save(io.BytesIO())


def test_open_groups_past_the_nesting_limit() -> None:
    data = _nested_groups(65)
    with pytest.raises(ParseLimitError, match="max_nesting_depth exceeded: 65 > 64"):
        PSDImage.open(io.BytesIO(data))
    with pytest.raises(ParseLimitError):
        PSDImage(PSD.frombytes(data))


@pytest.mark.parametrize("max_nesting_depth", [65, None])
def test_open_groups_with_a_raised_nesting_limit(
    max_nesting_depth: int | None,
) -> None:
    data = _nested_groups(65)
    limits = ParseLimits(max_nesting_depth=max_nesting_depth)
    psd = PSDImage.open(io.BytesIO(data), parse_limits=limits)
    assert len(list(psd.descendants())) == 66
    assert len(list(PSDImage(psd.low_level, parse_limits=limits).descendants())) == 66


def test_open_subclass_without_parse_limits_parameter() -> None:
    class Subclass(PSDImage):
        def __init__(self, data: PSD):
            super().__init__(data)

    data = _nested_groups(65)
    limits = ParseLimits(max_nesting_depth=65)
    psd = Subclass.open(io.BytesIO(data), parse_limits=limits)
    assert len(list(psd.descendants())) == 66
    # The limit ends with the call.
    with pytest.raises(ParseLimitError):
        Subclass(psd.low_level)


def test_init_rejects_other_parse_limits() -> None:
    with pytest.raises(TypeError, match="parse_limits"):
        PSDImage(PSDImage.new("RGB", (8, 8)).low_level, parse_limits=1)  # type: ignore[arg-type]
