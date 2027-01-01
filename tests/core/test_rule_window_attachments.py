"""Windows 監看規則辨識與通知附圖必須來自同一個指定視窗。"""
import json
import sys
from functools import partial

import cv2
import numpy as np
import pytest

from keyboard_executor.app.watch_controller import WatchController
from keyboard_executor.core.discord_notify import make_notifier, post_discord
from keyboard_executor.core.models import rule_from_dict
from keyboard_executor.core.rule_engine import RuleEngine
from keyboard_executor.core.vision import encode_png
from keyboard_executor.platforms.base import TextBox, WindowInfo
from keyboard_executor.platforms.factory import Platform
from keyboard_executor.storage.rules import RuleStorage
from tests.fakes import FakeInputBackend, FakeOcrEngine, FakeScreenCapture, FakeWindowManager


def rule_data(**options):
    return {
        "name": "通知",
        "target_window": {"title_pattern": "文件", "app_name": "Editor"},
        "condition": {"type": "text", "pattern": "完成"},
        "triggers": [{"type": "notify", "message": "狀態"}],
        "attach_screenshot": True,
        "region": [2, 3, 4, 5],
        **options,
    }


def sources():
    # 兩個視窗標題與位置相同，瀏覽器在最上面，規則只指定編輯器。
    cover = WindowInfo(11, "文件", "Browser", 40, 50, 20, 20, True)
    target = WindowInfo(12, "文件", "Editor", 40, 50, 20, 20, False)
    wm = FakeWindowManager([cover, target])
    desktop = FakeScreenCapture(np.full((5, 4, 3), (0, 0, 255), np.uint8))
    window = FakeScreenCapture(np.full((5, 4, 3), (20, 220, 10), np.uint8), supports_bg=True)
    ocr = FakeOcrEngine([TextBox("完成", 0, 0, 1, 1, 1.0)])
    return Platform(FakeInputBackend(), wm, desktop, ocr), window, target


@pytest.mark.parametrize("options", [{}, {"background_capture": False}, {"background_capture": True}])
def test_windows_attachment_and_detection_share_one_target_capture(monkeypatch, tmp_path, options):
    monkeypatch.setattr(sys, "platform", "win32")
    storage = RuleStorage(tmp_path)
    path = storage.path_for("通知")
    path.parent.mkdir()
    original = json.dumps(rule_data(**options)).encode()
    path.write_bytes(original)
    base, window, target = sources()
    received = []
    calls = []

    def factory(**kw):
        calls.append(kw)
        return Platform(FakeInputBackend(), base.window_manager, window, background_mode=True)

    engine = RuleEngine(base, None, platform_factory=factory,
                        notifier=lambda message, image_png=None: received.append((message, image_png)))
    engine.evaluate_once(storage.load_enabled())
    assert path.read_bytes() == original
    assert len(received) == 1
    message, png = received[0]
    assert message == "狀態"
    decoded = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    assert np.array_equal(decoded, window.image)
    assert calls == [{"background_mode": True}]
    assert window.window_captures == [(target, [2, 3, 4, 5])]
    assert not base.screen_capture.captures and not base.screen_capture.window_captures
    assert base.window_manager.activated == []
    assert len(base.ocr_engine.calls) == 1
    assert np.array_equal(base.ocr_engine.calls[0], decoded)


@pytest.mark.parametrize("failure", [
    "no_factory", "desktop_factory", "injected_desktop", "failed_capture",
    "minimized", "missing", "ambiguous",
])
def test_windows_attachment_never_falls_back_to_desktop_or_fires_absent(monkeypatch, failure):
    monkeypatch.setattr(sys, "platform", "win32")
    base, window, target = sources()
    wm = base.window_manager
    opts = {"background_capture": window}
    if failure == "no_factory":
        opts = {}
    elif failure == "desktop_factory":
        opts = {"platform_factory": lambda **kw: base}
    elif failure == "injected_desktop":
        opts = {"background_capture": base.screen_capture}
    elif failure == "failed_capture":
        def fail(*args):
            raise RuntimeError("無法擷取視窗")
        window.capture_window = fail
    elif failure == "minimized":
        wm.minimized.add(target.handle)
    elif failure == "missing":
        wm.windows.remove(target)
    elif failure == "ambiguous":
        wm.windows.append(WindowInfo(13, "文件二", "Editor", 10, 10, 20, 20, False))
    data = rule_data(background_capture=False,
                     condition={"type": "text", "pattern": "不存在", "absent": True})
    notes, errors = [], []
    engine = RuleEngine(base, None, **opts,
                        notifier=lambda *a, **kw: notes.append((a, kw)),
                        on_error=lambda name, error: errors.append(error))
    engine.evaluate_once([rule_from_dict(data)])
    assert not base.screen_capture.window_captures and not base.screen_capture.captures
    assert not base.ocr_engine.calls and not notes
    if failure != "missing":
        assert len(errors) == 1
    if failure == "ambiguous":
        assert "多個" in errors[0] and not window.window_captures


@pytest.mark.parametrize("platform,attach", [("win32", False), ("darwin", True)])
def test_existing_desktop_rules_and_macos_keep_their_capture_mode(monkeypatch, platform, attach):
    monkeypatch.setattr(sys, "platform", platform)
    base, _, target = sources()
    rule = rule_from_dict(rule_data(attach_screenshot=attach, background_capture=False))
    RuleEngine(base, None).evaluate_once([rule])
    assert base.screen_capture.window_captures == [(target, [2, 3, 4, 5])]


def test_gui_watch_builds_discord_attachment_from_target_only(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    storage = RuleStorage(tmp_path)
    storage.save(rule_from_dict(rule_data(background_capture=False)))
    base, window, target = sources()
    requests = []

    class SinglePass(RuleEngine):
        def run(self, rules):
            self.evaluate_once(rules)

    def get_platform(background_mode=False):
        if not background_mode:
            return base
        return Platform(FakeInputBackend(), base.window_manager, window, background_mode=True)

    def offline_notifier(notify, url):
        def record(_url, body, _timeout, content_type):
            requests.append((body, content_type))
        return make_notifier(notify, url, dispatch=lambda send: send(),
                             sender=partial(post_discord, poster=record))

    controller = WatchController(storage, None, None, get_platform=get_platform,
                                 engine_factory=SinglePass, notifier_factory=offline_notifier,
                                 discord_webhook_url="https://example.invalid")
    controller.build_job()(lambda record: None)
    (body, content_type), = requests
    assert content_type.startswith("multipart/form-data;")
    assert b'filename="screenshot.png"' in body
    assert encode_png(window.image) in body
    assert encode_png(base.screen_capture.image) not in body
    assert window.window_captures == [(target, [2, 3, 4, 5])]
    assert not base.screen_capture.captures
