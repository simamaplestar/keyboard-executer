"""Windows 輸入實作。

``game_input_mode=True`` 時改走 pydirectinput（DirectInput scan code）；
``window_message_mode=True`` 時只對目前位於前景的腳本目標 HWND 送
WM_KEYDOWN/WM_KEYUP；``scan_pulse_mode=True`` 時用 pydirectinput 掃描碼把長按
切成短暫按下/放開脈衝；``background_mode=True`` 時全程透過 Win32
``PostMessageW`` 對背景目標視窗（含子控制項解析與 ``WM_CHAR``/滑鼠/滾輪）
送出輸入而不搶佔前景或移動實體游標。四者互斥。不做任何反偵測——目標若不接受
該標準輸入路徑就如實失效。

game mode 覆蓋：key_press/key_combo/mouse_click/mouse_drag 全走 pdi；type_text 只有
在每個字元都是 pdi 不需 Shift 就能打出來時（小寫字母、數字、空白、不需 Shift 的標點）
才逐字 pdi.press，否則 fallback pynput（pdi 打大寫或需 Shift 的符號會被吞掉、也打不出
非 ASCII 字元；文件化限制：遊戲內輸入中文請用剪貼簿或改用非 game mode）。滑鼠動作各步
間以 _SETTLE 等待，與共用層政策一致。
"""
from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes

from keyboard_executor.platforms.base import MouseButton, WindowInfo
from keyboard_executor.platforms.common.input_pynput import _COMBO_HOLD, _SETTLE, PynputInputBackend
from keyboard_executor.platforms.win32.background_focus import BackgroundFocus, configure_focus_api
from keyboard_executor.platforms.win32.keycodes import vk_for_key

_PDI_NOSHIFT = set("abcdefghijklmnopqrstuvwxyz0123456789 `-=[]\\;',./")

# pydirectinput 的 KEYBOARD_MAPPING（104 個鍵名）沒有數字鍵盤的 0-9——只有
# add/subtract/multiply/divide/decimal/numlock。缺的補上 Set-1 掃描碼，否則
# game/scan-pulse 模式送 numpad 數字時 pdi 查不到鍵名、靜默什麼都不做。
_PDI_NUMPAD_SCANCODES = {
    "num0": 0x52, "num1": 0x4F, "num2": 0x50, "num3": 0x51, "num4": 0x4B,
    "num5": 0x4C, "num6": 0x4D, "num7": 0x47, "num8": 0x48, "num9": 0x49,
}

# 本專案名稱 → pydirectinput 既有鍵名（pdi 用文字名稱表示 numpad 運算符號）
_PDI_ALIAS = {
    "num*": "multiply", "num+": "add", "num-": "subtract",
    "num.": "decimal", "num/": "divide",
    "menu": "apps",
}


def _pdi_key(name: str) -> str:
    """腳本按鍵名稱 → pydirectinput 鍵名。"""
    return _PDI_ALIAS.get(name, name)


_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_CHAR = 0x0102
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_WM_MBUTTONDOWN = 0x0207
_WM_MBUTTONUP = 0x0208
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSEHWHEEL = 0x020E
_MK_LBUTTON = 0x0001
_MK_RBUTTON = 0x0002
_MK_MBUTTON = 0x0010
_WHEEL_DELTA = 120
_CWP_FLAGS = 0x0001 | 0x0002 | 0x0004
_VK_RETURN = 0x0D
_VK_SHIFT = 0x10
_VK_CONTROL = 0x11
_VK_MENU = 0x12
_MESSAGE_REPEAT_INTERVAL_S = 0.03
_SCAN_PULSE_DOWN_S = 0.018
_SCAN_PULSE_RELEASE_S = 0.012
_EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,       # PageUp/PageDown/End/Home
    0x25, 0x26, 0x27, 0x28,       # Left/Up/Right/Down
    0x2D, 0x2E,                    # Insert/Delete
    0x5B, 0x5C, 0x5D,             # Windows/Menu
    0x6F, 0x90, 0xA3, 0xA5,       # Divide/NumLock/right Ctrl/right Alt
}
_KNOWN_INPUT_CLASSES = frozenset({
    "Edit",
    "RichEditD2DPT",
    "RICHEDIT50W",
    "RICHEDIT20W",
    "Chrome_RenderWidgetHostHWND",
})
_BG_BUTTON = {
    MouseButton.LEFT: (_WM_LBUTTONDOWN, _WM_LBUTTONUP, _MK_LBUTTON),
    MouseButton.RIGHT: (_WM_RBUTTONDOWN, _WM_RBUTTONUP, _MK_RBUTTON),
    MouseButton.MIDDLE: (_WM_MBUTTONDOWN, _WM_MBUTTONUP, _MK_MBUTTON),
}
_UNUSED = object()


