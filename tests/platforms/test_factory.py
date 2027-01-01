import sys

import pytest

from keyboard_executor.platforms.factory import Platform, get_platform


@pytest.mark.parametrize("options", [
    {"game_input_mode": True}, {"window_message_mode": True}, {"scan_pulse_mode": True},
])
def test_windows_script_uses_standard_backend_on_mac(options, caplog):
    from keyboard_executor.platforms.common.input_pynput import PynputInputBackend
    from unittest.mock import patch

    with patch("keyboard_executor.platforms.common.input_pynput.KeyboardController"), \
         patch("keyboard_executor.platforms.common.input_pynput.MouseController"):
        platform = get_platform(_sys_platform="darwin", **options)
    assert isinstance(platform.input_backend, PynputInputBackend)
    assert "macOS" in caplog.text


def test_unsupported_platform_raises():
    with pytest.raises(RuntimeError, match="不支援的平台"):
        get_platform(_sys_platform="linux")


@pytest.mark.skipif(sys.platform != "darwin", reason="僅在 macOS 驗證")
def test_darwin_returns_pynput_and_pywinctl():
    from keyboard_executor.platforms.common.input_pynput import PynputInputBackend
    from keyboard_executor.platforms.common.window_pywinctl import PywinctlWindowManager

    platform = get_platform()
    assert isinstance(platform, Platform)
    assert isinstance(platform.input_backend, PynputInputBackend)
    assert isinstance(platform.window_manager, PywinctlWindowManager)


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_returns_win32_backend():
    from keyboard_executor.platforms.win32.input import Win32InputBackend

    platform = get_platform()
    assert isinstance(platform.input_backend, Win32InputBackend)


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_window_message_mode_reaches_backend():
    platform = get_platform(window_message_mode=True)
    assert platform.input_backend._window_message_mode is True


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_scan_pulse_mode_reaches_backend():
    platform = get_platform(scan_pulse_mode=True)
    assert platform.input_backend._scan_pulse_mode is True


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_wires_rapid_ocr_engine():
    from keyboard_executor.platforms.common.ocr_rapid import RapidOcrEngine

    platform = get_platform()
    assert isinstance(platform.ocr_engine, RapidOcrEngine)
    assert isinstance(get_platform(ocr_lang='en').ocr_engine, RapidOcrEngine)


@pytest.mark.skipif(sys.platform != "darwin", reason="僅在 macOS 驗證")
def test_darwin_wires_screen_capture():
    from keyboard_executor.platforms.common.capture_mss import MssScreenCapture

    platform = get_platform()
    assert isinstance(platform.screen_capture, MssScreenCapture)


@pytest.mark.skipif(sys.platform != "darwin", reason="僅在 macOS 驗證")
def test_darwin_wires_ocr_engine():
    from keyboard_executor.platforms.common.ocr_rapid import RapidOcrEngine

    platform = get_platform()
    assert isinstance(platform.ocr_engine, RapidOcrEngine)


@pytest.mark.skipif(sys.platform != "darwin", reason="僅在 macOS 驗證")
def test_darwin_legacy_language_does_not_select_another_model():
    from keyboard_executor.platforms.common.ocr_rapid import RapidOcrEngine
    platform = get_platform(ocr_lang='japan')
    assert isinstance(platform.ocr_engine, RapidOcrEngine)
    assert platform.ocr_engine._engine is None


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_wires_force_foreground_into_window_manager():
    from keyboard_executor.platforms.win32.foreground import force_foreground
    platform = get_platform()
    assert platform.window_manager._force_foreground is force_foreground


def test_darwin_background_mode_raises_runtime_error():
    with pytest.raises(RuntimeError, match="Windows"):
        get_platform(background_mode=True, _sys_platform="darwin")


@pytest.mark.parametrize("other", ["game_input_mode", "window_message_mode", "scan_pulse_mode"])
def test_factory_rejects_mutually_exclusive_background_mode(other):
    with pytest.raises(ValueError, match="不能同時"):
        get_platform(background_mode=True, _sys_platform="win32", **{other: True})


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_background_mode_wires_backend_and_window_capture():
    from keyboard_executor.platforms.win32.capture import Win32WindowScreenCapture

    platform = get_platform(background_mode=True)
    assert platform.background_mode is True
    assert platform.input_backend._background_mode is True
    assert isinstance(platform.screen_capture, Win32WindowScreenCapture)


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_foreground_keeps_mss_screen_capture():
    from keyboard_executor.platforms.common.capture_mss import MssScreenCapture

    platform = get_platform()
    assert platform.background_mode is False
    assert isinstance(platform.screen_capture, MssScreenCapture)


def test_win32_factory_background_and_foreground_wiring_cross_platform(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from keyboard_executor.platforms.common.capture_mss import MssScreenCapture
    from keyboard_executor.platforms.win32.capture import Win32WindowScreenCapture
    from keyboard_executor.platforms.win32.input import Win32InputBackend

    fn_names = (
        "GetForegroundWindow", "MapVirtualKeyW", "VkKeyScanW", "PostMessageW",
        "IsWindow", "IsIconic", "IsWindowVisible", "IsWindowEnabled",
        "ScreenToClient", "ChildWindowFromPointEx", "GetClassNameW", "EnumChildWindows",
    )
    fake_u32 = SimpleNamespace(**{name: SimpleNamespace() for name in fn_names})
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_u32), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *args: ("WNDENUMPROC", args), raising=False)
    monkeypatch.setattr(
        "keyboard_executor.platforms.common.window_pywinctl.PywinctlWindowManager",
        lambda force_foreground=None: SimpleNamespace(force_foreground=force_foreground),
    )
    monkeypatch.setattr("keyboard_executor.platforms.common.input_pynput.KeyboardController", lambda: object())
    monkeypatch.setattr("keyboard_executor.platforms.common.input_pynput.MouseController", lambda: object())

    bg_plat = get_platform(background_mode=True, _sys_platform="win32")
    assert bg_plat.background_mode is True
    assert isinstance(bg_plat.input_backend, Win32InputBackend)
    assert bg_plat.input_backend._background_mode is True
    assert isinstance(bg_plat.screen_capture, Win32WindowScreenCapture)

    fg_plat = get_platform(background_mode=False, _sys_platform="win32")
    assert fg_plat.background_mode is False
    assert isinstance(fg_plat.input_backend, Win32InputBackend)
    assert fg_plat.input_backend._background_mode is False
    assert isinstance(fg_plat.screen_capture, MssScreenCapture)


def test_background_focus_rejects_foreground_and_macos():
    with pytest.raises(ValueError, match="背景"):
        get_platform(background_focus=True, _sys_platform="win32")
    with pytest.raises(RuntimeError, match="Windows"):
        get_platform(background_focus=True, background_mode=True, _sys_platform="darwin")


@pytest.mark.skipif(sys.platform != "win32", reason="僅在 Windows 驗證")
def test_win32_background_focus_preserves_capture_and_avoids_global_input():
    from keyboard_executor.platforms.win32.capture import Win32WindowScreenCapture

    platform = get_platform(background_focus=True, background_mode=True)
    assert platform.background_mode and isinstance(platform.screen_capture, Win32WindowScreenCapture)
    backend = platform.input_backend
    assert backend._background_focus and not backend.requires_foreground
    assert backend._kb is None and backend._mouse is None and backend._pdi is None
