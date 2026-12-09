import pytest

from keyboard_executor.platforms.base import MouseButton, WindowInfo
from keyboard_executor.platforms.win32.input import Win32InputBackend
from tests.platforms.test_win32_input import (
    SpyKeyboard,
    SpyMouse,
    SpyNativeWindow,
    SpyPdi,
)


class SpyBackgroundUser32:
    """模擬 Win32 背景輸入所需 user32 API 的測試替身。"""

    def __init__(self, *, foreground=0x9999, hwnd=0x1234):
        self.foreground = foreground
        self.windows = {hwnd}
        self.iconic = set()
        self.visible = {hwnd}
        self.enabled = {hwnd}
        self.classes = {}
        self.children = {}
        self.client_origins = {}
        self.point_children = {}
        self.scans = {
            0x25: 0x4B, 0x26: 0x48, 0x27: 0x4D, 0x28: 0x50,
            0x0D: 0x1C, 0x11: 0x1D, 0x41: 0x1E, 0x43: 0x2E,
        }
        self.post_result = 1
        self.ops = []
        self.child_queries = []

    def GetForegroundWindow(self):
        return self.foreground

    def IsWindow(self, hwnd):
        return 1 if hwnd in self.windows else 0

    def IsIconic(self, hwnd):
        return 1 if hwnd in self.iconic else 0

    def IsWindowVisible(self, hwnd):
        return 1 if hwnd in self.visible else 0

    def IsWindowEnabled(self, hwnd):
        return 1 if hwnd in self.enabled else 0

    def MapVirtualKeyW(self, vk, mode):
        assert mode == 0
        return self.scans.get(vk, vk)

    def VkKeyScanW(self, char_code):
        ch = char_code if isinstance(char_code, str) else chr(char_code)
        return ord(ch.upper()) if ch.isalnum() else -1

    def PostMessageW(self, hwnd, message, wparam, lparam):
        self.ops.append((hwnd, message, wparam, lparam))
        return self.post_result

    def ScreenToClient(self, hwnd, pt_ptr):
        if hwnd not in self.windows:
            return 0
        pt = getattr(pt_ptr, "contents", pt_ptr)
        ox, oy = self.client_origins.get(hwnd, (0, 0))
        pt.x -= ox
        pt.y -= oy
        return 1

    def ChildWindowFromPointEx(self, hwnd, pt, flags):
        assert flags == (0x0001 | 0x0002 | 0x0004)
        self.child_queries.append((hwnd, pt.x, pt.y))
        return self.point_children.get((hwnd, pt.x, pt.y), hwnd)

    def EnumChildWindows(self, hwnd, callback, lparam):
        for child in self.children.get(hwnd, []):
            if not callback(child, lparam):
                break
        return 1

    def GetClassNameW(self, hwnd, buf, max_count):
        cls = self.classes.get(hwnd, "")[: max_count - 1]
        buf.value = cls
        return len(cls)


def _window(hwnd=0x1234):
    return WindowInfo(
        handle=SpyNativeWindow(hwnd),
        title="背景視窗",
        app_name="Target",
        x=0,
        y=0,
        width=800,
        height=600,
        is_active=False,
    )


def make_bg_backend(*, foreground=0x9999, hwnd=0x1234, bind=True):
    user32 = SpyBackgroundUser32(foreground=foreground, hwnd=hwnd)
    kb, mouse, pdi, sleeps, literal = SpyKeyboard(), SpyMouse(), SpyPdi(), [], []
    backend = Win32InputBackend(
        background_mode=True,
        pdi=pdi,
        user32=user32,
        keyboard=kb,
        mouse=mouse,
        sleep=sleeps.append,
        literal_typer=literal.append,
    )
    if bind:
        backend.set_target_window(_window(hwnd))
    return backend, user32, kb, mouse, pdi, sleeps, literal


