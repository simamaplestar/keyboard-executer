"""背景模式（background_mode=True）下 ChatReplySession 與 Sequence Input 的核心測試。"""
from __future__ import annotations

from dataclasses import replace
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from keyboard_executor.core.ai.provider import ChatResult
from keyboard_executor.core.ai.sequence_recognizer import SequenceReading
from keyboard_executor.core.chat_reply import ChatReplySession
from keyboard_executor.core.models import action_from_dict, script_from_dict
from keyboard_executor.core.sequence_input_config import sequence_config_from_dict
from keyboard_executor.core.sequence_panel import PanelFrame, PanelRound
from keyboard_executor.core.sequence_panel_watcher import PanelWatcher
from keyboard_executor.core.sequence_submitter import SequenceSubmitter
from keyboard_executor.core.sequence_watcher import SequenceWatcher, capture_region
from keyboard_executor.platforms.base import TextBox, WindowInfo
from keyboard_executor.platforms.factory import Platform
from tests.core.test_chat_reply_config import config_data as chat_config_data, script_data as chat_script_data
from tests.core.test_sequence_input import ready_round
from tests.core.test_sequence_input_config import config_data as seq_config_data
from tests.core.test_sequence_panel import ready as ready_panel_round
from tests.core.test_sequence_panel_helpers import ABSENT, PROMPT, make_panel_watcher
from tests.core.test_sequence_submitter import ReadyWatcher
from tests.fakes import FakeInputBackend, FakeOcrEngine, FakeScreenCapture, FakeWindowManager


class _NoRawCaptureScreenCapture(FakeScreenCapture):
    """僅支援 capture_window、直接呼叫 capture() 會失敗，模擬 Win32WindowScreenCapture。"""

    def capture(self, region):
        raise AssertionError(f"背景模式不可直接呼叫螢幕區域 capture(): {region}")

    def capture_window(self, window, region=None):
        self.window_captures.append((window, region))
        if region is None:
            return self.image.copy()
        _, _, w, h = region
        return np.full((h, w, 3), 42, dtype=np.uint8)


class _DummyProvider:
    def stream_chat(self, messages, **kwargs):
        del messages, kwargs
        return ChatResult(text='{"replies":[]}')


def _make_chat_session(*, background_mode: bool, is_active: bool, supports_bg: bool = True):
    cfg = chat_config_data()
    cfg["region"] = [10, 20, 90, 60]
    script = script_from_dict(chat_script_data(cfg))
    win = WindowInfo(
        handle=object(),
        title="遊戲視窗",
        app_name="game.exe",
        x=100,
        y=50,
        width=500,
        height=400,
        is_active=is_active,
    )
    image = np.full((60, 90, 3), 77, dtype=np.uint8)
    cap = FakeScreenCapture(image=image, supports_bg=supports_bg)
    wm = FakeWindowManager([win])
    backend = FakeInputBackend()
    ocr = FakeOcrEngine([TextBox("朋友[CH.301]>>早安", 0, 0, 85, 20, 0.99)])
    platform = Platform(
        input_backend=backend,
        window_manager=wm,
        screen_capture=cap,
        ocr_engine=ocr,
        background_mode=background_mode,
    )
    stop = threading.Event()
    session = ChatReplySession(platform, script.settings.chat_reply, _DummyProvider(), stop)
    return session, platform, wm, backend, cap, win, stop


def test_chat_reply_background_captures_and_checks_without_activate():
    session, _, wm, backend, cap, win, stop = _make_chat_session(
        background_mode=True,
        is_active=False,
        supports_bg=True,
    )
    try:
        captured = session._capture(win)
        assert isinstance(captured, np.ndarray)
        assert np.array_equal(captured, cap.image)
        assert cap.window_captures == [(win, (10, 20, 90, 60))]
        assert wm.activated == []

        assert session._activate_for_chat(win) is True
        assert wm.activated == []

        # 即使同時啟用 _foreground_only，背景模式仍應允許未聚焦視窗且不呼叫 activate
        session.set_input_preempted(lambda: False)
        assert session._activate_for_chat(win) is True
        assert wm.activated == []

        session._restore_window(win)
        assert backend.target_windows == [win]
        assert wm.activated == []

        frame_img = session._input_frame(win)
        assert np.array_equal(frame_img, cap.image)
        assert wm.activated == []

        session._move_pointer_outside_input(win, (10, 20, 40, 20))
        assert any(call[0] == "mouse_move" for call in backend.calls)

        session._send(
            [action_from_dict({"type": "mouse_click", "x": 30, "y": 40})],
            win,
            "",
            "",
        )
        assert any(call[0] == "mouse_click" for call in backend.calls)
        assert wm.activated == []

        # 最小化後：_capture 回 None，_activate_for_chat 回 False，_restore_window 與 _input_frame 皆失敗
        wm.minimized.add(win)
        assert session._capture(win) is None
        assert session._activate_for_chat(win) is False
        with pytest.raises(RuntimeError):
            session._restore_window(win)
        with pytest.raises(RuntimeError):
            session._input_frame(win)
        with pytest.raises(RuntimeError):
            session._move_pointer_outside_input(win, (10, 20, 40, 20))
        with pytest.raises(RuntimeError):
            session._send(
                [action_from_dict({"type": "mouse_click", "x": 30, "y": 40})],
                win,
                "",
                "",
            )
        assert wm.activated == []
    finally:
        stop.set()
        session.close()


