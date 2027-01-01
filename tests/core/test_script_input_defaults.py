"""Windows 腳本的預設模式、舊檔讀取與使用者明確選項。"""
import json
import sys
from types import SimpleNamespace

import pytest

from keyboard_executor.app.recorder_session import script_from_recording
from keyboard_executor.app.run_controller import RunController
from keyboard_executor.app.script_editor_model import ScriptEditorModel
from keyboard_executor.core.ai.script_gen import script_from_proposal
from keyboard_executor.core.models import script_from_dict, script_to_dict
from keyboard_executor.storage.scripts import ScriptStorage


def sample(**fields):
    return {
        "name": "測試",
        "target_window": {"title_pattern": "記事本"},
        "actions": [{"type": "key_press", "key": "a"}],
        **fields,
    }


@pytest.mark.parametrize("fields", [
    {}, {"settings": {}}, {"settings": {"hotkey": "f8", "repeat": 3}},
    {"settings": {"background_mode": True}},
    {"settings": {"background_mode": True, "game_input_mode": False,
                  "scan_pulse_mode": False, "window_message_mode": False}},
])
def test_windows_load_uses_focus_without_rewriting_legacy_file(tmp_path, monkeypatch, fields):
    monkeypatch.setattr(sys, "platform", "win32")
    storage = ScriptStorage(tmp_path)
    raw = json.dumps(sample(**fields)).encode()
    path = storage.path_for("測試")
    path.write_bytes(raw)
    script = storage.load("測試")
    assert ScriptEditorModel(script).input_mode == "background_focus"
    assert script.settings.background_mode and not script.settings.game_input_mode
    job = RunController(storage, None).build_job("測試")
    assert job.background_mode and job.background_focus
    assert path.read_bytes() == raw
    assert script.settings.hotkey == fields.get("settings", {}).get("hotkey", "")
    assert script.settings.repeat == fields.get("settings", {}).get("repeat", 1)


@pytest.mark.parametrize("settings, mode", [
    ({"game_input_mode": False}, "normal"),
    ({"game_input_mode": True}, "game"),
    ({"window_message_mode": True}, "window_message"),
    ({"scan_pulse_mode": True}, "scan_pulse"),
    ({"background_mode": True, "background_focus": False}, "background"),
    ({"background_mode": True, "background_focus": True}, "background_focus"),
])
def test_explicit_mode_survives_edit_and_reload(monkeypatch, settings, mode):
    monkeypatch.setattr(sys, "platform", "win32")
    script = script_from_dict(sample(settings=settings))
    assert ScriptEditorModel(script).input_mode == mode
    saved = script_to_dict(script)
    if mode == "background":
        assert saved["settings"]["background_focus"] is False
    if not script.settings.background_mode:
        assert "background_focus" not in saved["settings"]
    assert ScriptEditorModel(script_from_dict(saved)).input_mode == mode


@pytest.mark.parametrize("platform, expected", [("win32", "background_focus"), ("darwin", "normal")])
def test_editor_recorder_and_ai_agree_on_new_script_mode(monkeypatch, platform, expected):
    monkeypatch.setattr(sys, "platform", platform)
    editor = ScriptEditorModel.new("新增")
    editor.set_target("記事本", "")
    editor.insert(0, sample()["actions"][0])
    generated = script_from_proposal("提案", "記事本", sample()["actions"])
    recorded = script_from_recording("錄製", SimpleNamespace(title="記事本", app_name=""),
                                     generated.actions)
    for script in (editor.to_script(), generated, recorded):
        assert ScriptEditorModel(script).input_mode == expected
        assert script_from_dict(script_to_dict(script)) == script


def test_windows_user_can_turn_focus_off_after_legacy_load(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    storage = ScriptStorage(tmp_path)
    model = ScriptEditorModel(script_from_dict(sample(settings={"background_mode": True})))
    assert model.input_mode == "background_focus"
    model.set_input_mode("background")
    storage.save(model.to_script())
    assert ScriptEditorModel(storage.load("測試")).input_mode == "background"
    assert not RunController(storage, None).build_job("測試").background_focus
