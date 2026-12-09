# Windows Background Window Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Windows-only 5th script input mode (`background_mode`) and opt-in rule `background_capture` using pure Win32 `PostMessageW` and `PrintWindow`, so scripts, visual actions, watch rules, chat auto-reply, and sequence input run against a covered background window without stealing focus or cursor.

**Architecture:** Extend `ScriptSettings` with `background_mode` (mutually exclusive with existing modes) and `Rule` with `background_capture`. Isolate all Win32 `PostMessageW` (keyboard, child-control routing, `WM_CHAR`, mouse/drag/scroll) and `PrintWindow` (`PW_RENDERFULLCONTENT`) calls in `platforms/win32/`, expose `requires_foreground`, `is_minimized`, `supports_background_window_capture`, and `capture_window` on `platforms/base.py`, and gate focus/capture checks across `core/` and `app/` on `platform.background_mode` while keeping all 4 existing foreground modes and `MssScreenCapture` unchanged.

**Tech Stack:** Python 3.11+, stdlib `ctypes` (Win32 `user32`/`gdi32`), `numpy`, `PySide6`, `pytest` (zero new dependencies).

**Spec:** `docs/superpowers/specs/2026-12-09-background-execution-design.md`

## Global Constraints

- Zero new third-party dependencies (`ctypes` stdlib only; no WinRT/COM packages).
- Strict three-layer isolation: all Win32 `ctypes` code stays under `src/keyboard_executor/platforms/win32/`; `core/` and `storage/` have zero OS checks or Qt imports; `app/` stays thin.
- Existing 4 foreground modes (`normal`, `game`, `window_message`, `scan_pulse`), `window_message_mode` foreground checks, `MssScreenCapture` for `background_mode=False`, and legacy JSON files without new fields remain 100% backward-compatible.
- Four script input mode flags (`game_input_mode`, `window_message_mode`, `scan_pulse_mode`, `background_mode`) are mutually exclusive; omitting `game_input_mode` when any other flag is `True` defaults `game_input_mode` to `False`.
- Fail closed everywhere: `background_mode=True` on macOS raises `RuntimeError`; minimized or closed windows abort with clear Traditional Chinese messages; `Win32WindowScreenCapture` never falls back to `mss`; `Win32InputBackend(background_mode=True)` never falls back to `pynput`/`pydirectinput`/`SendInput`.
- All user-facing error messages, UI labels, and log lines are Traditional Chinese.
- Test command: run `pytest` in a Python 3.11+ environment with project `dev` dependencies installed and `QT_QPA_PLATFORM=offscreen` for GUI tests (no real Windows GUI needed for unit tests because Win32 DLLs are injected).

## Review Focus

1. **Negative / multi-monitor signed 16-bit mouse & wheel coordinates in `lParam`**: On monitors left of or above the primary screen, `x`/`y` are negative; naive bit-packing corrupts the high word — pin with negative client/screen coordinate assertions in Task 2.
2. **UTF-16 surrogate pairs (non-BMP emoji) and `\r\n` newlines in `type_text` / `type_text_literal`**: Sending raw `ord()` for non-BMP chars breaks `WM_CHAR`, and naive loops send double Enter for `\r\n` — pin in Task 2.
3. **Held-key and drag cleanup after window minimization or mid-hold `_keyboard_hwnd` change**: Releasing a held key must post `WM_KEYUP` to the exact HWND that received `WM_KEYDOWN` even after a click changes `_keyboard_hwnd` or the window minimizes, and `mouse_drag_checked` must release `BUTTONUP` in `finally` — pin in Task 2.
4. **GDI resource cleanup and returned-buffer ownership on `Win32WindowScreenCapture` error/success paths**: `PrintWindow` failure or empty crop must still restore/delete every GDI handle in `finally`, and mutating the DIB buffer after return must not corrupt the returned BGR array — pin in Task 3.
5. **No foreground leak on nested `run_script` or `Rule.background_capture=True` failure**: A background parent running a non-background sub-script must never call `wm.activate()` (logging a warning instead), and a `background_capture=True` rule on an unsupported platform or failed `PrintWindow` must fail closed without falling back to `mss` — pin in Task 4.

## File Structure

| File | Action | Responsibility |
| --- | --- | --- |
| `src/keyboard_executor/core/models.py` | Modify | `ScriptSettings.background_mode`, 4-way validation, `Rule.background_capture` |
| `src/keyboard_executor/platforms/base.py` | Modify | `InputBackend.requires_foreground`, `WindowManager.is_minimized`, `ScreenCapture.supports_background_window_capture` & `capture_window` |
| `src/keyboard_executor/platforms/common/window_pywinctl.py` | Modify | `PywinctlWindowManager.is_minimized` |
| `src/keyboard_executor/core/vision.py` | Modify | `capture_window_region(cap, window, region=None)` duck-type helper |
| `src/keyboard_executor/platforms/win32/input.py` | Modify | `background_mode` keyboard/child-HWND/`WM_CHAR`/mouse/drag/scroll via `PostMessageW` |
| `src/keyboard_executor/platforms/win32/capture.py` | Create | `Win32WindowScreenCapture` via `PrintWindow(PW_RENDERFULLCONTENT)` + GDI cleanup |
| `src/keyboard_executor/platforms/factory.py` | Modify | `Platform.background_mode`, `get_platform(..., background_mode=False)` |
| `src/keyboard_executor/core/player.py` | Modify | Background acquire/run_script/minimized checks & `capture_window_region` |
| `src/keyboard_executor/core/rule_engine.py` | Modify | Per-rule `background_capture` & per-script `platform_factory` for `run_script` |
| `src/keyboard_executor/core/chat_reply.py` | Modify | Background `_window_ready`, no-activate paths, `capture_window_region` |
| `src/keyboard_executor/core/sequence_watcher.py` | Modify | Minimized check, `capture_window_region`, background `VERIFYING`/resume checks |
| `src/keyboard_executor/core/sequence_panel_watcher.py` | Modify | Background `VERIFYING`/`_can_resume` checks |
| `src/keyboard_executor/core/sequence_submitter.py` | Modify | Background no-activate & minimized/geometry checks |
| `src/keyboard_executor/app/script_editor_model.py` | Modify | `"background"` input mode in model |
| `src/keyboard_executor/app/script_editor.py` | Modify | 5th Windows combo item + tooltip; macOS save clears `background_mode` |
| `src/keyboard_executor/app/script_list.py` | Modify | Display background badge in `summary_for_script` |
| `src/keyboard_executor/app/rule_editor_model.py` | Modify | `RuleEditorModel.background_capture` |
| `src/keyboard_executor/app/rule_editor.py` | Modify | Windows `background_capture_check` checkbox |
| `src/keyboard_executor/app/run_controller.py` | Modify | Pass `background_mode`, disable `corner_failsafe` in background mode |
| `src/keyboard_executor/app/watch_controller.py` | Modify | Wire `platform_factory` into `RuleEngine` safely |
| `src/keyboard_executor/cli.py` | Modify | Pass `background_mode`, disable `corner_failsafe` in background `play`, wire `platform_factory` in `run_watch` |
| `README.md`, `docs/usage-guide.md`, `src/keyboard_executor/core/ai/manual.py` | Modify | Document 5th mode, limitations, and update AI manual/boundary |

