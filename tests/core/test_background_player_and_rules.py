import logging

import cv2
import numpy as np
import pytest

from keyboard_executor.core.models import rule_from_dict, script_from_dict
from keyboard_executor.core.player import TAP_HOLD_MS, Player, PlayResult
from keyboard_executor.core.rule_engine import RuleEngine
from keyboard_executor.platforms.base import MouseButton, TextBox, WindowInfo
from keyboard_executor.platforms.factory import Platform
from tests.fakes import FakeInputBackend, FakeOcrEngine, FakeScreenCapture, FakeWindowManager


def _win(title="遊戲", x=10, y=20, w=400, h=300, is_active=False):
    return WindowInfo(
        handle=object(), title=title, app_name="Game",
        x=x, y=y, width=w, height=h, is_active=is_active,
    )


def _template_and_scene():
    tpl = np.zeros((12, 12, 3), dtype=np.uint8)
    tpl[:, :, 2] = 255
    tpl[3:9, 3:9] = (0, 255, 0)
    scene = np.full((120, 120, 3), 128, dtype=np.uint8)
    scene[10:22, 20:32] = tpl
    cv2.circle(scene, (40, 50), 6, (0, 230, 255), -1)
    return tpl, scene


class _MovingWorldCapture(FakeScreenCapture):
    """FakeScreenCapture supporting both static template/OCR scenes and moving minimap dot."""

    def __init__(self, scene, tpl, *, supports_bg=True):
        super().__init__(image=scene, scale=1.0, supports_bg=supports_bg)
        self._scene = scene
        self._tpl = tpl
        self.dot_x = 20.0
        self.t = 0.0

    def capture_window(self, window, region=None):
        self.window_captures.append((window, region))
        if region == [0, 0, 120, 100]:
            img = np.zeros((100, 120, 3), dtype=np.uint8)
            cv2.circle(img, (round(self.dot_x), 50), 6, (0, 230, 255), -1)
            return img
        if region == [200, 100, 120, 80]:
            img = np.full((80, 120, 3), 90, dtype=np.uint8)
            h, w = self._tpl.shape[:2]
            img[10:10 + h, 10:10 + w] = self._tpl
            return img
        return self._scene


class _DictStorage:
    def __init__(self, scripts=None):
        self._scripts = scripts or {}

    def load(self, name):
        return self._scripts[name]


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_player_background_mode_skips_activate_binds_target_and_uses_capture_window():
    win = _win(is_active=False)
    tpl, scene = _template_and_scene()
    cap = _MovingWorldCapture(scene, tpl, supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="任務完成", x=5, y=5, width=20, height=10, confidence=0.95)])
    wm = FakeWindowManager([win])
    backend = FakeInputBackend()
    moving = {"right": False}

    def on_key_down(key):
        backend.calls.append(("key_down", key))
        if key == "right":
            moving["right"] = True

    def on_key_up(key):
        backend.calls.append(("key_up", key))
        if key == "right":
            moving["right"] = False

    def sleep(seconds):
        cap.t += seconds
        if moving["right"]:
            cap.dot_x += 30.0 * seconds

    backend.key_down = on_key_down
    backend.key_up = on_key_up

    platform = Platform(
        input_backend=backend,
        window_manager=wm,
        screen_capture=cap,
        ocr_engine=ocr,
        background_mode=True,
    )
    script = script_from_dict({
        "name": "背景測試",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "key_press", "key": "a"},
            {"type": "mouse_click", "x": 15, "y": 25},
            {
                "type": "if_text",
                "region": [10, 10, 80, 40],
                "pattern": "任務完成",
                "then": [{"type": "key_press", "key": "b"}],
            },
            {
                "type": "if_image",
                "region": [5, 5, 100, 80],
                "template": "綠標",
                "threshold": 0.9,
                "then": [{"type": "key_press", "key": "c"}],
            },
            {
                "type": "minimap_move",
                "region": [0, 0, 120, 100],
                "target": [60, 50],
                "tolerance": 3,
                "path_key": "z",
                "path_template": "綠標",
                "path_region": [200, 100, 120, 80],
                "path_threshold": 0.9,
                "path_step": 5,
                "timeout_ms": 5000,
            },
        ],
    })

    result = Player(platform, sleep=sleep, clock=lambda: cap.t, templates=lambda _: tpl).play(script)

    assert result.ok is True, result.error
    assert wm.activated == []
    assert backend.target_windows == [win]
    captured_regions = [region for _, region in cap.window_captures]
    assert [10, 10, 80, 40] in captured_regions
    assert [5, 5, 100, 80] in captured_regions
    assert [0, 0, 120, 100] in captured_regions
    assert [200, 100, 120, 80] in captured_regions
    assert ("key_press", "a", TAP_HOLD_MS) in backend.calls
    assert ("mouse_click", 25, 45, MouseButton.LEFT, 1) in backend.calls
    assert ("key_press", "b", TAP_HOLD_MS) in backend.calls
    assert ("key_press", "c", TAP_HOLD_MS) in backend.calls
    assert ("key_down", "z") in backend.calls


