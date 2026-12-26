import pytest

from lepro_wled import correct, protocol

RED, BLACK = (255, 0, 0), (0, 0, 0)
MINE = correct.clean(
    {"name": "Mine", "whites": [{"level": 255, "to": "#ffe6d2"}], "colors": [{"from": "#ff0000", "to": "#e60010"}, {"from": "#ffb478", "to": "#ffa05a"}]}
)


def test_a_color_next_to_a_corrected_one_is_corrected_alike():
    fix = correct.Correction(MINE)
    assert fix(RED) == (230, 0, 16)
    assert max(abs(a - b) for a, b in zip(fix((255, 1, 1)), (230, 0, 16), strict=True)) <= 2


def test_the_ready_made_profile():
    fix = correct.Correction(correct.S1_5)
    assert fix((48, 48, 48)) == (48, 55, 70) and fix((30, 30, 30)) == BLACK
    assert fix((255, 255, 255), 0.25) == (204, 223, 255)
    for color in (BLACK, (128, 128, 128), (255, 255, 255), (64, 48, 38), RED):
        assert fix(color) == color
    assert {**correct.clean(correct.S1_5), "id": "lepro-s1"} == correct.S1_5


def test_an_own_profile():
    fix = correct.Correction(MINE)
    assert [fix(c) for c in ((255, 255, 255), RED, (255, 180, 120), (0, 0, 255))] == [(255, 230, 210), (230, 0, 16), (255, 160, 90), (0, 0, 255)]
    assert fix((128, 0, 0)) == (115, 0, 8)


def test_what_is_sent():
    fix, scene = correct.Correction(MINE), protocol.scene
    assert correct.wire({"d2": 1, "d5": protocol.hsv((255, 255, 255), 0.3)}, fix)["d5"] == protocol.hsv((255, 230, 210), 0.3)
    # The corrected red is a little weaker, and so is its brightness.
    assert protocol.read_hsv(correct.wire({"d2": 1, "d5": protocol.hsv(RED)}, fix)["d5"])[1] == round(230 / 255, 3)
    assert correct.wire({"d2": 2, "d50": scene([RED, (0, 0, 255)], "move"), "d52": 1000}, fix)["d50"] == scene([(230, 0, 16), (0, 0, 255)], "move")
    for left in ({"d2": 0, "d3": 500}, {"d2": 3, "d60": "2"}, {"d2": 2, "d50": "N01:P10001303030F300101U7V3000640000E1;"}, {"d2": 2, "d50": None}):
        assert correct.wire(left, fix) == left
    assert correct.wire({"d2": 1, "d5": "x"}, None) == {"d2": 1, "d5": "x"}


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {},
        {"name": ""},
        {"name": "x" * 61},
        {"name": "x", "whites": "x"},
        {"name": "x", "whites": [1]},
        {"name": "x", "whites": [{"level": 0, "to": "#ffffff"}]},
        {"name": "x", "whites": [{"level": True, "to": "#ffffff"}]},
        {"name": "x", "whites": [{"level": 9, "to": "red"}]},
        {"name": "x", "whites": [{"level": 9, "to": "#ffffff"}] * 65},
        {"name": "x", "colors": [{"from": "#000000", "to": "#ffffff"}]},
        {"name": "x", "colors": [{"to": "#ffffff"}]},
        {"name": "x", "reach": 0},
        {"name": "x", "curve": float("nan")},
        {"name": "x", "vivid": "1"},
    ],
)
def test_a_profile_is_checked(bad):
    with pytest.raises(ValueError):
        correct.clean(bad)


def test_a_short_profile_is_filled_in():
    assert correct.clean({"name": " x ", "id": "junk", "more": 1}) == {
        **{"name": "x", "whites": [{"level": 255, "to": "#ffffff"}], "colors": []},
        **{"least": 0, "reach": 1, "vivid": 1, "curve": 1},
    }
