import ctypes
from ctypes import wintypes
from types import SimpleNamespace

import numpy as np
import pytest

from keyboard_executor.core.geometry import Rect
from keyboard_executor.platforms.base import WindowInfo
from keyboard_executor.platforms.win32.capture import Win32WindowScreenCapture
from tests.platforms.test_win32_input import SpyNativeWindow


class FakeGdi32:
    """追蹤所有 GDI 物件配置、選取與釋放的假 gdi32。"""

    def __init__(self):
        self._next_handle = 0x1_0000_1000
        self.mem_dcs: set[int] = set()
        self.deleted_dcs: list[int] = []
        self.default_objs: dict[int, int] = {}
        self.selected_obj: dict[int, int] = {}
        self.bitmaps: dict[int, tuple[object, int, int, int]] = {}
        self.deleted_bitmaps: list[int] = []
        self.select_history: list[tuple[int, int]] = []
        self.fail_create_dc = False
        self.fail_create_dib = False
        self.fail_select = False
        self.last_bmi_header = None
        self.last_buf = None

    def _alloc(self) -> int:
        self._next_handle += 0x10
        return self._next_handle

    def CreateCompatibleDC(self, src_dc):
        assert src_dc
        if self.fail_create_dc:
            return 0
        mem_dc = self._alloc()
        default_bmp = self._alloc()
        self.mem_dcs.add(mem_dc)
        self.default_objs[mem_dc] = default_bmp
        self.selected_obj[mem_dc] = default_bmp
        return mem_dc

    def CreateDIBSection(self, mem_dc, pbmi, usage, ppv_bits, hsection, offset):
        assert mem_dc in self.mem_dcs
        assert usage == 0
        assert hsection is None
        assert offset == 0
        bmi = getattr(pbmi, "contents", pbmi)
        hdr = bmi.bmiHeader
        self.last_bmi_header = (
            hdr.biSize,
            hdr.biWidth,
            hdr.biHeight,
            hdr.biPlanes,
            hdr.biBitCount,
            hdr.biCompression,
        )
        assert hdr.biSize == 40
        assert hdr.biWidth > 0
        assert hdr.biHeight == -abs(hdr.biHeight)
        assert hdr.biPlanes == 1
        assert hdr.biBitCount == 32
        assert hdr.biCompression == 0
        if self.fail_create_dib:
            return 0
        w = int(hdr.biWidth)
        h = int(-hdr.biHeight)
        buf = (ctypes.c_ubyte * (w * h * 4))()
        self.last_buf = buf
        ptr_holder = getattr(ppv_bits, "contents", ppv_bits)
        ptr_holder.value = ctypes.addressof(buf)
        hbmp = self._alloc()
        self.bitmaps[hbmp] = (buf, w, h, ctypes.addressof(buf))
        return hbmp

    def SelectObject(self, mem_dc, obj):
        assert mem_dc in self.mem_dcs
        self.select_history.append((mem_dc, obj))
        if self.fail_select and obj in self.bitmaps:
            return 0
        prev = self.selected_obj[mem_dc]
        self.selected_obj[mem_dc] = obj
        return prev

    def DeleteObject(self, hbmp):
        assert hbmp in self.bitmaps, f"未知或重複釋放的 HBITMAP: {hbmp:#x}"
        # GDI 規範：釋放前必須已透過 SelectObject 換回舊物件
        assert hbmp not in self.selected_obj.values(), "釋放前未還原 SelectObject"
        buf, _w, _h, _addr = self.bitmaps.pop(hbmp)
        # 模擬系統釋放 DIB 後記憶體失效
        ctypes.memset(buf, 0xAA, len(buf))
        self.deleted_bitmaps.append(hbmp)
        return 1

    def DeleteDC(self, mem_dc):
        assert mem_dc in self.mem_dcs, f"未知或重複釋放的 HDC: {mem_dc:#x}"
        assert self.selected_obj.get(mem_dc) == self.default_objs.get(mem_dc)
        self.mem_dcs.remove(mem_dc)
        self.selected_obj.pop(mem_dc, None)
        self.default_objs.pop(mem_dc, None)
        self.deleted_dcs.append(mem_dc)
        return 1