---

### Task 1: Script & Rule Models + Platform Base Contracts

**Files:**
- Modify: `src/keyboard_executor/core/models.py:592-741,769-917`
- Modify: `src/keyboard_executor/platforms/base.py:71-210`
- Modify: `src/keyboard_executor/platforms/common/window_pywinctl.py:86-95`
- Modify: `src/keyboard_executor/core/vision.py:96-101`
- Modify: `tests/fakes.py:65-135`
- Create: `tests/core/test_models_background.py`
- Modify: `tests/platforms/test_base.py`
- Modify: `tests/platforms/test_window_pywinctl.py`

**Interfaces:**
- Consumes: Existing `ScriptSettings`, `Rule`, `InputBackend`, `WindowManager`, `ScreenCapture`, `WindowInfo`, `Rect`.
- Produces:
  - `ScriptSettings.background_mode: bool = False`
  - `Rule.background_capture: bool = False`
  - `InputBackend.requires_foreground -> bool` (property, default `True`)
  - `WindowManager.is_minimized(self, window: WindowInfo) -> bool` (default `False`)
  - `ScreenCapture.supports_background_window_capture -> bool` (property, default `False`)
  - `ScreenCapture.capture_window(self, window: WindowInfo, region: tuple[int, int, int, int] | list[int] | None = None) -> Any`
  - `keyboard_executor.core.vision.capture_window_region(cap, window: WindowInfo, region=None) -> Any`
  - `FakeWindowManager.minimized: set` / `is_minimized`, `FakeScreenCapture.supports_background_window_capture` & `window_captures: list`

- [ ] **Step 1: Write failing tests for models, base contracts, `PywinctlWindowManager.is_minimized`, and `capture_window_region`**

Create `tests/core/test_models_background.py`:
```python
import numpy as np
import pytest

from keyboard_executor.core.geometry import Rect
from keyboard_executor.core.models import (
    ScriptValidationError, rule_from_dict, rule_to_dict, script_from_dict, script_to_dict,
)
from keyboard_executor.core.vision import capture_window_region
from keyboard_executor.platforms.base import WindowInfo


def _base_script(settings=None):
    data = {
        "name": "背景測試",
        "target_window": {"title_pattern": "記事本"},
        "actions": [{"type": "key_press", "key": "a"}],
    }
    if settings is not None:
        data["settings"] = settings
    return data


def _base_rule(**extra):
    return {
        "name": "背景規則",
        "target_window": {"title_pattern": "遊戲"},
        "condition": {"type": "text", "pattern": "斷線"},
        "triggers": [{"type": "notify", "message": "hi"}],
        **extra,
    }


def test_script_background_mode_defaults_false_and_round_trips():
    s = script_from_dict(_base_script())
    assert s.settings.background_mode is False
    assert script_to_dict(s)["settings"]["background_mode"] is False


def test_script_background_mode_omitting_game_mode_disables_game_mode():
    s = script_from_dict(_base_script({"background_mode": True}))
    assert s.settings.background_mode is True
    assert s.settings.game_input_mode is False
    assert script_to_dict(s)["settings"]["background_mode"] is True


@pytest.mark.parametrize("other", ["game_input_mode", "window_message_mode", "scan_pulse_mode"])
def test_script_background_mode_mutually_exclusive(other):
    with pytest.raises(ScriptValidationError, match="不能同時"):
        script_from_dict(_base_script({"background_mode": True, other: True}))


def test_script_background_mode_rejects_non_bool():
    with pytest.raises(ScriptValidationError, match="background_mode"):
        script_from_dict(_base_script({"background_mode": "yes"}))


def test_rule_background_capture_defaults_false_and_round_trips():
    r_default = rule_from_dict(_base_rule())
    assert r_default.background_capture is False
    assert rule_to_dict(r_default)["background_capture"] is False

    r_bg = rule_from_dict(_base_rule(background_capture=True))
    assert r_bg.background_capture is True
    assert rule_to_dict(r_bg)["background_capture"] is True


def test_rule_background_capture_rejects_non_bool():
    with pytest.raises(ScriptValidationError, match="background_capture"):
        rule_from_dict(_base_rule(background_capture=1))


def test_capture_window_region_prefers_capture_window_and_supports_duck_typed_capture():
    win = WindowInfo(handle=1, title="T", app_name="A", x=10, y=20, width=200, height=100, is_active=False)
    img = np.zeros((5, 6, 3), dtype=np.uint8)

    class WithWindowCap:
        def capture_window(self, window, region=None):
            self.seen = (window, region)
            return img

    c1 = WithWindowCap()
    assert capture_window_region(c1, win, [5, 6, 30, 40]) is img
    assert c1.seen == (win, [5, 6, 30, 40])

    class DuckCap:
        def scale_factor(self):
            return 2.0
        def capture(self, rect):
            self.rect = rect
            return img

    c2 = DuckCap()
    assert capture_window_region(c2, win, [5, 6, 30, 40]) is img
    assert c2.rect == Rect(30, 52, 60, 80)
```

Also add tests in `tests/platforms/test_base.py` asserting:
- `FakeInputBackend().requires_foreground is True`
- `FakeWindowManager([]).is_minimized(win) is False`
- `FakeScreenCapture().supports_background_window_capture is False`
- `ScreenCapture.capture_window(win, [5, 6, 30, 40])` delegates to `capture(Rect(...))` scaled by `scale_factor()`.

