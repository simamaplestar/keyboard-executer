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


class _Panel:
    supports_sequence_input = True

    def __call__(self, script, win):
        pass

    def sequence_pending(self):
        return False

    def pause_for_sequence(self, script, win):
        pytest.fail("未要求暫停")


def _play_hold(action, *, panel=False, transitions=(), foreground=False, stop=None):
    """模擬目標在失去焦點時清空按鍵，記錄收到的新按下、重複與放開。"""
    backend, win = make_backend()
    if foreground:
        win.foreground = win.active = win.focus = ROOT
    stop = stop or threading.Event()
    now = 0.
    changes = list(transitions)
    messages = []
    post = win.PostMessageW

    def record(hwnd, message, key, lp):
        assert hwnd == ROOT
        kind = "up" if message == 0x101 else "repeat" if lp & (1 << 30) else "down"
        messages.append((round(now, 4), kind, key))
        return post(hwnd, message, key, lp)

    def advance(seconds):
        nonlocal now
        now += seconds
        while changes and now + 1e-9 >= changes[0][0]:
            _, state = changes.pop(0)
            if state == "front":
                win.foreground = win.active = win.focus = ROOT
            elif state == "back":
                win.foreground = FRONT
                win.active = win.focus = None
            elif state == "stop":
                stop.set()
            elif state == "slow_focus":
                focus = win.SetFocus

                def slow_focus(target):
                    nonlocal now
                    if target:
                        now += .1
                    return focus(target)

                win.SetFocus = slow_focus
            else:
                state(win)

    win.PostMessageW = record
    settings = {"background_mode": True, "background_focus": True}
    if panel:
        settings["sequence_input"] = {"enabled": True, "mode": "panel",
                                      "panel_region": [0, 0, 40, 40]}
    script = script_from_dict({"name": "長按", "target_window": {"title_pattern": "背景視窗"},
                               "actions": [action], "settings": settings})
    manager = FakeWindowManager([_window()])
    player = Player(Platform(backend, manager, background_mode=True), stop_event=stop,
                    sleep=advance, clock=lambda: now, on_action_boundary=_Panel() if panel else None)
    result = player.play(script)
    assert not manager.activated and not backend._bg_held
    assert not win.attached and not win.locked
    return result, win, messages


@pytest.mark.parametrize("panel", [False, True])
def test_long_combo_resumes_only_when_target_goes_back_to_background(panel):
    action = {"type": "key_combo", "keys": ["a", "right"], "hold_ms": 11000}
    result, win, messages = _play_hold(action, panel=panel, transitions=[(2., "front"), (6., "back")])
    assert result.ok, result.error
    assert win.foreground == FRONT and win.front_focus == FRONT + 1
    assert [(kind, key) for _, kind, key in messages] == [
        ("down", 0x27), ("down", 0x41), ("down", 0x27), ("down", 0x41),
        ("up", 0x41), ("up", 0x27)]
    assert 6 <= messages[2][0] == messages[3][0] <= 6.06
    assert [t for t, kind, _ in messages if kind == "up"] == [11.1, 11.2]
    assert win.lock_calls == [1, 2, 1, 2]


@pytest.mark.parametrize("panel", [False, True])
def test_typing_focus_changes_while_detaching_during_long_hold(panel):
    def change_on_detach(win):
        attach = win.AttachThreadInput

        def change(worker, tid, enabled):
            result = attach(worker, tid, enabled)
            if not enabled:
                win.front_focus += 1
                win.AttachThreadInput = attach
            return result

        win.AttachThreadInput = change

    action = {"type": "key_combo", "keys": ["right", "a"], "hold_ms": 11000}
    result, win, marks = _play_hold(action, panel=panel, foreground=True, transitions=[
        (2., change_on_detach), (2., "back")])
    assert result.ok, result.error
    assert [(kind, k) for _, kind, k in marks] == [
        ("down", 0x27), ("down", 0x41), ("down", 0x27), ("down", 0x41),
        ("up", 0x41), ("up", 0x27)]
    assert 2.02 <= marks[2][0] < 2.5
    assert marks[-1][0] == 11.2
    assert win.foreground == FRONT and win.front_focus == FRONT + 2
    assert win.previous == OTHER and win.lock_calls == [1, 2]


