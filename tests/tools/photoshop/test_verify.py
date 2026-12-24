import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from psd_tools import PSDImage
from psd_tools.constants import Tag
from tools.photoshop import spec
from tools.photoshop import verify as verify_module
from tools.photoshop.fields import BLEND_MODES
from tools.photoshop.verify import (
    BLEND_MODE_ENUMS,
    _effects_descriptor,
    _enabled_effects,
    _stroke,
    verify,
)

ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT / "tools/photoshop/specs/drop-shadow-opacity.json"
FIXTURE = ROOT / "tests/psd_files/effects/drop-shadow-opacity.psd"


def test_blend_mode_tables_name_the_same_modes() -> None:
    assert set(BLEND_MODE_ENUMS) == BLEND_MODES
    spellings = [spelling for names in BLEND_MODE_ENUMS.values() for spelling in names]
    assert len(set(spellings)) == len(spellings)


@pytest.fixture
def resolved() -> dict[str, Any]:
    return spec.load(SPEC_PATH)


def test_committed_fixture_matches_its_spec(resolved: dict[str, Any]) -> None:
    assert verify(FIXTURE, resolved) == []


@pytest.mark.parametrize(
    "name",
    [
        "drop-shadow-opacity",
        "drop-shadow-knockout",
        "drop-shadow-spread",
        "drop-shadow-blend-modes",
        "drop-shadow-groups",
        "outer-glow-softer",
        "outer-glow-softer-spread",
        "outer-glow-softer-range",
        "outer-glow-fill-zero",
        "outer-glow-layer-opacity",
        "outer-glow-feathered",
        "outer-glow-screen",
        "outer-glow-precise-spread",
        "outer-glow-precise-feathered",
        "stroke-positions",
        "stroke-fills",
        "stroke-gradient-methods",
        "gradient-overlay-methods",
        "gradient-overlay-smooth",
        "gradient-ramp-box",
        "gradient-scaled-lines",
        "gradient-angle-box",
        "effects-combined",
        "layout-escape-hatches",
    ],
)
def test_every_converted_fixture_matches_its_spec(name: str) -> None:
    resolved = spec.load(ROOT / f"tools/photoshop/specs/{name}.json")
    assert verify(ROOT / f"tests/psd_files/effects/{name}.psd", resolved) == []


def test_a_wrong_pixel_alpha_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    case["alpha"] = 60
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko: pixel alpha" in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda c: c.update(shape="ellipse"), "corners are as opaque"),
        (lambda c: c.update(feather=6), "bbox"),
    ],
    ids=["hard square as an ellipse", "hard square as feathered"],
)
def test_a_hard_square_is_not_accepted_as_a_soft_shape(edit: Any, message: str) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    edit(case)
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko" in p and message in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda g: g.update(blend_mode="normal"), "blend mode"),
        (lambda g: g["children"].reverse(), "children"),
        (lambda g: g.update(opacity=60), "opacity"),
        (lambda g: g.update(drop_shadow=None), "effects"),
        (lambda g: g.update(rect=[0, 0, 5, 5]), "bbox"),
    ],
)
def test_a_departure_in_a_group_is_reported(edit: Any, message: str) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-groups.json")
    group = next(c for c in resolved["cases"] if c["name"] == "group-passthrough")
    edit(group)
    problems = verify(ROOT / "tests/psd_files/effects/drop-shadow-groups.psd", resolved)
    assert any("group-passthrough" in p and message in p for p in problems), problems


def test_a_layer_where_a_group_is_expected_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-groups.json")
    child = resolved["cases"][0]["children"][0]
    resolved["cases"][0].update(kind="layer", children=[], **_layer_fields(child))
    problems = verify(ROOT / "tests/psd_files/effects/drop-shadow-groups.psd", resolved)
    assert any("expected a layer, found a group" in p for p in problems), problems


def _layer_fields(child: dict[str, Any]) -> dict[str, Any]:
    return {k: child[k] for k in ("shape", "alpha", "feather", "size", "color")}


def test_a_localized_background_name_is_still_the_backdrop(tmp_path: Path) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-blend-modes.json")
    psd = PSDImage.open(ROOT / "tests/psd_files/effects/drop-shadow-blend-modes.psd")
    psd[0].name = "背景"
    path = tmp_path / "localized.psd"
    psd.save(path)
    assert verify(path, resolved) == []


