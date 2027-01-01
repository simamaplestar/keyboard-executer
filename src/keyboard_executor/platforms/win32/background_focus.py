"""背景相容模式。只短暫連接播放工作執行緒與目標視窗的輸入佇列。"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes as w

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

    def _owner(self, hwnd: int) -> tuple[int, int]:
        pid = w.DWORD()
        tid = self._u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not tid or not pid.value:
            raise RuntimeError("無法確認背景視窗的執行緒")
        return tid, pid.value

    def _matches(self, target: int) -> bool:
        if not self._u.IsWindow(self._root) or self._owner(self._root) != self._identity:
            return False
        return target == self._root or (
            self._u.IsChild(self._root, target) and self._owner(target) == self._identity)

    def validate(self, target: int) -> None:
        if not self._matches(target):
            raise RuntimeError("背景接收視窗已變更或不屬於目標執行緒，已停止傳送")

    def _state(self, tid: int) -> tuple[int | None, int | None]:
        info = _GuiThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        if not self._u.GetGUIThreadInfo(tid, ctypes.byref(info)):
            raise RuntimeError("無法確認視窗的鍵盤焦點")
        return info.hwndActive, info.hwndFocus

    def _front(self):
        hwnd = self._u.GetForegroundWindow()
        if not hwnd:
            raise RuntimeError("前景視窗正在切換，無法安全設定背景焦點")
        return hwnd, self._state(0)

    def ensure(self, target: int) -> bool:
        """僅在本次實際取得背景焦點時回傳 True。"""
        self.validate(target)
        front = self._front()
        if front[0] == self._root:
            self._owned = None
            if target != self._root and front[1][1] != target:
                raise RuntimeError("目標視窗的輸入欄位已切換，已停止傳送")
            return False
        active, focused = self._state(self._identity[0])
        if active == self._root and focused == target:
            return False
        if active not in (None, self._root) or focused not in (None, self._owned):
            raise RuntimeError("目標程式的其他視窗正在接收輸入，已停止傳送")
        self._change(target, front, release=False)
        if self._state(self._identity[0]) != (self._root, target):
            raise RuntimeError("目標視窗未保留背景鍵盤焦點")
        return True

    def release(self) -> None:
        target = self._owned
        self._owned = None
        if target is None or not self._matches(target):
            return
        front = self._front()
        if front[0] == self._root or self._state(self._identity[0]) != (self._root, target):
            return
        self._change(target, front, release=True)

    def _acquire(self, target: int, front) -> None:
        # SetFocus 也可能啟用整個視窗。單靠事後檢查擋不住已發生的前景切換。
        # 只在設定焦點這個呼叫期間保護前景，絕不跨越按鍵、等待或回放。
        u = self._u
        if not u.LockSetForegroundWindow(_LSFW_LOCK):
            raise RuntimeError("Windows 無法保護前景視窗，請從 Keyboard Executor 主視窗按「執行」")
        try:
            if self._front() != front:
                raise RuntimeError("前景焦點正在切換，已停止設定背景焦點")
            # SetFocus 回傳舊焦點，原本沒有焦點時 NULL 也可能表示成功。
            u.SetFocus(target)
            if u.GetFocus() != target:
                raise RuntimeError("目標視窗無法設定背景鍵盤焦點")
            self._owned = target
        finally:
            if not u.LockSetForegroundWindow(_LSFW_UNLOCK):
                raise RuntimeError("前景保護已變更或無法解除，已停止傳送")

    def _change(self, target: int, front, *, release: bool) -> None:
        u = self._u
        worker = threading.get_native_id()
        tid, _ = self._identity
        front_tid, _ = self._owner(front[0])
        # 工作執行緒須有自己的訊息佇列，且不能持有使用者正在操作的視窗。
        if (len({worker, tid, front_tid}) != 3 or u.GetActiveWindow() or u.GetFocus()
                or u.IsHungAppWindow(self._root)):
            raise RuntimeError("無法隔離前景與目標視窗，已停止設定背景焦點")
        previous = u.GetWindow(self._root, _GW_HWNDPREV)
        if self._front() != front or not u.AttachThreadInput(worker, tid, True):
            raise RuntimeError("無法安全連接背景視窗的輸入佇列")
        failure = None
        try:
            self.validate(target)
            if self._front() != front or u.GetActiveWindow() not in (None, self._root):
                raise RuntimeError("視窗焦點已改變，已停止設定背景焦點")
            if release:
                if u.GetFocus() != target:
                    return
                u.SetFocus(None)
                if u.GetFocus() is not None:
                    raise RuntimeError("無法釋放目標視窗的背景鍵盤焦點")
            else:
                if u.GetFocus() not in (None, self._owned):
                    raise RuntimeError("目標程式已有其他鍵盤焦點")
                self._acquire(target, front)
        except Exception as exc:
            failure = exc
            raise
        finally:
            if not u.AttachThreadInput(worker, tid, False):
                raise RuntimeError("無法分離背景視窗的輸入佇列")
            try:
                self._restore_order(target, front, previous)
            except RuntimeError as exc:
                if failure is None:
                    raise
                failure.add_note(str(exc))

    def _restore_order(self, target: int, front, previous: int | None) -> None:
        u = self._u
        if self._front() != front:
            raise RuntimeError("前景視窗或打字焦點已變更，已停止傳送")
        # SetFocus 有時會把背景視窗往上移。只移動目標，不啟用任何視窗。
        self.validate(target)
        if previous and u.GetWindow(self._root, _GW_HWNDPREV) != previous:
            if not u.IsWindow(previous) or not u.SetWindowPos(
                    self._root, previous, 0, 0, 0, 0, _RESTORE_ORDER):
                raise RuntimeError("無法還原背景視窗順序，已停止傳送")
            if self._front() != front:
                raise RuntimeError("還原視窗順序時前景焦點已改變，已停止傳送")