def test_chat_reply_foreground_still_rejects_unfocused_capture():
    session, _, wm, _, cap, win, stop = _make_chat_session(
        background_mode=False,
        is_active=False,
        supports_bg=False,
    )
    try:
        assert session._capture(win) is None
        assert cap.window_captures == []
        assert cap.captures == []
        assert wm.activated == []
    finally:
        stop.set()
        session.close()


def test_sequence_capture_region_uses_capture_window_and_skips_minimized():
    win = WindowInfo(1, "記事本", "app", 0, 0, 500, 500, is_active=False)
    wm = FakeWindowManager([win])
    cap = _NoRawCaptureScreenCapture(np.zeros((500, 500, 3), dtype=np.uint8), supports_bg=True)
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=wm,
        screen_capture=cap,
        ocr_engine=FakeOcrEngine(),
        background_mode=True,
    )

    image = capture_region(platform, win, (10, 20, 30, 40))
    assert image is not None and image.shape == (40, 30, 3)
    assert cap.window_captures == [(win, (10, 20, 30, 40))]

    wm.minimized.add(win)
    assert capture_region(platform, win, (10, 20, 30, 40)) is None
    assert len(cap.window_captures) == 1

    # 擷取過程中若視窗被最小化，capture_region 也必須略過本幀
    wm.minimized.clear()
    orig_capture_window = cap.capture_window

    def minimize_during_capture(window, region=None):
        result = orig_capture_window(window, region)
        wm.minimized.add(window)
        return result

    cap.capture_window = minimize_during_capture
    assert capture_region(platform, win, (10, 20, 30, 40)) is None


def _setup_seq_watcher(*, background_mode: bool, supports_bg: bool, is_active: bool):
    now = [125.0]
    win = WindowInfo(1, "記事本", "app", 0, 0, 500, 500, is_active=is_active)
    cap = FakeScreenCapture(np.zeros((30, 30, 3), dtype=np.uint8), supports_bg=supports_bg)
    ocr = FakeOcrEngine([])
    wm = FakeWindowManager([win])
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=wm,
        screen_capture=cap,
        ocr_engine=ocr,
        background_mode=background_mode,
    )
    recognizer = SimpleNamespace(
        recognize=lambda samples, **kw: [SequenceReading(s.sample_id, None, None) for s in samples]
    )
    stop = threading.Event()
    watcher = SequenceWatcher(
        platform,
        sequence_config_from_dict(seq_config_data()),
        recognizer,
        stop,
        clock=lambda: now[0],
    )
    watcher._window = win
    return watcher, platform, wm, win, now, stop


def _setup_panel_watcher(*, background_mode: bool, supports_bg: bool, is_active: bool):
    watcher, platform, win, now, stop, calls = make_panel_watcher(ABSENT)
    del calls
    win = replace(win, is_active=is_active)
    platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([win]),
        screen_capture=FakeScreenCapture(np.zeros((300, 400, 3), dtype=np.uint8), supports_bg=supports_bg),
        ocr_engine=FakeOcrEngine(ABSENT),
        background_mode=background_mode,
    )
    watcher._platform = platform
    watcher._window = win
    return watcher, platform, platform.window_manager, win, now, stop


def _advance_panel_round_to_verifying(watcher, win, now):
    pr = ready_panel_round()
    pr.base.begin_submit(2.0)
    pr.base.mark_clicked(3.0)
    now[0] = 4.0
    watcher._round = pr
    watcher._window = win
    return pr


