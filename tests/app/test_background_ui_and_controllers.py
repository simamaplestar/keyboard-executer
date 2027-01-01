import logging
from types import SimpleNamespace

import numpy as np
import pytest

from keyboard_executor import cli
from keyboard_executor.app.rule_editor import RuleEditorDialog
from keyboard_executor.app.rule_editor_model import RuleEditorModel
from keyboard_executor.app.run_controller import RunController
from keyboard_executor.app.script_editor import ScriptEditorDialog
from keyboard_executor.app.script_editor_model import ScriptEditorModel
from keyboard_executor.app.script_list import summary_for_script
from keyboard_executor.app.watch_controller import WatchController
from keyboard_executor.core.models import rule_from_dict, script_from_dict
from keyboard_executor.core.player import PlayResult
from keyboard_executor.core.rule_engine import RuleEngine
from keyboard_executor.platforms.base import TextBox, WindowInfo
from keyboard_executor.platforms.factory import Platform
from keyboard_executor.storage.rules import RuleStorage
from keyboard_executor.storage.scripts import ScriptStorage
from tests.fakes import (
    FakeInputBackend,
    FakeInputHook,
    FakeOcrEngine,
    FakeScreenCapture,
    FakeWindowManager,
)


def test_script_editor_model_background_mode_round_trip():
    model = ScriptEditorModel.new("背景測試")
    model.set_target("記事本", "")
    model.insert(0, {"type": "delay", "ms": 100})

    model.set_input_mode("background")
    assert model.input_mode == "background"
    assert model.game_input_mode is False

    settings = model.to_script().settings
    assert settings.background_mode is True
    assert settings.game_input_mode is False
    assert settings.window_message_mode is False
    assert settings.scan_pulse_mode is False

    reloaded = ScriptEditorModel(model.to_script())
    assert reloaded.input_mode == "background"
    assert reloaded.game_input_mode is False

    model.set_game_input_mode(True)
    assert model.input_mode == "game"
    assert model.game_input_mode is True
    assert model.to_script().settings.background_mode is False


def test_script_editor_dialog_windows_has_background_option_and_macos_clears_it(qapp, tmp_path):
    storage = ScriptStorage(tmp_path)
    model = ScriptEditorModel.new("背景腳本")
    model.insert(0, {"type": "key_press", "key": "a"})

    win_dialog = ScriptEditorDialog(model, storage, platform_name="win32")
    try:
        idx = win_dialog.input_mode_combo.findData("background")
        assert idx >= 0
        assert (
            win_dialog.input_mode_combo.itemText(idx)
            == "背景模式（視窗訊息＋背景截圖；不可最小化）"
        )
        tooltip = win_dialog.input_mode_combo.toolTip()
        assert "背景模式" in tooltip and "最小化" in tooltip

        win_dialog.title_edit.setText("記事本")
        win_dialog.input_mode_combo.setCurrentIndex(idx)
        win_dialog._on_save()
    finally:
        win_dialog.close()

    saved = storage.load("背景腳本")
    assert saved.settings.background_mode is True

    reopened = ScriptEditorDialog(ScriptEditorModel(saved), storage, platform_name="win32")
    try:
        assert reopened.input_mode_combo.currentData() == "background"
    finally:
        reopened.close()

    mac_dialog = ScriptEditorDialog(ScriptEditorModel(saved), storage, platform_name="darwin")
    try:
        assert mac_dialog.input_mode_combo.count() == 1
        assert mac_dialog.input_mode_combo.currentData() == "normal"
        mac_dialog._on_save()
    finally:
        mac_dialog.close()

    resaved = storage.load("背景腳本").settings
    assert resaved.background_mode is False
    assert resaved.game_input_mode is False
    assert resaved.window_message_mode is False
    assert resaved.scan_pulse_mode is False


def test_summary_for_script_mentions_background_mode(tmp_path):
    storage = ScriptStorage(tmp_path)
    storage.save(script_from_dict({
        "name": "前景",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"background_mode": False},
        "actions": [{"type": "key_press", "key": "a"}],
    }))
    storage.save(script_from_dict({
        "name": "背景",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "a"}],
    }))

    assert "背景模式" not in summary_for_script(storage, "前景")
    assert "背景模式" in summary_for_script(storage, "背景")


