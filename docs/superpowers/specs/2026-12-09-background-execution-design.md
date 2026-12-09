# Windows 背景視窗執行模式設計

## 1. 意圖與背景（Intent & Why）

使用者希望在選定目標視窗並啟動腳本後，可以把目標視窗放到背景（被其他視窗遮擋），接著在前台繼續使用電腦處理其他工作；期間腳本仍持續對目標視窗執行所有動作與畫面辨識，不會把目標視窗搶回前景，也不會干擾前台滑鼠與鍵盤。

目前程式在三個環節依賴目標視窗位於前景：
1. `Player._acquire_window` 與 `run_script` 收尾會強制呼叫 `WindowManager.activate(win)`。
2. 輸入層（`SendInput` / `pydirectinput`）屬於系統全域輸入，永遠送往前景視窗並移動實體游標；既有 `window_message_mode`（`PostMessageW`）刻意檢查 `GetForegroundWindow() != hwnd` 並僅處理鍵盤，滑鼠與文字仍退回 `pynput`。
3. 截圖層（`MssScreenCapture`）擷取螢幕畫面，目標視窗被其他視窗蓋住時會拍到上層視窗；`chat_reply` 與 `sequence_*` 也多處檢查 `win.is_active`。

---

## 2. 目標、非目標與反目標

### 目標（Goals）
- 在 Windows 新增第五種每腳本輸入模式：**背景模式（`background_mode`）**，保留原本四種前景模式（一般／遊戲／前景訊息相容／掃描碼脈衝）行為與焦點保護完全不變。
- 啟用 `background_mode` 時：
  - **不搶焦點**：啟動、子腳本、聊天自動回覆與圖片順序輸入皆不呼叫 `window_manager.activate()`。
  - **純背景輸入**：鍵盤、長按重送、組合鍵、文字輸入（含中文）、滑鼠移動／點擊／拖曳／捲動與 `*_checked` 變體，一律透過 Win32 `PostMessageW` 送往目標視窗（含子視窗座標解析），絕不退回 `pynput`／`SendInput`／`pydirectinput`，不碰實體游標。
  - **背景視窗截圖**：透過 Win32 `PrintWindow(..., PW_RENDERFULLCONTENT)` 直接擷取目標視窗內容，讓 `wait_*` / `if_*` / `click_*` / `minimap_*`、監看規則、聊天自動回覆與圖片順序輸入在目標視窗被其他視窗蓋住時仍能正常運作。
  - **不干擾前台操作**：背景模式執行時自動停用「滑鼠甩到螢幕左上角停止」（`corner_failsafe`），保留 `F10`（或自訂緊急停止熱鍵）停止。
  - **安全失敗（Fail Closed）**：目標視窗關閉、最小化或在 macOS 嘗試執行背景模式腳本時，明確報錯中止，絕不靜默改送前景。
- 監看規則（`RuleEngine`）於 Windows 上支援擷取背景中的目標視窗，且觸發 `run_script` 時套用該目標腳本本身的輸入模式（含 `background_mode`）。
- 零新增第三方套件（純 Python 內建 `ctypes` 呼叫 Win32 API）。

### 非目標（Non-Goals）
- 不實作反偵測、反作弊繞過、核心驅動、DLL／記憶體注入或偽造 `WM_ACTIVATE`／`WM_SETFOCUS` 欺騙焦點。僅使用標準 Win32 視窗訊息與擷取 API；若目標程式本身在失焦時忽略 `PostMessageW` 或不支援 `PrintWindow`，屬作業系統／目標程式既有行為，不嘗試繞過。
- 不支援「最小化到工作列」的背景擷取與執行（Windows DWM 在視窗最小化時會停止繪製畫面）。
- 本次不實作 macOS 背景執行模式（macOS 執行 `background_mode=True` 腳本時直接報錯）。
- 不更動錄製（`F9`）與互動選取工具（`region_picker` / `point_picker` / `color_picker` / `template_capture` / `ai_demo` 示範錄製），這些仍屬於前台互動設定流程。

