"""背景相容模式的焦點隔離和清理。完全使用模擬視窗，不送真實輸入。"""
import threading

import pytest

from keyboard_executor.core.player import Player
from keyboard_executor.platforms.factory import Platform
from keyboard_executor.platforms.win32.input import Win32InputBackend
from keyboard_executor.core.models import script_from_dict
from tests.fakes import FakeWindowManager
from tests.platforms.test_win32_background_input import SpyBackgroundUser32, _window

ROOT, CHILD, OTHER, FRONT = 0x1234, 0x1235, 0x1236, 0x9999
TARGET_THREAD, FRONT_THREAD = 999991, 999992


class FocusWindows(SpyBackgroundUser32):
    def __init__(self):
        super().__init__()
        self.windows.update((FRONT, OTHER, CHILD))
        self.visible.update(self.windows)
        self.enabled.update(self.windows)
        self.owners = {hwnd: (TARGET_THREAD, 20) for hwnd in self.windows}
        self.owners[FRONT] = (FRONT_THREAD, 30)
        self.active = self.focus = None
        self.front_focus = FRONT + 1
        self.attached = False
        self.locked = False
        self.lock_calls = []
        self.events = []
        self.previous = OTHER

    def GetWindowThreadProcessId(self, hwnd, pid):
        tid, pid._obj.value = self.owners.get(hwnd, (0, 0))
        return tid

    def IsChild(self, root, child):
        return child in self.children.get(root, ())

    def IsHungAppWindow(self, hwnd):
        return False

    def GetGUIThreadInfo(self, tid, info):
        if tid == 0 and self.foreground != ROOT:
            active, focus = self.foreground, self.front_focus
        else:
            active, focus = self.active, self.focus
        info._obj.hwndActive, info._obj.hwndFocus = active, focus
        return True

    def GetFocus(self):
        return self.focus if self.attached else None

    def GetActiveWindow(self):
        return self.active if self.attached else None

    def AttachThreadInput(self, worker, thread, attach):
        assert worker == threading.get_native_id() and thread == TARGET_THREAD
        assert self.attached != attach
        self.events.append(("attach", attach))
        self.attached = attach
        return True

    def LockSetForegroundWindow(self, mode):
        assert self.attached and mode == (2 if self.locked else 1)
        self.lock_calls.append(mode)
        self.locked = mode == 1
        return True

    def SetFocus(self, target):
        assert self.attached
        self.events.append(("focus", target))
        if target is not None:
            if not self.locked:  # 部分桌面允許 SetFocus 將目標帶到前景
                self.foreground = ROOT
            self.active = ROOT
            self.previous = FRONT  # Windows 可能把目標往上移
        old, self.focus = self.focus, target
        return old  # 原本沒有焦點時回傳 NULL，仍可能成功

    def GetWindow(self, hwnd, which):
        assert hwnd == ROOT and which == 3
        return self.previous

    def SetWindowPos(self, hwnd, previous, x, y, w, h, flags):
        assert hwnd == ROOT and not self.attached and flags == 0x0213
        self.events.append(("order", previous))
        self.previous = previous
        return True

    def PostMessageW(self, hwnd, message, wparam, lparam):
        assert not self.attached and not self.locked
        self.events.append(("post", message))
        return super().PostMessageW(hwnd, message, wparam, lparam)


def make_backend():
    win = FocusWindows()
    backend = Win32InputBackend(
        background_mode=True, background_focus=True, user32=win, sleep=lambda _: None)
    backend.set_target_window(_window())
    return backend, win


def test_background_focus_requires_background_mode():
    with pytest.raises(ValueError, match="背景"):
        Win32InputBackend(background_focus=True, user32=FocusWindows())


def test_background_focus_keeps_foreground_order_and_reuses_focus():
    backend, win = make_backend()
    backend.key_down("left")
    backend.key_repeat("left")
    backend.key_up("left")
    backend.set_target_window(_window())
    backend.type_text("A")
    assert win.events == [
        ("attach", True), ("focus", ROOT), ("attach", False), ("order", OTHER),
        ("post", 0x100), ("post", 0x100), ("post", 0x101), ("post", 0x102)]
    assert win.foreground == FRONT and win.front_focus == FRONT + 1
    assert win.lock_calls == [1, 2]
    assert backend.requires_foreground is False
    backend.set_target_window(None)
    assert win.focus is None and not win.attached
    assert not win.locked
    assert win.events[-3:] == [("attach", True), ("focus", None), ("attach", False)]