def test_rule_editor_model_and_dialog_background_capture(qapp, tmp_path):
    model = RuleEditorModel()
    assert model.background_capture is False
    model.name = "模型規則"
    model.title_pattern = "遊戲"
    model.pattern = "斷線"
    model.notify_enabled = True
    model.message = "斷線了"
    model.background_capture = True
    assert model.to_dict()["background_capture"] is True
    assert model.to_rule().background_capture is True
    assert RuleEditorModel.from_rule(model.to_rule()).background_capture is True

    storage = RuleStorage(tmp_path)
    win_dialog = RuleEditorDialog(RuleEditorModel(), storage, platform_name="win32")
    try:
        assert (
            win_dialog.background_capture_check.text()
            == "背景視窗截圖（視窗被蓋住時仍可監看；不可最小化）"
        )
        assert not win_dialog.background_capture_check.isHidden()
        assert not win_dialog.background_capture_check.isChecked()

        win_dialog.name_edit.setText("規則甲")
        win_dialog.title_edit.setText("遊戲")
        win_dialog.pattern_edit.setText("斷線")
        win_dialog.notify_check.setChecked(True)
        win_dialog.message_edit.setText("通知")
        win_dialog.background_capture_check.setChecked(True)
        win_dialog.save_button.click()
    finally:
        win_dialog.close()

    saved = storage.load("規則甲")
    assert saved.background_capture is True

    reloaded_dialog = RuleEditorDialog(
        RuleEditorModel.from_rule(saved), storage, platform_name="win32"
    )
    try:
        assert reloaded_dialog.background_capture_check.isChecked() is True
    finally:
        reloaded_dialog.close()

    mac_dialog = RuleEditorDialog(
        RuleEditorModel.from_rule(saved), storage, platform_name="darwin"
    )
    try:
        assert mac_dialog.background_capture_check.isHidden()
        mac_dialog.save_button.click()
    finally:
        mac_dialog.close()

    assert storage.load("規則甲").background_capture is False


def test_run_controller_background_mode_passes_flag_and_disables_corner_failsafe(tmp_path, caplog):
    storage = ScriptStorage(tmp_path)
    storage.save(script_from_dict({
        "name": "背景",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "a"}],
    }))
    storage.save(script_from_dict({
        "name": "前景",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"game_input_mode": True},
        "actions": [{"type": "key_press", "key": "a"}],
    }))

    platform_calls = []
    guards = []

    class FakePlayer:
        def __init__(self, platform, storage=None, templates=None, stop_event=None, on_step=None):
            pass

        def play(self, script):
            return PlayResult(ok=True, actions_run=1)

    class SpyGuard:
        def __init__(self, hook, stop_event, *, stop_key="f10", corner_failsafe=True):
            self.corner_failsafe = corner_failsafe
            guards.append(self)

        def start(self):
            pass

        def stop(self):
            pass

    def spy_get_platform(**kwargs):
        platform_calls.append(kwargs)
        return object()

    controller = RunController(
        storage, object(),
        get_platform=spy_get_platform,
        player_factory=FakePlayer,
        hook_factory=FakeInputHook,
        guard_factory=SpyGuard,
        corner_failsafe=True,
    )

    with caplog.at_level(logging.INFO, logger="keyboard_executor"):
        controller.build_job("背景")(lambda _: None)

    assert platform_calls[-1]["background_mode"] is True
    assert guards[-1].corner_failsafe is False
    assert "背景模式已停用滑鼠左上角停止" in caplog.text

    controller.build_job("前景")(lambda _: None)
    assert platform_calls[-1]["background_mode"] is False
    assert guards[-1].corner_failsafe is True


