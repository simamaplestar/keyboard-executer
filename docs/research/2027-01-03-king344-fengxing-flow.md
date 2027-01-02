# KING344 楓星自動測謊完整流程（靜態還原）

2027 年 1 月 3 日。以 `KING.unprotected.exe`（Enigma Protector 脫殼後的 Nuitka standalone）與 `devirt_modules` 常數池、方法表、docstring、log 字串為證據。全程靜態分析，未執行 KING344。

## 一、主程式（`__main__` / `MapleBot`）流程

### 設定開關（`settings_MS.INI`、GUI）

- `polygraphalert`：啟用測謊警報（楓星 1、經典版 1）。
- `airiddle`：啟用 AI 猜謎自動作答（楓星 0、經典版 1；兩者分開設定）。
- `airiddlerelogin`：AI 題目後自動重登（兩版預設 0）。
- `polygraphchannelchange`：測謊相關換頻（預設 0）。
- `polygraphconf`：模板比對信心門檻（兩版 0.7）。
- `alertbeep`：提示音（楓星 1、經典版 0）。

### 背景掃描與接管

`MapleBot` 內有獨立高優先猜謎掃描：只要 `gui_polygraph_alert` 或 `gui_ai_riddle` 任一開啟，`_polygraph_scan_thread` 就持續以 `_polygraph_scan_interval_ms` 掃描（常數池見 1000 附近）。狀態欄位包含：

`polygraph_flow_active`、`polygraph_ai_enabled`、`polygraph_flow_id`、`_polygraph_cancel_event`、`_polygraph_deadline`、`_polygraph_completion_templates`、`_polygraph_finish_lock`、`polygraph_resume_context`、`polygraph_postcheck_active`、`polygraph_completion_blocked`、`polygraph_manual_until`、`polygraph_beeping`、`_polygraph_solver`。

流程：

1. `_check_polygraph` / `polygraph_scan_loop` 察覺畫面出現測謊題型。
2. `_trigger_polygraph_alarm`：啟動警報、提示音（`_start_player_alarm`、`_player_alarm_thread`），必要時 `_suspend_debug_for_polygraph` 暫停 DEBUG（只恢復原本有開的狀態）。
3. `_wait_for_polygraph_priority` / `_polygraph_priority_sleep`：取得獨佔優先權；一般流程（攻擊、移動、爬繩、換線、定時休息、自動回話）暫停或讓出，`_abort_rope_if_polygraph`、`_hold_stationary_motion_timers`、`allow_during_polygraph` 控制周邊動作不干擾。
4. 呼叫 `_polygraph_solver`（`CaptchaSolver`）：
   - 若主程式未啟用 AI 猜謎，仍會呼叫 `collect_type_T_logs_only` 只做 T 題截圖/DNN 選圖記錄，不輸入、不點擊、不呼叫 AI。
5. 解完後 `_wait_for_polygraph_clear`（等待畫面題目與計時器消失）、`_finish_polygraph_checked`、`_ensure_battle_running_after_polygraph`、`_polygraph_resync_ui_flow` / `_polygraph_recover_ui_after_solver` 重新確認 UI 與戰鬥狀態。
6. 可選後續：`_schedule_polygraph_channel_change` / `_process_polygraph_channel_change`（換頻）、`_start_auto_relogin_after_ai_riddle` / `_perform_ai_riddle_logout_login`（AI 題後重登）。完成後才恢復被暫停的原流程。

## 二、`CaptchaSolver.solve_sequence(hwnd)` 入口與題型判斷

`Riddle_solver_344.py` 版本 3.44。入口先嘗試將遊戲視窗帶到前景（`focus_game_window`；失敗仍用背景截圖），接著在 `type_detection_timeout` 內以 `type_detection_interval` 重複掃描：

- **請按號碼順序輸入文字（題型 T）**：比對 `img/captcha/please_text.png` 觸發 → `_init_ai` → `_solve_type_T_screen`。
- **Rona 圖形猜謎**：比對 `img/captcha/polygraph_Rona.png` 觸發 → `_solve_type_Rona_screen`。
- **經典版 T**：`_find_classic_t_screen` 使用 `polygraph_classic_t.png` → `_solve_type_classic_t_screen`。
- **經典版跟隨猜謎**：`_find_template_screen` 使用 `polygraph_classic.png` → `_solve_type_classic_screen`。