def test_player_background_mode_aborts_when_window_minimized():
    # Case 1: Minimized at acquire
    win = _win(is_active=False)
    wm = FakeWindowManager([win])
    wm.minimized.add(win)
    backend = FakeInputBackend()
    platform = Platform(input_backend=backend, window_manager=wm, background_mode=True)
    script = script_from_dict({
        "name": "最小化測試",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "a"}],
    })
    res_acquire = Player(platform).play(script)
    assert res_acquire.ok is False
    assert "最小化" in res_acquire.error
    assert wm.activated == []
    assert backend.calls == []

    # Case 2: Minimized mid-script before key_press
    win2 = _win(is_active=False)
    wm2 = FakeWindowManager([win2])
    backend2 = FakeInputBackend()
    orig_key_press = backend2.key_press

    def minimize_after_first_key(key, hold_ms=0):
        orig_key_press(key, hold_ms)
        wm2.minimized.add(win2)

    backend2.key_press = minimize_after_first_key
    platform2 = Platform(input_backend=backend2, window_manager=wm2, background_mode=True)
    script2 = script_from_dict({
        "name": "中途最小化鍵盤",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "key_press", "key": "a"},
            {"type": "key_press", "key": "b"},
        ],
    })
    res_key = Player(platform2).play(script2)
    assert res_key.ok is False
    assert "最小化" in res_key.error
    assert res_key.actions_run == 1
    assert backend2.calls == [("key_press", "a", TAP_HOLD_MS)]

    # Case 3: Minimized mid-script before mouse_click
    win3 = _win(is_active=False)
    wm3 = FakeWindowManager([win3])
    backend3 = FakeInputBackend()
    orig_key_press3 = backend3.key_press

    def minimize_before_mouse(key, hold_ms=0):
        orig_key_press3(key, hold_ms)
        wm3.minimized.add(win3)

    backend3.key_press = minimize_before_mouse
    platform3 = Platform(input_backend=backend3, window_manager=wm3, background_mode=True)
    script3 = script_from_dict({
        "name": "中途最小化滑鼠",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "key_press", "key": "a"},
            {"type": "mouse_click", "x": 10, "y": 20},
        ],
    })
    res_mouse = Player(platform3).play(script3)
    assert res_mouse.ok is False
    assert "最小化" in res_mouse.error
    assert res_mouse.actions_run == 1
    assert backend3.calls == [("key_press", "a", TAP_HOLD_MS)]


def test_player_background_run_script_inherits_background_warns_on_mismatch_and_never_activates(caplog):
    win_main = _win(title="主遊戲", is_active=False)
    win_sub = _win(title="子視窗", is_active=False)
    wm = FakeWindowManager([win_main, win_sub])
    backend = FakeInputBackend()
    platform = Platform(input_backend=backend, window_manager=wm, background_mode=True)

    sub = script_from_dict({
        "name": "前景子腳本",
        "target_window": {"title_pattern": "子視窗"},
        "settings": {"background_mode": False},
        "actions": [{"type": "key_press", "key": "b"}],
    })
    main = script_from_dict({
        "name": "背景主腳本",
        "target_window": {"title_pattern": "主遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "run_script", "script_name": "前景子腳本"},
            {"type": "key_press", "key": "a"},
        ],
    })

    with caplog.at_level(logging.WARNING, logger="keyboard_executor.core.player"):
        result = Player(platform, storage=_DictStorage({"前景子腳本": sub})).play(main)

    assert result.ok is True, result.error
    assert wm.activated == []
    assert [w.title for w in backend.target_windows] == ["主遊戲", "子視窗", "主遊戲"]
    assert backend.calls == [("key_press", "b", TAP_HOLD_MS), ("key_press", "a", TAP_HOLD_MS)]
    assert any(
        "前景子腳本" in r.message and "沿用主腳本設定" in r.message
        for r in caplog.records
    )