class FakeUser32:
    """追蹤 DC 借還與 PrintWindow 旗標的假 user32。"""

    def __init__(self, gdi32: FakeGdi32, *, hwnd=0x1_0000_2000, size=(40, 30)):
        self._gdi32 = gdi32
        self.windows: set[int] = {hwnd}
        self.iconic: set[int] = set()
        self.rects: dict[int, tuple[int, int, int, int]] = {
            hwnd: (100, 50, 100 + size[0], 50 + size[1]),
        }
        self._next_dc = 0x2_0000_1000
        self.active_dcs: dict[int, int] = {}
        self.released_dcs: list[tuple[int, int]] = []
        self.print_results: dict[int, int] = {2: 1, 0: 1}
        self.print_calls: list[tuple[int, int, int]] = []
        self.fail_get_window_rect = False
        self.fail_get_window_dc = False
        self.pattern_fn = self._default_pixel

    @staticmethod
    def _default_pixel(x: int, y: int) -> tuple[int, int, int, int]:
        # BGRA: B=(x*3)%251, G=(y*7)%251, R=((x+y)*5)%251, A=255
        return ((x * 3) % 251, (y * 7) % 251, ((x + y) * 5) % 251, 255)

    def IsWindow(self, hwnd):
        return 1 if hwnd in self.windows else 0

    def IsIconic(self, hwnd):
        return 1 if hwnd in self.iconic else 0

    def GetWindowRect(self, hwnd, rect_ptr):
        if self.fail_get_window_rect or hwnd not in self.rects:
            return 0
        rect = getattr(rect_ptr, "contents", rect_ptr)
        left, top, right, bottom = self.rects[hwnd]
        rect.left, rect.top, rect.right, rect.bottom = left, top, right, bottom
        return 1

    def GetWindowDC(self, hwnd):
        if self.fail_get_window_dc:
            return 0
        self._next_dc += 0x10
        dc = self._next_dc
        self.active_dcs[dc] = hwnd
        return dc

    def ReleaseDC(self, hwnd, dc):
        assert self.active_dcs.get(dc) == hwnd, "ReleaseDC 搭配的 HWND/HDC 不符或重複釋放"
        self.active_dcs.pop(dc)
        self.released_dcs.append((hwnd, dc))
        return 1

    def PrintWindow(self, hwnd, mem_dc, flags):
        self.print_calls.append((hwnd, mem_dc, flags))
        res = self.print_results.get(flags, 0)
        if not res:
            return 0
        hbmp = self._gdi32.selected_obj.get(mem_dc)
        assert hbmp in self._gdi32.bitmaps
        buf, w, h, _addr = self._gdi32.bitmaps[hbmp]
        for y in range(h):
            for x in range(w):
                b, g, r, a = self.pattern_fn(x, y)
                idx = (y * w + x) * 4
                buf[idx] = b
                buf[idx + 1] = g
                buf[idx + 2] = r
                buf[idx + 3] = a
        return 1


def _window(hwnd=0x1_0000_2000, width=40, height=30) -> WindowInfo:
    return WindowInfo(
        handle=SpyNativeWindow(hwnd),
        title="背景視窗",
        app_name="Target",
        x=100,
        y=50,
        width=width,
        height=height,
        is_active=False,
    )


def _assert_all_gdi_freed(user32: FakeUser32, gdi32: FakeGdi32) -> None:
    assert user32.active_dcs == {}
    assert gdi32.mem_dcs == set()
    assert gdi32.bitmaps == {}


def test_capture_window_full_and_cropped_bgr_and_buffer_independence():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(40, 30))
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    full = cap.capture_window(_window())
    assert user32.print_calls == [(0x1_0000_2000, gdi32.deleted_dcs[0], 0x2)]
    assert full.shape == (30, 40, 3)
    assert full.dtype == np.uint8
    assert full.flags["C_CONTIGUOUS"]
    assert full.base is None
    # 驗證 BGR 通道順序（與 _default_pixel(x, y) 的 (B, G, R) 完全一致）
    assert tuple(full[0, 0]) == (0, 0, 0)
    assert tuple(full[5, 10]) == (30, 35, 75)
    assert tuple(full[19, 29]) == (87, 133, 240)
    # DeleteObject 在 finally 已將假 DIB 覆寫為 0xAA，且再次直接改寫 buf 也不影響回傳陣列
    gdi32.last_buf[0] = 255
    gdi32.last_buf[1] = 255
    assert tuple(full[0, 0]) == (0, 0, 0)
    assert len(gdi32.deleted_bitmaps) == 1
    assert len(gdi32.deleted_dcs) == 1
    assert len(user32.released_dcs) == 1
    _assert_all_gdi_freed(user32, gdi32)

    cropped = cap.capture_window(_window(), region=[10, 5, 20, 15])
    assert cropped.shape == (15, 20, 3)
    assert cropped.flags["C_CONTIGUOUS"]
    assert cropped.base is None
    assert tuple(cropped[0, 0]) == (30, 35, 75)
    assert tuple(cropped[14, 19]) == (87, 133, 240)
    _assert_all_gdi_freed(user32, gdi32)