def test_first_key_retries_temporary_lock_denial_without_restarting_timed_keys():
    backend, win = make_backend()
    manager = FakeWindowManager([_window()])
    original = win.LockSetForegroundWindow
    n = 0
    waits = []

    def lock(mode):
        nonlocal n
        if mode == 1:
            n += 1
            if n <= 2:
                return False
        return original(mode)

    def wait(dt):
        assert not win.attached and not win.locked
        if n <= 2:
            assert not win.ops
        waits.append(dt)

    win.LockSetForegroundWindow = lock
    script = script_from_dict({
        "name": "啟動測試", "target_window": {"title_pattern": "背景視窗"},
        "settings": {"background_mode": True, "background_focus": True,
                     "timed_keys": [{"key": "a", "interval_sec": 600}]},
        "actions": [{"type": "key_press", "key": "left"}]})
    result = Player(Platform(backend, manager, background_mode=True),
                    sleep=wait, clock=lambda: sum(waits)).play(script)
    assert result.ok, result.error
    assert n == 3 and len(waits) >= 2
    # 定時技能預設按住 100 ms，正常的自動重複會帶 previous key state。
    assert [(m, key) for _, m, key, lp in win.ops if m == 0x101 or not lp & (1 << 30)] == [
        (0x100, 65), (0x101, 65), (0x100, 0x25), (0x101, 0x25)]
    assert not manager.activated and not win.attached and not win.locked


def _play_tap(backend, win, *, on_wait=None, stop=None):
    elapsed = 0.
    manager = FakeWindowManager([_window()])

    def wait(seconds):
        nonlocal elapsed
        assert not win.attached and not win.locked
        elapsed += seconds
        if on_wait:
            on_wait()

    script = script_from_dict({
        "name": "背景點按", "target_window": {"title_pattern": "背景視窗"},
        "settings": {"background_mode": True, "background_focus": True},
        "actions": [{"type": "key_press", "key": "left"}]})
    result = Player(Platform(backend, manager, background_mode=True), stop_event=stop,
                    sleep=wait, clock=lambda: elapsed).play(script)
    assert not manager.activated and not backend._bg_held
    assert not win.attached and not win.locked
    return result, elapsed


@pytest.mark.parametrize("transition", ["none", "unavailable", "inconsistent", "during_lock"])
def test_tap_waits_for_consistent_foreground_without_attaching_to_it(transition):
    backend, win = make_backend()
    get_info, lock = win.GetGUIThreadInfo, win.LockSetForegroundWindow
    if transition == "none":
        win.foreground = None
    elif transition == "during_lock":
        def change(mode):
            win.front_focus += 1
            win.LockSetForegroundWindow = lock
            return lock(mode)
        win.LockSetForegroundWindow = change
    else:
        def unstable(tid, info):
            get_info(tid, info)
            if not tid:
                info._obj.hwndActive = OTHER
            return tid != 0 or transition != "unavailable"
        win.GetGUIThreadInfo = unstable

    def settled():
        assert not win.ops and not any(event == "focus" for event, _ in win.events)
        win.foreground = FRONT
        win.GetGUIThreadInfo = get_info

    result, elapsed = _play_tap(backend, win, on_wait=settled)
    assert result.ok and 0 < elapsed < .5, result.error
    assert [m for _, m, *_ in win.ops] == [0x100, 0x101]
    assert win.foreground == FRONT and win.focus is None


@pytest.mark.parametrize("problem", ["stop", "closed", "minimized", "new_owner", "other_field"])
def test_wait_cannot_send_to_a_lost_receiver_or_after_stop(problem):
    backend, win = make_backend()
    stop = threading.Event()
    win.children[ROOT] = [CHILD]
    win.classes[CHILD] = "Edit"
    lock = win.LockSetForegroundWindow
    win.LockSetForegroundWindow = lambda mode: False

    def interrupt():
        win.LockSetForegroundWindow = lock
        if problem == "stop":
            stop.set()
        elif problem == "closed":
            win.windows.discard(ROOT)
        elif problem == "minimized":
            win.iconic.add(ROOT)
        elif problem == "new_owner":
            win.owners[CHILD] = (TARGET_THREAD, 100)
        else:
            win.active, win.focus = ROOT, OTHER

    result, elapsed = _play_tap(backend, win, on_wait=interrupt, stop=stop)
    assert not result.ok and 0 < elapsed <= .1
    assert "未預期" not in result.error
    if problem == "stop":
        assert "手動停止" in result.error and elapsed <= .03
    assert not win.ops and not win.lock_calls