def test_player_foreground_mode_still_activates():
    win = _win(title="前景視窗", is_active=False)
    wm = FakeWindowManager([win])
    backend = FakeInputBackend()
    platform = Platform(input_backend=backend, window_manager=wm, background_mode=False)
    script = script_from_dict({
        "name": "前景腳本",
        "settings": {"background_mode": False},
        "target_window": {"title_pattern": "前景視窗"},
        "actions": [{"type": "key_press", "key": "a"}],
    })

    result = Player(platform).play(script)

    assert result.ok is True
    assert wm.activated == [win]
    assert backend.target_windows == [win]


def test_rule_engine_background_capture_uses_background_capture_not_mss():
    win = _win(title="遊戲", is_active=False)
    fg_cap = FakeScreenCapture(supports_bg=False)
    bg_cap = FakeScreenCapture(supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="斷線", x=0, y=0, width=10, height=10, confidence=0.9)])
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=fg_cap,
        ocr_engine=ocr,
        background_mode=False,
    )
    notes = []
    engine = RuleEngine(
        platform,
        storage=_DictStorage(),
        notifier=notes.append,
        clock=_Clock(),
        background_capture=bg_cap,
    )
    bg_rule = rule_from_dict({
        "name": "背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "region": [5, 6, 30, 40],
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "背景命中"}],
        "background_capture": True,
    })
    fg_rule = rule_from_dict({
        "name": "前景規則",
        "target_window": {"title_pattern": "遊戲"},
        "region": [1, 2, 20, 20],
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "前景命中"}],
        "background_capture": False,
    })

    engine.evaluate_once([bg_rule])
    assert bg_cap.window_captures == [(win, [5, 6, 30, 40])]
    assert fg_cap.captures == []
    assert fg_cap.window_captures == []
    assert notes == ["背景命中"]

    bg_cap.window_captures.clear()
    engine.evaluate_once([fg_rule])
    assert bg_cap.window_captures == []
    assert fg_cap.window_captures == [(win, [1, 2, 20, 20])]
    assert notes == ["背景命中", "前景命中"]


def test_rule_engine_background_capture_fails_closed_when_platform_unsupported(caplog):
    win = _win(title="遊戲", is_active=False)
    fg_cap = FakeScreenCapture(supports_bg=False)
    ocr = FakeOcrEngine(boxes=[TextBox(text="其他文字", x=0, y=0, width=10, height=10, confidence=0.9)])
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=fg_cap,
        ocr_engine=ocr,
        background_mode=False,
    )
    notes = []
    factory_calls = []

    def unsupported_factory(**kwargs):
        factory_calls.append(kwargs)
        raise RuntimeError("背景模式目前僅支援 Windows，無法在 macOS 執行")

    clock = _Clock()
    engine = RuleEngine(
        platform,
        storage=_DictStorage(),
        notifier=notes.append,
        clock=clock,
        platform_factory=unsupported_factory,
    )
    absent_rule = rule_from_dict({
        "name": "背景消失規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "目標文字", "absent": True},
        "triggers": [{"type": "notify", "message": "不應誤觸發"}],
        "interval_sec": 1,
        "background_capture": True,
    })

    with caplog.at_level(logging.WARNING, logger="keyboard_executor.core.rule_engine"):
        engine.evaluate_once([absent_rule])

    assert factory_calls == [{"background_mode": True}]
    assert fg_cap.captures == []
    assert fg_cap.window_captures == []
    assert engine._fail_streak["背景消失規則"] == 1
    assert notes == []  # absent=True must NOT false-trigger
    assert "背景消失規則" in caplog.text
    assert "背景模式目前僅支援 Windows" in caplog.text