def test_watch_controller_wires_platform_factory_into_real_rule_engine(tmp_path):
    rule_storage = RuleStorage(tmp_path)
    rule_storage.save(rule_from_dict({
        "name": "背景監看",
        "target_window": {"title_pattern": "記事本"},
        "condition": {"type": "text", "pattern": "命中"},
        "triggers": [{"type": "notify", "message": "已觸發"}],
        "background_capture": True,
        "enabled": True,
    }))

    window = WindowInfo(
        handle=object(), title="記事本", app_name="Notepad",
        x=0, y=0, width=200, height=100, is_active=False,
    )
    fg_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([window]),
        screen_capture=FakeScreenCapture(image=np.zeros((4, 4, 3), dtype=np.uint8)),
        ocr_engine=FakeOcrEngine([]),
    )
    bg_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([window]),
        screen_capture=FakeScreenCapture(image=np.ones((4, 4, 3), dtype=np.uint8), supports_bg=True),
        ocr_engine=FakeOcrEngine([]),
        background_mode=True,
    )
    # Only the background capture should trigger OCR "命中"; foreground capture fails the match.
    class SwitchingOcr:
        def recognize(self, image):
            if int(image[0, 0, 0]) == 1:
                return [TextBox(text="命中", x=0, y=0, width=10, height=10, confidence=0.9)]
            return []

    fg_platform = Platform(
        input_backend=fg_platform.input_backend,
        window_manager=fg_platform.window_manager,
        screen_capture=fg_platform.screen_capture,
        ocr_engine=SwitchingOcr(),
    )

    get_platform_calls = []

    def spy_get_platform(**kwargs):
        get_platform_calls.append(kwargs)
        if kwargs.get("background_mode"):
            return bg_platform
        return fg_platform

    controller = WatchController(
        rule_storage, object(), None,
        get_platform=spy_get_platform,
        engine_factory=RuleEngine,
    )

    import threading

    records = []

    def on_progress(rec):
        records.append(rec)
        if rec.get("kind") in ("fire", "error"):
            controller.stop()

    watchdog = threading.Timer(2.0, controller.stop)
    watchdog.daemon = True
    watchdog.start()
    try:
        controller.build_job()(on_progress)
    finally:
        watchdog.cancel()

    assert any(call.get("background_mode") is True for call in get_platform_calls)
    assert {"kind": "fire", "rule": "背景監看", "trigger": "notify"} in records
    assert {"kind": "notify", "message": "已觸發"} in records

    # Also ensure SpyEngine without platform_factory parameter still works cleanly.
    class StrictSpyEngine:
        last = None

        def __init__(self, platform, storage=None, templates=None, notifier=None,
                     on_fire=None, on_error=None, player_factory=None, stop_event=None,
                     on_stop_all=None, on_fire_done=None):
            StrictSpyEngine.last = self

        def run(self, rules):
            self.ran = [r.name for r in rules]

    strict_ctrl = WatchController(
        rule_storage, object(), None,
        get_platform=spy_get_platform,
        engine_factory=StrictSpyEngine,
    )
    strict_ctrl.build_job()(lambda _: None)
    assert StrictSpyEngine.last.ran == ["背景監看"]


def test_cli_play_passes_background_mode_and_disables_corner_failsafe(tmp_path, monkeypatch, capsys):
    storage = ScriptStorage(tmp_path)
    storage.save(script_from_dict({
        "name": "背景腳本",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "a"}],
    }))

    captured_platform_kwargs = {}

    def spy_get_platform(**kwargs):
        captured_platform_kwargs.update(kwargs)
        return SimpleNamespace(background_mode=kwargs.get("background_mode", False))

    class FakePlayer:
        def __init__(self, platform, **kwargs):
            self._platform = platform
            self.stop_event = object()

        def play(self, script):
            return PlayResult(ok=True, actions_run=1)

    code = cli.main(
        ["play", "背景腳本", "--dir", str(tmp_path)],
        check_permissions=lambda: True,
        get_platform=spy_get_platform,
        player_factory=FakePlayer,
        guard_starter=lambda p: None,
    )
    assert code == 0
    assert captured_platform_kwargs["background_mode"] is True
    assert "背景模式已停用滑鼠左上角停止" in capsys.readouterr().out

    # Test _start_play_guard passes corner_failsafe=not bg
    guard_calls = []

    class FakeSessionGuard:
        def __init__(self, hook, stop_event, *, corner_failsafe=True):
            guard_calls.append(corner_failsafe)

        def start(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(cli, "SessionGuard", FakeSessionGuard)
    monkeypatch.setattr(cli, "PynputInputHook", lambda: FakeInputHook())

    bg_player = SimpleNamespace(_platform=SimpleNamespace(background_mode=True), stop_event=object())
    fg_player = SimpleNamespace(_platform=SimpleNamespace(background_mode=False), stop_event=object())
    cli._start_play_guard(bg_player)
    cli._start_play_guard(fg_player)
    assert guard_calls == [False, True]

    # Test cli.run_watch forwards platform_factory to real RuleEngine
    rule_storage = RuleStorage(tmp_path)
    rule = rule_from_dict({
        "name": "背景CLI",
        "target_window": {"title_pattern": "記事本"},
        "condition": {"type": "text", "pattern": "命中"},
        "triggers": [{"type": "notify", "message": "CLI觸發"}],
        "background_capture": True,
        "enabled": True,
    })
    window = WindowInfo(
        handle=object(), title="記事本", app_name="Notepad",
        x=0, y=0, width=200, height=100, is_active=False,
    )
    class SwitchingCliOcr:
        def recognize(self, image):
            if int(image[0, 0, 0]) == 1:
                return [TextBox(text="命中", x=0, y=0, width=10, height=10, confidence=0.9)]
            return []

    fg_plat = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([window]),
        screen_capture=FakeScreenCapture(image=np.zeros((4, 4, 3), dtype=np.uint8)),
        ocr_engine=SwitchingCliOcr(),
    )
    bg_plat = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([window]),
        screen_capture=FakeScreenCapture(image=np.ones((4, 4, 3), dtype=np.uint8), supports_bg=True),
        ocr_engine=FakeOcrEngine([]),
        background_mode=True,
    )
    watch_calls = []

    def watch_platform_factory(**kwargs):
        watch_calls.append(kwargs)
        return bg_plat

    class OneShotStop:
        def __init__(self):
            self._checked = False

        def is_set(self):
            if not self._checked:
                self._checked = True
                return False
            return True

        def wait(self, timeout=None):
            return False

    echoes = []
    watch_code = cli.run_watch(
        fg_plat, rule_storage, object(), templates=None,
        echo=echoes.append, engine_factory=RuleEngine,
        rules=[rule], stop_event=OneShotStop(),
        platform_factory=watch_platform_factory,
    )
    assert watch_code == 0
    assert {"background_mode": True} in watch_calls
    assert any("CLI觸發" in line for line in echoes)

    # Test cli.main(["watch", ...]) forwards platform_factory=get_platform
    main_watch_seen = {}

    def spy_run_watch(platform, rs, ss, templates, stop_event=None, platform_factory=None):
        main_watch_seen["platform_factory"] = platform_factory
        return 0

    def custom_get_platform(**kwargs):
        return object()

    assert cli.main(
        ["watch", "--dir", str(tmp_path)],
        check_permissions=lambda: True,
        get_platform=custom_get_platform,
        run_watch_fn=spy_run_watch,
        hook_factory=lambda: FakeInputHook(),
    ) == 0
    assert main_watch_seen["platform_factory"] is custom_get_platform

    # And a strict run_watch_fn without platform_factory still works cleanly
    def strict_run_watch(platform, rs, ss, templates, stop_event=None):
        main_watch_seen["strict"] = True
        return 0

    assert cli.main(
        ["watch", "--dir", str(tmp_path)],
        check_permissions=lambda: True,
        get_platform=custom_get_platform,
        run_watch_fn=strict_run_watch,
        hook_factory=lambda: FakeInputHook(),
    ) == 0
    assert main_watch_seen["strict"] is True


