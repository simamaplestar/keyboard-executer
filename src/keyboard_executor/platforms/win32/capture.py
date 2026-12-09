"""Windows 背景視窗截圖（Win32 PrintWindow + top-down DIB）。

以 ``PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)``（失敗時退回 flag ``0`` 一次）
直接擷取目標視窗內容，在釋放 GDI handle 前將像素複製為獨立連續 BGR ``np.ndarray``。
不接受無目標視窗的螢幕區域截圖（``capture(rect)`` 一律 fail closed），也絕不退回
``mss``，避免視窗被遮擋時誤拍到上層視窗。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading

import numpy as np

from keyboard_executor.core.geometry import Rect
from keyboard_executor.platforms.base import ScreenCapture, WindowInfo

_BI_RGB = 0
_DIB_RGB_COLORS = 0
_PW_RENDERFULLCONTENT = 0x00000002


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", ctypes.c_uint32 * 1),
    ]


def _configure_user32(u32) -> None:
    """設定 64-bit 安全的 user32 函式原型（handle 一律使用 c_void_p）。"""
    u32.IsWindow.argtypes = [ctypes.c_void_p]
    u32.IsWindow.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.IsIconic.restype = wintypes.BOOL
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
    u32.GetWindowRect.restype = wintypes.BOOL
    u32.GetWindowDC.argtypes = [ctypes.c_void_p]
    u32.GetWindowDC.restype = ctypes.c_void_p
    u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u32.ReleaseDC.restype = ctypes.c_int
    u32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    u32.PrintWindow.restype = wintypes.BOOL


def _configure_gdi32(g32) -> None:
    """設定 64-bit 安全的 gdi32 函式原型（HDC/HBITMAP/HGDIOBJ/bits_ptr 皆為 c_void_p）。"""
    g32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g32.CreateCompatibleDC.restype = ctypes.c_void_p
    g32.CreateDIBSection.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    g32.CreateDIBSection.restype = ctypes.c_void_p
    g32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g32.SelectObject.restype = ctypes.c_void_p
    g32.DeleteObject.argtypes = [ctypes.c_void_p]
    g32.DeleteObject.restype = wintypes.BOOL
    g32.DeleteDC.argtypes = [ctypes.c_void_p]
    g32.DeleteDC.restype = wintypes.BOOL


def _extract_hwnd(window: WindowInfo) -> int:
    native = window.handle
    if hasattr(native, "getHandle"):
        native = native.getHandle()
    if isinstance(native, bool):
        raise RuntimeError("無法取得目標視窗的 Windows handle")
    try:
        return int(native)
    except (TypeError, ValueError) as e:
        raise RuntimeError("無法取得目標視窗的 Windows handle") from e


def _parse_region(
    region: tuple[int, int, int, int] | list[int] | None,
) -> tuple[int, int, int, int] | None:
    if region is None:
        return None
    rx, ry, rw, rh = (int(v) for v in region)
    if rw <= 0 or rh <= 0:
        raise ValueError("擷取區域寬度與高度必須大於 0")
    return rx, ry, rw, rh


def _crop_region(
    bgr: np.ndarray,
    crop: tuple[int, int, int, int],
    win_w: int,
    win_h: int,
) -> np.ndarray:
    rx, ry, rw, rh = crop
    x1 = max(0, rx)
    y1 = max(0, ry)
    x2 = min(win_w, rx + rw)
    y2 = min(win_h, ry + rh)
    if x1 >= x2 or y1 >= y2:
        raise ValueError("擷取區域超出目標視窗範圍")
    return np.ascontiguousarray(bgr[y1:y2, x1:x2].copy())


def _capture_window_bgr(user32, gdi32, hwnd: int, win_w: int, win_h: int) -> np.ndarray:
    src_dc = None
    mem_dc = None
    hbmp = None
    old_obj = None
    try:
        src_dc = user32.GetWindowDC(hwnd)
        if not src_dc:
            raise RuntimeError("無法取得目標視窗繪圖裝置")
        mem_dc = gdi32.CreateCompatibleDC(src_dc)
        if not mem_dc:
            raise RuntimeError("無法建立背景擷取記憶體裝置")

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = win_w
        bmi.bmiHeader.biHeight = -win_h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = _BI_RGB

        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(
            mem_dc,
            ctypes.pointer(bmi),
            _DIB_RGB_COLORS,
            ctypes.pointer(bits_ptr),
            None,
            0,
        )
        if not hbmp or not bits_ptr.value:
            raise RuntimeError("無法建立背景擷取點陣圖")

        old_obj = gdi32.SelectObject(mem_dc, hbmp)
        if not old_obj:
            raise RuntimeError("無法選取背景擷取點陣圖")

        if not user32.PrintWindow(hwnd, mem_dc, _PW_RENDERFULLCONTENT):
            if not user32.PrintWindow(hwnd, mem_dc, 0):
                raise RuntimeError(
                    "無法擷取背景視窗畫面（目標視窗可能不支援背景繪製）"
                )

        buf_size = win_w * win_h * 4
        raw = (ctypes.c_ubyte * buf_size).from_address(bits_ptr.value)
        bgra = np.ctypeslib.as_array(raw).reshape((win_h, win_w, 4))
        # 先複製成獨立 BGR 陣列（即使 1x1 也不得與 DIB 共用記憶體），再由 finally 釋放 GDI。
        return np.ascontiguousarray(bgra[:, :, :3].copy())
    finally:
        if old_obj and mem_dc:
            gdi32.SelectObject(mem_dc, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        if src_dc:
            user32.ReleaseDC(hwnd, src_dc)


class Win32WindowScreenCapture(ScreenCapture):
    """透過 Win32 PrintWindow 直接擷取背景視窗的 BGR numpy 影像。"""

    def __init__(self, user32=None, gdi32=None):
        self._user32 = user32
        self._gdi32 = gdi32
        self._init_lock = threading.Lock()

    def _win32(self):
        if self._user32 is not None and self._gdi32 is not None:
            return self._user32, self._gdi32
        with self._init_lock:
            if self._user32 is None:
                u32 = ctypes.windll.user32
                _configure_user32(u32)
                self._user32 = u32
            if self._gdi32 is None:
                g32 = ctypes.windll.gdi32
                _configure_gdi32(g32)
                self._gdi32 = g32
            return self._user32, self._gdi32

    @property
    def supports_background_window_capture(self) -> bool:
        return True

    def scale_factor(self) -> float:
        return 1.0

    def capture(self, region: Rect) -> np.ndarray:
        del region
        raise RuntimeError("背景截圖模式必須指定目標視窗")

    def capture_window(
        self,
        window: WindowInfo,
        region: tuple[int, int, int, int] | list[int] | None = None,
    ) -> np.ndarray:
        if window is None:
            raise RuntimeError("背景截圖模式必須指定目標視窗")
        hwnd = _extract_hwnd(window)
        user32, gdi32 = self._win32()

        if not user32.IsWindow(hwnd):
            raise RuntimeError("目標視窗已關閉")
        if user32.IsIconic(hwnd):
            raise RuntimeError(
                "目標視窗已最小化，背景模式無法擷取畫面，請還原視窗（可置於其他視窗後方）"
            )

        rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.pointer(rect)):
            raise RuntimeError("無法取得目標視窗尺寸")
        win_w = int(rect.right - rect.left)
        win_h = int(rect.bottom - rect.top)
        if win_w <= 0 or win_h <= 0:
            raise RuntimeError("目標視窗尺寸無效，無法進行背景擷取")

        crop = _parse_region(region)
        bgr = _capture_window_bgr(user32, gdi32, hwnd, win_w, win_h)
        if crop is not None:
            return _crop_region(bgr, crop, win_w, win_h)
        return bgr