@pytest.mark.parametrize("background_focus", [False, True])
def test_rule_engine_run_script_builds_script_platform_from_platform_factory(background_focus):
    win = _win(title="遊戲", is_active=False)
    fg_cap = FakeScreenCapture(supports_bg=False)
    ocr = FakeOcrEngine(boxes=[TextBox(text="斷線", x=0, y=0, width=10, height=10, confidence=0.9)])
    base_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=fg_cap,
        ocr_engine=ocr,
        background_mode=False,
    )
    bg_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=FakeScreenCapture(supports_bg=True),
        ocr_engine=ocr,
        background_mode=True,
    )
    factory_calls = []
    seen_platforms = []

    def fake_factory(**kwargs):
        factory_calls.append(kwargs)
        return bg_platform

    class SpyPlayer:
        def __init__(self, plat, storage=None, templates=None, **kwargs):
            seen_platforms.append(plat)

        def play(self, script):
            return PlayResult(ok=True, actions_run=len(script.actions))

    bg_script = script_from_dict({
        "name": "背景重連",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": background_focus},
        "actions": [{"type": "key_press", "key": "enter"}],
    })
    rule = rule_from_dict({
        "name": "觸發背景腳本",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "run_script", "script_name": "背景重連"}],
    })

    engine = RuleEngine(
        base_platform,
        storage=_DictStorage({"背景重連": bg_script}),
        player_factory=SpyPlayer,
        clock=_Clock(),
        platform_factory=fake_factory,
    )
    engine.evaluate_once([rule])

    assert factory_calls == [{
        "game_input_mode": False,
        "window_message_mode": False,
        "scan_pulse_mode": False,
        "background_mode": True,
        "background_focus": background_focus,
    }]
    assert seen_platforms == [bg_platform]


def test_player_background_mode_sequence_pause_allows_unfocused_and_aborts_when_minimized():
    import threading

    win = _win(is_active=False)
    wm = FakeWindowManager([win])
    backend = FakeInputBackend()
    platform = Platform(input_backend=backend, window_manager=wm, background_mode=True)
    now = [0.0]

    class Runtime:
        supports_sequence_input = True
        pending = True

        def __call__(self, script, w):
            pass

        def sequence_pending(self):
            return self.pending

        def pause_for_sequence(self, script, w):
            now[0] += 1.0
            self.pending = False
            return True

    runtime = Runtime()
    script = script_from_dict({
        "name": "順序背景",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {
            "background_mode": True, "background_focus": False,
            "sequence_input": {"enabled": True, "mode": "panel", "panel_region": [0, 0, 50, 50]},
        },
        "actions": [{"type": "mouse_click", "x": 10, "y": 20}],
    })
    res = Player(
        platform,
        stop_event=threading.Event(),
        sleep=lambda s: None,
        clock=lambda: now[0],
        on_action_boundary=runtime,
    ).play(script)
    assert res.ok is True, res.error
    assert wm.activated == []
    assert ("mouse_click", 20, 40, MouseButton.LEFT, 1) in backend.calls

    # Now minimize right when pause completes -> _pause_window_geometry must abort
    win2 = _win(is_active=False)
    wm2 = FakeWindowManager([win2])
    backend2 = FakeInputBackend()
    platform2 = Platform(input_backend=backend2, window_manager=wm2, background_mode=True)

    class MinimizeOnPauseRuntime:
        supports_sequence_input = True
        pending = True

        def __call__(self, script, w):
            pass

        def sequence_pending(self):
            return self.pending

        def pause_for_sequence(self, script, w):
            self.pending = False
            wm2.minimized.add(win2)
            return True

    res2 = Player(
        platform2,
        stop_event=threading.Event(),
        sleep=lambda s: None,
        clock=lambda: 0.0,
        on_action_boundary=MinimizeOnPauseRuntime(),
    ).play(script)
    assert res2.ok is False
    assert "最小化" in res2.error
    assert backend2.calls == []