def test_main_window_run_script_logs_background_stop_message_without_corner_failsafe(qapp, tmp_path):
    from keyboard_executor.app.main_window import MainWindow
    from keyboard_executor.app.settings import Settings
    from tests.app.test_main_window import ImmediateWorker

    storage = ScriptStorage(tmp_path)
    storage.save(script_from_dict({
        "name": "背景腳本",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"background_mode": True, "background_focus": False},
        "actions": [{"type": "key_press", "key": "a"}],
    }))
    storage.save(script_from_dict({
        "name": "前景腳本",
        "target_window": {"title_pattern": "記事本"},
        "settings": {"game_input_mode": True},
        "actions": [{"type": "key_press", "key": "a"}],
    }))

    class FakePlayer:
        def __init__(self, *_, **__):
            pass

        def play(self, _script):
            return PlayResult(ok=True, actions_run=1)

    class SpyGuard:
        def __init__(self, *_a, **_kw):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    controller = RunController(
        storage,
        object(),
        get_platform=lambda **_: object(),
        player_factory=FakePlayer,
        hook_factory=FakeInputHook,
        guard_factory=SpyGuard,
        stop_key="f8",
    )
    assert controller.build_job("背景腳本").background_mode is True
    assert controller.build_job("前景腳本").background_mode is False

    window = MainWindow(
        tmp_path,
        permission_warnings=[],
        settings=Settings(stop_key="f8"),
        script_storage=storage,
        run_controller=controller,
        worker_factory=ImmediateWorker,
    )
    try:
        window._run_script("背景腳本")
        bg_log = window.log_view.toPlainText()
        assert "開始回放：背景腳本（背景模式已停用滑鼠左上角停止，請按 F8 緊急停止）" in bg_log
        assert "滑鼠甩到螢幕左上角可緊急停止" not in bg_log

        window.log_view.clear()
        window._run_script("前景腳本")
        fg_log = window.log_view.toPlainText()
        assert "開始回放：前景腳本（F8 或滑鼠甩到螢幕左上角可緊急停止）" in fg_log
    finally:
        window.close()