def test_permanent_denial_is_bounded_does_not_activate_and_disarms_wait(caplog):
    backend, win = make_backend()
    attempts = []

    def deny(mode):
        assert mode == 1
        attempts.append(mode)
        return False

    win.LockSetForegroundWindow = deny
    result, elapsed = _play_tap(backend, win)
    assert not result.ok and "保護前景" in result.error and "未預期" not in result.error
    assert 2.9 < elapsed < 3.1 and 2 <= len(attempts) <= 16
    assert win.foreground == FRONT and ("focus", ROOT) not in win.events and not win.ops
    assert caplog.text.count("背景相容模式中止") == 1
    assert "已完成 0 個動作" in caplog.text
    n = len(attempts)
    backend.set_target_window(_window())
    with pytest.raises(RuntimeError, match="保護前景"):
        backend.key_down("left")
    assert len(attempts) == n + 1


def test_no_new_press_if_focus_setup_itself_unexpectedly_activates_target():
    backend, win = make_backend()
    focus = win.SetFocus

    def activate(target):
        win.foreground = ROOT
        return focus(target)

    win.SetFocus = activate
    result, elapsed = _play_tap(backend, win)
    assert not result.ok and "前景" in result.error
    assert elapsed > 0 and not win.ops and win.foreground == win.focus == ROOT
    assert ("focus", None) not in win.events


def test_focus_change_after_final_release_does_not_abort_finished_script():
    backend, win = make_backend()
    focus = win.SetFocus

    def adjust(target):
        if target is None:
            win.front_focus += 1
        return focus(target)

    win.SetFocus = adjust
    result, elapsed = _play_tap(backend, win)
    assert result.ok and not elapsed and win.focus is None
    assert [m for _, m, *_ in win.ops] == [0x100, 0x101]
    assert win.front_focus == FRONT + 2


def test_losing_focus_during_final_verification_retries_without_duplicate_input():
    backend, win = make_backend()
    get_info = win.GetGUIThreadInfo

    def lose_again(tid, info):
        if tid == TARGET_THREAD and win.focus == ROOT:
            win.active = win.focus = None
            win.front_focus += 1
            win.GetGUIThreadInfo = get_info
        return get_info(tid, info)

    win.GetGUIThreadInfo = lose_again
    result, elapsed = _play_tap(backend, win)
    assert result.ok and 0 < elapsed < .5, result.error
    assert [m for _, m, *_ in win.ops] == [0x100, 0x101]
    assert win.lock_calls == [1, 2, 1, 2]


def test_stop_while_finishing_a_retry_prevents_the_first_key():
    backend, win = make_backend()
    stop = threading.Event()
    win.foreground = None
    focus = win.SetFocus

    def cancel(target):
        stop.set()
        return focus(target)

    win.SetFocus = cancel
    result, _ = _play_tap(backend, win, stop=stop, on_wait=lambda: setattr(win, "foreground", FRONT))
    assert not result.ok and "手動停止" in result.error
    assert not win.ops and win.focus is None


@pytest.mark.parametrize("failure", ["attach", "detach", "unlock", "order"])
def test_hard_errors_are_never_retried_even_if_the_foreground_also_changes(failure):
    backend, win = make_backend()
    attach, lock = win.AttachThreadInput, win.LockSetForegroundWindow

    def change(worker, tid, enabled):
        if enabled and failure == "attach":
            return False
        result = attach(worker, tid, enabled)
        if not enabled:
            win.front_focus += 1
            if failure == "detach":
                return False
        return result

    win.AttachThreadInput = change
    if failure == "unlock":
        win.LockSetForegroundWindow = lambda mode: lock(mode) and mode == 1
    if failure == "order":
        win.SetWindowPos = lambda *_: False
    result, elapsed = _play_tap(backend, win)
    assert not result.ok and "未預期" not in result.error
    assert not elapsed and not win.ops
    assert win.events.count(("focus", ROOT)) <= 1


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("single", [False, True])
def test_window_switch_right_before_keyup_never_extends_the_hold(panel, single):
    def change_on_lock(win):
        lock = win.LockSetForegroundWindow

        def change(mode):
            win.front_focus += 1
            return lock(mode)

        win.LockSetForegroundWindow = change

    action = ({"type": "key_press", "key": "left", "hold_ms": 600} if single else
              {"type": "key_combo", "keys": ["left"], "hold_ms": 600})
    result, win, marks = _play_hold(action, panel=panel, foreground=True, transitions=[
        (.54, change_on_lock), (.54, "back")])
    assert result.ok and marks[-1] == (.6, "up", 0x25)
    assert not any(t >= .54 and kind != "up" for t, kind, key in marks)
    assert win.foreground == FRONT