def test_a_wrong_backdrop_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-blend-modes.json")
    resolved["backdrop"][5]["color"] = [1, 2, 3]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-blend-modes.psd", resolved
    )
    assert any(p.startswith("backdrop: ") for p in problems), problems


def test_an_undersized_hard_ellipse_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "alpha50-ko")
    case["shape"] = "ellipse"
    case["rect"] = [c + d for c, d in zip(case["rect"], (-6, -6, 6, 6), strict=True)]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("alpha50-ko: bbox" in p for p in problems), problems


def test_a_feathered_shape_must_stay_centred_on_its_rect() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-knockout.json")
    case = next(c for c in resolved["cases"] if c["name"] == "soft-fill50-ko")
    case["rect"] = [c + 5 for c in case["rect"]]
    problems = verify(
        ROOT / "tests/psd_files/effects/drop-shadow-knockout.psd", resolved
    )
    assert any("soft-fill50-ko: bbox" in p for p in problems), problems


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda r: r["cases"][0]["drop_shadow"].update(distance=7), "distance is 6.0"),
        (lambda r: r["cases"][0]["drop_shadow"].update(size=8.01), "size is 8.0"),
        (lambda r: r["cases"][1].update(opacity=60), "opacity is 128"),
        (lambda r: r["cases"][2].update(fill=60), "fill opacity is 128"),
        (lambda r: r["cases"][3]["drop_shadow"].update(knockout=True), "knockout"),
        (lambda r: r["cases"][4]["drop_shadow"].update(color=[0, 0, 0]), "color"),
        (lambda r: r["cases"][5]["drop_shadow"].update(mode="screen"), "mode"),
        (lambda r: r["cases"][6].update(rect=[0, 0, 1, 1]), "bbox"),
        (lambda r: r["cases"][7].update(drop_shadow=None), "effects"),
        (lambda r: r.update(canvas=[10, 10]), "canvas"),
        (lambda r: r["cases"].pop(), "layers are"),
        (lambda r: r["cases"][0].update(name="renamed"), "layers are"),
    ],
)
def test_a_departure_from_the_spec_is_reported(
    resolved: dict[str, Any], edit: Any, message: str
) -> None:
    changed = copy.deepcopy(resolved)
    edit(changed)
    problems = verify(FIXTURE, changed)
    assert any(message in p for p in problems), problems


GLOW_SPEC = ROOT / "tools/photoshop/specs/outer-glow-precise-spread.json"
GLOW_FIXTURE = ROOT / "tests/psd_files/effects/outer-glow-precise-spread.psd"


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda g: g.update(technique="softer"), "technique"),
        (lambda g: g.update(spread=50), "spread is 25.0"),
        (lambda g: g.update(range=20), "range is 50.0"),
        (lambda g: g.update(size=21), "size is 20.0"),
        (lambda g: g.update(color=[255, 255, 1]), "color"),
        (lambda g: g.update(mode="screen"), "mode"),
    ],
)
def test_a_departure_in_an_outer_glow_is_reported(edit: Any, message: str) -> None:
    resolved = spec.load(GLOW_SPEC)
    edit(resolved["cases"][0]["outer_glow"])
    problems = verify(GLOW_FIXTURE, resolved)
    assert any(message in p for p in problems), problems


def test_an_outer_glow_is_not_accepted_as_a_drop_shadow() -> None:
    resolved = spec.load(GLOW_SPEC)
    resolved["cases"][0]["outer_glow"] = None
    resolved["cases"][0]["drop_shadow"] = dict(spec.DROP_SHADOW_DEFAULTS)
    problems = verify(GLOW_FIXTURE, resolved)
    assert any(
        "expected effects ['drop_shadow'], found ['outer_glow']" in p for p in problems
    )