### 反目標（Anti-Goals）
- 執行期間把目標視窗拉回前景或閃爍工作列。
- 移動使用者實體滑鼠游標，或把鍵盤／文字輸入漏打到使用者正在操作的前景視窗。
- 在 `background_mode=True` 時靜默退回 `mss` 螢幕截圖（把上層視窗誤判成目標畫面）或退回 `pynput` 全域輸入。
- 破壞既有「前景訊息相容模式（`window_message_mode`）」的失焦保護機制。

---

## 3. 限制與已知邊界（Constraints）

- **三層架構隔離**：所有 Win32 `ctypes` 呼叫僅允許存在於 `src/keyboard_executor/platforms/win32/`；`core/` 與 `storage/` 不得引入 OS 判斷或 Qt；`app/` 維持薄層。
- **向下相容**：既有腳本 JSON 未含 `background_mode` 時一律預設為 `False`；既有的 duck-typed 測試替身（只實作 `ScreenCapture.capture` / `scale_factor` 或 `WindowManager` 既有方法）不得被破壞。
- **輸入模式互斥**：`ScriptSettings` 的四個布林旗標（`game_input_mode`、`window_message_mode`、`scan_pulse_mode`、`background_mode`）至多只能有一個為 `True`。
- **座標系一致**：Windows 啟動時呼叫 `ensure_dpi_awareness()`（Per-Monitor DPI Aware），`WindowInfo(x, y, width, height)` 與 `GetWindowRect(hwnd)` 為實體像素座標（`scale_factor() == 1.0`）；`PrintWindow` 擷取範圍對應整個視窗矩形（含標題列與邊框），原點與既有的視窗相對座標 1:1 對齊。
- **已知 Windows 標準 API 限制**（須於 UI 提示與文件明載）：
  - 僅使用 DirectInput / Raw Input / `GetAsyncKeyState` 的程式可能在失焦時忽略 `PostMessageW`。
  - 組合鍵（含 `sequence_input` 的 `Ctrl+A`）若目標程式依賴 `GetKeyState` 而非訊息佇列，背景送訊可能失效。
  - 目標視窗可被其他視窗覆蓋，但不可最小化。

---

## 4. 方案比較（Approaches）

我們評估了三種方案，使用者已選定 **方案 1**：

1. **方案 1（已採用）：於「輸入模式」新增第五個模式 `background_mode`（`PostMessageW` ＋ `PrintWindow`）**
   - 與既有「每腳本選擇一種輸入模式」的模型與編輯器下拉選單一致；保留原四種前景模式零變動；純 `ctypes` 零新增套件，PyInstaller 打包無額外風險。
   - 取捨：受限於目標程式是否接受 `PostMessageW` 與 `PrintWindow(PW_RENDERFULLCONTENT)`。
2. **方案 2（未採用）：新增獨立「背景執行」核取方塊與原四種模式並存**
   - 雖然開關直覺，但一般／遊戲／掃描碼脈衝皆無法背景執行，會引入額外互斥狀態與 UI 鎖定邏輯，也容易讓使用者誤以為 DirectInput 遊戲模式可背景運行。
3. **方案 3（未採用）：背景截圖改用 Windows Graphics Capture（WGC）**
   - 對極少數 `PrintWindow` 黑畫面的獨佔渲染視窗相容性更高，但需引入 WinRT／COM 外部套件、提高 PyInstaller 打包風險，且部分 Windows 10 環境會顯示擷取黃框。

---

## 5. 架構與各模組決策

以下標註「**使用者決定**」者為使用者明確選定之方向；標註「**設計決定**」者為實作一致性的架構拍板，使用者可於審閱時覆寫。