def test_sequence_watcher_and_panel_watcher_background_verifying_and_resume():
    # 1. 背景模式 + supports_background_window_capture=True：未聚焦但未最小化可完成 VERIFYING、wait_complete、rearm
    sw, _, sw_wm, sw_win, sw_now, sw_stop = _setup_seq_watcher(
        background_mode=True, supports_bg=True, is_active=False
    )
    try:
        r = sw._round = ready_round()
        sw._round_geometry = (0, 0, 500, 500)
        r.begin_submit(117)
        r.mark_clicked(119)
        img = np.zeros((30, 30, 3), dtype=np.uint8)
        sw_now[0] = 126.0
        sw._ocr(0, (2, 126.0, img, (0, 0, 500, 500)))
        sw_now[0] = 127.0
        sw._ocr(0, (3, 127.0, img, (0, 0, 500, 500)))
        assert sw.snapshot().phase == "SUCCEEDED"
        assert sw.wait_complete(7) is True
        assert not sw_stop.is_set()
        sw.rearm(7)
        assert sw._round is None
        assert not sw_stop.is_set()
    finally:
        sw_stop.set()
        sw.close()

    # SequenceWatcher 最小化時：VERIFYING 忽略消失、rearm 失敗
    sw_min, _, sw_min_wm, sw_min_win, sw_min_now, sw_min_stop = _setup_seq_watcher(
        background_mode=True, supports_bg=True, is_active=False
    )
    try:
        r_min = sw_min._round = ready_round()
        sw_min._round_geometry = (0, 0, 500, 500)
        r_min.begin_submit(117)
        r_min.mark_clicked(119)
        sw_min_wm.minimized.add(sw_min_win)
        img = np.zeros((30, 30, 3), dtype=np.uint8)
        sw_min_now[0] = 126.0
        sw_min._ocr(0, (2, 126.0, img, (0, 0, 500, 500)))
        sw_min_now[0] = 127.0
        sw_min._ocr(0, (3, 127.0, img, (0, 0, 500, 500)))
        assert sw_min.snapshot().phase == "VERIFYING"

        # 若已完成卻最小化，wait_complete 與 rearm 都應拒絕恢復並停止
        sw_min_wm.minimized.clear()
        sw_min_now[0] = 128.0
        sw_min._ocr(0, (4, 128.0, img, (0, 0, 500, 500)))
        sw_min_now[0] = 129.0
        sw_min._ocr(0, (5, 129.0, img, (0, 0, 500, 500)))
        assert sw_min.snapshot().phase == "SUCCEEDED"
        sw_min_wm.minimized.add(sw_min_win)
        assert sw_min.wait_complete(7) is False
        assert sw_min_stop.is_set()
        sw_min_stop.clear()
        sw_min.rearm(7)
        assert sw_min_stop.is_set()
    finally:
        sw_min_stop.set()
        sw_min.close()

    # 2. PanelWatcher：背景模式 + supports_background_window_capture=True
    pw, _, pw_wm, pw_win, pw_now, pw_stop = _setup_panel_watcher(
        background_mode=True, supports_bg=True, is_active=False
    )
    try:
        _advance_panel_round_to_verifying(pw, pw_win, pw_now)
        panel_img = np.zeros((300, 400, 3), dtype=np.uint8)
        pw_now[0] = 4.0
        pw._ocr(0, PanelFrame(10, 4.0, panel_img, (0, 0, 500, 500), 0))
        pw_now[0] = 5.0
        pw._ocr(0, PanelFrame(11, 5.0, panel_img, (0, 0, 500, 500), 0))
        assert pw.snapshot().phase == "SUCCEEDED"
        assert pw._can_resume() is True
        assert pw.wait_complete(1) is True
        pw.rearm(1)
        assert pw._round is None
        assert not pw_stop.is_set()
    finally:
        pw_stop.set()
        pw.close()

    # PanelWatcher 最小化時：VERIFYING 忽略消失且 _can_resume 回傳 False
    pw_min, _, pw_min_wm, pw_min_win, pw_min_now, pw_min_stop = _setup_panel_watcher(
        background_mode=True, supports_bg=True, is_active=False
    )
    try:
        _advance_panel_round_to_verifying(pw_min, pw_min_win, pw_min_now)
        pw_min_wm.minimized.add(pw_min_win)
        panel_img = np.zeros((300, 400, 3), dtype=np.uint8)
        pw_min_now[0] = 4.0
        pw_min._ocr(0, PanelFrame(10, 4.0, panel_img, (0, 0, 500, 500), 0))
        pw_min_now[0] = 5.0
        pw_min._ocr(0, PanelFrame(11, 5.0, panel_img, (0, 0, 500, 500), 0))
        assert pw_min.snapshot().phase == "VERIFYING"
        assert pw_min._can_resume() is False
    finally:
        pw_min_stop.set()
        pw_min.close()

    # 3. 前景模式（background_mode=False）：即使 supports_bg=False（或 True），is_active=False 仍被拒絕
    sw_fg, _, _, _, sw_fg_now, sw_fg_stop = _setup_seq_watcher(
        background_mode=False, supports_bg=False, is_active=False
    )
    try:
        r_fg = sw_fg._round = ready_round()
        sw_fg._round_geometry = (0, 0, 500, 500)
        r_fg.begin_submit(117)
        r_fg.mark_clicked(119)
        img = np.zeros((30, 30, 3), dtype=np.uint8)
        sw_fg_now[0] = 126.0
        sw_fg._ocr(0, (2, 126.0, img, (0, 0, 500, 500)))
        sw_fg_now[0] = 127.0
        sw_fg._ocr(0, (3, 127.0, img, (0, 0, 500, 500)))
        assert sw_fg.snapshot().phase == "VERIFYING"

        r_fg.observe_absence(128.0, 128.0, valid=True, absent=True)
        r_fg.observe_absence(129.0, 129.0, valid=True, absent=True)
        assert sw_fg.snapshot().phase == "SUCCEEDED"
        sw_fg.rearm(7)
        assert sw_fg_stop.is_set()
    finally:
        sw_fg_stop.set()
        sw_fg.close()

    pw_fg, _, _, pw_fg_win, pw_fg_now, pw_fg_stop = _setup_panel_watcher(
        background_mode=False, supports_bg=False, is_active=False
    )
    try:
        pr_fg = _advance_panel_round_to_verifying(pw_fg, pw_fg_win, pw_fg_now)
        panel_img = np.zeros((300, 400, 3), dtype=np.uint8)
        pw_fg_now[0] = 4.0
        pw_fg._ocr(0, PanelFrame(10, 4.0, panel_img, (0, 0, 500, 500), 0))
        pw_fg_now[0] = 5.0
        pw_fg._ocr(0, PanelFrame(11, 5.0, panel_img, (0, 0, 500, 500), 0))
        assert pw_fg.snapshot().phase == "VERIFYING"
        assert pw_fg._can_resume() is False
        pr_fg.base.observe_absence(6.0, 6.0, valid=True, absent=True)
        pr_fg.base.observe_absence(7.0, 7.0, valid=True, absent=True)
        assert pw_fg.snapshot().phase == "SUCCEEDED"
        pw_fg.rearm(1)
        assert pw_fg_stop.is_set()
    finally:
        pw_fg_stop.set()
        pw_fg.close()


