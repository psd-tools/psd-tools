import copy
from typing import Any

import pytest

from tools.photoshop import effects, spec

CASE: dict[str, Any] = {"name": "a", "size": [40, 20]}
TINY: dict[str, Any] = {"name": "a", "size": [2, 2]}


def make(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "fixture",
        "cell": [100, 80],
        "columns": 2,
        "cases": [copy.deepcopy(CASE), {**CASE, "name": "b"}, {**CASE, "name": "c"}],
    }
    return {**base, **overrides}


def test_layout_centres_cases_in_row_major_cells() -> None:
    resolved = spec.resolve(make())
    assert resolved["canvas"] == [200, 160]
    assert [c["rect"] for c in resolved["cases"]] == [
        [30, 30, 70, 50],
        [130, 30, 170, 50],
        [30, 110, 70, 130],
    ]


def test_defaults_are_filled() -> None:
    case = spec.resolve(make())["cases"][0]
    assert (case["opacity"], case["fill"], case["drop_shadow"]) == (100, 100, None)
    assert spec.resolve(make())["backdrop"] == [
        {"rect": [0, 0, 200, 160], "color": [255, 255, 255]}
    ]


def test_drop_shadow_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "drop_shadow": {"distance": 9}}])
    shadow = spec.resolve(raw)["cases"][0]["drop_shadow"]
    assert shadow == {**spec.DROP_SHADOW_DEFAULTS, "distance": 9}


def test_resolve_does_not_mutate_its_input() -> None:
    raw = make(cases=[{**CASE, "drop_shadow": {}}])
    before = copy.deepcopy(raw)
    spec.resolve(raw)
    assert raw == before


@pytest.mark.parametrize(
    "raw",
    [
        make(typo=1),
        make(cases=[{**CASE, "colour": [0, 0, 0]}]),
        make(cases=[{**CASE, "drop_shadow": {"distence": 3}}]),
    ],
    ids=["spec", "case", "drop_shadow"],
)
def test_unknown_keys_are_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(spec.SpecError, match="unknown keys"):
        spec.resolve(raw)