### 5.1 腳本／規則資料模型與編輯器（`core/models.py`、`app/script_editor_model.py`、`app/script_editor.py`、`app/rule_editor_model.py`、`app/rule_editor.py`）
- **使用者決定**：背景模式作為腳本的第五種輸入模式，舊模式完全保留。
- **設計決定**：
  - **腳本（`ScriptSettings`）**：
    - 新增 `background_mode: bool = False`。
    - `_validate_settings` 允許 `"background_mode"` 鍵，型別必為 `bool`。`non_game_mode = window_message or scan_pulse or background`：手寫 JSON 若只寫 `"background_mode": true` 而省略 `"game_input_mode"`，自動將 `game_input_mode` 預設為 `False`（沿用既有 `window_message_mode` / `scan_pulse_mode` 規則）。若四個模式同時有多於一個為 `True`，拋出 `ScriptValidationError("settings 的鍵盤輸入模式不能同時啟用")`。
    - `script_to_dict` 輸出 `"background_mode": s.background_mode`。
    - `ScriptEditorModel`：`new()` 預設 `"background_mode": False`；`input_mode` 檢查順序為 `background` → `window_message` → `scan_pulse` → `game` → `normal`；`set_input_mode` 接受 `{"normal", "game", "window_message", "scan_pulse", "background"}`；`set_game_input_mode(True)` 同步清除 `background_mode = False`。
    - `ScriptEditorDialog`（Windows）：於 `input_mode_combo` 新增第五項 `"背景模式（視窗訊息＋背景截圖；不可最小化）"`（data `"background"`），更新 tooltip 說明背景運作與限制。
    - `ScriptEditorDialog`（macOS）：維持僅顯示標準輸入模式；載入含 `background_mode=True` 的 Windows 腳本並儲存時，照既有規則清除 Windows 專用旗標（含 `background_mode`）。
    - `script_list.py`：`summary_for_script` 在 `background_mode=True` 時附加「背景模式」標示，方便辨識。
  - **監看規則（`Rule`）**：
    - 新增選填欄位 `background_capture: bool = False`（舊規則 JSON 未提供時預設 `False`，維持既有 `mss` 行為零變動，避免雙螢幕或獨佔渲染遊戲的既有規則與 `absent=True` 條件出現回歸）。
    - `rule_from_dict` / `rule_to_dict`、`RuleEditorModel` 與 `RuleEditorDialog` 同步支援 `background_capture`；Windows 規則編輯器新增核取方塊「背景視窗截圖（視窗被蓋住時仍可監看；不可最小化）」（macOS 隱藏或維持關閉，執行時若規則開啟此旗標則明確報錯）。

### 5.2 平台抽象與工廠（`platforms/base.py`、`platforms/factory.py`、`platforms/common/window_pywinctl.py`）
- **設計決定**：
  - `InputBackend` 新增唯讀屬性 `requires_foreground -> bool`（預設 `True`）。
  - `WindowManager` 新增非抽象預設方法 `is_minimized(self, window: WindowInfo) -> bool`（預設回傳 `False`，不破壞既有假實作）。`PywinctlWindowManager.is_minimized(window)` 查詢 `bool(getattr(window.handle, "isMinimized", False))`（失敗時安全回傳 `False`）。
  - `ScreenCapture` 新增：
    - 屬性 `supports_background_window_capture -> bool`（預設 `False`）。
    - 非抽象預設方法 `capture_window(self, window: WindowInfo, region: tuple[int, int, int, int] | list[int] | None = None) -> Any`：預設依 `window.x/y/width/height`、`region` 與 `self.scale_factor()` 計算螢幕絕對實體像素 `Rect` 後委派 `self.capture(rect)`。所有既有 `ScreenCapture` 子類與測試假物件自動相容。
    - 另於 `core/` 提供薄共用函式 `capture_window_region(cap, window, region)`：若 `cap` 具 `capture_window` 方法就呼叫之，否則退回 `cap.capture(rect)`，確保未繼承 `ScreenCapture` 的 duck-typed 測試假物件也零斷裂。
  - `Platform` 新增欄位 `background_mode: bool = False`。
  - `get_platform(..., background_mode: bool = False, ...)`:
    - 四模式互斥檢查（`sum(...) > 1` 拋 `ValueError("鍵盤輸入模式不能同時啟用")`）。
    - `win32` + `background_mode=True`：
      - `input_backend = Win32InputBackend(background_mode=True)`
      - `screen_capture = Win32WindowScreenCapture()`
      - `Platform(..., background_mode=True)`
    - `win32` + `background_mode=False`：
      - **維持原有純 `MssScreenCapture()` 不變**（確保四種前景模式、前景 `Player`、雙螢幕 `SequenceWatcher`/`PanelWatcher` 及未勾選背景截圖的規則 100% 零行為變動）。
      - `Platform(..., background_mode=False)`
    - `darwin` + `background_mode=True`：
      - **立即拋出 `RuntimeError("背景模式目前僅支援 Windows，無法在 macOS 執行")`**，不靜默回退前景。