掃描模式可選「視窗背景優先／視窗前景／全畫面／隔離區域」；模板找尋優先使用遊戲視窗背景截圖，失敗退回全畫面。`polygraph_Rona.png`、`please_text.png`、`timer.png` 會自動使用 binary 比對；其他模板先彩色比對再 binary。信心門檻取 `polygraphconf`（0.7）。

沒有偵測到任何已知題型超過 `type_detection_timeout` 就記錄掃描次數並停止。

## 三、楓星題型 T（截圖中的「請按照號碼順序輸入文字」）

### 1. 觸發與計時器定位

- 觸發圖是 `please_text.png`（楓星 profile 中與橘色時鐘 `timer.png`、`polygraph.png`、`wrong.png` 同像素）。
- `_locate_timer_br_screen` 優先在視窗背景找 `timer.png`，找不到再用全畫面；回傳計時器右下角螢幕座標 `(rx, ry)`。
- 以 `(rx, ry)` 為基準，用 `t_sequence_offset_x/y`、`t_sequence_width/height` 裁切小圖；文件註解寫明題型 T 裁切 76 × 76 像素小圖，尺寸不足會拒絕。
- 固定間隔流程：`t_sequence_count` 張、每張間隔 `t_sequence_interval` 秒，每次重新定位 `timer.png`；以 `numpy.hstack` 橫向合併。預設圖片由三張小圖橫向排列，每張有醒目大字與黑色小字 1、2、3。

### 2. 本機 CNN/DNN 即時挑圖（3.44 主要流程）

`t_ai_use_cnn_picker` 開啟時走 `_solve_type_T_with_cnn`：

- `cnn_scan_timeout`：高頻掃描上限；`cnn_scan_interval`：掃描間隔；`cnn_scan_settle`：收齊後再觀察時間。
- 每張小圖呼叫 `_predict_type_T_cnn_piece`：
  - 大字：CNN/DNN 辨識 `big`，並以 `big_char_visibility` / `_score_type_T_big_char_clarity` 算清晰度（灰階、中值濾波、形態學 open、連通域；排除角落小字；分數衡量筆畫深度、面積、二維範圍）。
  - 小字順序（1/2/3）：先依 `t_order_ocr_first` 決定順序；`_init_type_T_order_ocr` 使用 RapidOCR PP-OCRv6 Small（ONNX Runtime、CH、SMALL、rec_img_shape=96），在圖片四角（top_left/top_right/bottom_left/bottom_right）以 `t_order_ocr_corner_size` 與 `t_order_ocr_dark_threshold` 找暗色小連通域，放大並送 `TextRecInput` 算數字 1/2/3 的 CTC 機率（`_type_T_order_digit_probabilities`）。失敗時用 `_init_type_T_order_dnn` 載入 `models/small_char` 的 DNN 模型 `_predict_type_T_order_dnn`。`_predict_type_T_order` 綜合 OCR/DNN 給 `order`、`order_conf`、`order_source`、`order_raw_ocr`、`order_constrained`。
- `TypeTTemporalPicker`（`type_t_picker_341.py`）時序挑選：
  - 參數：`order_confirm`（`cnn_order_confirm_count`）、`change_grace`（`cnn_order_change_grace`）、`pair_confirm`（`cnn_pair_confirm_count`）、`visibility_floor`（`t_big_visibility_floor`）、最近觀測 deque `maxlen`。
  - 需求：小字順序連續確認、首次換號後有 grace 過渡期；大字以可見度排序，最近多張要達共識（過半一致）；`selected` 回傳最佳三個順序的圖與答案。
- `TypeTRescue`（`type_t_rescue_343.py`）補救階梯（只在掃描有缺漏/衝突時啟用，不改變正常接受規則）：
  `lock → fill missing number → OCR55 → consistent constrained OCR → CNN → guess`。
  模式包含 `LOCK_NORMAL_OCR90`、`LOCK_NORMAL_CONSENSUS`、`RESCUE_OCR55`、`RESCUE_OCR55_RECHECK`、`RESCUE_CONSTRAINED_OCR_MULTI`、`CNN_FALLBACK`、`GUESS_OCR55`、`GUESS_CNN`、`GUESS_CONSTRAINED_OCR`、`GUESS_APPEARANCE_ORDER`。設定 `t_rescue_enabled`、`t_rescue_ocr_threshold`（正常 OCR 90% 直接鎖定，55% 保留作補救）、`t_rescue_enrich_budget`；不使用加權總分或排列分數，只在同一 reader 內比較信心。