@pytest.mark.parametrize(
    "raw",
    [
        make(cases=[]),
        make(columns=0),
        make(cases=[CASE, CASE]),
        make(cases=[{**CASE, "size": [0, 5]}]),
        make(cases=[{**CASE, "color": [0, 0, 256]}]),
        make(cases=[{**CASE, "opacity": 101}]),
        make(cases=[{**CASE, "opacity": True}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": "bogus"}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": -1}}]),
        make(cases=[{**CASE, "drop_shadow": {"knockout": 1}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": float("inf")}}]),
        make(cases=[{**CASE, "drop_shadow": {"size": float("nan")}}]),
        make(cases=[{**CASE, "drop_shadow": {"angle": 400}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": 1e308, "size": 1e308}}]),
        make(cases=[{**CASE, "drop_shadow": {"distance": 10**1000}}]),
        make(cases=[{**CASE, "drop_shadow": {"angle": 10**1000}}]),
        make(cases=[{**CASE, "opacity": 10**1000}]),
        make(name="../escape"),
        make(name=".hidden"),
        make(photoshop_version=28),
        [],
        make(cases=[{**CASE, "name": "Background"}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": ["multiply"]}}]),
        make(cases=[{**CASE, "drop_shadow": {"mode": {}}}]),
        make(cases=[{**CASE, "shape": "star"}]),
        make(cases=[{**CASE, "shape": ["ellipse"]}]),
        make(cases=[{**CASE, "alpha": 101}]),
        make(cases=[{**CASE, "alpha": 0}]),
        make(cases=[{**CASE, "feather": -1}]),
        make(cases=[{**CASE, "feather": spec.MAX_FEATHER + 1}]),
        make(backdrop={"x": {"channel": "alpha", "width": 4, "levels": 4}}),
        make(backdrop={"x": {"channel": "red", "width": 0, "levels": 4}}),
        make(backdrop={"x": {"channel": "red", "width": 4, "levels": 1}}),
        make(backdrop={"x": {"channel": "red", "width": 4}}),
        make(
            backdrop={
                "x": {"channel": "red", "width": 1, "levels": 4},
                "y": {"channel": "green", "width": 1, "levels": 4},
            }
        ),
        make(backdrop={"z": {}}),
        make(backdrop={"x": {"channel": [], "width": 4, "levels": 4}}),
        make(backdrop={"x": {"channel": {}, "width": 4, "levels": 4}}),
        make(
            backdrop={
                "x": {"channel": "red", "width": 4, "levels": 4},
                "y": {"channel": "red", "width": 4, "levels": 4},
            }
        ),
        make(
            cell=[4096, 8],
            columns=1,
            backdrop={"x": {"channel": "red", "width": 1, "levels": 4}},
        ),
        make(backdrop=[0, 0]),
    ],
)
def test_invalid_values_are_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(spec.SpecError):
        spec.resolve(raw)


def test_canvas_size_guard() -> None:
    raw = make(cell=[spec.MAX_CANVAS_SIDE, 100], columns=2)
    with pytest.raises(spec.SpecError, match="exceeds"):
        spec.resolve(raw)


def test_cell_must_hold_layer_plus_effect_reach() -> None:
    shadow = {"distance": 10, "size": 10}
    fits = make(
        cell=[60, 60], cases=[{**CASE, "size": [20, 20], "drop_shadow": shadow}]
    )
    assert spec.resolve(fits)
    tight = make(
        cell=[59, 60], cases=[{**CASE, "size": [20, 20], "drop_shadow": shadow}]
    )
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(tight)


def test_feather_counts_toward_the_cell_reach() -> None:
    reach = spec.FEATHER_REACH * 5
    case = {**CASE, "size": [20, 20], "feather": 5}
    assert spec.resolve(make(cell=[20 + 2 * reach] * 2, columns=1, cases=[case]))
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cell=[19 + 2 * reach] * 2, columns=1, cases=[case]))


def test_shape_alpha_and_feather_default_to_a_hard_opaque_rect() -> None:
    case = spec.resolve(make())["cases"][0]
    assert (case["shape"], case["alpha"], case["feather"]) == ("rect", 100, 0)


def test_stripes_step_a_channel_per_band() -> None:
    backdrop = {
        "base": [0, 0, 150],
        "x": {"channel": "red", "width": 10, "levels": 3},
        "y": {"channel": "green", "width": 4, "levels": 2},
    }
    fills = spec.resolve(
        make(cell=[30, 8], columns=1, backdrop=backdrop, cases=[TINY])
    )["backdrop"]
    assert [(f["rect"], f["color"]) for f in fills] == [
        ([0, 0, 10, 4], [0, 0, 150]),
        ([10, 0, 20, 4], [128, 0, 150]),
        ([20, 0, 30, 4], [255, 0, 150]),
        ([0, 4, 10, 8], [0, 255, 150]),
        ([10, 4, 20, 8], [128, 255, 150]),
        ([20, 4, 30, 8], [255, 255, 150]),
    ]


def test_stripes_hold_the_last_level_past_the_last_band() -> None:
    backdrop = {"x": {"channel": "blue", "width": 10, "levels": 2}}
    fills = spec.resolve(
        make(cell=[30, 8], columns=1, backdrop=backdrop, cases=[TINY])
    )["backdrop"]
    assert [f["color"][2] for f in fills] == [0, 255, 255]


GROUP: dict[str, Any] = {
    "name": "g",
    "origin": [10, 10],
    "children": [
        {"name": "g-a", "offset": [0, 0], "size": [20, 20]},
        {"name": "g-b", "offset": [10, 10], "size": [20, 20], "opacity": 50},
    ],
}


def test_a_group_places_children_from_its_origin_in_its_cell() -> None:
    raw = make(cell=[100, 100], columns=2, cases=[CASE, GROUP])
    group = spec.resolve(raw)["cases"][1]
    assert group["kind"] == "group"
    assert [c["rect"] for c in group["children"]] == [
        [110, 10, 130, 30],
        [120, 20, 140, 40],
    ]
    assert group["rect"] == [110, 10, 140, 40]
    assert (group["blend_mode"], group["opacity"]) == ("normal", 100)


def test_group_reach_must_fit_the_cell() -> None:
    shadow = {"distance": 2, "size": 2}
    fits = make(cell=[60, 60], columns=1, cases=[{**GROUP, "drop_shadow": shadow}])
    assert spec.resolve(fits)
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(
            make(
                cell=[60, 60],
                columns=1,
                cases=[{**GROUP, "origin": [3, 10], "drop_shadow": shadow}],
            )
        )


A_CHILD = GROUP["children"][0]


@pytest.mark.parametrize(
    ("group", "reason"),
    [
        ({**GROUP, "children": []}, "at least one child"),
        ({**GROUP, "blend_mode": "multiply"}, "blend_mode"),
        ({**GROUP, "blend_mode": ["normal"]}, "blend_mode"),
        ({k: v for k, v in GROUP.items() if k != "origin"}, "origin"),
        ({k: v for k, v in GROUP.items() if k != "children"}, "children"),
        ({**GROUP, "colour": [0, 0, 0]}, "unknown keys"),
        ({**GROUP, "fill": 50}, "unknown keys"),
        ({**GROUP, "name": "Background"}, "backdrop layer"),
        ({**GROUP, "children": [{"name": "g-a", "size": [20, 20]}]}, "offset"),
        ({**GROUP, "children": [{**A_CHILD, "children": []}]}, "unknown keys"),
        ({**GROUP, "children": [A_CHILD, A_CHILD]}, "duplicate"),
        ({**GROUP, "children": [{**A_CHILD, "name": "g"}]}, "duplicate"),
    ],
    ids=[
        "empty",
        "bad-blend-mode",
        "non-string-blend-mode",
        "no-origin",
        "no-children",
        "unknown-key",
        "group-fill",
        "reserved-name",
        "child-without-offset",
        "nested-group",
        "duplicate-child",
        "child-named-like-group",
    ],
)
def test_invalid_groups_are_rejected(group: dict[str, Any], reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cell=[100, 100], columns=1, cases=[group]))


def test_group_and_child_shadow_reach_add() -> None:
    shadow = {"distance": 2, "size": 2}
    child = {**A_CHILD, "drop_shadow": shadow}
    group = {**GROUP, "children": [child], "drop_shadow": shadow}
    assert spec.resolve(make(cell=[38, 38], columns=1, cases=[group]))
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cell=[37, 38], columns=1, cases=[group]))


def test_a_name_may_not_repeat_between_a_group_and_a_case() -> None:
    clash = {**CASE, "name": "g-a"}
    with pytest.raises(spec.SpecError, match="duplicate"):
        spec.resolve(make(cell=[100, 100], columns=2, cases=[GROUP, clash]))


def test_a_colour_backdrop_is_one_fill() -> None:
    fills = spec.resolve(make(backdrop=[1, 2, 3]))["backdrop"]
    assert fills == [{"rect": [0, 0, 200, 160], "color": [1, 2, 3]}]


def test_outer_glow_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "outer_glow": {"technique": "precise"}}])
    glow = spec.resolve(raw)["cases"][0]["outer_glow"]
    assert glow == {**spec.OUTER_GLOW_DEFAULTS, "technique": "precise"}


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ({"outer_glow": []}, "must be an object"),
        ({"outer_glow": {"angle": 90}}, "unknown keys"),
        ({"outer_glow": {"technique": "sharper"}}, "technique"),
        ({"outer_glow": {"technique": ["softer"]}}, "technique"),
        ({"outer_glow": {"mode": "bogus"}}, "blend mode"),
        ({"outer_glow": {"range": 101}}, "range"),
        ({"outer_glow": {"size": -1}}, "size"),
    ],
)
def test_invalid_outer_glows_are_rejected(case: dict[str, Any], reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cases=[{**CASE, **case}]))