### 5.3 Win32 背景輸入（`platforms/win32/input.py`）
- **使用者決定**：所有輸入在背景模式下透過 `PostMessageW` 送往目標視窗，不搶焦點、不碰實體滑鼠。
- **設計決定**：
  - `Win32InputBackend.__init__` 新增 `background_mode: bool = False`，與 `game_input_mode`、`window_message_mode`、`scan_pulse_mode` 四者互斥。
  - `requires_foreground`：回傳 `not self._background_mode`。
  - **初始化 user32**：`window_message_mode` 或 `background_mode` 時初始化 `ctypes.windll.user32` 並設定 `argtypes` / `restype`（含 `IsWindow`、`IsIconic`、`ScreenToClient`、`ChildWindowFromPointEx`、`EnumChildWindows`、`GetClassNameW`、`IsWindowVisible`、`IsWindowEnabled`、`MapVirtualKeyW`、`VkKeyScanW`、`PostMessageW`；保留 `user32` 注入介面供跨平台單元測試）。
  - **視窗狀態檢查（背景模式）**：
    - 未綁定 HWND：拋 `RuntimeError("背景模式尚未綁定目標視窗")`。
    - `IsWindow(hwnd)` 為假：拋 `RuntimeError("目標視窗已關閉")`。
    - `IsIconic(hwnd)` 為真：拒絕新的按下／文字／滑鼠操作並拋 `RuntimeError("目標視窗已最小化，背景模式無法送出輸入，請還原視窗（可置於其他視窗後方）")`；但**放行已記錄按住按鍵的 `key_up` 與進行中滑鼠拖曳／長按的 `BUTTONUP` 收尾釋放**，避免卡鍵或卡滑鼠鍵。
    - **不檢查 `GetForegroundWindow()`**（既有 `window_message_mode` 仍維持原本前景檢查不動）。
  - **鍵盤與文字的目標子視窗解析（背景模式）**：
    - 頂層視窗 `self._message_hwnd` 永遠作為視窗存活／最小化檢查的基準；另維護 `self._keyboard_hwnd: int | None`（每次 `set_target_window` 時重設為 `None`）。
    - 每當背景 `mouse_click` / `mouse_click_checked` 透過 `_resolve_mouse_target` 點擊到某個子視窗，即記錄該有效子視窗為 `self._keyboard_hwnd`（貼近 Windows 實際點擊聚焦語意，讓多控制項視窗與 `SequenceSubmitter` 先點輸入框再打字自然生效）。
    - 發送鍵盤或 `WM_CHAR` 時依序解析目標 HWND（`_resolve_keyboard_target()`）：
      1. 若 `self._keyboard_hwnd` 已設定且 `IsWindow(self._keyboard_hwnd)` 為真 → 使用 `self._keyboard_hwnd`。
      2. 否則（尚未點擊過的純鍵盤腳本）：以 `EnumChildWindows` 掃描 `self._message_hwnd` 底下可見且啟用（`IsWindowVisible` 且 `IsWindowEnabled`）的子視窗，若其 class name 屬於已知輸入／渲染子控制項（`Edit`、`RichEditD2DPT`、`RICHEDIT50W`、`RICHEDIT20W`、`Chrome_RenderWidgetHostHWND`），取第一個符合者（確保 Win10／Win11 記事本、瀏覽器與 Electron 在純鍵盤腳本也能收到輸入）；若無符合或無子視窗（如單一 HWND 遊戲）→ 直接使用 `self._message_hwnd`。
    - 以 `dict[int, int]`（`vk -> target_hwnd`）追蹤背景模式按住的鍵，確保 `key_repeat` 與 `key_up` 永遠送往當初按下 `key_down` 的**同一個 HWND**，即使中途點擊其他區域或視窗被最小化也不會漏放鍵。
  - **鍵盤動作**（`key_press` / `key_down` / `key_up` / `key_repeat_interval` / `key_repeat` / `key_combo*`）：
    - 共用既有的 `_message_key` 與 `WM_KEYDOWN` / `WM_KEYUP` / `WM_SYSKEYDOWN` / `WM_SYSKEYUP` `lParam` 組裝（含 scan code、extended flag、repeat bit、transition bit、30ms `key_repeat_interval`），送到 `_resolve_keyboard_target()`（`key_up`／`key_repeat` 優先用該 `vk` 紀錄的 `target_hwnd`）。
  - **文字輸入**（`type_text` / `type_text_literal`）：
    - 背景模式下兩者皆**不走 `pynput` 也不走 `SendInput(KEYEVENTF_UNICODE)`**。
    - 逐字以 UTF-16-LE 2-byte code unit 透過 `PostMessageW(target, WM_CHAR, unit, 1)` 送出（支援 ASCII、符號與繁簡中文；若字元為 `\r` 或 `\n` 則改送 `VK_RETURN` 的 `WM_KEYDOWN`/`WM_KEYUP`，且 `\r\n` 只送一次 Enter）。
  - **滑鼠動作與子視窗座標解析**（`mouse_move` / `mouse_click` / `mouse_click_checked` / `mouse_drag` / `mouse_drag_checked` / `scroll` / `scroll_checked`）：
    - 全部於背景模式獨立分派，**絕不呼叫 `super()`（`pynput`）或 `_pdi`**。
    - `_resolve_mouse_target(screen_x, screen_y)`：從 `self._message_hwnd` 開始，以 `ScreenToClient(target, &pt)` 換算客戶區座標，並反覆以 `ChildWindowFromPointEx(target, pt, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT)` 往下尋訪最深的可見可用子視窗（上限 16 層，防循環），每層更新 `ScreenToClient`。若注入的 fake `user32` 未提供 `ChildWindowFromPointEx`，則停留於 `self._message_hwnd`。
    - Client 座標封裝 `lParam = ((client_y & 0xFFFF) << 16) | (client_x & 0xFFFF)`（正確處理 16-bit signed 負值）。
    - `mouse_move`：`PostMessageW(target, WM_MOUSEMOVE, 0, lparam)`。
    - `mouse_click` / `mouse_click_checked`：解析 `target` 後更新 `self._keyboard_hwnd = target`，先送 `WM_MOUSEMOVE`，等待 `_SETTLE`（checked 版用 `_checked_wait`），每次點擊呼叫 `check()` 與 `before_click()`（若有），送 `WM_{L,R,M}BUTTONDOWN`（`wParam = MK_{L,R,M}BUTTON`），若有 `hold_ms` 則等待後於 `finally` 送 `WM_{L,R,M}BUTTONUP`（`wParam = 0`），否則直接送 `BUTTONUP`。
    - `mouse_drag` / `mouse_drag_checked`：於起點解析單一 `target` HWND（確保按下、移動、放開落在同一個捕獲視窗），起點 `WM_MOUSEMOVE` → settle → `before_press()` → 起點 `BUTTONDOWN` → settle → 終點以同一 `target` 做 `ScreenToClient` 送 `WM_MOUSEMOVE`（`wParam = MK_*`）→ settle → `finally` 於終點送 `BUTTONUP`（`wParam = 0`）。
    - `scroll` / `scroll_checked`：解析 `target` HWND，但依 Win32 規範 `WM_MOUSEWHEEL`（0x020A）與 `WM_MOUSEHWHEEL`（0x020E）之 `lParam` 使用**螢幕絕對座標** `((y & 0xFFFF) << 16) | (x & 0xFFFF)`，`wParam = (((delta * 120) & 0xFFFF) << 16)`；`dy != 0` 送 `WM_MOUSEWHEEL`，`dx != 0` 送 `WM_MOUSEHWHEEL`。

