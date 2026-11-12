from types import SimpleNamespace as S

import desktop


def test_one_screen_keeps_two_windows_side_by_side():
    gate, main = desktop.gate_layout([S(x=0, y=0, width=1920, height=1080)])
    assert main == (0, 0, 1113, 1032)
    assert (gate["x"], gate["y"], gate["width"], gate["height"]) == (1113, 0, 807, 1032)
    assert "fullscreen" not in gate


def test_second_screen_gets_the_gate_window_full_screen():
    second = S(x=1920, y=0, width=1920, height=1080)
    gate, main = desktop.gate_layout([S(x=0, y=0, width=1920, height=1080), second])
    assert gate == {"screen": second, "fullscreen": True} and main is None


def test_unknown_screens_fall_back_to_a_normal_window():
    gate, main = desktop.gate_layout([])
    assert gate["width"] == 1280 and main is None