def test_outer_glow_size_counts_toward_the_cell_reach() -> None:
    case = {**CASE, "size": [20, 20], "outer_glow": {"size": 10}}
    assert spec.resolve(make(cell=[40, 40], columns=1, cases=[case]))
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cell=[39, 40], columns=1, cases=[case]))


def test_a_group_takes_no_outer_glow() -> None:
    group = {**GROUP, "outer_glow": {}}
    with pytest.raises(spec.SpecError, match="unknown keys"):
        spec.resolve(make(cell=[100, 100], columns=1, cases=[group]))


def test_a_group_child_may_carry_an_outer_glow() -> None:
    child = {"name": "g-a", "offset": [0, 0], "size": [20, 20]}
    glow = {"size": 30}
    group = {**GROUP, "origin": [40, 40], "children": [{**child, "outer_glow": glow}]}
    resolved = spec.resolve(make(cell=[100, 100], columns=1, cases=[group]))["cases"][0]
    assert resolved["outer_glow"] is None
    assert resolved["children"][0]["outer_glow"]["size"] == 30
    near_edge = {**group, "origin": [10, 10]}
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cell=[100, 100], columns=1, cases=[near_edge]))


GLOW: dict[str, Any] = {"mode": "normal", "size": 10}


def twinned(**case: Any) -> dict[str, Any]:
    base = {**CASE, "outer_glow": GLOW, "twin": True}
    return make(columns=2, cases=[{**base, **case}, {**CASE, "name": "b"}])