### 5.4 Win32 背景視窗擷取（新模組 `platforms/win32/capture.py`）
- **使用者決定**：採用純 Win32 `PrintWindow`（零新增套件）。
- **設計決定**：
  - `Win32WindowScreenCapture(ScreenCapture)`：
    - `supports_background_window_capture` 回傳 `True`；`scale_factor()` 回傳 `1.0`。
    - 支援注入 `user32` / `gdi32` 以便在非 Windows 環境以單元測試驗證全部邏輯與資源釋放。
    - `capture(region: Rect)` 直接拋 `RuntimeError("背景截圖模式必須指定目標視窗")`（fail closed，避免任何呼叫端意外退回桌面截圖）。
    - `capture_window(window: WindowInfo, region=None) -> np.ndarray`：
      1. 取得 HWND，驗證 `IsWindow(hwnd)`（失敗拋 `"目標視窗已關閉"`）與 `not IsIconic(hwnd)`（最小化拋 `"目標視窗已最小化，背景模式無法擷取畫面，請還原視窗（可置於其他視窗後方）"`）。
      2. 呼叫 `GetWindowRect(hwnd)` 取得視窗寬高 `(win_w, win_h)`；`<= 0` 拋錯。
      3. 建立 `GetWindowDC(hwnd)`（或 `GetDC(0)`）、`CreateCompatibleDC`、32-bit top-down `CreateDIBSection`（`biHeight = -win_h`, `biBitCount = 32`, `BI_RGB`）並 `SelectObject`。
      4. 呼叫 `PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)`（`0x00000002`）；若回傳 0，退回嘗試一次 `PrintWindow(hwnd, mem_dc, 0)`；仍回傳 0 則拋 `RuntimeError("無法擷取背景視窗畫面（目標視窗可能不支援背景繪製）")`（fail closed，絕不退回 `mss`）。
      5. 從 DIB buffer 複製出 `(win_h, win_w, 3)` contiguous BGR `np.ndarray`（於 `finally` 釋放 GDI 物件前完成複製，保證無 dangling pointer 與 GDI handle 洩漏）。
      6. 若有 `region = (rx, ry, rw, rh)`：驗證 `rw > 0 and rh > 0`，裁切交集區域 `x1 = max(0, rx)`, `y1 = max(0, ry)`, `x2 = min(win_w, rx + rw)`, `y2 = min(win_h, ry + rh)`；若交集為空拋 `ValueError("擷取區域超出目標視窗範圍")`，否則回傳 `np.ascontiguousarray(bgr[y1:y2, x1:x2])`。