def test_player_background_mode_aborts_on_minimize_in_visual_action_and_sub_return():
    win = _win(is_active=False)
    wm = FakeWindowManager([win])
    cap = FakeScreenCapture(supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="完成", x=0, y=0, width=10, height=10, confidence=0.9)])
    backend = FakeInputBackend()
    orig_key_press = backend.key_press

    def minimize_first(key, hold_ms=0):
        orig_key_press(key, hold_ms)
        wm.minimized.add(win)

    backend.key_press = minimize_first
    platform = Platform(
        input_backend=backend,
        window_manager=wm,
        screen_capture=cap,
        ocr_engine=ocr,
        background_mode=True,
    )
    script = script_from_dict({
        "name": "視覺最小化",
        "target_window": {"title_pattern": "遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "key_press", "key": "a"},
            {"type": "wait_text", "pattern": "完成", "timeout_ms": 5000},
        ],
    })
    res = Player(platform, sleep=lambda s: None).play(script)
    assert res.ok is False
    assert "最小化" in res.error
    assert cap.window_captures == []

    # Minimized during sub-script before returning to parent
    win_main = _win(title="主", is_active=False)
    win_sub = _win(title="子", is_active=False)
    wm_sub = FakeWindowManager([win_main, win_sub])
    backend_sub = FakeInputBackend()
    orig_sub_key = backend_sub.key_press

    def minimize_parent_in_sub(key, hold_ms=0):
        orig_sub_key(key, hold_ms)
        wm_sub.minimized.add(win_main)

    backend_sub.key_press = minimize_parent_in_sub
    platform_sub = Platform(input_backend=backend_sub, window_manager=wm_sub, background_mode=True)
    sub = script_from_dict({
        "name": "子",
        "target_window": {"title_pattern": "子"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "b"}],
    })
    main = script_from_dict({
        "name": "主",
        "target_window": {"title_pattern": "主"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [
            {"type": "run_script", "script_name": "子"},
            {"type": "key_press", "key": "a"},
        ],
    })
    res_sub = Player(platform_sub, storage=_DictStorage({"子": sub})).play(main)
    assert res_sub.ok is False
    assert "最小化" in res_sub.error
    assert backend_sub.calls == [("key_press", "b", TAP_HOLD_MS)]


def test_player_foreground_run_script_warns_when_sub_script_is_background(caplog):
    win_main = _win(title="前景主", is_active=False)
    win_sub = _win(title="子目標", is_active=False)
    wm = FakeWindowManager([win_main, win_sub])
    backend = FakeInputBackend()
    platform = Platform(input_backend=backend, window_manager=wm, background_mode=False)
    sub = script_from_dict({
        "name": "背景子腳本",
        "target_window": {"title_pattern": "子目標"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "b"}],
    })
    main = script_from_dict({
        "name": "前景主腳本",
        "target_window": {"title_pattern": "前景主"},
        "settings": {"background_mode": False},
        "actions": [{"type": "run_script", "script_name": "背景子腳本"}],
    })
    with caplog.at_level(logging.WARNING, logger="keyboard_executor.core.player"):
        res = Player(platform, storage=_DictStorage({"背景子腳本": sub})).play(main)
    assert res.ok is True
    assert [w.title for w in wm.activated] == ["前景主", "子目標", "前景主"]
    assert any("背景子腳本" in r.message and "沿用主腳本設定" in r.message for r in caplog.records)


def test_rule_engine_background_capture_lazy_caches_and_fails_when_missing(caplog):
    win = _win(title="遊戲", is_active=False)
    fg_cap = FakeScreenCapture(supports_bg=False)
    bg_cap = FakeScreenCapture(supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="斷線", x=0, y=0, width=10, height=10, confidence=0.9)])
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=fg_cap,
        ocr_engine=ocr,
        background_mode=False,
    )
    factory_calls = []

    def fake_factory(**kwargs):
        factory_calls.append(kwargs)
        return Platform(
            input_backend=FakeInputBackend(),
            window_manager=FakeWindowManager([win]),
            screen_capture=bg_cap,
            ocr_engine=ocr,
            background_mode=True,
        )

    clock = _Clock()
    notes = []
    rule = rule_from_dict({
        "name": "延遲背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "命中"}],
        "interval_sec": 1,
        "cooldown_sec": 0,
        "background_capture": True,
    })
    engine = RuleEngine(
        platform,
        storage=_DictStorage(),
        notifier=notes.append,
        clock=clock,
        platform_factory=fake_factory,
    )
    engine.evaluate_once([rule])
    clock.t = 2.0
    engine.evaluate_once([rule])
    assert factory_calls == [{"background_mode": True}]
    assert len(bg_cap.window_captures) == 2
    assert fg_cap.captures == []
    assert notes == ["命中", "命中"]

    # Missing both background_capture and platform_factory -> fail closed without mss or absent false trigger
    notes2 = []
    absent_rule = rule_from_dict({
        "name": "無能力背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "不存在", "absent": True},
        "triggers": [{"type": "notify", "message": "誤觸發"}],
        "background_capture": True,
    })
    engine_missing = RuleEngine(platform, storage=_DictStorage(), notifier=notes2.append, clock=_Clock())
    with caplog.at_level(logging.WARNING, logger="keyboard_executor.core.rule_engine"):
        engine_missing.evaluate_once([absent_rule])
    assert notes2 == []
    assert fg_cap.captures == []
    assert "未提供背景視窗截圖能力" in caplog.text