@pytest.mark.parametrize("modes", [
    {"game_input_mode": True, "background_mode": True},
    {"window_message_mode": True, "background_mode": True},
    {"scan_pulse_mode": True, "background_mode": True},
    {"game_input_mode": True, "window_message_mode": True, "background_mode": True},
])
def test_background_mode_mutually_exclusive_with_all_other_modes(modes):
    with pytest.raises(ValueError, match="不能同時"):
        Win32InputBackend(
            **modes,
            pdi=SpyPdi(),
            user32=SpyBackgroundUser32(),
            keyboard=SpyKeyboard(),
            mouse=SpyMouse(),
        )


def test_background_mode_requires_foreground_is_false_and_sends_keys_while_unfocused():
    backend, user32, kb, mouse, pdi, sleeps, literal = make_bg_backend(foreground=0x9999, hwnd=0x1234)

    assert backend.requires_foreground is False
    backend.key_press("right", hold_ms=100)

    assert sleeps == [0.1]
    assert len(user32.ops) == 2
    down, up = user32.ops
    assert down[:3] == (0x1234, 0x0100, 0x27)
    assert up[:3] == (0x1234, 0x0101, 0x27)
    assert ((down[3] >> 16) & 0xFF) == 0x4D
    assert ((up[3] >> 16) & 0xFF) == 0x4D
    assert down[3] & (1 << 24)
    assert up[3] & (1 << 24)
    assert not (down[3] & ((1 << 30) | (1 << 31)))
    assert up[3] & ((1 << 30) | (1 << 31))
    assert kb.ops == []
    assert mouse.ops == []
    assert pdi.ops == []
    assert literal == []


def test_background_mode_child_keyboard_routing_enum_known_edit_and_click_override():
    backend, user32, kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    # 不可見與停用的子控制項應被略過，直到找到可見且啟用的 0x2222
    user32.windows.update({0x2001, 0x2002, 0x2222, 0x3333})
    user32.children[0x1234] = [0x2001, 0x2002, 0x2222]
    user32.classes[0x2001] = "Edit"
    user32.enabled.add(0x2001)  # 不可見
    user32.classes[0x2002] = "Edit"
    user32.visible.add(0x2002)  # 未啟用
    user32.classes[0x2222] = "RichEditD2DPT"
    user32.visible.add(0x2222)
    user32.enabled.add(0x2222)

    backend.key_press("a")
    backend.type_text("hi")
    assert all(op[0] == 0x2222 for op in user32.ops)
    assert [op[1] for op in user32.ops] == [0x0100, 0x0101, 0x0102, 0x0102]

    # 無已知輸入類別子控制項時，退回頂層 HWND 0x1234
    user32.ops.clear()
    user32.classes[0x2222] = "Static"
    backend.key_press("a")
    assert all(op[0] == 0x1234 for op in user32.ops)

    # mouse_click 解析到子視窗 0x3333 後，後續鍵盤與打字轉送給 0x3333
    user32.ops.clear()
    user32.classes[0x2222] = "RichEditD2DPT"
    user32.visible.add(0x3333)
    user32.enabled.add(0x3333)
    user32.point_children[(0x1234, 50, 60)] = 0x3333
    backend.mouse_click(50, 60)
    user32.ops.clear()

    backend.key_press("a")
    backend.type_text("ok")
    assert [op[0] for op in user32.ops] == [0x3333, 0x3333, 0x3333, 0x3333]

    # 0x3333 關閉後，自動清除快取並回到枚舉到的已知輸入子控制項 0x2222
    user32.windows.remove(0x3333)
    user32.ops.clear()
    backend.key_press("a")
    assert [op[0] for op in user32.ops] == [0x2222, 0x2222]

    # 再次點擊另一個子視窗，接著切換目標視窗應重設 _keyboard_hwnd
    user32.windows.add(0x3333)
    backend.mouse_click(50, 60)
    assert backend._keyboard_hwnd == 0x3333
    backend.set_target_window(_window(0x5678))
    user32.windows.add(0x5678)
    user32.ops.clear()
    backend.key_press("a")
    assert [op[0] for op in user32.ops] == [0x5678, 0x5678]
    assert kb.ops == []