### 5.5 核心執行層（`core/player.py`、`core/rule_engine.py`、`core/chat_reply.py`、`core/sequence_*.py`）
- **`Player`（`core/player.py`）**：
  - 判斷背景模式：`bg = bool(getattr(self._platform, "background_mode", False))`。
  - `_acquire_window(script)`：
    - `bg=False`：維持原有 `wm.activate(win)`。
    - `bg=True`：不呼叫 `wm.activate(win)`；檢查 `wm.is_minimized(win)`，若最小化則 `_PlayerAbort("目標視窗已最小化，背景模式無法執行，請還原視窗（可置於其他視窗後方）")`；綁定 `input_backend.set_target_window(win)`。
  - `RUN_SCRIPT`：
    - **設計決定**：子腳本沿用主腳本建立的 `self._platform`（與現有 `game_input_mode` / `window_message_mode` / `chat_reply` / `sequence_input` 規則一致）；若 `sub.settings.background_mode != bg`，記錄一筆 `logger.warning` 提醒使用者子腳本沿用主腳本執行模式。子腳本結束返回父腳本時，`bg=True` 不呼叫 `wm.activate(fresh)`，只檢查存活與未最小化並重新 `set_target_window(fresh)`。
  - `_ensure_alive(win)` 與 `_to_screen(win, rel_x, rel_y)`：`bg=True` 時額外檢查 `wm.is_minimized` 並安全中止。
  - `_pause_window_state(win)` 與 `_pause_window_geometry(win)`：`bg=True` 時以 `not wm.is_minimized(fresh)` 取代 `fresh.is_active` 檢查。
  - 所有視覺擷取（`_read_text_hit`、`_read_image_hit`、`_run_minimap_move` 的 `gate`、`_minimap_reader`）改用視窗擷取 helper（呼叫 `capture_window(fresh, region)`；前景模式下 `MssScreenCapture.capture_window` 委派 `mss`，行為 100% 不變）。