@pytest.mark.parametrize("panel", [False, True])
def test_fast_round_trips_do_not_send_a_new_down_while_target_is_returning_to_front(panel):
    def race(win):
        attach = win.AttachThreadInput

        def change(worker, tid, enabled):
            result = attach(worker, tid, enabled)
            if not enabled:
                win.foreground = win.active = win.focus = ROOT
                win.AttachThreadInput = attach
            return result

        win.AttachThreadInput = change

    action = {"type": "key_combo", "keys": ["left", "up"], "hold_ms": 1200}
    result, win, marks = _play_hold(action, panel=panel, foreground=True, transitions=[
        (.12, race), (.12, "back"), (.18, "back"), (.2, "front"), (.22, "back"),
        (.24, "front"), (.26, "back")])
    assert result.ok, result.error
    assert [k for _, kind, k in marks if kind == "down"] == [0x25, 0x26, 0x25, 0x26]
    assert .26 <= marks[2][0] < .6 and marks[-1][0] == 1.2
    assert win.foreground == FRONT


@pytest.mark.parametrize("panel", [False, True])
def test_single_key_restarts_instead_of_repeating_a_lost_key(panel):
    action = {"type": "key_press", "key": "right", "hold_ms": 300}
    result, win, messages = _play_hold(action, panel=panel, foreground=True,
                                       transitions=[(.12, "back")])
    assert result.ok, result.error
    assert [t for t, kind, _ in messages if kind == "down"] == [0, .12]
    assert messages[-1] == (.3, "up", 0x27)
    assert len(messages) == 11 and win.foreground == FRONT


@pytest.mark.parametrize("panel", [False, True])
def test_hold_resumes_each_loss_once_and_waits_out_transient_missing_foreground(panel):
    action = {"type": "key_combo", "keys": ["left", "up"], "hold_ms": 900}
    result, win, messages = _play_hold(action, panel=panel, foreground=True, transitions=[
        (.12, lambda w: setattr(w, "foreground", None)), (.18, "back"),
        (.3, "front"), (.6, "back")])
    assert result.ok, result.error
    assert [(t, key) for t, kind, key in messages if kind == "down"] == [
        (0, 0x25), (0, 0x26), (.18, 0x25), (.18, 0x26), (.6, 0x25), (.6, 0x26)]
    assert messages[-2:] == [(.9, "up", 0x26), (.9, "up", 0x25)]
    assert win.lock_calls == [1, 2, 1, 2]


@pytest.mark.parametrize("panel", [False, True])
def test_stop_or_end_of_hold_wins_over_focus_recovery(panel):
    action = {"type": "key_combo", "keys": ["left"], "hold_ms": 600}
    for changes, end in [([(.3, "back"), (.3, "stop")], .3), ([(.6, "back")], .6)]:
        _, win, messages = _play_hold(action, panel=panel, foreground=True, transitions=changes)
        assert messages == [(0, "down", 0x25), (end, "up", 0x25)]
        assert not win.lock_calls


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("switch", [.12, .54])
@pytest.mark.parametrize("single", [False, True])
def test_recovery_time_counts_toward_the_original_hold(panel, switch, single):
    action = ({"type": "key_press", "key": "left", "hold_ms": 600} if single else
              {"type": "key_combo", "keys": ["left"], "hold_ms": 600})
    result, win, messages = _play_hold(action, panel=panel, foreground=True,
                                       transitions=[(switch, "slow_focus"), (switch, "back")])
    assert result.ok and win.foreground == FRONT
    assert [t for t, kind, _ in messages if kind == "down"] == (
        [0., .22] if switch < .5 else [0.])
    assert messages[-1] == (max(.6, round(switch + .1, 2)), "up", 0x25)