@pytest.mark.parametrize("problem", [
    "cannot_attach", "cannot_focus", "cannot_restore", "changed_front", "changed_typing",
    "wrong_thread", "foreground_worker", "busy_worker", "hung", "other_focus", "no_foreground",
])
def test_background_focus_fails_closed(problem):
    backend, win = make_backend()
    if problem == "cannot_attach":
        win.AttachThreadInput = lambda *_: False
    elif problem == "cannot_focus":
        win.SetFocus = lambda *_: None
    elif problem == "cannot_restore":
        win.SetWindowPos = lambda *_: False
    elif problem in ("changed_front", "changed_typing"):
        attach = win.AttachThreadInput

        def change(*args):
            result = attach(*args)
            if problem == "changed_front":
                win.foreground = OTHER
            else:
                win.front_focus = FRONT + 2
            return result

        win.AttachThreadInput = change
    elif problem == "wrong_thread":
        win.owners[FRONT] = (TARGET_THREAD, 20)
    elif problem == "foreground_worker":
        win.owners[FRONT] = (threading.get_native_id(), 30)
    elif problem == "busy_worker":
        win.GetActiveWindow = lambda: FRONT
    elif problem == "hung":
        win.IsHungAppWindow = lambda *_: True
    elif problem == "other_focus":
        win.active, win.focus = OTHER, OTHER
    else:
        win.foreground = None
    with pytest.raises(RuntimeError):
        backend.key_down("left")
    assert not win.attached and not win.ops
    assert not win.locked
    if problem != "cannot_restore":
        assert not win.events or all(event[0] == "attach" for event in win.events)


def test_background_focus_uses_only_own_child_for_text_and_mouse_does_not_acquire():
    backend, win = make_backend()
    win.children[ROOT] = [CHILD]
    win.classes[CHILD] = "Edit"
    backend.mouse_move(1, 2)
    assert win.focus is None
    backend.type_text("字")
    assert win.focus == CHILD and win.ops[-1][:3] == (CHILD, 0x102, ord("字"))
    win.children.clear()
    win.focus = OTHER
    backend.set_target_window(None)
    assert win.focus == OTHER


@pytest.mark.parametrize("takeover", ["before", "after", "already_focused"])
def test_background_focus_respects_user_focus(takeover):
    backend, win = make_backend()
    if takeover != "after":
        win.active, win.focus = ROOT, ROOT
    if takeover == "before":
        win.foreground = ROOT
    backend.key_press("left")
    if takeover == "after":
        win.foreground = ROOT
    backend.set_target_window(None)
    assert win.focus == ROOT
    assert ("focus", None) not in win.events
    if takeover != "after":
        assert win.events == [("post", 0x100), ("post", 0x101)]


@pytest.mark.parametrize("reused", [ROOT, CHILD])
def test_background_focus_refuses_recycled_handles_even_on_release(reused):
    backend, win = make_backend()
    win.children[ROOT] = [CHILD]
    win.classes[CHILD] = "Edit"
    backend.key_down("left")
    win.owners[reused] = (TARGET_THREAD, 55)
    with pytest.raises(RuntimeError):
        backend.key_up("left")
    with pytest.raises(RuntimeError):
        backend.key_down("right")
    assert len(win.ops) == 1


def test_background_focus_releases_keys_before_switch_even_minimized():
    backend, win = make_backend()
    backend.key_down("right")
    win.iconic.add(ROOT)
    backend.set_target_window(_window(OTHER))
    assert [(h, m) for h, m, *_ in win.ops] == [(ROOT, 0x100), (ROOT, 0x101)]
    assert win.events.index(("post", 0x101)) < win.events.index(("focus", None))


@pytest.mark.parametrize("outcome", ["normal", "stop", "error"])
def test_background_focus_player_cleans_up(outcome):
    backend, win = make_backend()
    manager = FakeWindowManager([_window()])
    platform = Platform(backend, manager, background_mode=True)
    stop = threading.Event()

    def wait(_):
        if outcome == "stop":
            stop.set()
        if outcome == "error":
            raise RuntimeError("測試中斷")

    script = script_from_dict({
        "name": "背景測試", "target_window": {"title_pattern": "背景視窗"},
        "actions": [{"type": "key_combo", "keys": ["right"], "hold_ms": 280},
                    {"type": "delay", "ms": 5}],
        "settings": {"background_mode": True},
    })
    result = Player(platform, stop_event=stop, sleep=wait).play(script)
    assert result.ok == (outcome == "normal"), result
    assert not manager.activated
    assert [msg for _, msg, *_ in win.ops] == [0x100, 0x101]
    assert win.focus is None and not win.attached
    assert win.events[-2] == ("focus", None)


def test_background_focus_retries_failed_keyup_before_clearing_focus():
    backend, win = make_backend()
    backend.key_down("left")
    win.post_result = False
    with pytest.raises(RuntimeError):
        backend.key_up("left")
    win.post_result = True
    backend.finish_playback()
    assert [msg for _, msg, *_ in win.ops] == [0x100, 0x101, 0x101]
    assert win.focus is None


