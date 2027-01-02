"""Click a queued RONA answer on the player thread."""
from __future__ import annotations

import time

from keyboard_executor.core.geometry import Point, to_absolute
from keyboard_executor.core.sequence_watcher import geometry
from keyboard_executor.platforms.base import MouseButton


class RonaSubmitter:
    def __init__(self, platform, watcher, stop_event, *, clock=time.monotonic):
        self._platform, self._watcher = platform, watcher
        self._stop, self._clock = stop_event, clock

    def _background(self):
        return bool(getattr(self._platform, "background_mode", False))

    def run(self, win) -> bool:
        if self._stop.is_set():
            return False
        hit = self._watcher.take_hit(self._clock())
        if hit is None:
            return True
        wm = self._platform.window_manager
        fresh = wm.refresh(win)
        if fresh is None or wm.is_minimized(fresh):
            self._watcher.discard(hit, "目標視窗已關閉或最小化")
            return True
        if geometry(fresh) != hit.window_geometry:
            self._watcher.discard(hit, "視窗已移動，等待下一張畫面重新定位")
            return True
        if not self._background() and not fresh.is_active:
            if not wm.activate(fresh):
                self._watcher.discard(hit, "無法將目標視窗切回前景")
                return True
            fresh = wm.refresh(win)
            if fresh is None or not fresh.is_active or geometry(fresh) != hit.window_geometry:
                self._watcher.discard(hit, "目標視窗狀態改變")
                return True
        cap = self._platform.screen_capture
        scale = cap.scale_factor() if callable(getattr(cap, "scale_factor", None)) else 1.0
        rx = round(hit.answer_x / scale)
        ry = round(hit.answer_y / scale)
        if not (0 <= rx < fresh.width and 0 <= ry < fresh.height):
            self._watcher.discard(hit, "答案位置超出目標視窗")
            return True
        point = to_absolute(Point(fresh.x, fresh.y), Point(rx, ry))
        expected = geometry(fresh)
        backend = self._platform.input_backend

        def check():
            if self._stop.is_set():
                raise RuntimeError("已停止")
            current = wm.refresh(win)
            if current is None or geometry(current) != expected:
                raise RuntimeError("目標視窗已移動或關閉")
            if self._background():
                if wm.is_minimized(current):
                    raise RuntimeError("目標視窗已最小化")
            elif not current.is_active:
                raise RuntimeError("目標視窗已失去焦點")

        try:
            backend.set_target_window(fresh)
            backend.mouse_click_checked(point.x, point.y, MouseButton.LEFT, 1, check=check)
        except Exception as exc:
            self._watcher.discard(hit, f"自動點擊失敗：{exc}")
            return False
        self._watcher.mark_clicked(hit)
        return True