def forge(tmp_path: Path, source: Path, edit: Any) -> Path:
    """Save a copy of ``source`` with its first effects descriptor edited by ``edit``."""
    psd = PSDImage.open(source)
    for layer in psd.descendants():
        blocks = layer.low_level.tagged_blocks
        if Tag.OBJECT_BASED_EFFECTS_LAYER_INFO in blocks:
            edit(blocks.get_data(Tag.OBJECT_BASED_EFFECTS_LAYER_INFO))
            break
    path = tmp_path / "forged.psd"
    psd.save(path)
    return path


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        (b"ShdN", 5.0, "jitter is 5.0"),
        (b"AntA", True, "anti-aliased"),
        (b"Ckmt", 10.0, "spread is 10.0"),
        (b"blur", 3.0, "size is 3.0"),
        (b"Inpr", 5.0, "range is 5.0"),
    ],
)
def test_an_outer_glow_key_is_read_from_the_descriptor(
    tmp_path: Path, key: bytes, value: Any, message: str
) -> None:
    path = forge(
        tmp_path, GLOW_FIXTURE, lambda d: setattr(d[b"OrGl"][key], "value", value)
    )
    problems = verify(path, spec.load(GLOW_SPEC))
    assert any(message in p for p in problems), problems


def test_a_stray_enabled_effect_is_reported_by_its_descriptor_key(
    tmp_path: Path,
) -> None:
    path = forge(
        tmp_path, GLOW_FIXTURE, lambda d: setattr(d[b"IrGl"][b"enab"], "value", True)
    )
    problems = verify(path, spec.load(GLOW_SPEC))
    assert any("found ['IrGl', 'outer_glow']" in p for p in problems), problems


def test_a_switched_off_master_effects_switch_is_reported(tmp_path: Path) -> None:
    path = forge(
        tmp_path, GLOW_FIXTURE, lambda d: setattr(d[b"masterFXSwitch"], "value", False)
    )
    problems = verify(path, spec.load(GLOW_SPEC))
    assert any("master effects switch is off" in p for p in problems), problems


def test_effects_are_not_read_through_the_library_effect_classes() -> None:
    source = Path(verify_module.__file__).read_text(encoding="utf-8")
    assert "api.effects" not in source
    assert "terminology" not in source


@pytest.mark.parametrize(
    ("key", "value", "field"),
    [
        ("position", "inside", "position"),
        ("size", 9, "size"),
        ("opacity", 50, "opacity"),
        ("mode", "multiply", "mode"),
        ("color", [1, 2, 3], "color"),
    ],
)
def test_a_departure_in_a_stroke_is_reported(key: str, value: Any, field: str) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/stroke-positions.json")
    case = next(c for c in resolved["cases"] if c["name"] == "outside")
    case["stroke"][key] = value
    problems = verify(ROOT / "tests/psd_files/effects/stroke-positions.psd", resolved)
    assert any(f"outside stroke: {field} is" in p for p in problems), problems


def _stroke_effect() -> dict[bytes, Any]:
    return {
        b"Md  ": SimpleNamespace(enum=b"Nrml"),
        b"Styl": SimpleNamespace(enum=b"OutF"),
        b"PntT": SimpleNamespace(enum=b"SClr"),
        b"Opct": 100.0,
        b"Sz  ": 3.0,
        b"Clr ": {b"Rd  ": 255.0, b"Grn ": 0.0, b"Bl  ": 0.0},
        b"overprint": False,
    }


def _stroke_settings() -> dict[str, Any]:
    return {
        "mode": "normal",
        "position": "outside",
        "fill": "color",
        "opacity": 100,
        "size": 3,
        "color": [255, 0, 0],
    }


@pytest.mark.parametrize("key", [b"Md  ", b"Opct", b"Clr ", b"overprint"])
def test_missing_stroke_descriptor_keys_are_reported(key: bytes) -> None:
    effect = _stroke_effect()
    del effect[key]
    problems = _stroke("outside", effect, _stroke_settings())
    assert problems, f"missing {key!r} was not reported"


def test_stroke_overprint_is_pinned_off() -> None:
    effect = _stroke_effect()
    assert _stroke("outside", effect, _stroke_settings()) == []
    effect[b"overprint"] = True
    problems = _stroke("outside", effect, _stroke_settings())
    assert any(
        "outside stroke: overprint is True, expected False" in p for p in problems
    )


FILLS_FIXTURE = ROOT / "tests/psd_files/effects/stroke-fills.psd"