@pytest.mark.parametrize("panel", [False, True])
def test_tap_and_switching_to_foreground_do_not_redeliver_keys(panel):
    action = {"type": "key_combo", "keys": ["left", "a"]}
    result, win, messages = _play_hold(action, panel=panel, foreground=True,
                                       transitions=[(.14, "back")])
    assert result.ok and len(messages) == 4 and not win.lock_calls
    result, win, messages = _play_hold(dict(action, hold_ms=400), panel=panel,
                                       transitions=[(.18, "front")])
    assert result.ok and len(messages) == 4 and win.focus == ROOT
    assert ("focus", None) not in win.events


@pytest.mark.parametrize("panel", [False, True])
def test_long_combo_restores_leading_direction_before_pressing_second_key(panel):
    action = {"type": "key_combo", "keys": ["right", "a"], "hold_ms": 600}
    result, _, messages = _play_hold(action, panel=panel, foreground=True, transitions=[(.06, "back")])
    assert result.ok, result.error
    assert [(kind, key) for _, kind, key in messages] == [
        ("down", 0x27), ("down", 0x27), ("down", 0x41), ("up", 0x41), ("up", 0x27)]
    assert messages[2][0] == .1


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("problem", ["stop", "minimize", "changed_owner", "denied"])
@pytest.mark.parametrize("single", [False, True])
def test_lost_hold_never_represses_if_recovery_becomes_unsafe(panel, problem, single):
    stop = threading.Event()

    def interfere(win):
        if problem == "denied":
            win.LockSetForegroundWindow = lambda mode: False
            return
        focus = win.SetFocus

        def interrupted(target):
            old = focus(target)
            if target is not None:
                if problem == "stop":
                    stop.set()
                elif problem == "minimize":
                    win.iconic.add(ROOT)
                else:
                    win.owners[ROOT] = (TARGET_THREAD, 101)
            return old

        win.SetFocus = interrupted

    action = ({"type": "key_press", "key": "left", "hold_ms": 600} if single else
              {"type": "key_combo", "keys": ["left", "up"], "hold_ms": 600})
    result, win, messages = _play_hold(action, panel=panel, foreground=True, stop=stop,
                                       transitions=[(.12, interfere), (.12, "back")])
    assert not result.ok
    keys = [0x25] if single else [0x25, 0x26]
    assert [key for _, kind, key in messages if kind == "down"] == keys
    assert not any(t >= .12 and kind != "up" for t, kind, key in messages)
    assert [key for _, kind, key in messages if kind == "up"] == (
        [] if problem == "changed_owner" else keys[::-1])
    assert win.foreground == FRONT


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


def test_repeat_after_loss_recovers_original_child_and_modifier_order_once():
    backend, win = make_backend()
    win.children[ROOT] = [CHILD]
    win.classes[CHILD] = "Edit"
    win.foreground, win.active, win.focus = ROOT, ROOT, CHILD
    backend.key_combo_down(["alt", "a"])
    win.foreground, win.active, win.focus = FRONT, None, None
    backend.key_repeat("a")
    backend.key_repeat("a")
    backend.finish_playback()
    assert all(h == CHILD for h, *_ in win.ops)
    assert [(msg, vk, bool(lp & (1 << 30))) for _, msg, vk, lp in win.ops] == [
        (0x104, 0x12, False), (0x104, 0x41, False), (0x104, 0x12, False),
        (0x104, 0x41, False), (0x104, 0x41, True),
        (0x105, 0x41, True), (0x105, 0x12, True)]


def test_partial_recovery_failure_still_releases_all_keys_in_reverse_order():
    backend, win = make_backend()
    win.foreground = win.active = win.focus = ROOT
    backend.key_combo_down(["right", "a"])
    win.foreground, win.active, win.focus = FRONT, None, None
    post = win.PostMessageW

    def fail_second(hwnd, msg, key, lp):
        return False if msg == 0x100 and key == 0x41 else post(hwnd, msg, key, lp)

    win.PostMessageW = fail_second
    with pytest.raises(RuntimeError, match="長按"):
        backend.maintain_held_keys(can_send=lambda: True)
    backend.finish_playback()
    assert [(msg, key) for _, msg, key, _ in win.ops] == [
        (0x100, 0x27), (0x100, 0x41), (0x100, 0x27), (0x101, 0x41), (0x101, 0x27)]
    assert win.focus is None and not win.attached and not win.locked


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