def test_capture_window_falls_back_to_flag_zero_when_renderfullcontent_returns_zero():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(12, 8))
    user32.print_results = {2: 0, 0: 1}
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    img = cap.capture_window(_window(width=12, height=8))
    assert [flags for _h, _dc, flags in user32.print_calls] == [2, 0]
    assert img.shape == (8, 12, 3)
    assert tuple(img[3, 4]) == (12, 21, 35)
    _assert_all_gdi_freed(user32, gdi32)


def test_capture_window_cleans_gdi_handles_when_print_window_fails_or_region_empty():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(20, 15))
    user32.print_results = {2: 0, 0: 0}
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    with pytest.raises(RuntimeError, match="無法擷取背景視窗"):
        cap.capture_window(_window(width=20, height=15))
    assert [flags for _h, _dc, flags in user32.print_calls] == [2, 0]
    assert len(gdi32.deleted_bitmaps) == 1
    assert len(gdi32.deleted_dcs) == 1
    assert len(user32.released_dcs) == 1
    _assert_all_gdi_freed(user32, gdi32)

    user32.print_results = {2: 1, 0: 1}
    with pytest.raises(ValueError, match="超出目標視窗範圍"):
        cap.capture_window(_window(width=20, height=15), region=[25, 0, 10, 10])
    _assert_all_gdi_freed(user32, gdi32)


def test_capture_window_rejects_closed_and_minimized_window():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(20, 15))
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    user32.iconic.add(0x1_0000_2000)
    with pytest.raises(RuntimeError, match="最小化"):
        cap.capture_window(_window())
    assert user32.print_calls == []
    _assert_all_gdi_freed(user32, gdi32)

    user32.iconic.clear()
    user32.windows.remove(0x1_0000_2000)
    with pytest.raises(RuntimeError, match="已關閉"):
        cap.capture_window(_window())
    assert user32.print_calls == []
    _assert_all_gdi_freed(user32, gdi32)


def test_capture_rect_fails_closed():
    cap = Win32WindowScreenCapture(user32=FakeUser32(FakeGdi32()), gdi32=FakeGdi32())
    with pytest.raises(RuntimeError, match="必須指定目標視窗"):
        cap.capture(Rect(0, 0, 10, 10))


def test_supports_background_window_capture_and_scale_factor():
    cap = Win32WindowScreenCapture()
    assert cap.supports_background_window_capture is True
    assert cap.scale_factor() == 1.0


def test_capture_window_clamps_partial_region_and_handles_edge_cases():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(10, 8))
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    # 左上超出邊界的區域應裁切交集 [0..5, 0..4]
    cropped = cap.capture_window(_window(width=10, height=8), region=(-3, -2, 8, 6))
    assert cropped.shape == (4, 5, 3)
    assert cropped.flags["C_CONTIGUOUS"]
    assert tuple(cropped[0, 0]) == (0, 0, 0)
    assert tuple(cropped[3, 4]) == (12, 21, 35)
    _assert_all_gdi_freed(user32, gdi32)

    # 1x1 視窗（空間維度皆為 1）亦不得共享底層 DIB buffer
    user32.rects[0x1_0000_2000] = (0, 0, 1, 1)
    one_px = cap.capture_window(_window(width=1, height=1))
    assert one_px.shape == (1, 1, 3)
    assert one_px.base is None
    assert tuple(one_px[0, 0]) == (0, 0, 0)
    _assert_all_gdi_freed(user32, gdi32)

    # 非正數區域寬高應拒絕且不洩漏資源
    user32.rects[0x1_0000_2000] = (0, 0, 10, 8)
    with pytest.raises(ValueError):
        cap.capture_window(_window(width=10, height=8), region=(0, 0, 0, 5))
    _assert_all_gdi_freed(user32, gdi32)


def test_capture_window_cleans_gdi_handles_on_intermediate_failures():
    for fail_attr in ("fail_create_dc", "fail_create_dib", "fail_select"):
        gdi32 = FakeGdi32()
        user32 = FakeUser32(gdi32, size=(10, 8))
        setattr(gdi32, fail_attr, True)
        cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

        with pytest.raises(RuntimeError):
            cap.capture_window(_window(width=10, height=8))
        _assert_all_gdi_freed(user32, gdi32)