def test_background_mode_held_key_releases_on_original_hwnd_even_after_click_or_minimize():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x2222, 0x3333})
    user32.visible.update({0x2222, 0x3333})
    user32.enabled.update({0x2222, 0x3333})
    user32.children[0x1234] = [0x2222]
    user32.classes[0x2222] = "Edit"
    user32.point_children[(0x1234, 40, 40)] = 0x3333

    backend.key_down("left")
    assert user32.ops[-1][:3] == (0x2222, 0x0100, 0x25)

    # 中途點擊另一個子視窗 0x3333，再最小化主視窗 0x1234
    backend.mouse_click(40, 40)
    user32.iconic.add(0x1234)

    # 最小化時：全新按鍵必須拒絕並報錯，但已按住的鍵仍須送 WM_KEYUP 到原本的 0x2222
    with pytest.raises(RuntimeError, match="最小化"):
        backend.key_down("right")

    backend.key_up("left")
    assert user32.ops[-1][:3] == (0x2222, 0x0101, 0x25)

    # 視窗已關閉時應明確報錯
    user32.iconic.clear()
    user32.windows.remove(0x1234)
    with pytest.raises(RuntimeError, match="已關閉"):
        backend.key_down("right")


def test_background_mode_type_text_and_literal_utf16_surrogates_and_crlf():
    backend, user32, kb, _mouse, pdi, _sleeps, literal = make_bg_backend(hwnd=0x1234)

    backend.type_text("中😀a\r\nb\n")
    backend.type_text_literal("哈囉")

    assert kb.ops == []
    assert pdi.ops == []
    assert literal == []

    # "中" -> 0x4E2D; "😀" -> 0xD83D, 0xDE00; "a" -> 0x0061;
    # "\r\n" -> 1x VK_RETURN (down+up); "b" -> 0x0062; "\n" -> 1x VK_RETURN (down+up);
    # "哈" -> 0x54C8; "囉" -> 0x56C9
    expected = [
        (0x1234, 0x0102, 0x4E2D, 1),
        (0x1234, 0x0102, 0xD83D, 1),
        (0x1234, 0x0102, 0xDE00, 1),
        (0x1234, 0x0102, 0x0061, 1),
        (0x1234, 0x0100, 0x0D),
        (0x1234, 0x0101, 0x0D),
        (0x1234, 0x0102, 0x0062, 1),
        (0x1234, 0x0100, 0x0D),
        (0x1234, 0x0101, 0x0D),
        (0x1234, 0x0102, 0x54C8, 1),
        (0x1234, 0x0102, 0x56C9, 1),
    ]
    assert len(user32.ops) == len(expected)
    for actual, exp in zip(user32.ops, expected):
        if exp[1] == 0x0102:
            assert actual == exp
        else:
            assert actual[:3] == exp


def test_background_mode_mouse_click_negative_coords_and_child_traversal():
    backend, user32, _kb, mouse, pdi, sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x3333, 0x4444})
    user32.client_origins[0x1234] = (-600, -400)   # (-500, -300) -> (100, 100)
    user32.client_origins[0x3333] = (-550, -340)   # (-500, -300) -> (50, 40)
    user32.client_origins[0x4444] = (-490, -280)   # (-500, -300) -> (-10, -20)
    user32.point_children[(0x1234, 100, 100)] = 0x3333
    user32.point_children[(0x3333, 50, 40)] = 0x4444

    expected_lp = ((-20 & 0xFFFF) << 16) | (-10 & 0xFFFF)
    assert expected_lp == 0xFFECFFF6

    backend.mouse_click(-500, -300, MouseButton.LEFT, count=2)
    assert user32.ops == [
        (0x4444, 0x0200, 0, expected_lp),
        (0x4444, 0x0201, 0x0001, expected_lp),
        (0x4444, 0x0202, 0, expected_lp),
        (0x4444, 0x0201, 0x0001, expected_lp),
        (0x4444, 0x0202, 0, expected_lp),
    ]
    assert sleeps == [0.05]

    user32.ops.clear()
    backend.mouse_click(-500, -300, MouseButton.RIGHT, count=1)
    assert user32.ops == [
        (0x4444, 0x0200, 0, expected_lp),
        (0x4444, 0x0204, 0x0002, expected_lp),
        (0x4444, 0x0205, 0, expected_lp),
    ]

    user32.ops.clear()
    backend.mouse_click(-500, -300, MouseButton.MIDDLE, count=1)
    assert user32.ops == [
        (0x4444, 0x0200, 0, expected_lp),
        (0x4444, 0x0207, 0x0010, expected_lp),
        (0x4444, 0x0208, 0, expected_lp),
    ]
    assert mouse.ops == []
    assert pdi.ops == []


