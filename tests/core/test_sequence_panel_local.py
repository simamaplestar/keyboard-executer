import threading
from types import SimpleNamespace
import numpy as np
import pytest
from keyboard_executor.core.sequence_panel_vision import recognize_local_char
from keyboard_executor.core.sequence_submitter import SequenceSubmitter
from keyboard_executor.platforms.base import TextBox
from tests.core.test_sequence_panel import reading
from tests.core.test_sequence_panel_helpers import make_panel_watcher, step, settle, PROMPT, ABSENT
from tests.core.test_sequence_watcher import eventually
from tests.fakes import FakeInputBackend


def test_local_char_accepts_center_glyph_and_rejects_corner_digit():
    crop = np.full((120, 120, 3), 255, np.uint8)
    good = [TextBox('a', 45, 45, 30, 30, .95)]
    assert recognize_local_char(crop, lambda _: good) == ('A', .95)
    corner = [TextBox('1', 2, 2, 12, 12, .99)]
    assert recognize_local_char(crop, lambda _: corner) is None
    low = [TextBox('A', 45, 45, 30, 30, .80)]
    assert recognize_local_char(crop, lambda _: low) is None
    multi = [TextBox('AB', 30, 30, 50, 30, .99)]
    assert recognize_local_char(crop, lambda _: multi) is None


def test_local_char_preprocess_fallback_variant():
    crop = np.full((100, 100, 3), (40, 220, 40), np.uint8)  # 彩色干擾背景
    calls = []
    def recognize(image):
        calls.append(image)
        if len(calls) == 1:
            return []
        return [TextBox('R', 35, 35, 30, 30, .93)]
    assert recognize_local_char(crop, recognize) == ('R', .93)
    assert len(calls) >= 2


def test_local_ocr_char_locks_without_ai_char_call():
    calls = []
    from keyboard_executor.core.sequence_panel_vision import PanelVision
    def vision(image, _recognize):
        sid = int(image[0, 0, 0]) if image.size else 0
        return PanelVision(index=(sid-1) % 3 + 1, input_box=(100, 600, 600, 750),
                           confirm_box=(650, 600, 900, 750), crop=image)
    def local_char(crop, _recognize):
        v = int(crop[0, 0, 0])
        # 影像第一像素 = 幀編號 1..3 循環；字元與編號對應 1→A、2→B、3→C
        return ([('A', .96), ('B', .96), ('C', .96)][(v - 1) % 3])
    def recognize(samples, **kwargs):
        calls.extend(samples)
        return []
    w, p, win, now, stop, _ = make_panel_watcher(PROMPT, SimpleNamespace(recognize=recognize))
    w._vision = vision
    w._local_char = local_char
    try:
        w.start(win)
        settle(w, lambda: bool(p.ocr_engine.calls) and not w._ocr_busy)
        for t in range(1, 8):
            step(w, p, now, t)
            settle(w, lambda: not w._ai_running and not w._ai_pending)
        assert all(s.sample_id in (1, 2, 3) for s in calls), '本機高信心字元不應再送 AI 字元辨識'
        assert w.snapshot().phase == 'READY'
        assert w.snapshot().answer == 'ABC'
    finally:
        stop.set(); w.close()


def test_local_ocr_missing_falls_back_to_ai():
    calls = []
    def recognize(samples, **kwargs):
        calls.extend(samples)
        return [reading(s.sample_id, 1, 'ABC'[(s.sample_id-2) % 3]) for s in samples]
    w, p, win, now, stop, _ = make_panel_watcher(PROMPT, SimpleNamespace(recognize=recognize))
    w._local_char = lambda crop, _r: None
    try:
        w.start(win)
        settle(w, lambda: bool(p.ocr_engine.calls) and not w._ocr_busy)
        for t in range(1, 6):
            step(w, p, now, t)
            settle(w, lambda: len(calls) >= t and not w._ai_running)
        assert len(calls) >= 1
    finally:
        stop.set(); w.close()


def test_wrong_answer_retries_once_with_ai_backup():
    from keyboard_executor.core.ai.sequence_char_recognizer import CharReading
    chars_by_frame = {}
    def local_char(crop, _recognize):
        v = int(crop[0, 0, 0])
        # 第 1..3 幀三張圖，依序 A/B/C；第 4 輪重複
        return [('A', .96), ('B', .96), ('C', .96)][(v - 1) % 3]
    backup_calls = []
    def recognize(samples, should_abort=None, **kwargs):
        backup_calls.extend(samples)
        # 備援答案改為 X/Y/Z（sample_id 為 index 1/2/3）
        return [CharReading(s.sample_id, 'XYZ'[s.sample_id - 1]) for s in samples]
    def vision(image, _recognize):
        from keyboard_executor.core.sequence_panel_vision import PanelVision
        sid = int(image[0, 0, 0]) if image.size else 0
        return PanelVision(index=(sid-1) % 3 + 1, input_box=(100, 600, 600, 750),
                           confirm_box=(650, 600, 900, 750), crop=image)
    w, p, win, now, stop, _ = make_panel_watcher(PROMPT, SimpleNamespace(recognize=recognize))
    w._vision = vision
    w._local_char = local_char
    backend = p.input_backend = FakeInputBackend()
    sub = SequenceSubmitter(p, w._config, w, stop, clock=lambda: now[0], target_provider=w.submission_target)
    result, worker = [], None
    try:
        w.start(win)
        settle(w, lambda: bool(p.ocr_engine.calls) and not w._ocr_busy)
        for t in range(1, 7):
            step(w, p, now, t)
            settle(w, lambda: not w._ai_running and not w._ai_pending)
        assert w.snapshot().phase == 'READY'
        eventually(lambda: w._backup_answer is not None)
        assert w._backup_answer == 'XYZ'
        worker = threading.Thread(target=lambda: result.append(sub.run(win)))
        worker.start()
        import time as _time
        def pump(seconds, until):
            deadline = _time.monotonic() + seconds
            while _time.monotonic() < deadline:
                now[0] += 0.1
                w.tick()
                _time.sleep(.01)
                if until():
                    return True
            return False
        assert pump(4.0, lambda: any(c[0] == 'mouse_click' for c in backend.calls)
                    and any(c[0] == 'type_text' for c in backend.calls))
        assert pump(4.0, lambda: len([c for c in backend.calls if c[0] == 'mouse_click']) >= 2)
        p.ocr_engine._boxes = PROMPT
        assert pump(6.0, lambda: w._retry_count >= 1 and
                    ''.join(c[1] for c in backend.calls if c[0] == 'type_text').endswith('XYZ'))
        p.ocr_engine._boxes = ABSENT
        assert pump(6.0, lambda: bool(result))
        worker.join(2)
        assert result == [True]
        assert ''.join(c[1] for c in backend.calls if c[0] == 'type_text') == 'ABCXYZ'
        assert len([c for c in backend.calls if c[0] == 'mouse_click']) == 4  # 兩次：輸入框+確認
    finally:
        stop.set(); w.close()
        if worker: worker.join(2)