def test_background_focus_editor_roundtrip_and_switching(qapp, tmp_path):
    storage = ScriptStorage(tmp_path)
    model = ScriptEditorModel.new("相容")
    model.insert(0, {"type": "delay", "ms": 200})
    dialog = ScriptEditorDialog(model, storage, platform_name="win32")
    try:
        index = dialog.input_mode_combo.findData("background_focus")
        assert index >= 0
        assert "背景相容模式" in dialog.input_mode_combo.itemText(index)
        dialog.title_edit.setText("測試視窗")
        dialog.input_mode_combo.setCurrentIndex(index)
        dialog._on_save()
    finally:
        dialog.close()
    saved = storage.load("相容")
    assert saved.settings.background_mode and saved.settings.background_focus
    assert "背景相容模式" in summary_for_script(storage, "相容")
    for mode in ("background", "normal", "window_message", "scan_pulse", "game"):
        model = ScriptEditorModel(saved)
        assert model.input_mode == "background_focus"
        model.set_input_mode(mode)
        assert not model.to_script().settings.background_focus
        assert model.to_script().settings.background_mode == (mode == "background")
    model.set_input_mode("background_focus")
    model.set_game_input_mode(True)
    assert not model.to_script().settings.background_focus
    mac = ScriptEditorDialog(ScriptEditorModel(saved), storage, platform_name="darwin")
    try:
        assert mac.input_mode_combo.findData("background_focus") == -1
        mac._on_save()
    finally:
        mac.close()
    assert not storage.load("相容").settings.background_focus


@pytest.mark.parametrize("settings", [
    {}, {"background_mode": True}, {"background_mode": True, "background_focus": True},
])
def test_background_focus_reaches_gui_and_cli_play(tmp_path, capsys, caplog, monkeypatch, settings):
    storage = ScriptStorage(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr("sys.platform", "win32")
        storage.save(script_from_dict({
            "name": "相容", "target_window": {"title_pattern": "測試視窗"},
            "settings": settings,
            "actions": [{"type": "key_press", "key": "right", "hold_ms": 120}],
        }))
    options = []
    platforms = []

    class CompatibleInput(FakeInputBackend):
        background_focus_enabled = True
        requires_foreground = False

    def make_platform(**kwargs):
        options.append(kwargs)
        window = WindowInfo(1, "測試視窗", "test", 0, 0, 200, 200, False)
        platform = Platform(CompatibleInput(), FakeWindowManager([window]), background_mode=True)
        platforms.append(platform)
        return platform

    from keyboard_executor.core.player import Player
    controller = RunController(storage, object(), get_platform=make_platform,
                               player_factory=Player, hook_factory=FakeInputHook)
    job = controller.build_job("相容")
    assert job.background_mode and job.background_focus
    with caplog.at_level(logging.INFO, logger="keyboard_executor"):
        assert job(lambda _: None).ok
    assert "背景相容模式已停用滑鼠左上角停止" in caplog.text
    assert cli.main(["play", "相容", "--dir", str(tmp_path)], check_permissions=lambda: True,
                    get_platform=make_platform, guard_starter=lambda p: None) == 0
    assert "背景相容模式" in capsys.readouterr().out
    assert len(options) == 2
    assert all(o["background_mode"] and o["background_focus"] and not o["game_input_mode"]
               for o in options)
    for platform in platforms:
        assert platform.window_manager.activated == []
        assert platform.input_backend.calls == [("key_down", "right"), ("key_up", "right")]


@pytest.mark.parametrize("initial", [False, True])
def test_windows_rule_attachment_requires_window_capture(qapp, tmp_path, initial):
    model = RuleEditorModel()
    model.name, model.title_pattern = "通知", "文件"
    model.pattern, model.message = "完成", "狀態"
    model.attach_screenshot = initial
    storage = RuleStorage(tmp_path)
    dialog = RuleEditorDialog(model, storage, platform_name="win32")
    try:
        attach, background = dialog.attach_screenshot_check, dialog.background_capture_check
        assert background.isChecked() is initial
        attach.setChecked(True)
        assert background.isChecked() and not background.isEnabled()
        assert "指定視窗" in background.text()
        attach.setChecked(False)
        assert background.isEnabled() and not background.isChecked()
        background.setChecked(True)
        attach.setChecked(True)
        attach.setChecked(False)
        assert background.isEnabled() and background.isChecked()
        background.setChecked(False)
        attach.setChecked(True)
        dialog.save_button.click()
        saved = storage.load("通知")
        assert saved.attach_screenshot and saved.background_capture
    finally:
        dialog.close()