def test_capture_window_rejects_invalid_handle_and_empty_window_rect():
    gdi32 = FakeGdi32()
    user32 = FakeUser32(gdi32, size=(10, 8))
    cap = Win32WindowScreenCapture(user32=user32, gdi32=gdi32)

    bad_win = WindowInfo(
        handle="not-an-int", title="bad", app_name="T", x=0, y=0, width=10, height=8, is_active=False,
    )
    with pytest.raises(RuntimeError, match="handle"):
        cap.capture_window(bad_win)

    user32.rects[0x1_0000_2000] = (10, 10, 10, 20)
    with pytest.raises(RuntimeError, match="尺寸"):
        cap.capture_window(_window(width=0, height=10))
    _assert_all_gdi_freed(user32, gdi32)


def test_real_win32_lazy_init_and_64bit_ctypes_signatures(monkeypatch):
    # 建構時不得觸碰 ctypes.windll（確保在 macOS/Linux/headless 安全建立）
    monkeypatch.delattr(ctypes, "windll", raising=False)
    cap = Win32WindowScreenCapture()
    assert cap._user32 is None
    assert cap._gdi32 is None

    gdi_impl = FakeGdi32()
    user_impl = FakeUser32(gdi_impl, size=(6, 4))

    u32_names = (
        "IsWindow", "IsIconic", "GetWindowRect",
        "GetWindowDC", "ReleaseDC", "PrintWindow",
    )
    g32_names = (
        "CreateCompatibleDC", "CreateDIBSection",
        "SelectObject", "DeleteObject", "DeleteDC",
    )
    fake_u32 = SimpleNamespace(**{
        name: (lambda fn: lambda *args: fn(*args))(getattr(user_impl, name))
        for name in u32_names
    })
    fake_g32 = SimpleNamespace(**{
        name: (lambda fn: lambda *args: fn(*args))(getattr(gdi_impl, name))
        for name in g32_names
    })
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_u32, gdi32=fake_g32), raising=False)

    img = cap.capture_window(_window(width=6, height=4))
    assert img.shape == (4, 6, 3)
    _assert_all_gdi_freed(user_impl, gdi_impl)

    # 驗證 64-bit ctypes 簽名：HWND / HDC / HBITMAP / HGDIOBJ / bits_ptr 一律為 c_void_p
    assert fake_u32.IsWindow.argtypes == [ctypes.c_void_p]
    assert fake_u32.IsWindow.restype == wintypes.BOOL
    assert fake_u32.IsIconic.argtypes == [ctypes.c_void_p]
    assert fake_u32.IsIconic.restype == wintypes.BOOL
    assert fake_u32.GetWindowRect.argtypes[0] is ctypes.c_void_p
    assert len(fake_u32.GetWindowRect.argtypes) == 2
    assert fake_u32.GetWindowRect.restype == wintypes.BOOL
    assert fake_u32.GetWindowDC.argtypes == [ctypes.c_void_p]
    assert fake_u32.GetWindowDC.restype is ctypes.c_void_p
    assert fake_u32.ReleaseDC.argtypes == [ctypes.c_void_p, ctypes.c_void_p]
    assert fake_u32.ReleaseDC.restype is ctypes.c_int
    assert fake_u32.PrintWindow.argtypes == [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    assert fake_u32.PrintWindow.restype == wintypes.BOOL

    assert fake_g32.CreateCompatibleDC.argtypes == [ctypes.c_void_p]
    assert fake_g32.CreateCompatibleDC.restype is ctypes.c_void_p
    assert fake_g32.CreateDIBSection.argtypes[0] is ctypes.c_void_p
    assert fake_g32.CreateDIBSection.argtypes[3] == ctypes.POINTER(ctypes.c_void_p)
    assert fake_g32.CreateDIBSection.argtypes[4] is ctypes.c_void_p
    assert fake_g32.CreateDIBSection.restype is ctypes.c_void_p
    assert fake_g32.SelectObject.argtypes == [ctypes.c_void_p, ctypes.c_void_p]
    assert fake_g32.SelectObject.restype is ctypes.c_void_p
    assert fake_g32.DeleteObject.argtypes == [ctypes.c_void_p]
    assert fake_g32.DeleteObject.restype == wintypes.BOOL
    assert fake_g32.DeleteDC.argtypes == [ctypes.c_void_p]
    assert fake_g32.DeleteDC.restype == wintypes.BOOL