- 若 CNN 流程失敗或未取得有效結果，退回固定間隔 `_capture_type_T_sequence_pieces_screen` → `_merge_type_T_sequence_pieces` 三張合併圖。
- 選中的三張圖會存檔 `type_T_cnn_selected_*`；裁剪圖存 `type_T_crop_*`；送 AI 合併圖固定存檔 `type_T_ai_*` 供事後核對。

### 3. AI 辨識（輔助／備援）

- `_type_T_sequence_prompt` 固定提示詞：「圖片由三張小圖橫向排列，每張小圖有一個醒目的大英文字母或數字，以及黑色小字 1、2、3；黑色小字只代表排序，不是答案。請依黑色小字 1、2、3 的順序輸出三個大字。答案字元只能從以下集合選擇：3,4,6,A,B,C,D,E,G,H,J,K,M,N,P,R,S,W,X,Y。只回傳排序後的 3 個大寫英文字母或數字，不要輸出空格、標點、信心值或任何其他文字。」
- `_ask_ai_text` 在 ThreadPoolExecutor 中送出（`max_workers`、`t_ai_timeout`）。送 AI 同時已有 DNN/CNN 參考答案 `dnn_fallback_answer`；AI 超時、失敗或格式不符時改用參考答案。
- `_clean_answer` / `_is_allowed_type_T_answer`：去除非英數、正規化大寫，必須 `fullmatch([A-Za-z0-9]{3})` 且三個字元都在 `allowed_type_T_chars` 集合；不符就跳過輸入等待手動。
- 支援 provider：`gemini | openai | deepseek | custom | claude | huoyan | CNN`（楓星 type T 主要用本機 CNN/DNN，經典版才用外部 provider）。

### 4. 清空、輸入與確認

- 辨識持續進行時，`_solve_type_T_screen` 內建 `TypeTInputClear344` 背景執行緒：**開始辨識滿 3 秒**即定位並清空答案框，不中斷辨識；完成後才允許輸入答案。`_focus_type_T_input_box` 若未確認焦點仍會嘗試清空。
- 點擊或鍵盤輸入前 `_require_active_game_window` 必須確認遊戲在背景/前景 HWND 並取得焦點；沒有 HWND 不送輸入。
- `_clear_type_T_input_box_quick`：用 win32api 快速清空（VK_BACK 四次、VK_RIGHT 八次，收尾放鍵；避免殘留前一次輸入）。
- `_capture_answer_region_screen` / 確認按鈕定位：搜尋 `confirm.png` 前先把滑鼠移開避免遮住；找不到 `confirm.png` 時略過點擊答案框直接嘗試逐字輸入。找到時由確認鈕位置加 `t_input_from_confirm_x`、`t_input_from_confirm_y` 推算答案框並點擊。
- `_type_char_by_char`：逐字輸入，每字元 100–200ms 隨機延遲；數字用 Numpad VK_NUMPAD0–9（自動確保 NumLock ON，結束還原），字母預設 Shift+字母（經典 T 可保留大小寫、依 Caps Lock 調整 Shift）。
- 送出：優先找 `confirm.png` 點擊（`_click_at_screen`）；找不到則 `_press_enter`。每一步另外確認遊戲焦點，失敗就停止，不盲目重送。
- 錯誤補救：等待 `wrong.png` 出現；若出現，DNN 答案疑似錯誤，若 AI future 尚未完成則以剩餘 `ai_deadline` 等待 AI 答案；AI 答案有效且與 DNN 不同 → 重新確認焦點、清空、逐字輸入 AI 答案、再按確認或 Enter 一次；相同答案不重試。補救仍失敗就停止。
- 完成：`_wait_type_T_timer_gone` 等待 `timer.png` 消失（`t_finish_wait_timeout`、`t_finish_missing_count` 次連續未偵測、`t_finish_wait_interval`；若 timer 又出現就重新計數），確認消失後 log「═══ 題型 T 完成，timer 已消失，可恢復戰鬥 ═══」交回主程式。

### 5. 楓星 profile 另一題型：Rona 選圖題