def test_a_twin_is_an_effect_free_copy_in_the_next_cell() -> None:
    resolved = spec.resolve(twinned(name="obj"))
    assert resolved["canvas"] == [200, 160]
    on, off, other = resolved["cases"]
    assert (on["twin"], off["twin_of"], off["name"]) == ("obj-off", "obj", "obj-off")
    assert off["outer_glow"] is None and off["drop_shadow"] is None
    assert on["outer_glow"]["size"] == 10
    left, top, right, bottom = on["rect"]
    assert off["rect"] == [left + 100, top, right + 100, bottom]
    assert on["cell"] == [0, 0, 100, 80] and off["cell"] == [100, 0, 200, 80]
    assert other["rect"][1] > 80


def test_a_twin_keeps_the_geometry_but_not_the_effect() -> None:
    resolved = spec.resolve(twinned(shape="ellipse", feather=3, alpha=50, fill=40))
    on, off = resolved["cases"][:2]
    shared = ("size", "color", "shape", "alpha", "feather", "opacity", "fill")
    assert [on[k] for k in shared] == [off[k] for k in shared]


def test_twin_false_is_no_twin() -> None:
    resolved = spec.resolve(twinned(twin=False))
    assert [c["name"] for c in resolved["cases"]] == ["a", "b"]


@pytest.mark.parametrize("value", [1, "yes", None])
def test_twin_must_be_a_bool(value: Any) -> None:
    with pytest.raises(spec.SpecError, match="twin must be true or false"):
        spec.resolve(twinned(twin=value))


def test_a_twin_needs_an_effect() -> None:
    raw = make(cases=[{**CASE, "twin": True}])
    with pytest.raises(spec.SpecError, match="needs an effect"):
        spec.resolve(raw)


def test_a_drop_shadow_can_have_a_twin() -> None:
    case = {**CASE, "twin": True, "drop_shadow": {"distance": 3}}
    resolved = spec.resolve(make(cases=[case]))
    assert resolved["cases"][1]["drop_shadow"] is None


def test_a_twin_that_would_wrap_is_rejected() -> None:
    raw = twinned()
    raw["cases"].insert(0, {**CASE, "name": "first"})
    with pytest.raises(spec.SpecError, match="wrap onto the next row"):
        spec.resolve(raw)


def test_a_twin_needs_a_plain_backdrop() -> None:
    raw = twinned(name="obj")
    raw["backdrop"] = {
        "base": [0, 0, 0],
        "x": {"channel": "red", "width": 20, "levels": 4},
    }
    with pytest.raises(spec.SpecError, match="plain-colour backdrop"):
        spec.resolve(raw)


def test_a_twin_name_is_reserved() -> None:
    raw = twinned(name="obj")
    raw["cases"][1]["name"] = "obj-off"
    with pytest.raises(spec.SpecError, match="obj-off.*reserved by a twin"):
        spec.resolve(raw)


def test_a_case_named_like_a_twin_is_fine_without_one() -> None:
    raw = make(cases=[{**CASE, "name": "obj"}, {**CASE, "name": "obj-off"}])
    assert len(spec.resolve(raw)["cases"]) == 2


def test_a_group_and_a_group_child_cannot_have_a_twin() -> None:
    child = {**CASE, "offset": [0, 0], "outer_glow": GLOW, "twin": True}
    group = {"name": "g", "origin": [0, 0], "children": [child]}
    with pytest.raises(spec.SpecError, match="group child cannot have a twin"):
        spec.resolve(make(cases=[group]))
    with pytest.raises(spec.SpecError, match="unknown keys.*twin"):
        spec.resolve(make(cases=[{**group, "twin": True}]))


def test_a_twin_in_a_single_column_is_rejected() -> None:
    with pytest.raises(spec.SpecError, match="wrap onto the next row"):
        spec.resolve(twinned(name="obj") | {"columns": 1})