def _pack_lparam(x: int, y: int) -> int:
    """將帶號 16-bit x/y 座標封裝為 Win32 LPARAM（保留負值雙螢幕座標）。"""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _pdi_typeable(text: str) -> bool:
    """pydirectinput 逐字能打的字元：小寫字母、數字、空白與不需 Shift 的標點。
    大寫與需 Shift 的符號 pdi 不會自動加 Shift（會被吞掉），非 ASCII 也不行——這些
    改走 pynput 才打得出正確字元。"""
    return all(ch in _PDI_NOSHIFT for ch in text)


class Win32InputBackend(PynputInputBackend):
    def __init__(self, game_input_mode: bool = False,
                 window_message_mode: bool = False,
                 scan_pulse_mode: bool = False,
                 background_mode: bool = False,
                 pdi=None, user32=None, literal_typer=None, *,
                 background_focus: bool = False, **kwargs):
        if background_focus and not background_mode:
            raise ValueError("背景相容模式必須搭配背景模式")
        if sum((game_input_mode, window_message_mode, scan_pulse_mode, background_mode)) > 1:
            raise ValueError("鍵盤輸入模式不能同時啟用")
        if background_mode:
            # 背景模式絕不退回 pynput，未注入測試替身時也不建立全域 Controller。
            if kwargs.get("keyboard") is None:
                kwargs["keyboard"] = _UNUSED
            if kwargs.get("mouse") is None:
                kwargs["mouse"] = _UNUSED
        super().__init__(**kwargs)
        if background_mode:
            if self._kb is _UNUSED:
                self._kb = None
            if self._mouse is _UNUSED:
                self._mouse = None
        self._pdi = None
        self._literal_typer = literal_typer
        self._window_message_mode = window_message_mode
        self._scan_pulse_mode = scan_pulse_mode
        self._background_mode = background_mode
        self._background_focus = background_focus
        self._focus: BackgroundFocus | None = None
        self._focus_wait: Callable[[float], None] | None = None
        self._message_hwnd: int | None = None
        self._keyboard_hwnd: int | None = None
        self._message_held: set[int] = set()
        self._bg_held: dict[int, int] = {}
        self._user32 = user32
        self._wndenumproc = None
        if game_input_mode or scan_pulse_mode:
            if pdi is None:
                import pydirectinput as pdi
            pdi.PAUSE = 0  # 由我們自己的 delay 動作控制節奏（注入的 pdi 也一併設定）
            mapping = getattr(pdi, "KEYBOARD_MAPPING", None)   # 注入的假 pdi 可能沒有
            if mapping is not None:
                for _name, _scan in _PDI_NUMPAD_SCANCODES.items():
                    mapping.setdefault(_name, _scan)
            self._pdi = pdi
        if (window_message_mode or background_mode) and self._user32 is None:
            self._user32 = self._init_real_user32(background_mode=background_mode)

    def _init_real_user32(self, *, background_mode: bool):
        if self._background_focus:
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            configure_focus_api(u32)
        else:
            u32 = ctypes.windll.user32
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        u32.MapVirtualKeyW.restype = wintypes.UINT
        u32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        u32.VkKeyScanW.restype = ctypes.c_short
        u32.PostMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.PostMessageW.restype = wintypes.BOOL
        if background_mode:
            u32.IsWindow.argtypes = [wintypes.HWND]
            u32.IsWindow.restype = wintypes.BOOL
            u32.IsIconic.argtypes = [wintypes.HWND]
            u32.IsIconic.restype = wintypes.BOOL
            u32.IsWindowVisible.argtypes = [wintypes.HWND]
            u32.IsWindowVisible.restype = wintypes.BOOL
            u32.IsWindowEnabled.argtypes = [wintypes.HWND]
            u32.IsWindowEnabled.restype = wintypes.BOOL
            u32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            u32.ScreenToClient.restype = wintypes.BOOL
            u32.ChildWindowFromPointEx.argtypes = [
                wintypes.HWND, wintypes.POINT, wintypes.UINT]
            u32.ChildWindowFromPointEx.restype = wintypes.HWND
            u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u32.GetClassNameW.restype = ctypes.c_int
            # WINFUNCTYPE 僅存在於 Windows；保持於 real-user32 路徑內以便跨平台測試。
            self._wndenumproc = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            u32.EnumChildWindows.argtypes = [
                wintypes.HWND, self._wndenumproc, wintypes.LPARAM]
            u32.EnumChildWindows.restype = wintypes.BOOL
        return u32

    @property
    def requires_foreground(self) -> bool:
        """背景模式不需拉至前景；其餘模式維持前景要求。"""
        return not self._background_mode

    @property
    def background_focus_enabled(self) -> bool:
        return self._background_focus

    def set_focus_wait(self, wait: Callable[[float], None]) -> None:
        self._focus_wait = wait

    def finish_playback(self) -> None:
        self._focus_wait = None
        if self._background_focus:
            self.set_target_window(None)

    def _release_background(self) -> None:
        focus = self._focus
        if focus is None:
            return
        try:
            first_error = None
            for vk in reversed(tuple(self._bg_held)):
                try:
                    self._post_bg_key(vk, False)
                except RuntimeError as exc:
                    first_error = first_error or exc
            if first_error:
                raise first_error
        finally:
            self._focus = None
            self._message_hwnd = None
            self._keyboard_hwnd = None
            self._bg_held.clear()
            focus.release()

    def set_target_window(self, window: WindowInfo | None) -> None:
        """綁定訊息接收 HWND；其他輸入模式保留但不使用。"""
        if window is None:
            self._release_background()
            self._message_hwnd = None
            self._keyboard_hwnd = None
            self._bg_held.clear()
            return
        native = window.handle
        if hasattr(native, "getHandle"):
            native = native.getHandle()
        try:
            hwnd = int(native)
        except (TypeError, ValueError) as e:
            self._release_background()
            self._keyboard_hwnd = None
            self._bg_held.clear()
            raise RuntimeError("無法取得目標視窗的 Windows handle") from e
        if hwnd != self._message_hwnd:
            self._release_background()
            self._keyboard_hwnd = None
            self._bg_held.clear()
            if self._background_focus:
                self._focus = BackgroundFocus(self._user32, hwnd)
        elif self._focus is not None:
            self._focus.validate(hwnd)
        self._message_hwnd = hwnd

    def _message_key(self, key: str) -> tuple[int, list[int]]:
        vk = vk_for_key(key)
        if vk is not None:
            return vk, []
        n = key.strip()
        if len(n) != 1:
            raise ValueError(f"無法轉成 Windows 視窗訊息按鍵: {key!r}")
        raw = int(self._user32.VkKeyScanW(n))
        if raw == -1 or (raw & 0xFFFF) == 0xFFFF:
            raise ValueError(f"無法轉成 Windows 視窗訊息按鍵: {key!r}")
        modifiers: list[int] = []
        state = (raw >> 8) & 0xFF
        if state & 1:
            modifiers.append(_VK_SHIFT)
        if state & 2:
            modifiers.append(_VK_CONTROL)
        if state & 4:
            modifiers.append(_VK_MENU)
        return raw & 0xFF, modifiers

    def _build_key_message(self, vk: int, down: bool, held_vks) -> tuple[int, int]:
        scan = int(self._user32.MapVirtualKeyW(vk, 0)) & 0xFF
        lparam = 1 | (scan << 16)
        if vk in _EXTENDED_VKS:
            lparam |= 1 << 24
        system = vk == _VK_MENU or _VK_MENU in held_vks
        if down and vk in held_vks:
            lparam |= 1 << 30  # 實體鍵盤自動重複：previous key state=1
        elif not down:
            lparam |= (1 << 30) | (1 << 31)
        message = (_WM_SYSKEYDOWN if down else _WM_SYSKEYUP) if system else (
            _WM_KEYDOWN if down else _WM_KEYUP)
        return message, lparam

    def _post_message_key(self, vk: int, down: bool) -> None:
        hwnd = self._message_hwnd
        if hwnd is None:
            raise RuntimeError("前景視窗訊息模式尚未綁定目標視窗")
        foreground = self._user32.GetForegroundWindow()
        # Key-up for a key we pressed is cleanup, so allow that one release after a
        # focus change; new key-downs and unrelated releases remain foreground-only.
        if (not foreground or int(foreground) != hwnd) and (down or vk not in self._message_held):
            raise RuntimeError("目標視窗已不是前景視窗，已停止送出按鍵訊息")
        message, lparam = self._build_key_message(vk, down, self._message_held)
        if not self._user32.PostMessageW(hwnd, message, vk, lparam):
            raise RuntimeError("無法將按鍵訊息送到目標視窗")
        if down:
            self._message_held.add(vk)
        else:
            self._message_held.discard(vk)

    def _require_bg_hwnd(self, *, allow_minimized: bool = False) -> int:
        hwnd = self._message_hwnd
        if hwnd is None:
            self._bg_held.clear()
            raise RuntimeError("背景模式尚未綁定目標視窗")
        if not self._user32.IsWindow(hwnd):
            self._bg_held.clear()
            raise RuntimeError("目標視窗已關閉")
        if not allow_minimized and self._user32.IsIconic(hwnd):
            raise RuntimeError(
                "目標視窗已最小化，背景模式無法送出輸入，請還原視窗（可置於其他視窗後方）")
        return hwnd

    def _is_usable_child(self, hwnd: int) -> bool:
        if not self._user32.IsWindow(hwnd):
            return False
        is_visible = getattr(self._user32, "IsWindowVisible", None)
        if is_visible is not None and not is_visible(hwnd):
            return False
        is_enabled = getattr(self._user32, "IsWindowEnabled", None)
        if is_enabled is not None and not is_enabled(hwnd):
            return False
        return True

    def _resolve_keyboard_target(self) -> int:
        hwnd = self._require_bg_hwnd()
        if self._keyboard_hwnd is not None:
            if self._is_usable_child(self._keyboard_hwnd):
                return self._keyboard_hwnd
            self._keyboard_hwnd = None
        enum_fn = getattr(self._user32, "EnumChildWindows", None)
        if enum_fn is not None:
            matched: list[int] = []

            def _on_child(child_hwnd, _lparam):
                if not self._user32.IsWindowVisible(child_hwnd):
                    return True
                if not self._user32.IsWindowEnabled(child_hwnd):
                    return True
                buf = ctypes.create_unicode_buffer(256)
                cls = buf.value if self._user32.GetClassNameW(child_hwnd, buf, len(buf)) else ""
                if cls in _KNOWN_INPUT_CLASSES:
                    matched.append(int(child_hwnd))
                    return False
                return True

            callback = self._wndenumproc(_on_child) if self._wndenumproc is not None else _on_child
            enum_fn(hwnd, callback, 0)
            if matched:
                return matched[0]
        return hwnd

    def _bg_post(self, hwnd: int, message: int, wparam: int, lparam: int,
                 *, error: str = "無法將滑鼠訊息送到目標視窗") -> None:
        if self._focus is not None:
            self._focus.validate(hwnd)
        if not self._user32.PostMessageW(hwnd, message, wparam, lparam):
            raise RuntimeError(error)

    def maintain_held_keys(self, *, can_send, repeat_key=None, remaining=None) -> float:
        if self._focus is None:
            return super().maintain_held_keys(can_send=can_send, repeat_key=repeat_key)
        repeat = self._message_key(repeat_key)[0] if repeat_key is not None else None
        if repeat is not None and repeat not in self._bg_held:
            raise RuntimeError("無法重複尚未按住的按鍵")
        if not self._bg_held:
            return 0.0
        self._require_bg_hwnd()
        target = next(iter(self._bg_held.values()))
        if any(hwnd != target for hwnd in self._bg_held.values()):
            raise RuntimeError("長按期間背景接收視窗已變更，已停止傳送")
        # 切換途中可能暫時沒有前景視窗，留給下一次檢查，不在此時送鍵。
        if not self._user32.GetForegroundWindow():
            return 0.0
        if self._focus.ensure(target, wait=self._focus_wait, can_send=can_send,
                              remaining=remaining):
            # 失焦的接收端可能清空整組按鍵。依原順序補一次全新的按下，
            # 保留放鍵紀錄，避免停止或部分送出失敗時漏掉清理。
            keys, prior = self._bg_held, set()
        elif repeat is not None:
            keys, prior = (repeat,), set(self._bg_held)
        else:
            return 0.0
        for vk in keys:
            if not can_send():
                break
            self._require_bg_hwnd()
            message, lparam = self._build_key_message(vk, True, prior)
            self._bg_post(target, message, vk, lparam, error="無法傳送背景長按按鍵")
            prior.add(vk)
        return 0.0

    def _post_bg_key(self, vk: int, down: bool) -> None:
        if self._background_focus and not down and vk not in self._bg_held:
            # 取消未送達的按鍵時沒有原接收視窗，不能重新查找並誤送放鍵。
            return
        releasing = not down and vk in self._bg_held
        if releasing:
            target = self._bg_held.pop(vk)
            self._require_bg_hwnd(allow_minimized=True)
            if not self._user32.IsWindow(target):
                return
        else:
            self._require_bg_hwnd(allow_minimized=False)
            # 相容模式的重複訊息只准送到原接收視窗，由 ensure 驗證。
            if (down and vk in self._bg_held
                    and (self._focus is not None or self._user32.IsWindow(self._bg_held[vk]))):
                target = self._bg_held[vk]
            else:
                target = self._resolve_keyboard_target()
            if down and self._focus is not None:
                self._focus.ensure(target, wait=self._focus_wait)
                self._require_bg_hwnd()
        message, lparam = self._build_key_message(vk, down, self._bg_held)
        try:
            self._bg_post(target, message, vk, lparam, error="無法將按鍵訊息送到目標視窗")
        except RuntimeError:
            if releasing and self._focus is not None:
                # 保留原接收視窗，結束回放時再驗證身分並嘗試放鍵一次。
                self._bg_held[vk] = target
            raise
        if down:
            self._bg_held[vk] = target

    def _bg_type_text(self, text: str) -> None:
        target = self._resolve_keyboard_target()
        for ch in text.replace("\r\n", "\n"):
            if self._focus is not None:
                self._require_bg_hwnd()
                self._focus.ensure(target, wait=self._focus_wait)
                self._require_bg_hwnd()
            if ch in ("\r", "\n"):
                if self._focus is not None:
                    self._post_bg_key(_VK_RETURN, True)
                    self._post_bg_key(_VK_RETURN, False)
                    continue
                for down in (True, False):
                    msg, lparam = self._build_key_message(_VK_RETURN, down, ())
                    self._bg_post(target, msg, _VK_RETURN, lparam,
                                  error="無法將按鍵訊息送到目標視窗")
                continue
            encoded = ch.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i:i + 2], "little")
                self._bg_post(target, _WM_CHAR, unit, 1,
                              error="無法將文字訊息送到目標視窗")

    def _client_coords(self, hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int]:
        pt = wintypes.POINT(int(screen_x), int(screen_y))
        if not self._user32.ScreenToClient(hwnd, ctypes.pointer(pt)):
            raise RuntimeError("無法轉換目標視窗座標")
        return int(pt.x), int(pt.y)

    def _resolve_mouse_target(self, screen_x: int, screen_y: int) -> tuple[int, int, int]:
        """從頂層視窗遞迴尋訪最深可見可用子視窗與對應 client 座標。"""
        target = self._require_bg_hwnd()
        cx, cy = self._client_coords(target, screen_x, screen_y)
        child_from_pt = getattr(self._user32, "ChildWindowFromPointEx", None)
        if child_from_pt is None:
            return target, cx, cy
        for _ in range(16):
            child = child_from_pt(target, wintypes.POINT(cx, cy), _CWP_FLAGS)
            if not child:
                break
            child_hwnd = int(child)
            if child_hwnd == target:
                break
            target = child_hwnd
            cx, cy = self._client_coords(target, screen_x, screen_y)
        return target, cx, cy

    def _bg_is_target_alive(self, target: int) -> bool:
        return (
            self._message_hwnd is not None
            and bool(self._user32.IsWindow(self._message_hwnd))
            and bool(self._user32.IsWindow(target))
        )

    def _bg_mouse_click(
        self, x: int, y: int, button: MouseButton, count: int,
        *, check=None, before_click=None, hold_ms: int = 0,
    ) -> None:
        if check is not None:
            check()
        target, cx, cy = self._resolve_mouse_target(x, y)
        lparam = _pack_lparam(cx, cy)
        down_msg, up_msg, mk = _BG_BUTTON[button]
        wait = (lambda s: self._checked_wait(s, check)) if check is not None else self._sleep
        self._bg_post(target, _WM_MOUSEMOVE, 0, lparam)
        wait(_SETTLE)
        for _ in range(count):
            if check is not None:
                check()
            self._require_bg_hwnd()
            if before_click is not None:
                before_click()
            self._keyboard_hwnd = target if target != self._message_hwnd else None
            self._bg_post(target, down_msg, mk, lparam)
            if hold_ms:
                try:
                    self._sleep(hold_ms / 1000)
                finally:
                    if self._bg_is_target_alive(target):
                        self._bg_post(target, up_msg, 0, lparam)
            else:
                self._bg_post(target, up_msg, 0, lparam)

    def _bg_mouse_drag(
        self, from_x: int, from_y: int, to_x: int, to_y: int,
        button: MouseButton, *, check=None, before_press=None,
    ) -> None:
        if check is not None:
            check()
        target, sx, sy = self._resolve_mouse_target(from_x, from_y)
        down_msg, up_msg, mk = _BG_BUTTON[button]
        start_lp = _pack_lparam(sx, sy)
        wait = (lambda s: self._checked_wait(s, check)) if check is not None else self._sleep
        self._bg_post(target, _WM_MOUSEMOVE, 0, start_lp)
        wait(_SETTLE)
        self._require_bg_hwnd()
        if before_press is not None:
            before_press()
        release_lp = start_lp
        self._bg_post(target, down_msg, mk, start_lp)
        try:
            wait(_SETTLE)
            self._require_bg_hwnd()
            ex, ey = self._client_coords(target, to_x, to_y)
            release_lp = _pack_lparam(ex, ey)
            self._bg_post(target, _WM_MOUSEMOVE, mk, release_lp)
            wait(_SETTLE)
        finally:
            if self._bg_is_target_alive(target):
                self._bg_post(target, up_msg, 0, release_lp)

    def _bg_scroll(self, x: int, y: int, dx: int, dy: int, *, check=None) -> None:
        if check is not None:
            check()
        target, cx, cy = self._resolve_mouse_target(x, y)
        self._bg_post(target, _WM_MOUSEMOVE, 0, _pack_lparam(cx, cy))
        wait = (lambda s: self._checked_wait(s, check)) if check is not None else self._sleep
        wait(_SETTLE)
        self._require_bg_hwnd()
        screen_lp = _pack_lparam(x, y)
        if dy:
            self._bg_post(target, _WM_MOUSEWHEEL, ((int(dy) * _WHEEL_DELTA) & 0xFFFF) << 16, screen_lp)
        if dx:
            self._bg_post(target, _WM_MOUSEHWHEEL, ((int(dx) * _WHEEL_DELTA) & 0xFFFF) << 16, screen_lp)

    def key_press(self, key: str, hold_ms: int = 0) -> None:
        if self._window_message_mode or self._background_mode:
            self.key_down(key)
            try:
                if hold_ms > 0:
                    self._sleep(hold_ms / 1000)
            finally:
                self.key_up(key)
            return
        if self._pdi is None:
            return super().key_press(key, hold_ms)
        self._pdi.keyDown(_pdi_key(key))
        if hold_ms > 0:
            self._sleep(hold_ms / 1000)
        self._pdi.keyUp(_pdi_key(key))

    def key_down(self, key: str) -> None:
        if self._window_message_mode or self._background_mode:
            vk, modifiers = self._message_key(key)
            post = self._post_bg_key if self._background_mode else self._post_message_key
            posted_modifiers: list[int] = []
            try:
                for modifier in modifiers:
                    post(modifier, True)
                    posted_modifiers.append(modifier)
                post(vk, True)
            except Exception:
                for modifier in reversed(posted_modifiers):
                    try:
                        post(modifier, False)
                    except Exception:
                        pass
                raise
            return
        if self._pdi is None:
            return super().key_down(key)
        self._pdi.keyDown(_pdi_key(key))

    def key_up(self, key: str) -> None:
        if self._window_message_mode or self._background_mode:
            vk, modifiers = self._message_key(key)
            post = self._post_bg_key if self._background_mode else self._post_message_key
            first_exc: Exception | None = None
            for code in (vk, *reversed(modifiers)):
                try:
                    post(code, False)
                except Exception as exc:
                    if first_exc is None:
                        first_exc = exc
            if first_exc is not None:
                raise first_exc
            return
        if self._pdi is None:
            return super().key_up(key)
        self._pdi.keyUp(_pdi_key(key))

    def key_combo_down(self, keys: list[str]) -> None:
        pressed: list[str] = []
        try:
            for k in keys:
                self.key_down(k)
                pressed.append(k)
        except Exception:
            for k in reversed(pressed):
                try:
                    self.key_up(k)
                except Exception:
                    pass
            raise

    def key_combo_up(self, keys: list[str]) -> None:
        first_exc: Exception | None = None
        for k in reversed(keys):
            try:
                self.key_up(k)
            except Exception as exc:
                if first_exc is None:
                    first_exc = exc
        if first_exc is not None:
            raise first_exc

    def key_combo(self, keys: list[str]) -> None:
        if not self._background_mode:
            super().key_combo(keys)
            return
        self.key_combo_down(keys)
        primary_exc: BaseException | None = None
        try:
            self._sleep(_COMBO_HOLD)
        except BaseException as exc:
            primary_exc = exc
            raise
        finally:
            try:
                self.key_combo_up(keys)
            except Exception:
                if primary_exc is None:
                    raise

    def key_repeat_interval(self, key: str) -> float | None:
        del key
        if self._window_message_mode or self._background_mode:
            return _MESSAGE_REPEAT_INTERVAL_S
        if self._scan_pulse_mode:
            return _SCAN_PULSE_DOWN_S
        return None

    def key_repeat(self, key: str) -> float:
        if self._focus is not None:
            return self.maintain_held_keys(can_send=lambda: True, repeat_key=key)
        if self._window_message_mode or self._background_mode:
            vk, _modifiers = self._message_key(key)
            held = self._bg_held if self._background_mode else self._message_held
            if vk not in held:
                raise RuntimeError("無法重複尚未按住的按鍵")
            post = self._post_bg_key if self._background_mode else self._post_message_key
            post(vk, True)
            return 0.0
        if self._scan_pulse_mode:
            self._pdi.keyUp(_pdi_key(key))
            self._sleep(_SCAN_PULSE_RELEASE_S)
            self._pdi.keyDown(_pdi_key(key))
            return _SCAN_PULSE_RELEASE_S
        return super().key_repeat(key)

    def type_text(self, text: str) -> None:
        if self._background_mode:
            self._bg_type_text(text)
            return
        if self._pdi is None or not _pdi_typeable(text):
            return super().type_text(text)
        for ch in text:
            self._pdi.press(ch)

    def type_text_literal(self, text: str) -> None:
        if self._background_mode:
            self._bg_type_text(text)
            return
        from keyboard_executor.platforms.win32.text_input import send_unicode_text
        typer = self._literal_typer or send_unicode_text
        typer(text)

    def mouse_move(self, x: int, y: int) -> None:
        if self._background_mode:
            target, cx, cy = self._resolve_mouse_target(x, y)
            self._bg_post(target, _WM_MOUSEMOVE, 0, _pack_lparam(cx, cy))
            return
        super().mouse_move(x, y)

    def mouse_click(
        self, x: int, y: int, button: MouseButton = MouseButton.LEFT, count: int = 1
    ) -> None:
        if self._background_mode:
            self._bg_mouse_click(x, y, button, count)
            return
        if self._pdi is None:
            return super().mouse_click(x, y, button, count)
        self._pdi.moveTo(x, y)
        self._sleep(_SETTLE)
        for _ in range(count):
            self._pdi.click(button=str(button))

    def mouse_click_checked(self, x, y, button=MouseButton.LEFT, count=1, *, check,
                            before_click=None, hold_ms=0):
        if self._background_mode:
            self._bg_mouse_click(x, y, button, count, check=check,
                                 before_click=before_click, hold_ms=hold_ms)
            return
        if self._pdi is None:
            return super().mouse_click_checked(x, y, button, count, check=check,
                                               before_click=before_click, hold_ms=hold_ms)
        check()
        self._pdi.moveTo(x, y)
        self._checked_wait(_SETTLE, check)
        for _ in range(count):
            check()
            if before_click is not None:
                before_click()
            if hold_ms:
                self._pdi.mouseDown(button=str(button))
                try:
                    self._sleep(hold_ms / 1000)
                finally:
                    self._release_mouse(button)
            else:
                self._pdi.click(button=str(button))

    def _release_mouse(self, button):
        try:
            self._pdi.mouseUp(button=str(button))
        except Exception as exc:
            # Cleanup must still release after PyDirectInput's corner failsafe.
            release = getattr(self._pdi.mouseUp, '__wrapped__', None)
            if release is not None and isinstance(exc, getattr(self._pdi, 'FailSafeException', ())):
                release(button=str(button))
            raise

    def mouse_drag_checked(self, from_x, from_y, to_x, to_y, button=MouseButton.LEFT,
                           *, check, before_press=None):
        if self._background_mode:
            self._bg_mouse_drag(from_x, from_y, to_x, to_y, button,
                                check=check, before_press=before_press)
            return
        if self._pdi is None:
            return super().mouse_drag_checked(from_x, from_y, to_x, to_y, button,
                                              check=check, before_press=before_press)
        check()
        self._pdi.moveTo(from_x, from_y)
        self._checked_wait(_SETTLE, check)
        if before_press is not None:
            before_press()
        try:
            self._pdi.mouseDown(button=str(button))
            self._checked_wait(_SETTLE, check)
            self._pdi.moveTo(to_x, to_y)
            self._checked_wait(_SETTLE, check)
        finally:
            self._release_mouse(button)

    def mouse_drag(
        self, from_x: int, from_y: int, to_x: int, to_y: int,
        button: MouseButton = MouseButton.LEFT,
    ) -> None:
        if self._background_mode:
            self._bg_mouse_drag(from_x, from_y, to_x, to_y, button)
            return
        if self._pdi is None:
            return super().mouse_drag(from_x, from_y, to_x, to_y, button)
        self._pdi.moveTo(from_x, from_y)
        self._sleep(_SETTLE)
        self._pdi.mouseDown(button=str(button))
        self._sleep(_SETTLE)
        self._pdi.moveTo(to_x, to_y)
        self._sleep(_SETTLE)
        self._pdi.mouseUp(button=str(button))

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        if self._background_mode:
            self._bg_scroll(x, y, dx, dy)
            return
        super().scroll(x, y, dx, dy)

    def scroll_checked(self, x, y, dx, dy, *, check):
        if self._background_mode:
            self._bg_scroll(x, y, dx, dy, check=check)
            return
        super().scroll_checked(x, y, dx, dy, check=check)