And add a test in `tests/platforms/test_window_pywinctl.py` asserting `PywinctlWindowManager.is_minimized(win)` returns `True` when `handle.isMinimized` is `True`, `False` when `False`, and `False` when accessing `isMinimized` raises.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/core/test_models_background.py tests/platforms/test_base.py tests/platforms/test_window_pywinctl.py -v`
Expected: FAIL (missing `background_mode`, `background_capture`, `capture_window_region`, `is_minimized`, `capture_window`).

- [ ] **Step 3: Implement model fields, platform base contracts, `PywinctlWindowManager.is_minimized`, `capture_window_region`, and `tests/fakes.py` extensions**

- `src/keyboard_executor/core/models.py`:
  - Add `background_mode: bool = False` to `ScriptSettings`.
  - In `_validate_settings`: add `"background_mode"` to `allowed`; validate `bool` with `"settings.background_mode 必須是布林值"`; update `non_game_mode = window_message or scan_pulse or background`; update `sum((game, window_message, scan_pulse, background)) > 1`; pass `background_mode=background` to `ScriptSettings`; emit `"background_mode": s.background_mode` in `script_to_dict`.
  - Add `background_capture: bool = False` to `Rule`.
  - In `rule_from_dict`: add `"background_capture"` to allowed set; validate `bool` with `"規則欄位 background_capture 必須是布林值"`; pass to `Rule`; emit `"background_capture": rule.background_capture` in `rule_to_dict`.
- `src/keyboard_executor/platforms/base.py`:
  - On `InputBackend`: `@property def requires_foreground(self) -> bool: return True`.
  - On `WindowManager`: `def is_minimized(self, window: WindowInfo) -> bool: del window; return False`.
  - On `ScreenCapture`:
    - `@property def supports_background_window_capture(self) -> bool: return False`.
    - `def capture_window(self, window: WindowInfo, region: tuple[int, int, int, int] | list[int] | None = None) -> Any:` computes `(rx, ry, rw, rh) = (0, 0, window.width, window.height) if region is None else region`, scales by `self.scale_factor()`, and returns `self.capture(Rect(round((window.x + rx) * scale), round((window.y + ry) * scale), round(rw * scale), round(rh * scale)))`.
- `src/keyboard_executor/platforms/common/window_pywinctl.py`:
  - Implement `is_minimized(self, window: WindowInfo) -> bool` returning `bool(getattr(window.handle, "isMinimized", False))` inside `try/except Exception: return False`.
- `src/keyboard_executor/core/vision.py`:
  - Add `capture_window_region(cap, window, region=None)`: calls `cap.capture_window(window, region)` if `callable(getattr(cap, "capture_window", None))`, else computes scaled `Rect` and calls `cap.capture(rect)`.
- `tests/fakes.py`:
  - Add `self.minimized: set = set()` and `is_minimized(self, window)` to `FakeWindowManager` (checking `window in self.minimized or window.handle in self.minimized`).
  - Add `supports_bg: bool = False` parameter, `supports_background_window_capture` property, and `self.window_captures: list[tuple[WindowInfo, object]] = []` tracking inside `capture_window` override on `FakeScreenCapture` (still delegating to `super().capture_window` so `self.captures` also records).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/core/test_models_background.py tests/platforms/test_base.py tests/platforms/test_window_pywinctl.py tests/core/test_models_script.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/core/models.py src/keyboard_executor/platforms/base.py src/keyboard_executor/platforms/common/window_pywinctl.py src/keyboard_executor/core/vision.py tests/fakes.py tests/core/test_models_background.py tests/platforms/test_base.py tests/platforms/test_window_pywinctl.py
git commit -m "feat: add background mode models and platform base contracts"
```

---

### Task 2: Win32 Background Input Backend (`PostMessageW`)

**Files:**
- Modify: `src/keyboard_executor/platforms/win32/input.py:1-308`
- Create: `tests/platforms/test_win32_background_input.py`
- Verify untouched: `tests/platforms/test_win32_input.py`

**Interfaces:**
- Consumes: `InputBackend.requires_foreground`, `MouseButton`, `WindowInfo`, `vk_for_key`.
- Produces:
  - `Win32InputBackend(..., background_mode: bool = False, ...)` (4-way mutual exclusivity with `game_input_mode`, `window_message_mode`, `scan_pulse_mode`)
  - `Win32InputBackend.requires_foreground -> bool` (`False` when `background_mode=True`)
  - Background `PostMessageW` implementations for `key_press`, `key_down`, `key_up`, `key_repeat_interval`, `key_repeat`, `key_combo*`, `type_text`, `type_text_literal`, `mouse_move`, `mouse_click`, `mouse_click_checked`, `mouse_drag`, `mouse_drag_checked`, `scroll`, `scroll_checked`.

- [ ] **Step 1: Write failing tests covering all background input behaviors & Review Focus #1–#3**

Create `tests/platforms/test_win32_background_input.py` with an injectable `SpyBackgroundUser32` implementing `GetForegroundWindow`, `IsWindow`, `IsIconic`, `IsWindowVisible`, `IsWindowEnabled`, `MapVirtualKeyW`, `VkKeyScanW`, `PostMessageW`, `ScreenToClient`, `ChildWindowFromPointEx`, `EnumChildWindows`, `GetClassNameW` (plus `SpyKeyboard`, `SpyMouse`, `SpyPdi`, `literal_typer` spy asserting zero calls). Pin these tests:
1. `test_background_mode_mutually_exclusive_with_all_other_modes` (`ValueError` match `"不能同時"`).
2. `test_background_mode_requires_foreground_is_false_and_sends_keys_while_unfocused`: `foreground=0x9999`, bound `hwnd=0x1234`, `key_press("right", hold_ms=100)` posts `WM_KEYDOWN`/`WM_KEYUP` with scan code & extended bit, `kb.ops == []`.
3. `test_background_mode_child_keyboard_routing_enum_known_edit_and_click_override`:
   - Without click, when `EnumChildWindows` exposes visible+enabled child `0x2222` of class `"RichEditD2DPT"` (or `"Edit"` / `"Chrome_RenderWidgetHostHWND"`), `key_press("a")` and `type_text("hi")` post to `0x2222`; invisible/disabled children are skipped; when no known class matches, posts to top-level `0x1234`.
   - After `mouse_click` resolves child `0x3333` via `ChildWindowFromPointEx`, subsequent `key_press` / `type_text` posts to `0x3333` until `set_target_window` resets `_keyboard_hwnd` or `IsWindow(0x3333)` becomes False.