def test_background_mode_mouse_click_checked_and_drag_checked_release_in_finally():
    backend, user32, _kb, mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x3333, 0x4444})
    user32.point_children[(0x1234, 10, 20)] = 0x3333
    user32.point_children[(0x1234, 100, 200)] = 0x4444

    events = []
    def sleep_minimize(sec):
        events.append(("sleep", sec))
        if any(op[1] == 0x0201 for op in user32.ops):
            user32.iconic.add(0x1234)
    backend._sleep = sleep_minimize

    def before_click():
        events.append(("before_click", len(user32.ops)))

    backend.mouse_click_checked(
        10, 20, MouseButton.LEFT, 1,
        check=lambda: events.append("check"),
        before_click=before_click,
        hold_ms=50,
    )

    lp1 = (20 << 16) | 10
    assert user32.ops == [
        (0x3333, 0x0200, 0, lp1),
        (0x3333, 0x0201, 0x0001, lp1),
        (0x3333, 0x0202, 0, lp1),
    ]
    # before_click 必須在 WM_LBUTTONDOWN 之前發生（此時只有 WM_MOUSEMOVE）
    assert ("before_click", 1) in events

    # 測試 drag：在起點解析一次 target (0x3333)，即使終點座標對頂層會對應到 0x4444，仍全程送給 0x3333
    user32.iconic.clear()
    user32.ops.clear()
    backend._sleep = lambda _s: None
    backend.mouse_drag_checked(
        10, 20, 100, 200, MouseButton.LEFT,
        check=lambda: None,
        before_press=lambda: events.append("before_press"),
    )
    lp2 = (200 << 16) | 100
    assert user32.ops == [
        (0x3333, 0x0200, 0, lp1),
        (0x3333, 0x0201, 0x0001, lp1),
        (0x3333, 0x0200, 0x0001, lp2),
        (0x3333, 0x0202, 0, lp2),
    ]

    # 若 check() 在拖曳移動後、放開前拋錯，finally 仍必須補送 WM_LBUTTONUP
    user32.ops.clear()
    checks = 0
    def fail_after_move():
        nonlocal checks
        checks += 1
        if any(op[1] == 0x0200 and op[2] == 0x0001 for op in user32.ops):
            raise RuntimeError("中斷拖曳")

    with pytest.raises(RuntimeError, match="中斷拖曳"):
        backend.mouse_drag_checked(10, 20, 100, 200, check=fail_after_move)

    assert user32.ops[-1] == (0x3333, 0x0202, 0, lp2)
    assert mouse.ops == []


def test_background_mode_scroll_uses_screen_coords_including_negative():
    backend, user32, _kb, mouse, pdi, sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.add(0x3333)
    user32.client_origins[0x1234] = (-300, -200)   # (-200, -100) -> (100, 100)
    user32.client_origins[0x3333] = (-250, -150)   # (-200, -100) -> (50, 50)
    user32.point_children[(0x1234, 100, 100)] = 0x3333

    backend.scroll(-200, -100, dx=1, dy=-2)

    screen_lp = ((-100 & 0xFFFF) << 16) | (-200 & 0xFFFF)
    wheel_ops = [op for op in user32.ops if op[1] in (0x020A, 0x020E)]
    assert wheel_ops == [
        (0x3333, 0x020A, ((-240 & 0xFFFF) << 16), screen_lp),
        (0x3333, 0x020E, ((120 & 0xFFFF) << 16), screen_lp),
    ]
    assert sleeps == [0.05]
    assert mouse.ops == []
    assert pdi.ops == []