def test_background_focus_cleanup_error_does_not_hide_playback_error():
    backend, win = make_backend()
    platform = Platform(backend, FakeWindowManager([_window()]), background_mode=True)

    def fail(_):
        win.AttachThreadInput = lambda *_: False
        raise RuntimeError("播放中斷測試")

    script = script_from_dict({
        "name": "清理測試", "target_window": {"title_pattern": "背景視窗"},
        "actions": [{"type": "key_combo", "keys": ["left"], "hold_ms": 200}],
        "settings": {"background_mode": True},
    })
    result = Player(platform, sleep=fail).play(script)
    assert not result.ok and "播放中斷測試" in result.error


def test_background_focus_balancing_an_unaccepted_key_does_not_post():
    backend, win = make_backend()
    win.AttachThreadInput = lambda *_: False
    with pytest.raises(RuntimeError):
        backend.key_down("right")
    # 暫停機制會對「已嘗試」按下的按鍵一併呼叫 key_up。
    backend.key_up("right")
    assert win.ops == []


def test_background_focus_never_activates_when_windows_denies_protection():
    backend, win = make_backend()
    win.LockSetForegroundWindow = lambda mode: False
    with pytest.raises(RuntimeError, match="保護前景"):
        backend.key_press("right")
    assert win.foreground == FRONT and not win.attached
    assert ("focus", ROOT) not in win.events and not win.ops


def test_background_focus_releases_protection_even_if_setfocus_raises():
    backend, win = make_backend()

    def fail(_):
        raise RuntimeError("設定失敗")

    win.SetFocus = fail
    with pytest.raises(RuntimeError, match="設定失敗"):
        backend.key_press("left")
    assert not win.attached and not win.locked
    assert win.lock_calls == [1, 2] and not win.ops


def test_background_focus_does_not_redirect_repeat_when_child_closes():
    backend, win = make_backend()
    win.children[ROOT] = [CHILD]
    win.classes[CHILD] = "Edit"
    backend.key_down("right")
    win.windows.remove(CHILD)
    win.children.clear()
    win.focus = None
    with pytest.raises(RuntimeError, match="接收視窗"):
        backend.key_repeat("right")
    backend.finish_playback()
    assert [(hwnd, message) for hwnd, message, *_ in win.ops] == [(CHILD, 0x100)]


def test_background_focus_aborts_if_foreground_changes_during_lock():
    backend, win = make_backend()
    lock = win.LockSetForegroundWindow

    def change_focus(mode):
        if mode == 1:
            win.front_focus += 1
        return lock(mode)

    win.LockSetForegroundWindow = change_focus
    with pytest.raises(RuntimeError, match="前景"):
        backend.key_down("left")
    assert win.lock_calls == [1, 2] and not win.attached and not win.locked
    assert ("focus", ROOT) not in win.events and not win.ops


def test_background_focus_does_not_post_if_protection_was_lost():
    backend, win = make_backend()
    lock = win.LockSetForegroundWindow

    def lost(mode):
        lock(mode)
        return mode == 1

    win.LockSetForegroundWindow = lost
    with pytest.raises(RuntimeError, match="前景保護"):
        backend.key_down("right")
    backend.finish_playback()
    assert not win.attached and not win.ops and win.focus is None
    assert win.previous == OTHER


def test_background_focus_newline_retries_enter_release_on_finish():
    backend, win = make_backend()
    post = win.PostMessageW

    def fail_first_release(hwnd, msg, vk, lp):
        if msg == 0x101:
            win.PostMessageW = post
            post(hwnd, msg, vk, lp)
            return False
        return post(hwnd, msg, vk, lp)

    win.PostMessageW = fail_first_release
    with pytest.raises(RuntimeError):
        backend.type_text("\r\n")
    backend.finish_playback()
    assert [(m, key) for _, m, key, _ in win.ops] == [
        (0x100, 13), (0x101, 13), (0x101, 13)]


@pytest.mark.parametrize("user_switched", [True, False])
def test_background_focus_text_stops_when_receiver_changes(user_switched):
    backend, win = make_backend()
    win.classes[CHILD] = "Edit"
    win.children[ROOT] = [CHILD, OTHER]
    post = win.PostMessageW

    def move_focus(*args):
        result = post(*args)
        win.focus = OTHER
        if user_switched:
            win.foreground = ROOT
        return result

    win.PostMessageW = move_focus
    with pytest.raises(RuntimeError, match="焦點|輸入"):
        backend.type_text("甲乙")
    backend.finish_playback()
    assert len(win.ops) == 1 and win.ops[0][:3] == (CHILD, 0x102, ord("甲"))
    assert win.focus == OTHER