def test_rule_engine_background_capture_fails_closed_when_window_minimized(caplog):
    win = _win(title="遊戲", is_active=False)
    wm = FakeWindowManager([win])
    wm.minimized.add(win)
    fg_cap = FakeScreenCapture(supports_bg=False)
    bg_cap = FakeScreenCapture(supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="其他", x=0, y=0, width=10, height=10, confidence=0.9)])
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=wm,
        screen_capture=fg_cap,
        ocr_engine=ocr,
        background_mode=False,
    )
    notes = []
    absent_rule = rule_from_dict({
        "name": "最小化背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "斷線", "absent": True},
        "triggers": [{"type": "notify", "message": "不應誤觸發"}],
        "background_capture": True,
    })
    engine = RuleEngine(
        platform,
        storage=_DictStorage(),
        notifier=notes.append,
        clock=_Clock(),
        background_capture=bg_cap,
    )
    with caplog.at_level(logging.WARNING, logger="keyboard_executor.core.rule_engine"):
        engine.evaluate_once([absent_rule])

    assert notes == []
    assert bg_cap.window_captures == []
    assert fg_cap.captures == []
    assert engine._fail_streak["最小化背景規則"] == 1
    assert "最小化" in caplog.text


def test_player_background_direction_combo_and_hold_combo_release_held_keys_on_minimize():
    from keyboard_executor.platforms.win32.input import Win32InputBackend
    from tests.platforms.test_win32_background_input import SpyBackgroundUser32, SpyKeyboard, SpyMouse, SpyPdi

    def _bg_win(hwnd=0x1234):
        return WindowInfo(
            handle=hwnd, title="背景遊戲", app_name="Game",
            x=0, y=0, width=800, height=600, is_active=False,
        )

    # 1) _direction_combo(["down", "space"]) 在方向鍵領先等待期間最小化：必須放開 down，不可按 space
    user32 = SpyBackgroundUser32(hwnd=0x1234)
    win = _bg_win(0x1234)
    wm = FakeWindowManager([win])
    backend = Win32InputBackend(
        background_mode=True, pdi=SpyPdi(), user32=user32,
        keyboard=SpyKeyboard(), mouse=SpyMouse(), sleep=lambda _s: None,
    )

    def minimize_in_lead(seconds):
        del seconds
        user32.iconic.add(0x1234)
        wm.minimized.add(win)

    res_dir = Player(
        Platform(input_backend=backend, window_manager=wm, background_mode=True),
        sleep=minimize_in_lead,
    ).play(script_from_dict({
        "name": "方向組合最小化",
        "target_window": {"title_pattern": "背景遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_combo", "keys": ["down", "space"]}],
    }))
    assert res_dir.ok is False
    assert "最小化" in res_dir.error
    assert [(op[1], op[2]) for op in user32.ops] == [(0x0100, 0x28), (0x0101, 0x28)]
    assert backend._bg_held == {}

    # 2) _direction_combo finally 逐鍵隔離例外：finally 中釋放 down 失敗時仍必須釋放前鍵 left
    fb = FakeInputBackend()
    orig_up = fb.key_up

    def boom_down_up(key):
        if key == "down":
            raise RuntimeError("release failed")
        orig_up(key)

    fb.key_up = boom_down_up
    fb_win = _win(title="前景", is_active=True)
    res_iso = Player(
        Platform(input_backend=fb, window_manager=FakeWindowManager([fb_win])),
        sleep=lambda _s: None,
    ).play(script_from_dict({
        "name": "方向組合隔離",
        "settings": {"background_mode": False},
        "target_window": {"title_pattern": "前景"},
        "actions": [{"type": "key_combo", "keys": ["left", "down", "space"]}],
    }))
    assert res_iso.ok is False
    assert "release failed" in res_iso.error
    assert ("key_up", "space") in fb.calls
    assert ("key_up", "left") in fb.calls

    # 3) KEY_COMBO(hold_ms > 0) 在按下 ctrl 後、按 a 前最小化：必須放開 ctrl
    user32_a = SpyBackgroundUser32(hwnd=0x1234)
    win_a = _bg_win(0x1234)
    wm_a = FakeWindowManager([win_a])
    orig_post = user32_a.PostMessageW

    def minimize_after_ctrl(hwnd, msg, wp, lp):
        res = orig_post(hwnd, msg, wp, lp)
        if msg == 0x0100 and wp == 0x11:
            user32_a.iconic.add(0x1234)
            wm_a.minimized.add(win_a)
        return res

    user32_a.PostMessageW = minimize_after_ctrl
    backend_a = Win32InputBackend(
        background_mode=True, pdi=SpyPdi(), user32=user32_a,
        keyboard=SpyKeyboard(), mouse=SpyMouse(), sleep=lambda _s: None,
    )
    res_hold_down = Player(
        Platform(input_backend=backend_a, window_manager=wm_a, background_mode=True),
        sleep=lambda _s: None,
    ).play(script_from_dict({
        "name": "長按組合最小化1",
        "target_window": {"title_pattern": "背景遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_combo", "keys": ["ctrl", "a"], "hold_ms": 200}],
    }))
    assert res_hold_down.ok is False
    assert "最小化" in res_hold_down.error
    assert [(op[1], op[2]) for op in user32_a.ops] == [(0x0100, 0x11), (0x0101, 0x11)]
    assert backend_a._bg_held == {}

    # 4) KEY_COMBO(hold_ms > 0) 在 hold_ms 等待途中最小化：必須反序放開 a 與 ctrl
    user32_b = SpyBackgroundUser32(hwnd=0x1234)
    win_b = _bg_win(0x1234)
    wm_b = FakeWindowManager([win_b])
    backend_b = Win32InputBackend(
        background_mode=True, pdi=SpyPdi(), user32=user32_b,
        keyboard=SpyKeyboard(), mouse=SpyMouse(), sleep=lambda _s: None,
    )

    def minimize_during_hold(seconds):
        del seconds
        user32_b.iconic.add(0x1234)
        wm_b.minimized.add(win_b)

    res_hold_mid = Player(
        Platform(input_backend=backend_b, window_manager=wm_b, background_mode=True),
        sleep=minimize_during_hold,
    ).play(script_from_dict({
        "name": "長按組合最小化2",
        "target_window": {"title_pattern": "背景遊戲"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_combo", "keys": ["ctrl", "a"], "hold_ms": 200}],
    }))
    assert res_hold_mid.ok is True
    assert [(op[1], op[2]) for op in user32_b.ops] == [
        (0x0100, 0x11), (0x0100, 0x41), (0x0101, 0x41), (0x0101, 0x11),
    ]
    assert backend_b._bg_held == {}


def test_minimap_mover_release_all_handles_mid_press_minimize_and_isolates_release_errors():
    import pytest
    from keyboard_executor.core.minimap import MinimapMover
    from keyboard_executor.platforms.win32.input import Win32InputBackend
    from tests.platforms.test_win32_background_input import SpyBackgroundUser32, SpyKeyboard, SpyMouse, SpyPdi

    user32 = SpyBackgroundUser32(hwnd=0x1234)
    win = WindowInfo(
        handle=0x1234, title="背景遊戲", app_name="Game",
        x=0, y=0, width=800, height=600, is_active=False,
    )
    backend = Win32InputBackend(
        background_mode=True, pdi=SpyPdi(), user32=user32,
        keyboard=SpyKeyboard(), mouse=SpyMouse(), sleep=lambda _s: None,
    )
    backend.set_target_window(win)
    orig_post = user32.PostMessageW

    def minimize_after_c(hwnd, msg, wp, lp):
        res = orig_post(hwnd, msg, wp, lp)
        if msg == 0x0100 and wp == 0x43:
            user32.iconic.add(0x1234)
        return res

    user32.PostMessageW = minimize_after_c
    t = [0.0]

    def sleep(sec):
        t[0] += sec

    mover = MinimapMover(
        lambda: (20.0, 50.0),
        backend.key_down,
        backend.key_up,
        sleep,
        lambda: t[0],
        hold_keys=("c",),
    )
    with pytest.raises(RuntimeError, match="最小化"):
        mover.walk(80.0, 3, deadline=10.0)
    assert [(op[1], op[2]) for op in user32.ops] == [(0x0100, 0x43), (0x0101, 0x43)]
    assert mover._held == []
    assert backend._bg_held == {}

    # 獨立 release_all() 若某一鍵釋放拋錯，仍必須嘗試釋放其餘所有鍵並清空 _held
    released = []

    def flaky_release(key):
        released.append(key)
        if key == "right":
            raise RuntimeError("release right failed")

    mover2 = MinimapMover(lambda: (20.0, 50.0), lambda _k: None, flaky_release, lambda _s: None, lambda: 0.0)
    mover2._held.extend(["c", "right"])
    with pytest.raises(RuntimeError, match="release right failed"):
        mover2.release_all()
    assert released == ["right", "c"]
    assert mover2._held == []


def test_player_background_mode_fails_closed_when_capture_unsupported():
    class _StrictUnsupportedCapture(FakeScreenCapture):
        def capture(self, region):
            raise AssertionError(f"不應呼叫 capture({region})")

        def capture_window(self, window, region=None):
            raise AssertionError(f"不應呼叫 capture_window({window}, {region})")

    win = _win(is_active=False)
    for action in (
        {"type": "wait_text", "pattern": "完成", "timeout_ms": 1000},
        {"type": "if_image", "template": "綠標", "threshold": 0.8, "then": [{"type": "key_press", "key": "a"}]},
        {"type": "minimap_move", "region": [0, 0, 120, 100], "target": [60, 50], "timeout_ms": 1000},
    ):
        cap = _StrictUnsupportedCapture(supports_bg=False)
        platform = Platform(
            input_backend=FakeInputBackend(),
            window_manager=FakeWindowManager([win]),
            screen_capture=cap,
            ocr_engine=FakeOcrEngine(),
            background_mode=True,
        )
        res = Player(platform, sleep=lambda _s: None, templates=lambda _: np.zeros((4, 4, 3), dtype=np.uint8)).play(
            script_from_dict({
                "name": "拒絕非背景截圖",
                "target_window": {"title_pattern": "遊戲"},
                "settings": {"background_mode": True, "background_focus": False},
                "actions": [action],
            })
        )
        assert res.ok is False
        assert "背景模式需要支援背景視窗擷取的後端" in res.error
        assert cap.captures == []
        assert cap.window_captures == []


def test_rule_engine_reuses_background_platform_screen_capture_without_factory():
    win = _win(title="遊戲", is_active=False)
    bg_cap = FakeScreenCapture(supports_bg=True)
    ocr = FakeOcrEngine(boxes=[TextBox(text="斷線", x=0, y=0, width=10, height=10, confidence=0.9)])
    bg_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=bg_cap,
        ocr_engine=ocr,
        background_mode=True,
    )
    notes = []
    engine = RuleEngine(bg_platform, storage=_DictStorage(), notifier=notes.append, clock=_Clock())
    rule = rule_from_dict({
        "name": "直接重用背景截圖",
        "target_window": {"title_pattern": "遊戲"},
        "region": [1, 2, 20, 20],
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "已命中"}],
        "background_capture": True,
    })

    engine.evaluate_once([rule])
    assert bg_cap.window_captures == [(win, [1, 2, 20, 20])]
    assert notes == ["已命中"]