def _build_submitter(*, background_mode: bool, is_active: bool):
    stop = threading.Event()
    backend = FakeInputBackend()
    win = WindowInfo(1, "記事本", "app", 0, 0, 500, 500, is_active=is_active)
    wm = FakeWindowManager([win])
    platform = Platform(
        input_backend=backend,
        window_manager=wm,
        screen_capture=FakeScreenCapture(supports_bg=background_mode),
        background_mode=background_mode,
    )
    watcher = ReadyWatcher()
    now = [1.0]
    submitter = SequenceSubmitter(
        platform,
        sequence_config_from_dict(seq_config_data()),
        watcher,
        stop,
        clock=lambda: now[0],
    )
    return submitter, watcher, platform, wm, backend, win, stop, now


def test_sequence_submitter_background_submits_without_activate_and_aborts_on_minimize():
    # 1. 背景未聚焦但未最小化：不呼叫 activate，完成點輸入框、Ctrl+A、打字、點確認
    submitter, watcher, _, wm, backend, win, stop, _ = _build_submitter(
        background_mode=True, is_active=False
    )
    assert submitter.run(win) is True
    assert wm.activated == []
    assert backend.target_windows == [win]
    assert [c[1:3] for c in backend.calls if c[0] == "mouse_click"] == [(80, 220), (330, 220)]
    assert ("key_down", "ctrl") in backend.calls
    assert ("key_down", "a") in backend.calls
    assert "".join(c[1] for c in backend.calls if c[0] == "type_text") == "HDP"
    assert watcher.clicked == 1
    assert not stop.is_set()

    # 2. 開始前即最小化：直接失敗並回報指定訊息，不觸發輸入也不 activate
    sub_min, w_min, _, wm_min, be_min, win_min, stop_min, _ = _build_submitter(
        background_mode=True, is_active=False
    )
    wm_min.minimized.add(win_min)
    assert sub_min.run(win_min) is False
    assert w_min.failure == "目標視窗已最小化，無法執行背景輸入"
    assert be_min.calls == []
    assert wm_min.activated == []
    assert stop_min.is_set()

    # 3. 送出中途最小化：_check 拋出例外並停止，不可點擊確認
    sub_mid, w_mid, _, wm_mid, be_mid, win_mid, stop_mid, _ = _build_submitter(
        background_mode=True, is_active=False
    )
    orig_type_text = be_mid.type_text

    def minimize_mid_typing(text):
        orig_type_text(text)
        wm_mid.minimized.add(win_mid)

    be_mid.type_text = minimize_mid_typing
    assert sub_mid.run(win_mid) is False
    assert stop_mid.is_set()
    assert w_mid.clicked == 0
    assert wm_mid.activated == []

    # 直接驗證 _check 在 SUBMITTING 中最小化時拋出例外
    sub_chk, w_chk, _, wm_chk, _, win_chk, _, _ = _build_submitter(
        background_mode=True, is_active=False
    )
    w_chk.phase = "SUBMITTING"
    wm_chk.minimized.add(win_chk)
    with pytest.raises(RuntimeError):
        sub_chk._check(win_chk, 1, (0, 0, 500, 500))


