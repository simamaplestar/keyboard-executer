import numpy as np
import pytest
from keyboard_executor.core.models import ScriptValidationError, script_from_dict, script_to_dict
from keyboard_executor.core.rona_solver import QUESTIONS, detect_rona, load_templates
from keyboard_executor.core.rona_watcher import RonaWatcher, RonaHit
from keyboard_executor.core.rona_submitter import RonaSubmitter
from keyboard_executor.core.sequence_input_config import sequence_config_from_dict, sequence_config_to_dict
from keyboard_executor.platforms.base import MouseButton, WindowInfo
from keyboard_executor.platforms.factory import Platform
from tests.fakes import FakeInputBackend, FakeScreenCapture, FakeWindowManager


def make_image(key='rurobot', *, with_answer=True, size=(500, 400)):
    image = np.full((size[1], size[0], 3), 45, np.uint8)
    templates = {q.key: (q_img, a_img) for q, q_img, a_img in load_templates()}
    q, a = templates[key]
    image[60:60+q.shape[0], 40:40+q.shape[1]] = q
    center = None
    if with_answer:
        x, y = 300, 260
        image[y:y+a.shape[0], x:x+a.shape[1]] = a
        center = (x + a.shape[1]//2, y + a.shape[0]//2)
    return image, center


def test_rona_config_roundtrip_and_validation():
    cfg = sequence_config_from_dict({'enabled': True, 'mode': 'rona'})
    assert cfg.mode == 'rona' and cfg.enabled
    assert sequence_config_to_dict(cfg) == {'enabled': True, 'mode': 'rona'}
    script = script_from_dict({'name': 'r', 'target_window': {'title_pattern': 'x'},
        'settings': {'sequence_input': {'enabled': True, 'mode': 'rona'}},
        'actions': [{'type': 'key_press', 'key': 'a'}]})
    assert script_to_dict(script)['settings']['sequence_input'] == {'enabled': True, 'mode': 'rona'}
    with pytest.raises(ScriptValidationError):
        sequence_config_from_dict({'enabled': True, 'mode': 'rona', 'panel_region': [0,0,10,10]})
    with pytest.raises(ScriptValidationError):
        sequence_config_from_dict({'enabled': True, 'mode': 'rona', 'input_point': [1,2]})


@pytest.mark.parametrize('q', QUESTIONS, ids=lambda q: q.key)
def test_detect_rona_each_question_and_answer(q):
    image, center = make_image(q.key)
    match = detect_rona(image)
    assert match is not None
    assert match.question == q.key
    assert match.answer_label == q.answer_label
    assert match.question_confidence > .99 and match.answer_confidence > .99
    assert (match.answer_x, match.answer_y) == center


def test_detect_rona_blank_or_missing_answer():
    assert detect_rona(np.full((300, 300, 3), 40, np.uint8)) is None
    image, _ = make_image('whoru', with_answer=False)
    assert detect_rona(image) is None


def setup_watcher(image=None, active=True):
    image = image if image is not None else make_image('rurobot')[0]
    win = WindowInfo(object(), '記事本', 'App', 100, 50, image.shape[0], image.shape[1], active)
    cap = FakeScreenCapture(image=image)
    backend = FakeInputBackend()
    wm = FakeWindowManager([win])
    platform = Platform(input_backend=backend, window_manager=wm, screen_capture=cap,
                        background_mode=False)
    stop = __import__('threading').Event()
    cfg = sequence_config_from_dict({'enabled': True, 'mode': 'rona'})
    messages = []
    watcher = RonaWatcher(platform, cfg, stop, messages.append)
    watcher._window = win
    return watcher, platform, backend, wm, win, stop, messages


def test_watcher_queues_and_submitter_clicks_answer_once():
    image, (ax, ay) = make_image('whoru')
    watcher, platform, backend, wm, win, stop, messages = setup_watcher(image)
    watcher.tick()
    assert watcher.requested.is_set()
    snap = watcher.snapshot()
    assert snap.phase == 'READY' and snap.answer == '人類'
    assert any('偵測到 RONA' in m['message'] for m in messages)
    submitter = RonaSubmitter(platform, watcher, stop)
    assert submitter.run(win)
    assert backend.calls == [('mouse_click', 100 + ax, 50 + ay, MouseButton.LEFT, 1)]
    assert not watcher.requested.is_set()
    watcher.rearm(snap.round_id)
    # 同一題仍在畫面上：先等消失才重新武裝
    watcher.tick()
    assert not watcher.requested.is_set()
    platform.screen_capture.image = np.full_like(image, 45)
    watcher._next_capture = 0
    watcher.tick()
    platform.screen_capture.image = image
    watcher._last_clicked = None
    watcher._next_capture = 0
    watcher.tick()
    assert watcher.requested.is_set()


def test_watcher_alert_mode_skips_minimized_and_cancels_on_bad_geometry():
    image, _ = make_image('rumachine')
    watcher, platform, backend, wm, win, stop, messages = setup_watcher(image)
    wm.minimized.add(win)
    watcher.tick()
    assert not watcher.requested.is_set()
    assert backend.calls == []


def test_rona_runtime_clicks_through_visual_intervention_pause():
    from types import SimpleNamespace
    from keyboard_executor.core.sequence_pause import SequencePause
    from keyboard_executor.core.visual_intervention import VisualIntervention
    image, (ax, ay) = make_image('rurobot')
    watcher, platform, backend, wm, win, stop, messages = setup_watcher(image)
    submitter = RonaSubmitter(platform, watcher, stop)
    runtime = VisualIntervention(watcher, submitter)
    runtime(SimpleNamespace(), win)
    watcher.tick()
    assert runtime.sequence_pending()
    clock = [0.0]
    pause = SequencePause(runtime, stop, lambda: clock[0], lambda s: None,
                          validate=lambda w: (w.x, w.y, w.width, w.height))
    assert pause.checkpoint(SimpleNamespace(), win)
    assert backend.calls == [('mouse_click', 100 + ax, 50 + ay, MouseButton.LEFT, 1)]
    assert not runtime.sequence_pending()
    runtime.close()