@pytest.mark.parametrize("entry", ["direct", "nested", "rule", "plain_background"])
def test_background_focus_requires_compatible_backend_before_activating(entry, caplog):
    wm = FakeWindowManager([_win(title="主視窗"), _win(title="相容目標")])
    backend = FakeInputBackend()
    platform = Platform(backend, wm, background_mode=entry == "plain_background")
    target = script_from_dict({
        "name": "相容", "target_window": {"title_pattern": "相容目標"},
        "settings": {"background_mode": True, "background_focus": True},
        "actions": [{"type": "key_press", "key": "left"}],
    })
    storage = _DictStorage({"相容": target})
    if entry == "rule":
        rule = rule_from_dict({
            "name": "觸發", "target_window": {"title_pattern": "主視窗"},
            "condition": {"type": "text", "pattern": "開始"},
            "triggers": [{"type": "run_script", "script_name": "相容"}],
        })
        RuleEngine(platform, storage=storage)._fire(rule, None)
        assert "背景相容" in caplog.text
    else:
        top = script_from_dict({
            "name": "主", "target_window": {"title_pattern": "主視窗"},
            "settings": {"background_mode": False},
            "actions": [{"type": "run_script", "script_name": "相容"}],
        }) if entry == "nested" else target
        result = Player(platform, storage=storage).play(top)
        assert not result.ok and "背景相容" in result.error
    assert all(w.title != "相容目標" for w in wm.activated)
    assert backend.calls == []