def test_background_mode_key_repeat_and_combo_and_checked_scroll_and_unbound():
    backend, user32, kb, mouse, _pdi, sleeps, _literal = make_bg_backend(hwnd=0x1234, bind=False)
    with pytest.raises(RuntimeError, match="目標視窗"):
        backend.key_press("a")

    backend.set_target_window(_window(0x1234))
    user32.windows.update({0x2222, 0x3333})
    user32.visible.update({0x2222, 0x3333})
    user32.enabled.update({0x2222, 0x3333})
    user32.children[0x1234] = [0x2222]
    user32.classes[0x2222] = "Edit"
    user32.point_children[(0x1234, 10, 10)] = 0x3333

    assert backend.key_repeat_interval("left") == pytest.approx(0.03)
    with pytest.raises(RuntimeError, match="尚未按住"):
        backend.key_repeat("left")

    backend.key_down("left")
    backend.mouse_click(10, 10)  # _keyboard_hwnd 改成 0x3333，但 left 仍屬於 0x2222
    user32.ops.clear()
    assert backend.key_repeat("left") == 0.0
    backend.key_up("left")
    assert user32.ops[0][:3] == (0x2222, 0x0100, 0x25)
    assert user32.ops[0][3] & (1 << 30)
    assert user32.ops[1][:3] == (0x2222, 0x0101, 0x25)

    # combo 按順序按下、反序放開
    user32.ops.clear()
    sleeps.clear()
    backend.key_combo(["ctrl", "c"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0100, 0x11), (0x0100, 0x43), (0x0101, 0x43), (0x0101, 0x11),
    ]
    assert sleeps == [0.04]

    # mouse_move 與非 checked mouse_drag
    user32.ops.clear()
    backend.mouse_move(10, 10)
    assert user32.ops == [(0x3333, 0x0200, 0, (10 << 16) | 10)]

    user32.ops.clear()
    backend.mouse_drag(10, 10, 30, 40)
    assert user32.ops == [
        (0x3333, 0x0200, 0, (10 << 16) | 10),
        (0x3333, 0x0201, 0x0001, (10 << 16) | 10),
        (0x3333, 0x0200, 0x0001, (40 << 16) | 30),
        (0x3333, 0x0202, 0, (40 << 16) | 30),
    ]

    # scroll_checked 於 settle 期間中斷不得送出滾輪訊息
    user32.ops.clear()
    paused = [False]
    backend._sleep = lambda _s: paused.__setitem__(0, True)
    with pytest.raises(RuntimeError, match="中斷"):
        backend.scroll_checked(10, 10, 0, -1, check=lambda: (_ for _ in ()).throw(RuntimeError("中斷")) if paused[0] else None)
    assert not any(op[1] in (0x020A, 0x020E) for op in user32.ops)

    # mouse_drag_checked 在按下後、移動前中斷時，於起點釋放 WM_LBUTTONUP 且不得移動到終點
    user32.ops.clear()
    backend._sleep = lambda _s: None
    def fail_while_held_before_move():
        if any(op[1] == 0x0201 for op in user32.ops):
            raise RuntimeError("按下後中斷")
    with pytest.raises(RuntimeError, match="按下後中斷"):
        backend.mouse_drag_checked(10, 10, 30, 40, check=fail_while_held_before_move)
    assert user32.ops == [
        (0x3333, 0x0200, 0, (10 << 16) | 10),
        (0x3333, 0x0201, 0x0001, (10 << 16) | 10),
        (0x3333, 0x0202, 0, (10 << 16) | 10),
    ]

    # key_combo 中途視窗最小化時仍必須放開已按下的修飾鍵
    user32.ops.clear()
    backend._sleep = lambda _s: user32.iconic.add(0x1234)
    backend.key_combo(["ctrl", "c"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0100, 0x11), (0x0100, 0x43), (0x0101, 0x43), (0x0101, 0x11),
    ]
    assert kb.ops == []
    assert mouse.ops == []


