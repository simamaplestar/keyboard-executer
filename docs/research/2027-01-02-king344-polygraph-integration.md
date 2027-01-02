# KING344 測謊逆向與 Keyboard Executor 整合紀錄

2027 年 1 月 2 日。對象為 `KING344_多版本_更新經典版與楓星測謊` 下載目錄；全程唯讀，沒有啟動 KING344、`win64.exe` 或任何 DLL，也沒有連絡外部服務。

## REA 與脫殼檢查

- REA 靜態檢查確認 `KING/KING.exe` 為 x64、匯入 `python313.dll` 與其他 DLL；`Ichiro.dll` 具模板比對與 OpenCV ONNX 介面，`Jiro.dll` 具 `PrintWindow` 視窗擷取，`WgcCore.dll` 具 Windows Graphics Capture，`Charlie/Kevin.dll` 具 `PostMessageW` 輸入。
- 後續以靜態工具脫殼確認主程式為 **Enigma Protector 保護的 Nuitka standalone**（詳見 `2027-01-02-king344-unpacked.md`）。
- 從常數與方法名稱可知 KING344 同時具備：
  - **題型 T**：`type_t_picker_341`、`type_t_rescue_343`、`model_package_344` 與 `CaptchaSolver._solve_type_T_screen` 等，處理「請按照號碼順序輸入文字」的輪播圖片題。
  - **RONA 選圖題**：`RONA_Q/` 題目模板與 `RONA_A/` 答案模板比對（`IFURAICorrect`、`RUmachine`、`RUrobot`、`WhoRU` 等圖檔）。
  - **經典版**：`polygraph_classic*.png` 與 `ClassicTProvider`（`huoyan`、`gemini`、`openai` 等）外部辨識流程。

## 實際楓星測謊形式與整合結果

2027 年 1 月 2 日確認實際楓星測謊畫面是 **題型 T**：

- 橘色時鐘計時圖示。
- 標題「請按照號碼順序輸入文字。（不區分大小寫）」。
- 同一位置輪播含單一字元與順序編號的圖片。
- 文字輸入框與「確認」按鈕。

必須在時限內把編號 1、2、3 對應的字元依序輸入並按確認，**只點選答案圖片無法通過**。因此專案改用既有的「號碼順序圖片文字」流程並更名為 **自動測謊**：

- GUI 腳本編輯器的「自動測謊」按鈕與對話框（原本的圖片順序輸入設定，腳本 JSON 仍使用相容的 `sequence_input` 欄位）。
- 單框選完整面板（提示、輪播圖片、輸入框、確認按鈕）；背景每秒以本機 OCR 檢查提示，命中「請按照號碼順序輸入文字」及其繁簡／空白／標點變體才啟動。
- 收集輪播圖片，交由設定頁的支援圖片 AI 模型辨識字元與編號；輸入前以本機影像處理定位輸入框與確認按鈕，輸入三個字元後只點一次確認。
- 共用 18／20／30 秒期限與消失驗證；長按與延遲可被合作式暫停中斷；背景模式使用 `PrintWindow`。
- 先前的 RONA 答案模板點擊實作已移除，避免與實際楓星題型不符。

## 驗證與限制

- 自動測試涵蓋提示正規化、輪播收集、AI 字元辨識、截止時間、暫停與恢復、背景擷取、輸入與確認流程、設定驗證／往返與 GUI 對話框。
- 仍需在真實楓星測謊彈窗上以實際畫面驗收；AI 模型需支援圖片，且輪播速度、縮放或遮擋可能影響成功率。經典版 LIE DETECTOR 與其他伺服器題庫不在本次範圍。