- **`RuleEngine`（`core/rule_engine.py`）與 `WatchController` / `cli.py`**：
  - `RuleEngine.__init__` 新增選填參數 `platform_factory=None` 與 `background_capture=None`。
  - `_matches(rule)`：
    - `rule.background_capture` 為 `False`（預設）：使用 `self._platform.screen_capture`（既有 `mss`，行為 100% 不變）。
    - `rule.background_capture` 為 `True`：使用 `self._background_capture`（若未注入且有 `platform_factory`，延遲呼叫一次 `platform_factory(background_mode=True).screen_capture` 快取；若平台不支援如 macOS 則依規則隔離機制記錄錯誤並失敗，不退回 `mss`），呼叫 `capture_window(win, rule.region)`（fail closed）。
  - `_fire_one` 觸發 `run_script` 時：先載入 `sub_script = self._storage.load(trig.script_name)`，若提供 `platform_factory` 則依 `sub_script.settings` 的四個模式旗標建立對應 `Platform`（未提供時沿用 `self._platform` 保持舊測試相容）。
  - `WatchController` 與 `cli.run_watch` 注入 `platform_factory`（透過既有 `get_platform`）。
- **聊天自動回覆（`core/chat_reply.py`）**：
  - **設計決定**：納入背景模式支援；非背景模式維持原行為不變。
  - 新增內部判定 `_is_background()`（`bool(getattr(self._platform, "background_mode", False))`）與 `_window_ready(win)`（前景模式要求 `win.is_active`；背景模式要求 `not wm.is_minimized(win)`）。
  - 背景模式下：
    - `_activate_for_chat(win)` 與 `_restore_window(win)` 不呼叫 `wm.activate(win)`，僅 refresh 並確認 `_window_ready(fresh)` 與綁定 `set_target_window(fresh)`。
    - `_capture(win, region)` 使用 `capture_window(fresh, region)`，前後以 `_window_ready` 與幾何一致性驗證（不要求 `is_active`）。
    - `_input_frame`、`_move_pointer_outside_input`、`_prepare_recipient_input` 及送出期間檢查改用 `_window_ready`。
    - 所有點擊、移游標、輸入字元（`type_text_literal`）、按鍵經由背景 `Win32InputBackend` 走 `PostMessageW`。
- **圖片順序輸入（`core/sequence_watcher.py`、`core/sequence_panel_watcher.py`、`core/sequence_submitter.py`）**：
  - **設計決定**：納入背景模式支援；非背景模式維持原行為不變。
  - `capture_region(platform, win, region)`：額外檢查 `wm.is_minimized(fresh)` 回傳 `None`，擷取改用視窗擷取 helper（`capture_window(fresh, region)`）。
  - `SequenceWatcher` 與 `PanelWatcher`：背景模式且 `cap.supports_background_window_capture` 為真時，`VERIFYING` 消失判定與 `wait_complete`／`rearm` 的視窗有效條件改為 `fresh is not None and not wm.is_minimized(fresh)`（因為 `PrintWindow` 直接抓目標視窗，不會被前景遮擋誤判為提示消失）；前景模式維持原本只信任 `fresh.is_active`。
  - `SequenceSubmitter`：背景模式下 `_check` 與 `run` 不呼叫 `wm.activate(fresh)`，改以 `fresh is not None and not wm.is_minimized(fresh) and geometry(fresh) == expected_geometry` 把關；點擊與輸入皆經由背景 `Win32InputBackend` 執行。

### 5.6 緊急停止、控制器與 CLI（`app/run_controller.py`、`cli.py`）
- **設計決定**：
  - `RunController.build_job` 與 `cli.py`（`play` 指令）將 `background_mode=script.settings.background_mode` 傳給 `get_platform(...)`。
  - 當 `script.settings.background_mode` 為 `True` 時，該次執行的 `SessionGuard` 強制 `corner_failsafe=False`（避免使用者在前台移動滑鼠到螢幕左上角時誤停背景腳本），並於日誌／CLI 輸出清楚標示「背景模式已停用滑鼠左上角停止，請使用熱鍵停止（如 F10）」。前景腳本維持使用者設定的 `corner_failsafe`。