def test_background_mode_skips_pynput_controllers_and_configures_real_user32(monkeypatch):
    import ctypes
    from types import SimpleNamespace

    # 未傳 keyboard/mouse 時不應建立全域 pynput Controller
    b_injected = Win32InputBackend(background_mode=True, user32=SpyBackgroundUser32())
    assert b_injected._kb is None
    assert b_injected._mouse is None

    # 驗證 real-user32 路徑設定全部 ctypes argtypes/restype 與 WNDENUMPROC
    fn_names = (
        "GetForegroundWindow", "MapVirtualKeyW", "VkKeyScanW", "PostMessageW",
        "IsWindow", "IsIconic", "IsWindowVisible", "IsWindowEnabled",
        "ScreenToClient", "ChildWindowFromPointEx", "GetClassNameW", "EnumChildWindows",
    )
    fake_u32 = SimpleNamespace(**{name: SimpleNamespace() for name in fn_names})
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_u32), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *args: ("WNDENUMPROC", args), raising=False)

    backend = Win32InputBackend(background_mode=True)
    assert backend._user32 is fake_u32
    assert len(fake_u32.PostMessageW.argtypes) == 4
    assert len(fake_u32.ScreenToClient.argtypes) == 2
    assert len(fake_u32.ChildWindowFromPointEx.argtypes) == 3
    assert len(fake_u32.GetClassNameW.argtypes) == 3
    assert fake_u32.EnumChildWindows.argtypes[1][0] == "WNDENUMPROC"


def test_background_mode_closing_window_mid_hold_and_mid_combo_clears_bg_held():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x2222, 0x5678})
    user32.visible.add(0x2222)
    user32.enabled.add(0x2222)
    user32.children[0x1234] = [0x2222]
    user32.classes[0x2222] = "Edit"

    # 1) 單鍵按住中途目標視窗關閉：key_up 拋出已關閉並清除 _bg_held
    backend.key_down("alt")
    assert backend._bg_held == {0x12: 0x2222}
    user32.windows.remove(0x1234)
    with pytest.raises(RuntimeError, match="已關閉"):
        backend.key_up("alt")
    assert backend._bg_held == {}

    # 改綁新視窗後不得殘留 Alt 觸發 WM_SYSKEYDOWN 或把 alt 送到舊子控制項 0x2222
    backend.set_target_window(_window(0x5678))
    user32.ops.clear()
    with pytest.raises(RuntimeError, match="尚未按住"):
        backend.key_repeat("alt")
    backend.key_press("a")
    assert user32.ops[0][:3] == (0x5678, 0x0100, 0x41)
    assert user32.ops[1][:3] == (0x5678, 0x0101, 0x41)
    assert not (user32.ops[0][3] & (1 << 30))

    # 2) key_combo 中途目標視窗關閉：即使中途拋錯也必須清空整個 _bg_held（含 Alt）
    user32.windows.add(0x1234)
    backend.set_target_window(_window(0x1234))
    backend._sleep = lambda _s: user32.windows.discard(0x1234)
    with pytest.raises(RuntimeError, match="已關閉"):
        backend.key_combo(["alt", "c"])
    assert backend._bg_held == {}

    # 改綁至 0x5678 後不得殘留 alt/c 狀態
    backend.set_target_window(_window(0x5678))
    user32.ops.clear()
    with pytest.raises(RuntimeError, match="尚未按住"):
        backend.key_repeat("alt")
    with pytest.raises(RuntimeError, match="尚未按住"):
        backend.key_repeat("c")
    backend.key_press("c")
    assert user32.ops[0][:3] == (0x5678, 0x0100, 0x43)
    assert not (user32.ops[0][3] & (1 << 30))

    # 3) PostMessageW 在放開按鍵時失敗，也必須移除該鍵避免卡死在 _bg_held
    backend.key_down("a")
    assert 0x41 in backend._bg_held
    user32.post_result = 0
    with pytest.raises(RuntimeError, match="無法將按鍵訊息送到目標視窗"):
        backend.key_up("a")
    assert 0x41 not in backend._bg_held