4. *(Review Focus #3)* `test_background_mode_held_key_releases_on_original_hwnd_even_after_click_or_minimize`:
   - `key_down("left")` records `(0x25 -> 0x2222)`.
   - Clicking another child `0x3333` OR setting `iconic=True` still allows `key_up("left")` to post `WM_KEYUP` to `0x2222`, while a brand-new `key_down("right")` when `iconic=True` raises `RuntimeError` matching `"最小化"`.
   - `IsWindow(hwnd) == False` raises `RuntimeError` matching `"已關閉"`.
5. *(Review Focus #2)* `test_background_mode_type_text_and_literal_utf16_surrogates_and_crlf`:
   - `type_text("中😀a\r\nb\n")` and `type_text_literal("哈囉")` post `WM_CHAR` (`0x0102`) for each UTF-16-LE code unit (`"😀"` → `0xD83D`, `0xDE00`), send exactly one `VK_RETURN` (`0x0D`) `WM_KEYDOWN`+`WM_KEYUP` for `\r\n` and one for `\n`, and never touch `kb.ops` or `literal_typer`.
6. *(Review Focus #1)* `test_background_mode_mouse_click_negative_coords_and_child_traversal`:
   - Multi-monitor negative screen coords `(-500, -300)` mapped to client `(-10, -20)` on deepest child `0x4444` pack `lParam == ((-20 & 0xFFFF) << 16) | (-10 & 0xFFFF)`.
   - Verifies `WM_MOUSEMOVE` (`0x0200`) → settle → `WM_LBUTTONDOWN` (`0x0201`, `wParam=0x0001`) → `WM_LBUTTONUP` (`0x0202`, `wParam=0`) for LEFT, RIGHT (`0x0204`/`0x0205`, `0x0002`), MIDDLE (`0x0207`/`0x0208`, `0x0010`), `count=2`, and `mouse.ops == []`.
7. *(Review Focus #3)* `test_background_mode_mouse_click_checked_and_drag_checked_release_in_finally`:
   - `mouse_click_checked(..., hold_ms=50, check=..., before_click=...)` invokes `before_click` before `DOWN`, holds, and posts `UP` even if `iconic=True` mid-hold.
   - `mouse_drag_checked` resolves target once at start, posts `WM_MOUSEMOVE` with `MK_LBUTTON` at end on the SAME target HWND, and still posts `WM_LBUTTONUP` in `finally` if `check()` raises mid-drag.
8. *(Review Focus #1)* `test_background_mode_scroll_uses_screen_coords_including_negative`:
   - `scroll(-200, -100, dx=1, dy=-2)` posts `WM_MOUSEWHEEL` (`0x020A`, `wParam=((-240 & 0xFFFF) << 16)`) and `WM_MOUSEHWHEEL` (`0x020E`, `wParam=((120 & 0xFFFF) << 16)`) to child target with **screen** `lParam == ((-100 & 0xFFFF) << 16) | (-200 & 0xFFFF)`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/platforms/test_win32_background_input.py -v`
Expected: FAIL (`TypeError: unexpected keyword argument 'background_mode'`).

- [ ] **Step 3: Implement `background_mode` in `src/keyboard_executor/platforms/win32/input.py`**

Key design details to implement cleanly:
- Constants: `_WM_CHAR = 0x0102`, `_WM_MOUSEMOVE = 0x0200`, `_WM_LBUTTONDOWN/UP = 0x0201/0x0202`, `_WM_RBUTTONDOWN/UP = 0x0204/0x0205`, `_WM_MBUTTONDOWN/UP = 0x0207/0x0208`, `_WM_MOUSEWHEEL = 0x020A`, `_WM_MOUSEHWHEEL = 0x020E`, `_MK_LBUTTON = 0x0001`, `_MK_RBUTTON = 0x0002`, `_MK_MBUTTON = 0x0010`, `_WHEEL_DELTA = 120`, `_CWP_FLAGS = 0x0001 | 0x0002 | 0x0004`, `_KNOWN_INPUT_CLASSES = frozenset({"Edit", "RichEditD2DPT", "RICHEDIT50W", "RICHEDIT20W", "Chrome_RenderWidgetHostHWND"})`.
- `Win32InputBackend.__init__(..., background_mode: bool = False, ...)`: 4-way mutual exclusivity check (`sum((game_input_mode, window_message_mode, scan_pulse_mode, background_mode)) > 1`), `self._background_mode = background_mode`, `self._keyboard_hwnd: int | None = None`, `self._bg_held: dict[int, int] = {}` (keep `self._message_held: set[int]` intact for `window_message_mode` or unify cleanly so `window_message_mode` tests stay 100% identical).
- Configure ctypes argtypes/restypes on real `user32` when `window_message_mode or background_mode` (include `POINT` struct and `WNDENUMPROC` callback for `EnumChildWindows`).
- `@property def requires_foreground(self) -> bool: return not self._background_mode`.
- `set_target_window`: reset `self._keyboard_hwnd = None` whenever target changes.
- `_require_bg_hwnd(*, allow_minimized: bool = False) -> int`: validates `self._message_hwnd` bound, `IsWindow(hwnd)`, and (unless `allow_minimized`) `not IsIconic(hwnd)`.
- `_resolve_keyboard_target() -> int`:
  1. `_require_bg_hwnd()`
  2. If `self._keyboard_hwnd` and `IsWindow(self._keyboard_hwnd)`: return `self._keyboard_hwnd`.
  3. Enumerate children via `EnumChildWindows` (if present on `user32`); pick first visible+enabled child whose `GetClassNameW` is in `_KNOWN_INPUT_CLASSES`.
  4. Fallback to `self._message_hwnd`.
- `_pack_lparam(x: int, y: int) -> int`: `((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)`.
- `_resolve_mouse_target(screen_x: int, screen_y: int) -> tuple[int, int, int]`: starts from `hwnd = _require_bg_hwnd()`, converts via `ScreenToClient`, walks `ChildWindowFromPointEx` up to 16 hops while child != 0 and child != target, returning `(target, pt.x, pt.y)`.
- Route `key_press`, `key_down`, `key_up`, `key_repeat_interval`, `key_repeat`, `type_text`, `type_text_literal`, `mouse_move`, `mouse_click`, `mouse_click_checked`, `mouse_drag`, `mouse_drag_checked`, `scroll`, `scroll_checked` to Win32 `PostMessageW` when `self._background_mode` is True; never delegate to `super()` or `self._pdi` in background mode.

- [ ] **Step 4: Run tests to verify new & existing Win32 input tests pass**

Run: `pytest tests/platforms/test_win32_background_input.py tests/platforms/test_win32_input.py tests/platforms/test_win32_text_input.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/platforms/win32/input.py tests/platforms/test_win32_background_input.py
git commit -m "feat: implement Win32 background PostMessage input backend"
```

---

### Task 3: Win32 Background Window Capture (`PrintWindow`) & Platform Factory

**Files:**
- Create: `src/keyboard_executor/platforms/win32/capture.py`
- Modify: `src/keyboard_executor/platforms/factory.py:16-63`
- Create: `tests/platforms/test_win32_capture.py`
- Modify: `tests/platforms/test_factory.py`

**Interfaces:**
- Consumes: `ScreenCapture`, `WindowInfo`, `Rect`, `Win32InputBackend(background_mode=...)`.
- Produces:
  - `Win32WindowScreenCapture(user32=None, gdi32=None)` in `keyboard_executor.platforms.win32.capture`
    - `supports_background_window_capture -> True`
    - `scale_factor() -> 1.0`
    - `capture(region: Rect)` raises `RuntimeError("背景截圖模式必須指定目標視窗")`
    - `capture_window(window: WindowInfo, region=None) -> np.ndarray` (BGR contiguous)
  - `Platform.background_mode: bool = False`
  - `get_platform(game_input_mode=False, window_message_mode=False, scan_pulse_mode=False, background_mode=False, ocr_lang=None, _sys_platform=None) -> Platform`

- [ ] **Step 1: Write failing tests for `Win32WindowScreenCapture` (including Review Focus #4) and `get_platform(background_mode=True)`**

Create `tests/platforms/test_win32_capture.py` with fake `user32` and `gdi32` tracking GDI object allocations/frees and populating a known BGRA pattern buffer:
1. `test_capture_window_full_and_cropped_bgr_and_buffer_independence`: verifies `PW_RENDERFULLCONTENT` (`0x2`), BGR channel order `(h, w, 3)` contiguous, region crop `[10, 5, 20, 15]` matches expected pixels, AND *(Review Focus #4)* mutating the fake DIB buffer after `capture_window` returns does NOT change the returned `np.ndarray`; verifies all GDI handles (`SelectObject` restore, `DeleteObject`, `DeleteDC`, `ReleaseDC`) are freed.
2. `test_capture_window_falls_back_to_flag_zero_when_renderfullcontent_returns_zero`: `PrintWindow(..., 2)` returns `0`, `PrintWindow(..., 0)` returns `1` → succeeds.
3. *(Review Focus #4)* `test_capture_window_cleans_gdi_handles_when_print_window_fails_or_region_empty`: both `PrintWindow` calls return `0` → raises `RuntimeError` matching `"無法擷取背景視窗"` AND all GDI handles released; out-of-bounds empty intersection region raises `ValueError` AND all GDI handles released.
4. `test_capture_window_rejects_closed_and_minimized_window`: `IsWindow == 0` raises `"已關閉"`; `IsIconic == 1` raises `"最小化"`.
5. `test_capture_rect_fails_closed`: `cap.capture(Rect(0, 0, 10, 10))` raises `RuntimeError` matching `"必須指定目標視窗"`.
6. `test_supports_background_window_capture_and_scale_factor`: `True` and `1.0`.

Modify `tests/platforms/test_factory.py` to add:
- `test_darwin_background_mode_raises_runtime_error`: `get_platform(background_mode=True, _sys_platform="darwin")` raises `RuntimeError` matching `"Windows"`.
- `test_factory_rejects_mutually_exclusive_background_mode`: `get_platform(game_input_mode=True, background_mode=True, _sys_platform="win32")` raises `ValueError` matching `"不能同時"`.
- `test_win32_background_mode_wires_backend_and_window_capture` (`skipif win32`): checks `platform.background_mode is True`, `platform.input_backend._background_mode is True`, `isinstance(platform.screen_capture, Win32WindowScreenCapture)`.
- `test_win32_foreground_keeps_mss_screen_capture` (`skipif win32`): checks `get_platform().background_mode is False` and `isinstance(get_platform().screen_capture, MssScreenCapture)`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/platforms/test_win32_capture.py tests/platforms/test_factory.py -v`
Expected: FAIL (`ModuleNotFoundError: keyboard_executor.platforms.win32.capture` and `unexpected keyword argument 'background_mode'`).

- [ ] **Step 3: Implement `src/keyboard_executor/platforms/win32/capture.py` and update `src/keyboard_executor/platforms/factory.py`**

- In `src/keyboard_executor/platforms/win32/capture.py`:
  - Define `_RECT`, `_BITMAPINFOHEADER`, `_BITMAPINFO` ctypes structures (`biHeight = -win_h`, `biPlanes = 1`, `biBitCount = 32`, `biCompression = 0` (`BI_RGB`)).
  - Implement `Win32WindowScreenCapture(ScreenCapture)` with `user32=None, gdi32=None` DI (real `ctypes.windll.user32`/`gdi32` configured lazily on first capture so construction is safe on non-Windows/headless).
  - Use `try ... finally` to unconditionally restore `SelectObject(mem_dc, old_obj)`, `DeleteObject(hbmp)`, `DeleteDC(mem_dc)`, `ReleaseDC(hwnd, win_dc)` (or `ReleaseDC(0, src_dc)`).
  - Copy BGRA bytes from `bits_ptr` into a fresh NumPy array (`np.ascontiguousarray(bgra[:, :, :3].copy())`) BEFORE freeing `hbmp`.
  - If `region is not None`: validate `rw > 0 and rh > 0`, clamp `[rx, rx+rw]` / `[ry, ry+rh]` to `[0, win_w]` / `[0, win_h]`, raise `ValueError("擷取區域超出目標視窗範圍")` if empty, return `np.ascontiguousarray(bgr[y1:y2, x1:x2])`.
- In `src/keyboard_executor/platforms/factory.py`:
  - Add `background_mode: bool = False` field to `Platform`.
  - Add `background_mode: bool = False` to `get_platform(...)`.
  - Validate 4-way mutual exclusivity (`sum((game_input_mode, window_message_mode, scan_pulse_mode, background_mode)) > 1` → `ValueError("鍵盤輸入模式不能同時啟用")`).
  - On `win32`: pass `background_mode=background_mode` to `Win32InputBackend`; use `Win32WindowScreenCapture()` when `background_mode=True`, else keep `MssScreenCapture()`; set `Platform(..., background_mode=background_mode)`.
  - On `darwin`: if `background_mode` is True, raise `RuntimeError("背景模式目前僅支援 Windows，無法在 macOS 執行")`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/platforms/test_win32_capture.py tests/platforms/test_factory.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/platforms/win32/capture.py src/keyboard_executor/platforms/factory.py tests/platforms/test_win32_capture.py tests/platforms/test_factory.py
git commit -m "feat: add Win32 PrintWindow background capture and platform factory wiring"
```

---

### Task 4: Core `Player` & `RuleEngine` Background Execution

**Files:**
- Modify: `src/keyboard_executor/core/player.py:177-192,259-277,323-420,678-693,735-748,798-813`
- Modify: `src/keyboard_executor/core/rule_engine.py:26-46,124-194`
- Create: `tests/core/test_background_player_and_rules.py`

**Interfaces:**
- Consumes: `Platform.background_mode`, `WindowManager.is_minimized`, `capture_window_region`, `Rule.background_capture`, `ScriptSettings.background_mode`.
- Produces:
  - `Player` respects `platform.background_mode` (no `activate`, minimized abort, `capture_window_region`, sub-script warning on mismatch).
  - `RuleEngine(..., platform_factory=None, background_capture=None)` handles `rule.background_capture=True` (fail closed) and builds per-script platform via `platform_factory` for `run_script`.

- [ ] **Step 1: Write failing tests for `Player` and `RuleEngine` background behavior (including Review Focus #5)**

Create `tests/core/test_background_player_and_rules.py`:
1. `test_player_background_mode_skips_activate_binds_target_and_uses_capture_window`:
   - `Platform(..., background_mode=True)` with `is_active=False` target window.
   - Runs `key_press`, `mouse_click`, `if_text`, `if_image`, and `minimap_move` (or `minimap_goto`).
   - Asserts `wm.activated == []`, `backend.target_windows == [win]`, `cap.window_captures` recorded each visual check, `result.ok is True`.
2. `test_player_background_mode_aborts_when_window_minimized`:
   - Minimized at acquire → `result.ok is False`, `"最小化" in result.error`, `wm.activated == []`.
   - Minimized mid-script before `key_press` or `mouse_click` → aborts with `"最小化"`.
3. *(Review Focus #5)* `test_player_background_run_script_inherits_background_warns_on_mismatch_and_never_activates`:
   - Parent script (`background_mode=True`) calls `run_script` on sub-script (`background_mode=False`).
   - Asserts `wm.activated == []`, `caplog` contains warning about sub-script inheriting main mode, `result.ok is True`.
4. `test_player_foreground_mode_still_activates`: `background_mode=False` still calls `wm.activate(win)` (regression check).
5. `test_rule_engine_background_capture_uses_background_capture_not_mss`:
   - Rule with `background_capture=True` calls `background_capture.capture_window(win, rule.region)` and leaves `platform.screen_capture.captures == []`.
   - Rule with `background_capture=False` keeps using `platform.screen_capture` and never touches `background_capture`.
6. *(Review Focus #5)* `test_rule_engine_background_capture_fails_closed_when_platform_unsupported`:
   - `Rule(background_capture=True)` with `platform_factory` raising `RuntimeError("背景模式目前僅支援 Windows...")` logs failure, records fail streak, does NOT fall back to `mss`, and does NOT false-trigger `absent=True` rules!
7. `test_rule_engine_run_script_builds_script_platform_from_platform_factory`:
   - Rule triggers a script with `background_mode=True`; asserts `platform_factory` was called with `game_input_mode=False, window_message_mode=False, scan_pulse_mode=False, background_mode=True`, and `Player` received the created background platform.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/core/test_background_player_and_rules.py -v`
Expected: FAIL (`wm.activated` non-empty, `RuleEngine.__init__` rejects `platform_factory`/`background_capture`).

- [ ] **Step 3: Implement changes in `src/keyboard_executor/core/player.py` and `src/keyboard_executor/core/rule_engine.py`**

- `src/keyboard_executor/core/player.py`:
  - Add helper `_is_background(self) -> bool`: `return bool(getattr(self._platform, "background_mode", False))`.
  - Add helper `_check_not_minimized(self, win: WindowInfo) -> None`: when `self._is_background()` and `self._platform.window_manager.is_minimized(win)`, raise `_PlayerAbort("目標視窗已最小化，背景模式無法執行，請還原視窗（可置於其他視窗後方）")`.
  - In `_acquire_window`: when `self._is_background()`, check `_check_not_minimized(win)` instead of `wm.activate(win)`.
  - In `RUN_SCRIPT`: if `sub.settings.background_mode != self._is_background()`, log `logger.warning("子腳本「%s」的執行模式與主腳本不同，將沿用主腳本設定", sub.name)`; after `_execute_script(sub, ...)`, when `self._is_background()`, check `_check_not_minimized(fresh)` instead of `wm.activate(fresh)`.
  - In `_ensure_alive` and `_to_screen`: call `_check_not_minimized`.
  - In `_pause_window_state` and `_pause_window_geometry`: when `self._is_background()`, check `not self._platform.window_manager.is_minimized(fresh)` instead of requiring `fresh.is_active`.
  - Replace `cap.capture(rect)` in `_read_text_hit`, `_read_image_hit`, `_run_minimap_move` (`gate`), and `_minimap_reader` with `capture_window_region(cap, fresh, region)` (computing `rx, ry, scale, fresh` cleanly without redundant `refresh`).
- `src/keyboard_executor/core/rule_engine.py`:
  - Add `platform_factory=None, background_capture=None` parameters to `RuleEngine.__init__`.
  - Add helper `_capture_for_rule(self, rule: Rule)`: if `not rule.background_capture`, return `self._platform.screen_capture`; else return `self._background_capture` (lazily initializing via `self._platform_factory(background_mode=True).screen_capture` if `None` and `platform_factory` is provided, else raising `RuntimeError("此執行環境未提供背景視窗截圖能力")`).
  - In `_matches(rule)`: use `capture_window_region(cap, win, rule.region)`.
  - In `_fire_one` for `run_script`: load `script = self._storage.load(trig.script_name)`, construct `target_platform = self._platform_factory(game_input_mode=script.settings.game_input_mode, window_message_mode=script.settings.window_message_mode, scan_pulse_mode=script.settings.scan_pulse_mode, background_mode=script.settings.background_mode)` when `self._platform_factory is not None` else `self._platform`, and pass `target_platform` to `self._player_factory(...)`.

- [ ] **Step 4: Run tests to verify new & existing Player/RuleEngine tests pass**

Run: `pytest tests/core/test_background_player_and_rules.py tests/core/test_rule_engine.py tests/core/test_player*.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/core/player.py src/keyboard_executor/core/rule_engine.py tests/core/test_background_player_and_rules.py
git commit -m "feat: support background execution in Player and RuleEngine"
```

---

### Task 5: Background `ChatReplySession` & `Sequence` Input

**Files:**
- Modify: `src/keyboard_executor/core/chat_reply.py:400-425,604-619,679-705,723-731,936-961,1043-1065,1275-1287`
- Modify: `src/keyboard_executor/core/sequence_watcher.py:23-43,242-270,355-382`
- Modify: `src/keyboard_executor/core/sequence_panel_watcher.py:283-308,513-518`
- Modify: `src/keyboard_executor/core/sequence_submitter.py:13-50`
- Create: `tests/core/test_background_chat_and_sequence.py`

**Interfaces:**
- Consumes: `Platform.background_mode`, `WindowManager.is_minimized`, `ScreenCapture.supports_background_window_capture`, `capture_window_region`.
- Produces: Background-compatible `ChatReplySession`, `SequenceWatcher`, `PanelWatcher`, `SequenceSubmitter` with zero regression on foreground runs.

- [ ] **Step 1: Write failing tests for background `ChatReplySession`, `SequenceWatcher`, `PanelWatcher`, and `SequenceSubmitter`**

Create `tests/core/test_background_chat_and_sequence.py`:
1. `test_chat_reply_background_captures_and_checks_without_activate`:
   - `Platform(..., background_mode=True)` with `win.is_active=False`.
   - `_capture(win)` returns image via `capture_window`, `_activate_for_chat(win)` returns `True` with `wm.activated == []`, `_restore_window(win)` binds target without `activate`, `_input_frame(win)` succeeds when unfocused and raises when minimized.
2. `test_chat_reply_foreground_still_rejects_unfocused_capture`:
   - `Platform(..., background_mode=False)` with `win.is_active=False` → `_capture(win)` returns `None` (unchanged).
3. `test_sequence_capture_region_uses_capture_window_and_skips_minimized`:
   - `capture_region` uses `capture_window_region` and returns `None` when `wm.is_minimized(fresh)` is `True`.
4. `test_sequence_watcher_and_panel_watcher_background_verifying_and_resume`:
   - With `background_mode=True` and `cap.supports_background_window_capture=True`, `is_active=False` (not minimized) is treated as valid during `VERIFYING` absence observation, `wait_complete`, and `rearm` (`PanelWatcher._can_resume` returns `True`); if minimized, `VERIFYING` ignores absence and `_can_resume` returns `False`.
   - With `background_mode=False`, `is_active=False` is STILL rejected during `VERIFYING` and `rearm`.
5. `test_sequence_submitter_background_submits_without_activate_and_aborts_on_minimize`:
   - `SequenceSubmitter.run(win)` with `background_mode=True`, `is_active=False` completes clicking input, `ctrl+a`, typing answer, clicking confirm with `wm.activated == []`.
   - If `wm.is_minimized(fresh)` becomes `True` mid-submit, `_check` raises and stops.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/core/test_background_chat_and_sequence.py -v`
Expected: FAIL (`_capture` returns `None`, `SequenceSubmitter` calls `activate`, `_can_resume` returns `False`).

- [ ] **Step 3: Implement background checks in `chat_reply.py`, `sequence_watcher.py`, `sequence_panel_watcher.py`, and `sequence_submitter.py`**

- `src/keyboard_executor/core/chat_reply.py`:
  - Add `_is_background(self) -> bool` (`bool(getattr(self._platform, "background_mode", False))`) and `_window_ready(self, win) -> bool` (`win is not None and (not self._platform.window_manager.is_minimized(win) if self._is_background() else win.is_active)`).
  - In `_activate_for_chat(win)`: when `_is_background()`, refresh `win` and return `self._window_ready(fresh)` without calling `wm.activate(win)`.
  - In `_capture(win, region)`: check `if not self._window_ready(fresh): return None`; capture via `capture_window_region(cap, fresh, (x, y, w, h))`; verify `after` with `self._window_ready(after)` and identical geometry.
  - Replace all remaining `not <win>.is_active` checks in `_input_frame`, `_move_pointer_outside_input`, `_prepare_recipient_input`, `_ensure_public_channel.read`, and `_send` (`check_click`) with `not self._window_ready(<win>)`.
- `src/keyboard_executor/core/sequence_watcher.py`:
  - In `capture_region(platform, win, region)`: return `None` if `wm.is_minimized(fresh)`; capture via `capture_window_region(cap, fresh, region)`.
  - Add helper `_view_valid(self, fresh) -> bool`: returns `fresh is not None and not self._platform.window_manager.is_minimized(fresh)` when `getattr(self._platform, "background_mode", False)` and `getattr(self._platform.screen_capture, "supports_background_window_capture", False)`, else `fresh is not None and fresh.is_active`.
  - Use `_view_valid(fresh)` in `_ocr` (`VERIFYING`), `wait_complete`, and `rearm`.
- `src/keyboard_executor/core/sequence_panel_watcher.py`:
  - Add identical `_view_valid(self, fresh) -> bool` and use in `_ocr` (`VERIFYING`) and `_can_resume`.
- `src/keyboard_executor/core/sequence_submitter.py`:
  - Add `_is_background(self) -> bool` and `_window_ready(self, fresh) -> bool`.
  - In `_check`: check `not self._window_ready(fresh)`.
  - In `run`: when `_is_background()`, verify `self._window_ready(fresh)` (if minimized raise `"目標視窗已最小化，無法執行背景輸入"`) without calling `wm.activate(fresh)`; when foreground, preserve existing `activate` path.

- [ ] **Step 4: Run tests to verify new & existing chat/sequence tests pass**

Run: `pytest tests/core/test_background_chat_and_sequence.py tests/core/test_sequence*.py tests/core/test_chat*.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/core/chat_reply.py src/keyboard_executor/core/sequence_watcher.py src/keyboard_executor/core/sequence_panel_watcher.py src/keyboard_executor/core/sequence_submitter.py tests/core/test_background_chat_and_sequence.py
git commit -m "feat: support background execution in chat auto-reply and sequence input"
```

---

### Task 6: GUI Editors, Controllers & CLI Wiring

**Files:**
- Modify: `src/keyboard_executor/app/script_editor_model.py:74-127`
- Modify: `src/keyboard_executor/app/script_editor.py:1223-1248`
- Modify: `src/keyboard_executor/app/script_list.py:56-66`
- Modify: `src/keyboard_executor/app/rule_editor_model.py:45-130`
- Modify: `src/keyboard_executor/app/rule_editor.py:43-50,168-175,277-284`
- Modify: `src/keyboard_executor/app/run_controller.py:53-107`
- Modify: `src/keyboard_executor/app/watch_controller.py:46-68`
- Modify: `src/keyboard_executor/cli.py:164-223,253-295`
- Modify: `tests/app/test_script_editor_model.py`, `tests/app/test_script_editor_widget.py`, `tests/app/test_macos_script_editor.py`, `tests/app/test_rule_editor.py` (or create `tests/app/test_background_ui_and_controllers.py`), `tests/app/test_run_controller.py`, `tests/test_cli_main.py`, `tests/test_cli_watch.py`

**Interfaces:**
- Consumes: `ScriptSettings.background_mode`, `Rule.background_capture`, `get_platform(..., background_mode=...)`, `RuleEngine(..., platform_factory=...)`.
- Produces:
  - `ScriptEditorModel.input_mode` supports `"background"`, `ScriptEditorDialog` Windows 5th item `"背景模式（視窗訊息＋背景截圖；不可最小化）"`.
  - `RuleEditorModel.background_capture` & `RuleEditorDialog.background_capture_check`.
  - `RunController` & `cli.py` pass `background_mode`, force `corner_failsafe=False` in background mode, and wire `platform_factory` into `RuleEngine` while keeping custom test `engine_factory` / `guard_starter` call signatures backward-compatible.

- [ ] **Step 1: Write failing tests for editors, `script_list`, `RunController`, `WatchController`, and `cli.py`**

Create `tests/app/test_background_ui_and_controllers.py`:
1. `test_script_editor_model_background_mode_round_trip`: `set_input_mode("background")` → `to_script().settings.background_mode is True` and `game_input_mode is False`; `set_game_input_mode(True)` clears `background_mode`.
2. `test_script_editor_dialog_windows_has_background_option_and_macos_clears_it` (QT offscreen):
   - `platform_name="win32"` combo has data `"background"`, saving writes `background_mode=True`.
   - `platform_name="darwin"` opening a `background_mode=True` script and saving writes `background_mode=False`.
3. `test_summary_for_script_mentions_background_mode`: `summary_for_script` includes `"背景模式"` when enabled and omits it when disabled.
4. `test_rule_editor_model_and_dialog_background_capture`: toggling `background_capture_check` saves `rule.background_capture=True` and reloads checked; on `platform_name="darwin"` checkbox is hidden and stays `False`.
5. `test_run_controller_background_mode_passes_flag_and_disables_corner_failsafe`:
   - For `background_mode=True` script with `corner_failsafe=True` on controller: `get_platform` receives `background_mode=True` AND `SpyGuard` receives `corner_failsafe=False`.
   - For `background_mode=False` script: `SpyGuard` still receives `corner_failsafe=True`.
6. `test_watch_controller_wires_platform_factory_into_real_rule_engine`: when `engine_factory=RuleEngine`, `WatchController` passes `platform_factory=self._get_platform` (while still staying compatible with existing `SpyEngine` that doesn't accept `platform_factory`).
7. `test_cli_play_passes_background_mode_and_disables_corner_failsafe`:
   - `cli.main(["play", ...])` passes `background_mode=True` to `get_platform`.
   - `_start_play_guard(player)` creates `SessionGuard(..., corner_failsafe=False)` when `player._platform.background_mode` is `True`, and `True` when `False`.
   - `cli.run_watch(..., platform_factory=fn)` forwards `platform_factory` to `RuleEngine`.

Also update the 3 exact `captured == {...}` dicts in `tests/app/test_run_controller.py:215-232` to include `"background_mode": False`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `QT_QPA_PLATFORM=offscreen pytest tests/app/test_background_ui_and_controllers.py tests/app/test_run_controller.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement editor, controller, and CLI changes**

- `src/keyboard_executor/app/script_editor_model.py`:
  - Initialize `"background_mode": False` in `new()`.
  - Clear `self._settings["background_mode"] = False` in `set_game_input_mode(True)`.
  - Return `"background"` in `input_mode` when `background_mode` is True; accept `"background"` in `set_input_mode` and set all 4 flags accordingly.
- `src/keyboard_executor/app/script_editor.py`:
  - On non-darwin, add `self.input_mode_combo.addItem("背景模式（視窗訊息＋背景截圖；不可最小化）", "background")` and expand tooltip explaining background mode + limitations (covered OK, minimized not supported, target app must accept background messages).
- `src/keyboard_executor/app/script_list.py`:
  - In `summary_for_script`, append `"，背景模式"` when `script.settings.background_mode` is True.
- `src/keyboard_executor/app/rule_editor_model.py`:
  - Add `self.background_capture = False` in `__init__`, load from `rule.background_capture` in `from_rule`, emit `data["background_capture"] = self.background_capture` in `to_dict`.
- `src/keyboard_executor/app/rule_editor.py`:
  - Accept optional `platform_name: str | None = None` on `RuleEditorDialog.__init__`.
  - Add `self.background_capture_check = QCheckBox("背景視窗截圖（視窗被蓋住時仍可監看；不可最小化）")`, checked from `model.background_capture`, hidden on `"darwin"` (where `_apply_to_model` forces `False` if hidden, or reads `isChecked()` on Windows).
- `src/keyboard_executor/app/run_controller.py`:
  - Pass `background_mode=script.settings.background_mode` to `self._get_platform(...)`.
  - In `_start_guard(self, stop_event, *, background_mode: bool = False)`: compute `effective_corner = False if background_mode else self._corner_failsafe`; pass `corner_failsafe=effective_corner` to `self._guard_factory`; log `"緊急停止已啟用：熱鍵 %s（背景模式已停用滑鼠左上角停止，避免前景操作誤觸）"` when `background_mode` is True.
- `src/keyboard_executor/app/watch_controller.py`:
  - Use `inspect.signature(self._engine_factory)` helper: if `engine_factory` accepts `platform_factory` (or `VAR_KEYWORD`), pass `platform_factory=self._get_platform` so real `RuleEngine` gets it without breaking `SpyEngine` tests.
- `src/keyboard_executor/cli.py`:
  - In `_start_play_guard(player)`: compute `bg = bool(getattr(getattr(player, "_platform", None), "background_mode", False))` and pass `corner_failsafe=not bg` to `SessionGuard`.
  - In `main` `play` branch: pass `background_mode=script.settings.background_mode` to `get_platform(...)`; print appropriate stop hint when `background_mode` is True.
  - In `run_watch(..., platform_factory=None)`: pass `platform_factory=platform_factory` into `engine_factory` when `platform_factory is not None` and `engine_factory` accepts it; in `main` `watch` branch pass `platform_factory=get_platform` to `run_watch_fn` (checking signature so `spy_run_watch` with `**k` works cleanly).

- [ ] **Step 4: Run tests to verify all GUI/controller/CLI tests pass**

Run: `QT_QPA_PLATFORM=offscreen pytest tests/app/test_background_ui_and_controllers.py tests/app/test_run_controller.py tests/app/test_watch_controller.py tests/app/test_script_editor_model.py tests/app/test_script_editor_widget.py tests/app/test_macos_script_editor.py tests/test_cli_main.py tests/test_cli_watch.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/keyboard_executor/app/script_editor_model.py src/keyboard_executor/app/script_editor.py src/keyboard_executor/app/script_list.py src/keyboard_executor/app/rule_editor_model.py src/keyboard_executor/app/rule_editor.py src/keyboard_executor/app/run_controller.py src/keyboard_executor/app/watch_controller.py src/keyboard_executor/cli.py tests/app/test_background_ui_and_controllers.py tests/app/test_run_controller.py
git commit -m "feat: wire background mode into GUI editors, controllers, and CLI"
```

---

### Task 7: Documentation, AI Assistant Manual & Full Regression Suite

**Files:**
- Modify: `README.md:68-78,150-154`
- Modify: `docs/usage-guide.md:68-78,276-289`
- Modify: `src/keyboard_executor/core/ai/manual.py:16-20,117-124,184-192`
- Modify: `tests/core/test_ai_manual_tools.py`

**Interfaces:**
- Consumes: Final implemented behavior from Tasks 1–6.
- Produces: Up-to-date docs and AI manual matching all 5 Windows modes and explicit boundaries.

- [ ] **Step 1: Add failing test for AI manual documenting `background_mode` while keeping refusal boundaries**

In `tests/core/test_ai_manual_tools.py`, add:
```python
def test_manual_documents_background_mode_and_preserves_boundaries():
    p = build_system_prompt(None)
    assert "background_mode" in p
    assert "不可最小化" in p or "最小化" in p
    for needle in ("反偵測", "驗證碼", "婉拒"):
        assert needle in p
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/core/test_ai_manual_tools.py -v`
Expected: FAIL (`"background_mode" not in p`).

- [ ] **Step 3: Update `README.md`, `docs/usage-guide.md`, and `src/keyboard_executor/core/ai/manual.py`**

- `README.md`: update Windows row to "提供五種鍵盤輸入模式（含標準 API 背景模式）"; update line 154 to state that anti-detection/anti-cheat bypass, minimized-window background capture, macOS background mode, remote control, and cloud sync remain out of scope (and background mode still depends on the target program accepting standard Win32 messages/rendering when unfocused).
- `docs/usage-guide.md`: add `背景模式` row to `#windows-鍵盤輸入模式` table and explain `PostMessageW` + `PrintWindow`, cannot minimize, target app compatibility, auto-disabled corner failsafe, and Rule `background_capture`; update major packages table (`PrintWindow`).
- `src/keyboard_executor/core/ai/manual.py`:
  - Update `APP_MANUAL` input modes bullet + `settings` line to document `background_mode` (Windows only, covered OK, cannot minimize) and `Rule` `background_capture`.
  - Update `BOUNDARY` bullet 3 from blanket background-input refusal to refusing anti-cheat/focus bypass via hooking, kernel drivers, or DLL/memory injection (keeping `"反偵測"`, `"驗證碼"`, `"婉拒"` intact).

- [ ] **Step 4: Run full regression test suite**

Run: `QT_QPA_PLATFORM=offscreen pytest -q`
Expected: All existing + new tests PASS (0 failures).

- [ ] **Step 5: Commit**

```bash
git add README.md docs/usage-guide.md src/keyboard_executor/core/ai/manual.py tests/core/test_ai_manual_tools.py docs/superpowers/specs/2026-12-09-background-execution-design.md docs/superpowers/plans/2026-12-09-background-execution.md
git commit -m "docs: document Windows background execution mode and update AI manual"
```

---

## Real-Windows Manual Acceptance Checklist (Post-Implementation)

Because unit tests mock Win32 DLLs (`user32`/`gdi32`) and run cross-platform, verify these on a real Windows machine after implementation:
1. Open Notepad (Win10/Win11) and cover it completely with a browser window (do NOT minimize). Run a `background_mode` script with `key_press` (short + long hold), `text_input` (English + Traditional Chinese + newline), `mouse_click`, `mouse_drag`, and `scroll`; confirm Notepad receives all input while browser keeps focus and physical mouse cursor never moves.
2. Cover a windowed target app/game and run visual actions (`wait_text` / `if_image` / `minimap_move`) and a `Rule` with `background_capture=True`; confirm matches trigger while occluded.
3. Minimize the target window mid-run; confirm script immediately aborts with the minimized-window message and releases any held keys.
4. Move the physical mouse to top-left corner `(0, 0)` during a background script; confirm it does NOT stop; press `F10` and confirm immediate stop.
5. Verify a foreground script (`game_input_mode=True` or `window_message_mode=True`) still activates the target window and keeps all existing focus checks intact.