- 觸發圖 `polygraph_Rona.png`，模板根目錄 `img/captcha/RONA_Q`。
- `_solve_type_Rona_screen`：
  1. 在 `RONA_Q/` 各題目子資料夾比對題目圖（支援多張題目圖任意命名）。
  2. 命中題目後到該題的 `RONA_A/` 找專屬答案；沒命中再退回全域 `RONA_Q/RONA_A/` fallback。
  3. 可用 `rona_match_method`（binary/canny）；`_rona_make_binary` 用 `rona_binary_method`（otsu/adaptive/fixed）與 `rona_binary_thresh`；也可彩色比對 `_rona_match_color`。
  4. 題目、題目專屬答案、外層 fallback 各自有獨立門檻；`_rona_pick_top_candidates`、`_rona_choose_match`、`_rona_break_close_answer_tie`、`_rona_check_acceptance` 處理候選排序、接近平手與接受條件。
  5. 點擊前等待隨機延遲與 ±`rona_click_jitter` 抖動；log 會顯示點擊前與第二次點擊前座標。
- 注意：楓星下載包的 4 題模板 `IFURAICorrect/RUmachine/RUrobot/WhoRU` 屬於此 Rona 流程；截圖中的「請按照號碼順序輸入文字」屬於上面 Type T 流程，兩者由不同觸發圖分流。

## 四、與 Keyboard Executor 目前實作的對照

目前專案「自動測謊」對應 KING344 的 **Type T** 流程，但實作方式不同：

| 項目 | KING344 楓星 Type T | Keyboard Executor（2027-01-03 更新後） |
| --- | --- | --- |
| 觸發 | `please_text.png` 模板比對（楓星為橘色時鐘） | 本機 OCR 比對提示文字（`請按照號碼順序輸入文字` 等變體） |
| 順序/大字辨識 | 本機 CNN/DNN + RapidOCR PP-OCRv6 Small 四角小字；AI 僅輔助 | 本機 OCR 優先（中央大字＋四角編號，含去干擾線/Otsu 前處理），讀不出時才送 AI；未設定 AI 也可本機執行 |
| 輸入 | 由 `confirm.png` 反推輸入框、背景 3 秒清空、逐字輸入、Enter/click 確認 | 框選面板內本機定位輸入框/確認鈕，Ctrl+A 後輸入，點一次確認 |
| 失敗補救 | `wrong.png` 偵測後用 AI 補救一次；TypeTRescue 多層補救 | 第一次確認後題目仍在且 AI 備援答案不同時，清空並重試一次（以題目仍在取代楓星無法區分的 wrong.png 模板） |
| Rona 選圖 | 有完整模板流程 | 已加入「RONA 選圖題」模式與楓星四題模板 |

## 五、證據與限制

- 還原檔案：`C:\Users\puddi\Downloads\KING344_reverse\`（`KING.unprotected.exe`、`KING.loader.exe`、`app-constants/`、`bytecode_pyc/`、`nuitka-outlines/`、`module-list.txt`）。
- 已抽出 `Riddle_solver_344` 6,843 條字串（4,030 常數）、`type_t_picker_341`、`type_t_rescue_343`、`__main__` 等常數與方法大綱；上述流程全部由這些常數、docstring、方法名稱與 log 字串還原。
- 無法完整還原 Python 原始碼的原因：KING.exe 先用 Enigma Protector 加密，脫殼後原始 Nuitka 匯入表（`.idata`）已被清空並改由 Enigma 執行時重建，因此 Hexpyrion/Nuitkadec 無法解析 Python C API IAT 與所有函式主體；目前只到常數、結構、docstring 與方法級流程，非逐行原始碼。

## 六、已落實到 Keyboard Executor 的項目（2027-01-03）

- 完整面板模式：本機 OCR/CV 優先（中央大字＋四角編號、去彩色干擾線與 Otsu 前處理），本機讀不出時才送 AI；未設定 AI 時可用本機模式。
- 本機鎖定答案後，若已設定 AI，背景取得一次 AI 備援答案；第一次確認後題目仍在約 2 秒且備援答案不同時，自動清空並重試一次（以題目仍在取代楓星無法區分的 wrong.png 模板）。
- 新增「RONA 選圖題」模式：內建楓星 RONA 四題模板，不需 AI/OCR/框選，模板比對命中後點擊正確答案。
- 注意：沒有使用 KING344 的 `.kmodel` CNN 模型（自訂 `KIKIM344` 格式，未解出），本機優先辨識改用現有 RapidOCR + OpenCV 前處理；其餘流程依 KING344 常數/方法記錄對齊。