def test_stroke_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "stroke": {"position": "inside"}}])
    stroke = spec.resolve(raw)["cases"][0]["stroke"]
    pattern = {"name": "Tree Tile 4", "id": spec.PATTERNS["Tree Tile 4"]}
    assert stroke == {
        **spec.STROKE_DEFAULTS,
        "position": "inside",
        "pattern": pattern,
        "gradient_locations": [0, 100],
    }


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ({"stroke": []}, "must be an object"),
        ({"stroke": {"spread": 1}}, "unknown keys"),
        ({"stroke": {"position": "around"}}, "position"),
        ({"stroke": {"mode": "bogus"}}, "blend mode"),
        ({"stroke": {"size": 0}}, "size"),
        ({"stroke": {"size": spec.MAX_STROKE_PIXELS + 1}}, "size"),
        ({"stroke": {"opacity": 101}}, "opacity"),
        ({"stroke": {"fill": "noise"}}, "fill"),
        ({"stroke": {"gradient_style": "conical"}}, "gradient_style"),
        ({"stroke": {"gradient_method": "bogus"}}, "gradient_method"),
        ({"stroke": {"gradient_smoothness": 101}}, "gradient_smoothness"),
        ({"stroke": {"gradient_smoothness": "full"}}, "gradient_smoothness"),
        ({"stroke": {"gradient_colors": [[0, 0, 0]]}}, "two or more colours"),
        ({"stroke": {"gradient_colors": [[0, 0, 0], [256, 0, 0]]}}, "gradient_colors"),
        ({"stroke": {"angle": 181}}, "angle"),
        ({"stroke": {"scale": 9}}, "scale"),
        ({"stroke": {"reverse": 1}}, "reverse"),
        ({"stroke": {"align": "yes"}}, "align"),
        ({"stroke": {"pattern": "Blue Daisies"}}, "pattern"),
        ({"stroke": {"pattern": 3}}, "pattern"),
    ],
)
def test_invalid_strokes_are_rejected(case: dict[str, Any], reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cases=[{**CASE, **case}]))


@pytest.mark.parametrize(
    ("position", "reach"), [("outside", 7), ("center", 4), ("inside", 0)]
)
def test_stroke_reach_depends_on_its_position(position: str, reach: int) -> None:
    case = {"stroke": {"position": position, "size": 7}}
    assert (
        spec._layer_reach(spec.resolve(make(cases=[{**CASE, **case}]))["cases"][0])
        == reach
    )


def test_a_twin_of_a_stroke_has_none() -> None:
    raw = make(cases=[{**CASE, "stroke": {}, "twin": True}], columns=2)
    cases = spec.resolve(raw)["cases"]
    assert cases[0]["stroke"] is not None and cases[1]["stroke"] is None


def test_an_outside_stroke_that_overflows_its_cell_is_rejected() -> None:
    case = {**CASE, "stroke": {"position": "outside", "size": spec.MAX_STROKE_PIXELS}}
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cases=[case]))


@pytest.mark.parametrize(
    ("position", "size", "covers"),
    [
        ("inside", 20, True),
        ("inside", 19, False),
        ("center", 40, True),
        ("outside", 5, False),
    ],
)
def test_a_stroke_that_covers_the_whole_layer_is_rejected(
    position: str, size: int, covers: bool
) -> None:
    case = {**CASE, "size": [40, 40], "stroke": {"position": position, "size": size}}
    if covers:
        with pytest.raises(spec.SpecError, match="cover the whole layer"):
            spec.resolve(make(cases=[case]))
    else:
        spec.resolve(make(cases=[case]))


def test_a_layer_takes_several_effects_and_their_reach_adds() -> None:
    case = {**CASE, "size": [20, 20], "drop_shadow": {"distance": 4, "size": 4}}
    case |= {"stroke": {"size": 3}, "outer_glow": {"size": 5}, "gradient_overlay": {}}
    case |= {"pattern_overlay": {}}
    resolved = spec.resolve(make(cell=[60, 60], cases=[case]))["cases"][0]
    assert all(resolved[key] is not None for key in spec.EFFECTS)
    tight = make(cell=[20 + 2 * 16, 60], cases=[case])
    assert spec.resolve(tight)
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cell=[20 + 2 * 16 - 1, 60], cases=[case]))


