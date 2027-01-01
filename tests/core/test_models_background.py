import numpy as np
import pytest

from keyboard_executor.core.geometry import Rect
from keyboard_executor.core.models import (
    ScriptValidationError,
    rule_from_dict,
    rule_to_dict,
    script_from_dict,
    script_to_dict,
)
from keyboard_executor.core.vision import capture_window_region
from keyboard_executor.platforms.base import WindowInfo


def _base_script(settings=None):
    data = {
        "name": "背景測試",
        "target_window": {"title_pattern": "記事本"},
        "actions": [{"type": "key_press", "key": "a"}],
    }
    if settings is not None:
        data["settings"] = settings
    return data


def _base_rule(**extra):
    return {
        "name": "背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "hi"}],
        **extra,
    }


def test_script_background_mode_defaults_false_and_round_trips():
    s = script_from_dict(_base_script())
    assert s.settings.background_mode is False
    assert script_to_dict(s)["settings"]["background_mode"] is False


def test_script_background_mode_omitting_game_mode_disables_game_mode():
    s = script_from_dict(_base_script({"background_mode": True}))
    assert s.settings.background_mode is True
    assert s.settings.game_input_mode is False
    assert script_to_dict(s)["settings"]["background_mode"] is True


@pytest.mark.parametrize("other", ["game_input_mode", "window_message_mode", "scan_pulse_mode"])
def test_script_background_mode_mutually_exclusive(other):
    with pytest.raises(ScriptValidationError, match="不能同時"):
        script_from_dict(_base_script({"background_mode": True, other: True}))


def test_script_background_mode_rejects_non_bool():
    with pytest.raises(ScriptValidationError, match="background_mode"):
        script_from_dict(_base_script({"background_mode": "yes"}))


def test_rule_background_capture_defaults_false_and_round_trips():
    r_default = rule_from_dict(_base_rule())
    assert r_default.background_capture is False
    assert rule_to_dict(r_default)["background_capture"] is False

    r_bg = rule_from_dict(_base_rule(background_capture=True))
    assert r_bg.background_capture is True
    assert rule_to_dict(r_bg)["background_capture"] is True


def test_rule_background_capture_rejects_non_bool():
    with pytest.raises(ScriptValidationError, match="background_capture"):
        rule_from_dict(_base_rule(background_capture=1))


def test_capture_window_region_prefers_capture_window_and_supports_duck_typed_capture():
    win = WindowInfo(handle=1, title="T", app_name="A", x=10, y=20, width=200, height=100, is_active=False)
    img = np.zeros((5, 6, 3), dtype=np.uint8)

    class WithWindowCap:
        def capture_window(self, window, region=None):
            self.seen = (window, region)
            return img

    c1 = WithWindowCap()
    assert capture_window_region(c1, win, [5, 6, 30, 40]) is img
    assert c1.seen == (win, [5, 6, 30, 40])

    class DuckCap:
        def scale_factor(self):
            return 2.0

        def capture(self, rect):
            self.rect = rect
            return img

    c2 = DuckCap()
    assert capture_window_region(c2, win, [5, 6, 30, 40]) is img
    assert c2.rect == Rect(30, 52, 60, 80)


def test_background_focus_is_opt_in_and_round_trips():
    for old in ({}, {"background_mode": True}, {"background_focus": False}):
        original = script_from_dict(_base_script(old))
        assert not original.settings.background_focus
        assert "background_focus" not in script_to_dict(original)["settings"]
    new = script_from_dict(_base_script({"background_mode": True, "background_focus": True}))
    assert new.settings.background_focus and not new.settings.game_input_mode
    encoded = script_to_dict(new)
    assert encoded["settings"]["background_focus"] is True
    assert script_from_dict(encoded) == new


@pytest.mark.parametrize("settings", [
    {"background_focus": True},
    {"background_mode": False, "background_focus": True},
    {"background_mode": True, "background_focus": 1},
    {"background_mode": True, "background_focus": "false"},
])
def test_background_focus_invalid_settings(settings):
    with pytest.raises(ScriptValidationError, match="background_focus"):
        script_from_dict(_base_script(settings))