def test_background_mode_set_target_window_clears_bg_held_only_when_target_changes():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x2222, 0x3333, 0x5678})
    user32.visible.update({0x2222, 0x3333})
    user32.enabled.update({0x2222, 0x3333})
    user32.point_children[(0x1234, 20, 20)] = 0x3333

    backend.mouse_click(20, 20)
    backend.key_down("alt")
    assert backend._keyboard_hwnd == 0x3333
    assert backend._bg_held == {0x12: 0x3333}

    # 重新傳入相同 HWND（例如 Player/ChatReply refresh 後重綁）必須保留 _keyboard_hwnd 與 _bg_held
    backend.set_target_window(_window(0x1234))
    assert backend._keyboard_hwnd == 0x3333
    assert backend._bg_held == {0x12: 0x3333}
    user32.ops.clear()
    backend.key_repeat("alt")
    assert user32.ops[0][:3] == (0x3333, 0x0104, 0x12)

    # 切換到不同 HWND 必須清空 _bg_held（不再對新視窗送出 WM_SYSKEYDOWN 或重送舊鍵）
    backend.set_target_window(_window(0x5678))
    assert backend._keyboard_hwnd is None
    assert backend._bg_held == {}
    with pytest.raises(RuntimeError, match="尚未按住"):
        backend.key_repeat("alt")
    user32.ops.clear()
    backend.key_press("a")
    assert user32.ops[0][:3] == (0x5678, 0x0100, 0x41)

    # 傳入 None 也必須清空 _bg_held
    backend.key_down("alt")
    assert backend._bg_held == {0x12: 0x5678}
    backend.set_target_window(None)
    assert backend._keyboard_hwnd is None
    assert backend._bg_held == {}


def test_background_mode_key_down_releases_posted_modifiers_when_later_post_fails():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.scans.update({0x10: 0x2A, 0x11: 0x1D, 0x31: 0x02, 0x36: 0x07})

    # 1) 單一修飾鍵（Shift+'1' -> '!'）：Shift 按下後視窗最小化，main vk 失敗時必須放開 Shift
    user32.VkKeyScanW = lambda ch: (1 << 8) | 0x31 if ch == "!" else ord(ch.upper())
    orig_post = user32.PostMessageW

    def minimize_after_shift(hwnd, msg, wp, lp):
        res = orig_post(hwnd, msg, wp, lp)
        if msg == 0x0100 and wp == 0x10:
            user32.iconic.add(0x1234)
        return res

    user32.PostMessageW = minimize_after_shift
    with pytest.raises(RuntimeError, match="最小化"):
        backend.key_down("!")
    assert [(op[0], op[1], op[2]) for op in user32.ops] == [
        (0x1234, 0x0100, 0x10),
        (0x1234, 0x0101, 0x10),
    ]
    assert backend._bg_held == {}

    # 2) 多修飾鍵（Shift+Ctrl+'6' -> '^'）：主鍵 PostMessageW 失敗，且釋放 Ctrl 也失敗時，仍必須釋放 Shift
    user32.iconic.clear()
    user32.ops.clear()
    user32.VkKeyScanW = lambda ch: (3 << 8) | 0x36 if ch == "^" else ord(ch.upper())

    def fail_main_and_ctrl_release(hwnd, msg, wp, lp):
        user32.ops.append((hwnd, msg, wp, lp))
        if msg == 0x0100 and wp == 0x36:
            return 0
        if msg == 0x0101 and wp == 0x11:
            return 0
        return 1

    user32.PostMessageW = fail_main_and_ctrl_release
    with pytest.raises(RuntimeError, match="無法將按鍵訊息送到目標視窗"):
        backend.key_down("^")
    assert [(op[0], op[1], op[2]) for op in user32.ops] == [
        (0x1234, 0x0100, 0x10),
        (0x1234, 0x0100, 0x11),
        (0x1234, 0x0100, 0x36),
        (0x1234, 0x0101, 0x11),
        (0x1234, 0x0101, 0x10),
    ]
    assert backend._bg_held == {}