def test_pattern_overlay_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "pattern_overlay": {"angle": 30, "phase": [1, 2]}}])
    overlay = spec.resolve(raw)["cases"][0]["pattern_overlay"]
    assert overlay["angle"] == 30
    assert overlay["phase"] == [1, 2]
    assert overlay["pattern"] == {
        "name": "Tree Tile 4",
        "id": spec.PATTERNS["Tree Tile 4"],
    }


def test_pattern_overlays_do_not_share_the_default_phase() -> None:
    cases = [{**CASE, "name": name, "pattern_overlay": {}} for name in ("a", "b")]
    first, second = (
        c["pattern_overlay"] for c in spec.resolve(make(cases=cases))["cases"]
    )
    first["phase"][0] = 99
    assert second["phase"] == [0, 0]
    assert effects.PATTERN_OVERLAY_DEFAULTS["phase"] == [0, 0]


@pytest.mark.parametrize(
    ("overlay", "reason"),
    [
        ({"spread": 1}, "unknown keys"),
        ({"pattern": "Bogus"}, "pattern"),
        ({"pattern": []}, "pattern"),
        ({"pattern": {}}, "pattern"),
        ({"angle": 181}, "angle"),
        ({"scale": 0}, "scale"),
        ({"align": "yes"}, "align"),
        ({"phase": [1]}, "phase"),
    ],
)
def test_a_bad_pattern_overlay_is_rejected(overlay: dict, reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cases=[{**CASE, "pattern_overlay": overlay}]))


def test_a_translated_layer_is_drawn_where_the_move_starts() -> None:
    case = {**CASE, "size": [20, 10], "position": [30, 40], "translate": [7, 5]}
    layer = spec.resolve(make(cell=[100, 100], cases=[case]))["cases"][0]
    assert layer["rect"] == [30, 40, 50, 50]
    assert layer["draw_rect"] == [23, 35, 43, 45]
    assert layer["translate"] == [7, 5]


def test_a_layer_without_a_translate_is_drawn_in_its_rect() -> None:
    layer = spec.resolve(make(cases=[CASE]))["cases"][0]
    assert "draw_rect" not in layer and layer["translate"] == [0, 0]


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        ({"translate": [1]}, "translate"),
        ({"translate": [1, 2], "twin": True, "stroke": {}}, "twin"),
        ({"translate": [90, 0], "position": [10, 10]}, "fit"),
        # Centred in the cell, the layer starts at the left edge before the move
        # and its feather would be clipped there.
        ({"translate": [40, 0], "feather": 5, "position": [40, 40]}, "fit"),
    ],
)
def test_a_bad_translate_is_rejected(extra: dict, reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cell=[100, 100], cases=[{**CASE, "size": [20, 20], **extra}]))


def test_a_twin_leaves_out_one_effect_only() -> None:
    case = {**CASE, "drop_shadow": {}, "stroke": {}, "twin": True}
    with pytest.raises(spec.SpecError, match="one effect"):
        spec.resolve(make(columns=2, cases=[case]))


def test_an_explicit_canvas_may_exceed_the_grid_but_not_undercut_it() -> None:
    assert spec.resolve(make(canvas=[300, 200]))["canvas"] == [300, 200]
    with pytest.raises(spec.SpecError, match="smaller than"):
        spec.resolve(make(canvas=[199, 160]))
    with pytest.raises(spec.SpecError, match="exceeds"):
        spec.resolve(make(canvas=[spec.MAX_CANVAS_SIDE + 1, 160]))


def test_a_position_replaces_centring_and_must_fit_its_cell() -> None:
    case = {**CASE, "position": [5, 7], "stroke": {"size": 3}}
    rect = spec.resolve(make(cases=[case]))["cases"][0]["rect"]
    assert rect == [5, 7, 45, 27]
    with pytest.raises(spec.SpecError, match="does not fit"):
        spec.resolve(make(cases=[{**case, "position": [2, 7]}]))


def test_a_twin_follows_its_layer_position() -> None:
    case = {**CASE, "position": [5, 7], "stroke": {}, "twin": True}
    first, twin = spec.resolve(make(cases=[case]))["cases"]
    assert twin["rect"] == [105, 7, 145, 27]
    assert first["rect"] == [5, 7, 45, 27]


def test_a_group_child_is_placed_by_offset_only() -> None:
    child = {**CASE, "offset": [0, 0], "position": [1, 1]}
    group = {"name": "g", "origin": [20, 20], "children": [child]}
    with pytest.raises(spec.SpecError, match="offset, not position"):
        spec.resolve(make(cases=[group]))