@pytest.mark.parametrize(
    ("case", "key", "value", "field"),
    [
        ("gradient-linear", "fill", "color", "fill type"),
        ("gradient-linear", "gradient_style", "radial", "gradient style"),
        ("gradient-linear", "angle", 45, "angle"),
        ("gradient-linear", "scale", 50, "scale"),
        ("gradient-linear", "reverse", True, "reverse"),
        (
            "gradient-linear",
            "gradient_colors",
            [[0, 0, 0], [1, 1, 1]],
            "gradient colors",
        ),
        ("pattern", "fill", "gradient", "fill type"),
        ("pattern", "scale", 50, "scale"),
        ("pattern", "align", False, "align"),
        ("pattern", "pattern", {"name": "Grass", "id": "x"}, "pattern name"),
    ],
)
def test_a_departure_in_a_stroke_fill_is_reported(
    case: str, key: str, value: Any, field: str
) -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/stroke-fills.json")
    next(c for c in resolved["cases"] if c["name"] == case)["stroke"][key] = value
    problems = verify(FILLS_FIXTURE, resolved)
    assert any(f"{case} stroke: {field}" in p for p in problems), problems


METHODS_SPEC = ROOT / "tools/photoshop/specs/stroke-gradient-methods.json"
METHODS_FIXTURE = ROOT / "tests/psd_files/effects/stroke-gradient-methods.psd"


@pytest.mark.parametrize(
    ("case", "key", "value", "field"),
    [
        ("perceptual", "gradient_method", "linear", "gradient method"),
        ("perceptual", "gradient_smoothness", 40, "gradient smoothness"),
        ("classic-smoothness-0", "gradient_smoothness", 100, "gradient smoothness"),
    ],
)
def test_a_departure_in_a_gradient_ramp_is_reported(
    case: str, key: str, value: Any, field: str
) -> None:
    resolved = spec.load(METHODS_SPEC)
    next(c for c in resolved["cases"] if c["name"] == case)["stroke"][key] = value
    problems = verify(METHODS_FIXTURE, resolved)
    assert any(f"{case} stroke: {field}" in p for p in problems), problems


OVERLAY_SPEC = ROOT / "tools/photoshop/specs/gradient-overlay-methods.json"
OVERLAY_FIXTURE = ROOT / "tests/psd_files/effects/gradient-overlay-methods.psd"


@pytest.mark.parametrize(
    ("case", "key", "value", "field"),
    [
        ("perceptual", "gradient_method", "linear", "gradient method"),
        ("perceptual-smoothness-50", "gradient_smoothness", 100, "gradient smoothness"),
        ("classic", "angle", 45, "angle"),
        ("classic", "opacity", 50, "opacity"),
        ("classic", "offset", [11, 13], "offset"),
    ],
)
def test_a_departure_in_a_gradient_overlay_is_reported(
    case: str, key: str, value: Any, field: str
) -> None:
    resolved = spec.load(OVERLAY_SPEC)
    next(c for c in resolved["cases"] if c["name"] == case)["gradient_overlay"][key] = (
        value
    )
    problems = verify(OVERLAY_FIXTURE, resolved)
    assert any(f"{case} gradient overlay: {field}" in p for p in problems), problems


PATTERN_OVERLAY_SPEC = ROOT / "tools/photoshop/specs/pattern-overlay-rotation.json"
PATTERN_OVERLAY_FIXTURE = ROOT / "tests/psd_files/effects/pattern-overlay-rotation.psd"


def test_pattern_overlays_read_back_clean() -> None:
    assert verify(PATTERN_OVERLAY_FIXTURE, spec.load(PATTERN_OVERLAY_SPEC)) == []


@pytest.mark.parametrize(
    ("key", "value", "field"),
    [("angle", 45, "angle"), ("scale", 50, "scale"), ("phase", [0, 0], "phase")],
)
def test_a_departure_in_a_pattern_overlay_is_reported(
    key: str, value: Any, field: str
) -> None:
    resolved = spec.load(PATTERN_OVERLAY_SPEC)
    case = next(c for c in resolved["cases"] if c["name"] == "overlay-30-phase")
    case["pattern_overlay"][key] = value
    problems = verify(PATTERN_OVERLAY_FIXTURE, resolved)
    assert any(f"overlay-30-phase pattern overlay: {field}" in p for p in problems), (
        problems
    )