### 5.7 文件與 AI 助手手冊（`README.md`、`docs/usage-guide.md`、`core/ai/manual.py`）
- 更新 `README.md` 與 `docs/usage-guide.md` 的「Windows 鍵盤輸入模式」表與範圍說明，清楚列出第五種模式「背景模式」的用法、不支援最小化與目標程式相容限制；反偵測／反外掛繞過與 macOS 背景模式仍明列不在範圍內。
- 更新 `src/keyboard_executor/core/ai/manual.py`：在 `APP_MANUAL` 補充 `background_mode` 說明與限制；調整 `BOUNDARY` 條文以繼續嚴格婉拒反偵測、反作弊繞過、驗證碼繞過與記憶體／掛鉤注入等規避手法，同時不再與本工具內建的標準 Win32 `background_mode` 衝突（維持既有測試對 `"反偵測"`、`"驗證碼"`、`"婉拒"` 的斷言）。

---

## 6. 留給實作者決定的細節（Left to the Builder）

- 視窗擷取共用 helper（`capture_window_region`）放置的模組位置（例如 `core/vision.py` 或 `platforms/base.py`）。
- `Win32InputBackend` 內部鍵盤訊息共用邏輯的重構方式（抽取共用方法或拆成私有 helper）。
- `script_list.py` 摘要文字的精確措辭與 `script_editor.py` tooltip 排版。
- 測試替身與檔案切分方式，只要覆蓋第 7 節所有關鍵契約。

---

## 7. 驗證策略

### 自動化單元測試（跨平台 `pytest`）
1. **模型與 UI**：`background_mode` 驗證／序列化／四模式互斥／省略 `game_input_mode` 自動關閉、`ScriptEditorModel` 與 `ScriptEditorDialog` 五模式切換、macOS 儲存清除旗標；`Rule.background_capture` 序列化與規則編輯器開關。
2. **工廠與跨平台**：`get_platform(background_mode=True)` 於 `win32` 配線 `Win32InputBackend(background_mode=True)` + `Win32WindowScreenCapture`；於 `darwin` 明確拋錯；`background_mode=False` 維持原有 `MssScreenCapture`。
3. **Win32 背景輸入**（注入 fake `user32`）：非前景時照常送 `WM_KEYDOWN`/`WM_KEYUP`/`WM_SYSKEY*` 與長按重送；子視窗鍵盤目標解析（先點過子視窗 → 已知輸入／渲染子控制項 → 頂層視窗）與按住鍵同 HWND 釋放；`type_text` / `type_text_literal` 送 `WM_CHAR`（ASCII 與中文）且不觸碰 `pynput`/`SendInput`；滑鼠移動／點擊／`*_checked`／拖曳／滾輪（含子視窗尋訪、client 座標與 wheel 螢幕座標）不觸碰 `pynput`/`pdi`；視窗關閉／最小化時拒絕新操作但放行已按住按鍵與拖曳的收尾釋放；既有 `window_message_mode` 前景檢查測試全數通過。
4. **Win32 背景擷取**（注入 fake `user32`/`gdi32`）：`PW_RENDERFULLCONTENT` 成功與退回 flag `0`、區域裁切、錯誤時 GDI 資源必釋放、最小化／關閉報錯、`capture(rect)` fail closed。
5. **核心執行與監看**：`Player` 背景模式不呼叫 `activate`（含 `run_script`）、改走 `capture_window`、最小化即停；`RuleEngine` 依 `rule.background_capture` 分別走 `mss` 或背景 `PrintWindow`，且 `run_script` 依目標腳本建立對應平台；`ChatReplySession`、`SequenceWatcher`、`PanelWatcher`、`SequenceSubmitter` 在背景模式不搶前景且放行非前景未最小化視窗、前景模式保持原有嚴格檢查；`RunController` 與 `cli.py` 於背景模式停用 `corner_failsafe`。
6. 全套既有 `pytest` 回歸零失敗。

### Windows 實機驗收清單（單元測試無法取代）
- 在真實 Windows 上以記事本／一般視窗化程式及目標程式測試：將視窗置於瀏覽器後方（不最小化），驗證鍵盤按鍵、長按、中文輸入、滑鼠點擊／拖曳／滾輪、小地圖／圖像／OCR 判斷、監看規則與（如啟用）聊天自動回覆／圖片順序輸入皆可在背景運作且前台游標與焦點完全不受干擾；最小化視窗時確認立即提示並停止；按 `F10` 確認可隨時中止。