def test_a_null_backdrop_resolves_to_no_fills_and_rejects_a_twin() -> None:
    assert spec.resolve(make(backdrop=None))["backdrop"] == []
    twinned = {**CASE, "stroke": {}, "twin": True}
    with pytest.raises(spec.SpecError, match="plain-colour backdrop"):
        spec.resolve(make(backdrop=None, cases=[twinned]))


def test_an_empty_layer_has_no_rect_and_takes_no_pixel_settings() -> None:
    empty = spec.resolve(make(cases=[{"name": "e", "empty": True, "opacity": 40}]))
    layer = empty["cases"][0]
    assert (layer["rect"], layer["opacity"], layer["empty"]) == ([0, 0, 0, 0], 40, True)
    assert all(layer[key] is None for key in spec.EFFECTS)
    with pytest.raises(spec.SpecError, match="unknown keys"):
        spec.resolve(make(cases=[{"name": "e", "empty": True, "size": [1, 1]}]))


def test_an_empty_layer_cannot_be_a_group_child() -> None:
    child = {"name": "e", "empty": True, "offset": [0, 0]}
    group = {"name": "g", "origin": [0, 0], "children": [child]}
    with pytest.raises(spec.SpecError, match="cannot be empty"):
        spec.resolve(make(cases=[group]))


def test_empty_must_be_a_boolean() -> None:
    with pytest.raises(spec.SpecError, match="true or false"):
        spec.resolve(make(cases=[{**CASE, "empty": 1}]))


def test_a_resolved_pattern_stroke_validates_again() -> None:
    stroke = spec.EFFECTS["stroke"]
    once = stroke.validate({"fill": "pattern", "pattern": "Grass"}, "case", [40, 40])
    assert stroke.validate(once, "case", [40, 40]) == once


def test_gradient_overlay_defaults_merge_with_overrides() -> None:
    raw = make(cases=[{**CASE, "gradient_overlay": {"angle": 0}}])
    overlay = spec.resolve(raw)["cases"][0]["gradient_overlay"]
    assert overlay == {
        **spec.GRADIENT_OVERLAY_DEFAULTS,
        "angle": 0,
        "gradient_locations": [0, 100],
    }


@pytest.mark.parametrize(
    ("overlay", "reason"),
    [
        ({"spread": 1}, "unknown keys"),
        ({"mode": "bogus"}, "blend mode"),
        ({"opacity": 101}, "opacity"),
        ({"gradient_style": "conical"}, "gradient_style"),
        ({"gradient_method": "bogus"}, "gradient_method"),
        ({"gradient_smoothness": 101}, "gradient_smoothness"),
        ({"gradient_colors": [[0, 0, 0]]}, "two or more colours"),
        ({"angle": 181}, "angle"),
        ({"scale": 9}, "scale"),
        ({"reverse": 1}, "reverse"),
        ({"align": "yes"}, "align"),
        ({"offset": [1]}, "offset"),
        ({"offset": ["1", 2]}, "offset"),
    ],
)
def test_a_bad_gradient_overlay_is_rejected(overlay: dict, reason: str) -> None:
    with pytest.raises(spec.SpecError, match=reason):
        spec.resolve(make(cases=[{**CASE, "gradient_overlay": overlay}]))


def test_gradient_stops_are_spaced_evenly_unless_located() -> None:
    colors = [[0, 0, 0], [255, 0, 0], [255, 255, 255]]

    def locations(**overlay: Any) -> list[float]:
        case = {**CASE, "gradient_overlay": {"gradient_colors": colors, **overlay}}
        resolved = spec.resolve(make(cases=[case]))
        return resolved["cases"][0]["gradient_overlay"]["gradient_locations"]

    assert locations() == [0, 50, 100]
    assert locations(gradient_locations=[0, 20, 100]) == [0, 20, 100]


@pytest.mark.parametrize("locations", [[0, 100], [0, 60, 40], [0, 50, 101], "even"])
def test_bad_gradient_locations_are_rejected(locations: Any) -> None:
    overlay = {
        "gradient_colors": [[0, 0, 0]] * 3,
        "gradient_locations": locations,
    }
    with pytest.raises(spec.SpecError, match="gradient_locations"):
        spec.resolve(make(cases=[{**CASE, "gradient_overlay": overlay}]))
