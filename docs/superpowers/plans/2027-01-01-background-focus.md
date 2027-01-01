# Windows 背景相容模式 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** 在其他視窗遮住目標時，使使用者可繼續在前景打字，目標仍能接收方向鍵。

**Architecture:** 背景輸入後端選擇性管理目標輸入佇列的焦點。Player 負責回放結束清理，設定和各入口共享同一種模式。

**Tech Stack:** Python、ctypes、Win32、PySide6、pytest、PyInstaller。

**Spec:** [設計](../specs/2027-01-01-background-focus-design.md)

## Global Constraints

保留原有模式和舊版執行檔，不批次改寫腳本。不可切換前景或退回全域輸入。實機驗收遵守使用者授權，禁止自行擴大範圍。

## Review Focus

1. 工作執行緒僅短暫連接目標，前景及其焦點不受影響。
2. 異常、停止及換窗的放鍵、身分驗證與焦點復原。
3. 拒絕不合法模式，舊背景腳本載入時套用相容模式，明確指定的前景模式維持原樣。
4. 編輯、執行、CLI 及規則引擎傳遞一致。
5. Windows 實測與套件驗收，揭露未涵蓋範圍。

### Task 1: 目標焦點和按鍵生命週期

**Files:** 新增 `src/keyboard_executor/platforms/win32/background_focus.py`、`tests/platforms/test_win32_background_focus.py`，修改 `src/keyboard_executor/platforms/win32/input.py`、`src/keyboard_executor/core/player.py` 及播放測試。

- [x] 撰寫測試。以替身驗證只連接目標、保留視窗順序、失敗不送、視窗代號重用、換窗放鍵及停止清理。
- [x] 執行 `python -m pytest -q tests/platforms/test_win32_background_focus.py`，確認缺少相容模式而失敗。
- [x] 實作 `Win32InputBackend(background_mode=True, background_focus=True)`，綁定目標、每次驗證身分、必要時設定目標鍵盤焦點。`set_target_window(None)` 先放鍵再清理。
- [x] 播放結束、錯誤或手動停止都要清理。執行新測試、既有背景輸入及播放測試，檢查自有 Windows 視窗。全部通過再提交程式與測試。

### Task 2: 腳本設定、操作介面與 Windows 驗收

**Files:** 修改 `src/keyboard_executor/` 下的 `core/models.py`、`platforms/factory.py`、`core/rule_engine.py`、`cli.py`、編輯器、列表及執行控制器，更新對應測試、`core/ai/manual.py`、`README.md` 和 `docs/usage-guide.md`。

- [x] 撰寫設定往返、非法組合、編輯器切換和執行入口測試，先以 `python -m pytest -q -k background_focus` 確認缺少設定而失敗。
- [x] 新增 `ScriptSettings.background_focus`，工廠將選項交給工作 1 的後端。Windows 預設啟用背景相容模式，手動選回一般背景模式則明寫 `false`。
- [x] 驗證舊背景腳本、指定的前景選項、錄製、編輯器、AI 提案和命令列使用一致的模式，讀取舊檔不改寫內容。
- [x] 加入模式選項、提示、摘要與操作說明。執行選定測試與 `python -m pytest -q`，提交通過的變更。
- [x] 使用獨立輸出路徑打包 Windows 執行檔，確認封裝內容及啟動，驗證背景位移與前景焦點。記錄受限或未通過項目。