def test_a_pattern_overlay_phase_missing_a_coordinate_is_reported() -> None:
    psd = PSDImage.open(PATTERN_OVERLAY_FIXTURE)
    layer = next(layer for layer in psd if layer.name == "overlay-30-phase")
    overlay = layer.effects.pattern_overlay
    assert overlay is not None
    del overlay.low_level[b"phase"][b"Vrtc"]
    resolved = spec.load(PATTERN_OVERLAY_SPEC)
    case = next(c for c in resolved["cases"] if c["name"] == "overlay-30-phase")
    problems = verify_module._pattern_overlay(
        "overlay-30-phase", overlay.low_level, case["pattern_overlay"]
    )
    assert any("phase" in problem for problem in problems), problems


COMBINED_SPEC = ROOT / "tools/photoshop/specs/effects-combined.json"
COMBINED_FIXTURE = ROOT / "tests/psd_files/effects/effects-combined.psd"


def test_a_layer_with_several_effects_reads_back_clean() -> None:
    assert verify(COMBINED_FIXTURE, spec.load(COMBINED_SPEC)) == []


def test_a_missing_effect_on_a_combined_layer_is_reported() -> None:
    resolved = spec.load(COMBINED_SPEC)
    resolved["cases"][0]["outer_glow"] = dict(spec.OUTER_GLOW_DEFAULTS)
    problems = verify(COMBINED_FIXTURE, resolved)
    assert any("expected effects" in p and "outer_glow" in p for p in problems)


def test_a_stray_background_on_a_transparent_spec_is_reported() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/drop-shadow-opacity.json")
    resolved["backdrop"] = []
    problems = verify(FIXTURE, resolved)
    assert any(p.startswith("layers are") for p in problems), problems


def test_pixels_on_a_layer_the_spec_calls_empty_are_reported() -> None:
    resolved = spec.load(SPEC_PATH)
    resolved["cases"][0]["empty"] = True
    resolved["cases"][0]["rect"] = [0, 0, 0, 0]
    name = resolved["cases"][0]["name"]
    problems = verify(FIXTURE, resolved)
    assert any(p.startswith(f"{name}: bbox") for p in problems), problems


def test_a_layer_the_spec_calls_filled_is_not_accepted_empty() -> None:
    resolved = spec.load(ROOT / "tools/photoshop/specs/layout-escape-hatches.json")
    next(c for c in resolved["cases"] if c["name"] == "nothing")["empty"] = False
    problems = verify(
        ROOT / "tests/psd_files/effects/layout-escape-hatches.psd", resolved
    )
    assert any(p.startswith("nothing:") for p in problems), problems


def test_every_enabled_effect_in_a_multi_slot_is_found() -> None:
    psd = PSDImage.open(ROOT / "tests/psd_files/effects/double-stroke-effects.psd")
    layer = next(x for x in psd.descendants() if x.name == "Rectangle 1")
    assert [n for n, _ in _enabled_effects(_effects_descriptor(layer))] == [
        "stroke",
        "stroke",
    ]


class _Blocks(dict):  # type: ignore[type-arg]
    def get_data(self, tag: Tag) -> Any:
        return self[tag]


def test_an_unparsed_effects_block_falls_through_to_the_next_tag() -> None:
    first, _, last = verify_module.EFFECT_TAGS
    layer = SimpleNamespace(
        low_level=SimpleNamespace(tagged_blocks=_Blocks({first: None, last: {"a": 1}}))
    )
    assert _effects_descriptor(layer) == {"a": 1}
    layer.low_level.tagged_blocks = _Blocks({first: None})
    assert _enabled_effects(_effects_descriptor(layer)) == []


def test_a_gradient_ramp_the_script_did_not_write_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify_module, "GRADIENT_END", 100)
    resolved = spec.load(ROOT / "tools/photoshop/specs/stroke-fills.json")
    problems = verify(FILLS_FIXTURE, resolved)
    assert any("gradient-linear stroke: colour stop locations" in p for p in problems)
    assert any("gradient-linear stroke: opacity stop locations" in p for p in problems)
