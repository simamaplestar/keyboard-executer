# KING344 主程式靜態脫殼與內容盤點

2027 年 1 月 2 日。對象為 `KING344_多版本_更新經典版與楓星測謊/KING/KING.exe`。全程唯讀原檔，只在 `/tmp` 的工作副本上執行靜態工具；沒有啟動 KING.exe、win64.exe 或任何 KING 元件，也沒有連絡授權或驗證服務。

## 保護與脫殼

- PE 檢查確認 `KING.exe` 是 **Enigma Protector** 保護的 x64 程式：9 個區段只有 `.rsrc` 有名稱，其餘原始資料區段熵值約 8.0；最後一個區段含 Enigma Protector 的 Taggant 憑證字串，匯入 `python313.dll` 等 DLL。
- 以開源靜態脫殼工具 [ashduino101/EnigmaUnprotector](https://github.com/ashduino101/EnigmaUnprotector) 在工作副本上還原：解出 loader 的 XOR 區塊、解密並解壓 metadata 與各區段。
  - 產生 `KING.unprotected.exe`（153,325,568 bytes，9 個區段，原始區段大小與虛擬大小一致）。
  - 產生 `KING.loader.exe`（11,968,512 bytes）。
- 脫殼後確認為 **Nuitka standalone**（字串含 `nuitka`/`Nuitka`），非 PyInstaller。內嵌 `.bytecode` 錨點在 `+0xD60`，constants blob 23,750,390 bytes、3,472 個 chunk；CRC32 `0x8AA17BDF` 驗證通過。
- 以 HEXPYRION 靜態 devirt：
  - `.bytecode` chunk 內 477 個 marshal code object 已還原為 Python 3.13 `.pyc`（多為標準庫）。
  - 3,470 個原生編譯模組抽出常數池，其中第一方模組 37 個。
  - Nuitka 原生模組沒有保留 code-object body，`--emit-all-source` 只還原到 import、class／method 名稱與 docstring 常數；函式主體覆蓋率為 0%，不能當作完整原始碼。

## 還原出的第一方模組與架構

主要模組（常數池見 `app-constants/`）：

- `__main__`、`__parents_main__`：`MapleBot` 主程式、GUI、設定、授權、導航、測謊流程控制。
- `Riddle_solver_344`（4,030 個常數、6,843 個字串）：`CaptchaSolver` 與 `Ichiro`／`Jiro` 包裝。
- `native_vision`、`vision_api`、`capture_api`、`desktop_capture_321`、`wgc_capture_333`：對應 `Ichiro.dll`、`Jiro.dll`、`WgcCore.dll` 的影像比對、桌面擷取與 Windows Graphics Capture。
- `charlie_input_client_322`：對應 `Charlie`／`Kevin.dll` 的輸入客戶端。
- `type_t_picker_341`、`type_t_rescue_343`、`type_t_picker_341`：題型 T 的挑選與救援。
- `model_package_344`：載入 `models/`、`DNN/models/` 的本機模型。
- `license_system`、`license_check_state`、`gk_restart_checkpoint`：授權與重啟狀態。
- `CLASSIC_MOTION_SIMULATOR.*`、`CLASSIC_THIRD_FEATURE_LAB.*`：經典版 T 題型的運動追蹤、軌跡預測、粒子濾波與邊緣形狀追蹤。

從常數與方法名稱可確認的行為：

- **楓星 RONA**：`RONA_Q/` 比對題目圖，命中後到該題 `RONA_A/` 找答案，未命中才退回全域 `RONA_Q/RONA_A/`；支援 `binary`／`canny` 比對方法、候選排序、接近平手處理與點擊抖動（`rona_click_jitter`）。這與先前的靜態圖片檢查一致。
- **經典版 T 題**：固定找 `polygraph_classic.png`／`polygraph_classic_t.png`，以 `ClassicTProvider` 路由到 `huoyan`、`gemini`、`openai`、`claude`、`custom` 等 provider；含題目區域準備、答案確認、貼上與重試流程。火眼預設端點常數為 `http://dt1.hyocr.com:8080`。
- **AI 猜謎**：`Riddle_solver_344` 內有 `_ask_gemini`、`_ask_openai_compat`、`_ask_claude`、`_ask_huoyan`、`_ask_classic_t_answer`、`_ask_classic_t_huoyan`、`_ask_classic_t_ai_http` 等方法。
- **設定與授權**：常數包含 `AI_KEY.json`、`settings_MS.INI`、`profile_config.ini`、`license.INI`、`WORKER_URLS`、授權綁定／解綁／轉移與監控模式的訊息字串。
- **其他**：`CLASSIC_THIRD_FEATURE_LAB` 另含多個版本的 `edge_shape_follower_*`、`motion_tracker_330`、`trajectory_forecast` 等實驗性流程。

## 產物位置與限制

- 還原檔與抽出資料保存在 `C:\Users\puddi\Downloads\KING344_reverse\`：
  - `KING.unprotected.exe`、`KING.loader.exe`
  - `app-constants/`：37 個第一方模組的常數 JSON（含 `.strings.txt` 全字串）
  - `bytecode_pyc/`：477 個標準庫 `.pyc`
  - `nuitka-outlines/`：模組 import／class／method 名稱與 docstring 大綱
  - `module-list.txt`：3,472 個模組清單
- 這些檔案仍來自未信任下載包，**不要執行**；原下載包仍含先前記錄的 `win64.exe` 與可疑內容。
- 函式主體是原生 x64 程式碼，靜態工具只還原到常數與介面大綱；若要逐一還原控制流程，需在隔離環境做進一步反組譯或動態記憶體擷取。本次未做動態執行。
