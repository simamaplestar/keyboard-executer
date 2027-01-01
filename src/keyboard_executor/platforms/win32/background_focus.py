"""背景相容模式。只短暫連接播放工作執行緒與目標視窗的輸入佇列。"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections.abc import Callable
from ctypes import wintypes as w

from keyboard_executor.platforms.base import BackgroundFocusError

logger = logging.getLogger(__name__)
_RETRY_STEP = .025
_RETRY_TIMEOUT = 3.
_STABLE_SAMPLES = 3
_MAX_BACKOFF_SAMPLES = 12
_NOTICE_AFTER = .3
_Front = tuple[int, tuple[int | None, int | None]]


class _FocusTransition(BackgroundFocusError):
    """可在解除保護、分離執行緒之後重新確認的暫時性狀態。"""


class _ProtectionDenied(_FocusTransition):
    """Windows 尚未允許保護前景。未呼叫 SetFocus。"""


_GW_HWNDPREV = 3
_LSFW_LOCK, _LSFW_UNLOCK = 1, 2
# SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
_RESTORE_ORDER = 0x0001 | 0x0002 | 0x0010 | 0x0200


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND),
        ("hwndFocus", w.HWND), ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND),
        ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT),
    ]


def configure_focus_api(user32) -> None:
    """僅在 Windows 上為相容模式的專用 DLL 實例設定指標寬度。"""
    for fn, result, args in (
        (user32.GetWindowThreadProcessId, w.DWORD, [w.HWND, ctypes.POINTER(w.DWORD)]),
        (user32.GetGUIThreadInfo, w.BOOL, [w.DWORD, ctypes.POINTER(_GuiThreadInfo)]),
        (user32.AttachThreadInput, w.BOOL, [w.DWORD, w.DWORD, w.BOOL]),
        (user32.GetFocus, w.HWND, []),
        (user32.GetActiveWindow, w.HWND, []),
        (user32.SetFocus, w.HWND, [w.HWND]),
        (user32.LockSetForegroundWindow, w.BOOL, [w.UINT]),
        (user32.GetWindow, w.HWND, [w.HWND, w.UINT]),
        (user32.SetWindowPos, w.BOOL, [w.HWND, w.HWND, w.INT, w.INT, w.INT, w.INT, w.UINT]),
        (user32.IsChild, w.BOOL, [w.HWND, w.HWND]),
        (user32.IsHungAppWindow, w.BOOL, [w.HWND]),
    ):
        fn.restype, fn.argtypes = result, args


class BackgroundFocus:
    """一次綁定一個頂層視窗。已經有焦點的視窗不歸本次播放清理。"""

    def __init__(self, user32, root: int):
        self._u = user32
        self._root = root
        self._identity = self._owner(root)
        self._owned: int | None = None
        self._acquisitions = 0

    def _owner(self, hwnd: int) -> tuple[int, int]:
        pid = w.DWORD()
        tid = self._u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not tid or not pid.value:
            raise BackgroundFocusError("無法確認背景視窗的執行緒")
        return tid, pid.value

    def _matches(self, target: int) -> bool:
        if not self._u.IsWindow(self._root) or self._owner(self._root) != self._identity:
            return False
        return target == self._root or (
            self._u.IsChild(self._root, target) and self._owner(target) == self._identity)

    def validate(self, target: int) -> None:
        if not self._matches(target):
            raise BackgroundFocusError("背景接收視窗已變更或不屬於目標執行緒，已停止傳送")

    def _state(self, tid: int) -> tuple[int | None, int | None]:
        info = _GuiThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        if not self._u.GetGUIThreadInfo(tid, ctypes.byref(info)):
            if not tid:
                raise _FocusTransition("前景視窗正在切換，無法確認打字焦點")
            raise BackgroundFocusError("無法確認視窗的鍵盤焦點")
        return info.hwndActive, info.hwndFocus

    def _front(self) -> _Front:
        hwnd = self._u.GetForegroundWindow()
        if not hwnd:
            raise _FocusTransition("前景視窗正在切換，無法安全設定背景焦點")
        state = self._state(0)
        if state[0] != hwnd or self._u.GetForegroundWindow() != hwnd:
            raise _FocusTransition("前景視窗與打字焦點尚未穩定，已停止傳送")
        return hwnd, state

    def ensure(self, target: int, *, wait: Callable[[float], None] | None = None,
               can_send: Callable[[], bool] | None = None,
               remaining: Callable[[], float] | None = None) -> bool:
        """只在本次實際取得背景焦點時回傳 True。未提供可中斷等待時直接回報失敗。"""
        self.validate(target)
        started = self._acquisitions
        try:
            return self._ensure_once(target, self._front())
        except _FocusTransition as exc:
            if wait is None:
                raise
            reason = exc

        # 焦點操作尚未送鍵，且已解除保護並分離輸入佇列，才可等待。
        began = time.monotonic()
        expires = began + _RETRY_TIMEOUT
        last, stable, required = None, 0, _STABLE_SAMPLES
        for attempt in range(round(_RETRY_TIMEOUT / _RETRY_STEP)):
            if attempt == round(_NOTICE_AFTER / _RETRY_STEP):
                if isinstance(reason, _ProtectionDenied):
                    logger.warning("Windows 暫時拒絕保護前景，可點一下 Keyboard Executor 標題列，不必重新執行")
                else:
                    logger.info("背景相容模式正在等候前景視窗與打字焦點穩定")
            delay = min(_RETRY_STEP, expires - time.monotonic())
            if delay <= 0:
                break
            if remaining is not None:
                delay = min(delay, remaining())
            if delay > 0:
                wait(delay)
            if can_send is not None and not can_send():
                # 提示暫停由播放端接手。長按到期前持續遭拒才回報錯誤。
                if (remaining is not None and remaining() <= 0
                        and isinstance(reason, _ProtectionDenied) and required > _STABLE_SAMPLES):
                    raise reason
                return False
            self.validate(target)
            if self._u.IsIconic(self._root):
                raise BackgroundFocusError("目標視窗已最小化，請還原視窗")
            try:
                front = self._front()
                # 若設定焦點後目標意外跳到前景，不可把它當成使用者原先選取的視窗。
                if front[0] == self._root and self._acquisitions != started:
                    raise _FocusTransition("設定背景焦點時目標已切到前景，請切回其他視窗")
                if front != last:
                    last, stable, required = front, 0, _STABLE_SAMPLES
                stable += 1
                if stable < required:
                    continue
                self._ensure_once(target, front)
            except _FocusTransition as exc:
                reason = exc
                stable = 0
                if isinstance(exc, _ProtectionDenied):
                    required = min(_MAX_BACKOFF_SAMPLES, required * 2)
                else:
                    last = None
                continue
            wait(0)  # 取得焦點期間仍可能按下緊急停止。
            cause = "前景保護遭拒" if isinstance(reason, _ProtectionDenied) else "前景或打字焦點切換"
            logger.info("背景相容模式已恢復（%s，等待 %.0f 毫秒）", cause, (time.monotonic() - began) * 1000)
            # SetFocus 成功後、分離期間才切窗，第二次檢查可能已經有焦點。
            return self._acquisitions != started and self._owned == target
        raise reason

    def _ensure_once(self, target: int, front: _Front) -> bool:
        if front[0] == self._root:
            self._owned = None
            if target != self._root and front[1][1] != target:
                raise BackgroundFocusError("目標視窗的輸入欄位已切換，已停止傳送")
            return False
        active, focused = self._state(self._identity[0])
        if active == self._root and focused == target:
            if self._front() != front:
                raise _FocusTransition("前景視窗或打字焦點已變更，已停止傳送")
            return False
        if active not in (None, self._root) or focused not in (None, self._owned):
            raise BackgroundFocusError("目標程式的其他視窗正在接收輸入，已停止傳送")
        self._change(target, front, release=False)
        active, focused = self._state(self._identity[0])
        if self._front() != front:
            raise _FocusTransition("前景視窗或打字焦點已變更，已停止傳送")
        if (active, focused) != (self._root, target):
            raise BackgroundFocusError("目標視窗未保留背景鍵盤焦點")
        return True

    def release(self) -> None:
        target = self._owned
        self._owned = None
        if target is None or not self._matches(target):
            return
        try:
            front = self._front()
            if front[0] == self._root or self._state(self._identity[0]) != (self._root, target):
                return
            self._change(target, front, release=True)
        except _FocusTransition:
            # 已清掉焦點或使用者已接手，結束時不可重新連接或改動使用者的焦點。
            if (self._u.GetForegroundWindow() != self._root
                    and self._state(self._identity[0]) == (self._root, target)):
                raise

    def _acquire(self, target: int, front: _Front) -> None:
        # SetFocus 也可能啟用整個視窗。單靠事後檢查擋不住已發生的前景切換。
        # 只在設定焦點這個呼叫期間保護前景，絕不跨越按鍵、等待或回放。
        u = self._u
        if not u.LockSetForegroundWindow(_LSFW_LOCK):
            raise _ProtectionDenied("Windows 無法保護前景視窗，請從 Keyboard Executor 主視窗按「執行」")
        try:
            if self._front() != front:
                raise _FocusTransition("前景焦點正在切換，已停止設定背景焦點")
            # SetFocus 回傳舊焦點，原本沒有焦點時 NULL 也可能表示成功。
            u.SetFocus(target)
            if u.GetFocus() != target:
                raise BackgroundFocusError("目標視窗無法設定背景鍵盤焦點")
            self._owned = target
            self._acquisitions += 1
        finally:
            if not u.LockSetForegroundWindow(_LSFW_UNLOCK):
                raise BackgroundFocusError("前景保護已變更或無法解除，已停止傳送")

    def _change(self, target: int, front: _Front, *, release: bool) -> None:
        u = self._u
        worker = threading.get_native_id()
        tid, _ = self._identity
        front_tid, _ = self._owner(front[0])
        # 工作執行緒須有自己的訊息佇列，且不能持有使用者正在操作的視窗。
        if (len({worker, tid, front_tid}) != 3 or u.GetActiveWindow() or u.GetFocus()
                or u.IsHungAppWindow(self._root)):
            raise BackgroundFocusError("無法隔離前景與目標視窗，已停止設定背景焦點")
        previous = u.GetWindow(self._root, _GW_HWNDPREV)
        if self._front() != front:
            raise _FocusTransition("前景視窗正在切換，無法安全連接背景視窗")
        if not u.AttachThreadInput(worker, tid, True):
            raise BackgroundFocusError("無法安全連接背景視窗的輸入佇列")
        failure = None
        try:
            self.validate(target)
            if self._front() != front:
                raise _FocusTransition("前景焦點正在切換，已停止設定背景焦點")
            if u.GetActiveWindow() not in (None, self._root):
                raise BackgroundFocusError("視窗焦點已改變，已停止設定背景焦點")
            if release:
                if u.GetFocus() != target:
                    return
                u.SetFocus(None)
                if u.GetFocus() is not None:
                    raise BackgroundFocusError("無法釋放目標視窗的背景鍵盤焦點")
            else:
                if u.GetFocus() not in (None, self._owned):
                    raise BackgroundFocusError("目標程式已有其他鍵盤焦點")
                self._acquire(target, front)
        except Exception as exc:
            failure = exc
            raise
        finally:
            if not u.AttachThreadInput(worker, tid, False):
                raise BackgroundFocusError("無法分離背景視窗的輸入佇列")
            try:
                self._restore_order(target, front, previous)
            except RuntimeError as exc:
                if failure is None or (isinstance(failure, _FocusTransition)
                                       and not isinstance(exc, _FocusTransition)):
                    raise
                failure.add_note(str(exc))

    def _restore_order(self, target: int, front: _Front, previous: int | None) -> None:
        u = self._u
        current = self._front()
        if current[0] != front[0]:
            raise _FocusTransition("前景視窗已變更，已停止傳送")
        # SetFocus 有時會把背景視窗往上移。只移動目標，不啟用任何視窗。
        self.validate(target)
        if previous and u.GetWindow(self._root, _GW_HWNDPREV) != previous:
            if not u.IsWindow(previous) or not u.SetWindowPos(
                    self._root, previous, 0, 0, 0, 0, _RESTORE_ORDER):
                raise BackgroundFocusError("無法還原背景視窗順序，已停止傳送")
        if current != front or self._front() != front:
            raise _FocusTransition("前景視窗或打字焦點已變更，已停止傳送")
