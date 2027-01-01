"""平台工廠：整個程式唯一依 sys.platform 分派的進入點。"""
from __future__ import annotations

import sys
import logging
from dataclasses import dataclass

from keyboard_executor.platforms.base import (
    InputBackend,
    OcrEngine,
    ScreenCapture,
    WindowManager,
)


@dataclass(frozen=True)
class Platform:
    input_backend: InputBackend
    window_manager: WindowManager
    screen_capture: ScreenCapture | None = None
    ocr_engine: OcrEngine | None = None
    background_mode: bool = False


def get_platform(game_input_mode: bool = False, window_message_mode: bool = False,
                 scan_pulse_mode: bool = False,
                 background_mode: bool = False,
                 ocr_lang: str | None = None,
                 _sys_platform: str | None = None, *,
                 background_focus: bool = False) -> Platform:
    # Retain the old argument for settings/callers, not model selection.
    del ocr_lang
    if background_focus and not background_mode:
        raise ValueError("背景相容模式必須搭配背景模式")
    if sum((
        bool(game_input_mode),
        bool(window_message_mode),
        bool(scan_pulse_mode),
        bool(background_mode),
    )) > 1:
        raise ValueError("鍵盤輸入模式不能同時啟用")
    plat = _sys_platform if _sys_platform is not None else sys.platform
    if plat == "win32":
        from keyboard_executor.platforms.common.capture_mss import MssScreenCapture
        from keyboard_executor.platforms.common.ocr_rapid import RapidOcrEngine
        from keyboard_executor.platforms.common.window_pywinctl import PywinctlWindowManager
        from keyboard_executor.platforms.win32.capture import Win32WindowScreenCapture
        from keyboard_executor.platforms.win32.dpi import ensure_dpi_awareness
        from keyboard_executor.platforms.win32.foreground import force_foreground
        from keyboard_executor.platforms.win32.input import Win32InputBackend

        ensure_dpi_awareness()
        screen_capture: ScreenCapture = (
            Win32WindowScreenCapture() if background_mode else MssScreenCapture()
        )
        return Platform(
            input_backend=Win32InputBackend(
                game_input_mode=game_input_mode,
                window_message_mode=window_message_mode,
                scan_pulse_mode=scan_pulse_mode,
                background_mode=background_mode,
                background_focus=background_focus),
            window_manager=PywinctlWindowManager(force_foreground=force_foreground),
            screen_capture=screen_capture,
            ocr_engine=RapidOcrEngine(),
            background_mode=background_mode,
        )
    if plat == "darwin":
        if background_mode:
            raise RuntimeError("背景模式目前僅支援 Windows，無法在 macOS 執行")
        if game_input_mode or window_message_mode or scan_pulse_mode:
            logging.getLogger(__name__).warning(
                "腳本的 Windows 輸入模式不適用 macOS，改用 macOS 標準輸入")
        from keyboard_executor.platforms.common.capture_mss import MssScreenCapture
        from keyboard_executor.platforms.common.input_pynput import PynputInputBackend
        from keyboard_executor.platforms.common.ocr_rapid import RapidOcrEngine
        from keyboard_executor.platforms.common.window_pywinctl import PywinctlWindowManager

        return Platform(
            input_backend=PynputInputBackend(),
            window_manager=PywinctlWindowManager(),
            screen_capture=MssScreenCapture(),
            ocr_engine=RapidOcrEngine(),
        )
    raise RuntimeError(f"不支援的平台: {plat}")