def test_sequence_submitter_ctrl_a_releases_ctrl_when_a_fails_on_minimize():
    from keyboard_executor.platforms.win32.input import Win32InputBackend
    from tests.platforms.test_win32_background_input import SpyBackgroundUser32, SpyKeyboard, SpyMouse, SpyPdi

    def _run_case(*, minimize_in_key_down: bool):
        stop = threading.Event()
        user32 = SpyBackgroundUser32(hwnd=0x1234)
        user32.point_children[(0x1234, 80, 220)] = 0x1234
        backend = Win32InputBackend(
            background_mode=True, pdi=SpyPdi(), user32=user32,
            keyboard=SpyKeyboard(), mouse=SpyMouse(), sleep=lambda _s: None,
        )
        win = WindowInfo(0x1234, "記事本", "app", 0, 0, 500, 500, is_active=False)
        wm = FakeWindowManager([win])
        platform = Platform(
            input_backend=backend,
            window_manager=wm,
            screen_capture=FakeScreenCapture(supports_bg=True),
            background_mode=True,
        )
        watcher = ReadyWatcher()
        now = [1.0]
        submitter = SequenceSubmitter(
            platform, sequence_config_from_dict(seq_config_data()), watcher, stop, clock=lambda: now[0]
        )

        if minimize_in_key_down:
            orig_key_down = backend.key_down

            def minimize_right_before_a(key):
                if key == "a":
                    user32.iconic.add(0x1234)
                    wm.minimized.add(win)
                return orig_key_down(key)

            backend.key_down = minimize_right_before_a
        else:
            orig_post = user32.PostMessageW

            def minimize_after_ctrl_post(hwnd, msg, wp, lp):
                res = orig_post(hwnd, msg, wp, lp)
                if msg == 0x0100 and wp == 0x11:
                    user32.iconic.add(0x1234)
                    wm.minimized.add(win)
                return res

            user32.PostMessageW = minimize_after_ctrl_post

        assert submitter.run(win) is False
        assert watcher.clicked == 0
        key_ops = [(op[1], op[2]) for op in user32.ops if op[1] in (0x0100, 0x0101)]
        assert key_ops == [(0x0100, 0x11), (0x0101, 0x11)]
        assert backend._bg_held == {}

    _run_case(minimize_in_key_down=False)
    _run_case(minimize_in_key_down=True)


def test_chat_reply_and_sequence_capture_fail_closed_when_capture_unsupported():
    session, _, _, _, cap, win, stop = _make_chat_session(
        background_mode=True,
        is_active=False,
        supports_bg=False,
    )
    try:
        with pytest.raises(RuntimeError, match="背景模式需要支援背景視窗擷取的後端"):
            session._capture(win)
        assert cap.captures == []
        assert cap.window_captures == []
    finally:
        stop.set()
        session.close()

    seq_win = WindowInfo(1, "記事本", "app", 0, 0, 500, 500, is_active=False)
    seq_cap = _NoRawCaptureScreenCapture(np.zeros((500, 500, 3), dtype=np.uint8), supports_bg=False)
    seq_platform = Platform(
        input_backend=FakeInputBackend(),
        window_manager=FakeWindowManager([seq_win]),
        screen_capture=seq_cap,
        ocr_engine=FakeOcrEngine(),
        background_mode=True,
    )
    with pytest.raises(RuntimeError, match="背景模式需要支援背景視窗擷取的後端"):
        capture_region(seq_platform, seq_win, (10, 20, 30, 40))
    assert seq_cap.captures == []
    assert seq_cap.window_captures == []