def test_background_mode_key_combo_down_and_up_isolate_failures_and_release_held():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.scans.update({0x12: 0x38})
    orig_post = user32.PostMessageW

    # 1) key_combo_down(["ctrl", "a"]) 在 ctrl 按下後最小化 -> a 失敗前先釋放 ctrl 並清空 _bg_held
    def minimize_after_ctrl(hwnd, msg, wp, lp):
        res = orig_post(hwnd, msg, wp, lp)
        if msg == 0x0100 and wp == 0x11:
            user32.iconic.add(0x1234)
        return res

    user32.PostMessageW = minimize_after_ctrl
    with pytest.raises(RuntimeError, match="最小化"):
        backend.key_combo_down(["ctrl", "a"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0100, 0x11),
        (0x0101, 0x11),
    ]
    assert backend._bg_held == {}

    # 2) key_combo(["ctrl", "a"]) 途中最小化亦不得殘留 ctrl
    user32.iconic.clear()
    user32.ops.clear()
    with pytest.raises(RuntimeError, match="最小化"):
        backend.key_combo(["ctrl", "a"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0100, 0x11),
        (0x0101, 0x11),
    ]
    assert backend._bg_held == {}

    # 3) key_combo_down(["ctrl", "alt", "a"]) 在 a PostMessageW 失敗時反序釋放 alt 與 ctrl
    user32.iconic.clear()
    user32.ops.clear()

    def fail_a_down(hwnd, msg, wp, lp):
        user32.ops.append((hwnd, msg, wp, lp))
        if msg in (0x0100, 0x0104) and wp == 0x41:
            return 0
        return 1

    user32.PostMessageW = fail_a_down
    with pytest.raises(RuntimeError, match="無法將按鍵訊息送到目標視窗"):
        backend.key_combo_down(["ctrl", "alt", "a"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0100, 0x11),
        (0x0104, 0x12),
        (0x0104, 0x41),
        (0x0105, 0x12),
        (0x0101, 0x11),
    ]
    assert backend._bg_held == {}

    # 4) key_combo_up(["ctrl", "alt", "a"]) 若 a 釋放失敗，仍須繼續釋放 alt 與 ctrl，並重拋首個錯誤
    user32.PostMessageW = orig_post
    user32.ops.clear()
    backend.key_combo_down(["ctrl", "alt", "a"])
    user32.ops.clear()

    def fail_a_up(hwnd, msg, wp, lp):
        user32.ops.append((hwnd, msg, wp, lp))
        if msg in (0x0101, 0x0105) and wp == 0x41:
            return 0
        return 1

    user32.PostMessageW = fail_a_up
    with pytest.raises(RuntimeError, match="無法將按鍵訊息送到目標視窗"):
        backend.key_combo_up(["ctrl", "alt", "a"])
    assert [(op[1], op[2]) for op in user32.ops] == [
        (0x0105, 0x41),
        (0x0105, 0x12),
        (0x0101, 0x11),
    ]
    assert backend._bg_held == {}


def test_background_mode_resolve_keyboard_target_clears_hidden_or_disabled_child():
    backend, user32, _kb, _mouse, _pdi, _sleeps, _literal = make_bg_backend(hwnd=0x1234)
    user32.windows.update({0x2222, 0x3333})
    user32.visible.update({0x2222, 0x3333})
    user32.enabled.update({0x2222, 0x3333})
    user32.children[0x1234] = [0x2222]
    user32.classes[0x2222] = "Edit"
    user32.point_children[(0x1234, 50, 60)] = 0x3333

    # 點擊子控制項 0x3333 建立快取
    backend.mouse_click(50, 60)
    assert backend._keyboard_hwnd == 0x3333

    # 1) 0x3333 變成隱藏（IsWindowVisible == 0）：清除快取並退回 0x2222
    user32.visible.discard(0x3333)
    user32.ops.clear()
    backend.key_press("a")
    backend.type_text("hi")
    assert backend._keyboard_hwnd is None
    assert all(op[0] == 0x2222 for op in user32.ops)

    # 2) 重新顯示後再點擊取得 0x3333，接著變成停用（IsWindowEnabled == 0）：清除快取並退回 0x1234（無已知輸入子視窗時）
    user32.visible.add(0x3333)
    backend.mouse_click(50, 60)
    assert backend._keyboard_hwnd == 0x3333
    user32.enabled.discard(0x3333)
    user32.classes[0x2222] = "Static"
    user32.ops.clear()
    backend.key_press("b")
    backend.type_text("ok")
    assert backend._keyboard_hwnd is None
    assert all(op[0] == 0x1234 for op in user32.ops)
