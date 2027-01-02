"""Background RONA template watcher; never sends input itself."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import time

from keyboard_executor.core.rona_solver import DEFAULT_RONA_THRESHOLD, detect_rona
from keyboard_executor.core.sequence_watcher import SequenceSnapshot, capture_region, geometry

logger = logging.getLogger(__name__)
_INTERVAL_SEC = 0.5
_MAX_HIT_AGE_SEC = 2.0
_COOLDOWN_SEC = 3.0


@dataclass(frozen=True)
class RonaHit:
    serial: int
    question: str
    question_label: str
    answer_label: str
    answer_x: int
    answer_y: int
    question_confidence: float
    answer_confidence: float
    window_geometry: tuple[int, int, int, int]
    captured_at: float


class RonaWatcher:
    def __init__(self, platform, config, stop_event, on_progress=None, *,
                 clock=time.monotonic, detector=detect_rona):
        self._platform, self._config = platform, config
        self._stop, self._progress, self._clock = stop_event, on_progress, clock
        self._detector = detector
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self.requested = threading.Event()
        self._window = None
        self._hit: RonaHit | None = None
        self._serial = 0
        self._next_capture = 0.0
        self._last_clicked: tuple[str, float] | None = None
        self._wait_absence = False
        self._generation = 0
        self._last_error = None

    def _notify(self, text):
        message = f"自動測謊：{text}"
        logger.info(message)
        if self._progress:
            try:
                self._progress({"kind": "notify", "message": message})
            except Exception:
                logger.exception("自動測謊日誌回呼失敗")

    def _aborted(self):
        return self._closed.is_set() or self._stop.is_set()

    def start(self, win):
        with self._lock:
            if self._window is not None or self._aborted():
                return
            self._window = win
        threading.Thread(target=self._supervise, name="rona-watch", daemon=True).start()
        logger.info("自動測謊：RONA 模板監看已啟動（每 %.1f 秒，門檻 %.2f）",
                    _INTERVAL_SEC, DEFAULT_RONA_THRESHOLD)

    def close(self):
        self._closed.set()
        with self._lock:
            self.requested.clear()
            self._hit = None

    def fail(self, reason):
        self.requested.clear()
        self._notify(reason)
        self._stop.set()

    def require_input_release(self):
        pass

    def _supervise(self):
        while not self._aborted():
            try:
                self.tick()
            except Exception:
                logger.exception("自動測謊 RONA 監看未預期錯誤")
            self._closed.wait(.05)

    def tick(self):
        now = self._clock()
        with self._lock:
            if self._aborted() or self._window is None or self.requested.is_set():
                return
            if now < self._next_capture:
                return
            self._next_capture = now + _INTERVAL_SEC
            win = self._window
            gen = self._generation
        fresh = self._platform.window_manager.refresh(win)
        if fresh is None or fresh.width <= 0 or fresh.height <= 0:
            return
        try:
            if self._platform.window_manager.is_minimized(fresh):
                return
            image = capture_region(self._platform, win, (0, 0, fresh.width, fresh.height))
            after = self._platform.window_manager.refresh(win)
        except Exception as exc:
            self._report_error(str(exc))
            return
        if image is None or after is None or geometry(after) != geometry(fresh):
            return
        try:
            match = self._detector(image, DEFAULT_RONA_THRESHOLD)
        except Exception as exc:
            self._report_error(f"模板比對失敗：{exc}")
            return
        self._last_error = None
        notify = None
        with self._lock:
            if self._aborted() or gen != self._generation or self.requested.is_set():
                return
            now = self._clock()
            if match is None:
                if self._wait_absence:
                    self._wait_absence = False
                self._hit = None
                return
            if self._wait_absence and self._last_clicked and self._last_clicked[0] == match.question:
                return
            if self._last_clicked and self._last_clicked[0] == match.question and now - self._last_clicked[1] < _COOLDOWN_SEC:
                return
            self._wait_absence = False
            self._serial += 1
            self._hit = RonaHit(self._serial, match.question, match.question_label,
                                match.answer_label, match.answer_x, match.answer_y,
                                match.question_confidence, match.answer_confidence,
                                geometry(fresh), now)
            self.requested.set()
            notify = (f"偵測到 RONA 測謊題目「{match.question_label}」→ 準備點擊"
                      f"「{match.answer_label}」（{match.question_confidence:.2f}／"
                      f"{match.answer_confidence:.2f}）")
        if notify:
            self._notify(notify)

    def _report_error(self, detail):
        with self._lock:
            if self._last_error == detail:
                return
            self._last_error = detail
        self._notify(detail)

    def snapshot(self):
        with self._lock:
            if self._hit is not None:
                hit = self._hit
                return SequenceSnapshot(self._serial, "READY", hit.answer_label,
                                        hit.captured_at + 5.0, None, hit.window_geometry)
            return SequenceSnapshot(None, "WATCHING", None, None, None)

    def acknowledge_pause(self, round_id):
        with self._lock:
            return (not self._aborted() and self._hit is not None
                    and round_id == self._serial)

    def resume_allowed(self, round_id, deadline):
        with self._lock:
            return not self._aborted() and round_id == self._serial

    def take_hit(self, now):
        with self._lock:
            if self._aborted() or self._hit is None:
                return None
            if now - self._hit.captured_at > _MAX_HIT_AGE_SEC:
                self._hit = None
                self.requested.clear()
                return None
            return self._hit

    def discard(self, hit, reason):
        with self._lock:
            if self._hit is not None and self._hit.serial == hit.serial:
                self._hit = None
                self.requested.clear()
        self._notify(f"未點擊：{reason}")

    def mark_clicked(self, hit):
        with self._lock:
            if self._hit is not None and self._hit.serial == hit.serial:
                self._hit = None
            self.requested.clear()
            self._last_clicked = (hit.question, self._clock())
            self._wait_absence = True
        self._notify(f"已自動點擊 RONA 答案「{hit.answer_label}」")

    def rearm(self, round_id):
        with self._lock:
            self._generation += 1
            self._hit = None
            self.requested.clear()
            self._next_capture = self._clock() + _INTERVAL_SEC
