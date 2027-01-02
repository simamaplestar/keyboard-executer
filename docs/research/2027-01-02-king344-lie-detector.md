# KING344 如何處理測謊

2027 年 1 月 2 日 · 本機靜態檢查 · 檔案路徑均相對於 `KING344_多版本_更新經典版與楓星測謊` 下載目錄

**這份下載包中，楓星的測謊警報和提示音已開啟，AI 題目選項關閉。經典版的 AI 題目選項已開啟，另有專用的服務商設定。** 目前最有把握的推論是，兩版都可能辨識測謊視窗，經典版還有將題目交給其他辨識服務的選項。尚無實際作答紀錄可以證實哪一版能全自動通過。

`profile_config.ini` 第 2 行記錄的是「經典版」。這只能代表下載目錄當下保存的選擇。檔名提到「更新經典版與楓星測謊」，不代表兩版機制或預設值相同。

## 兩版的差別

下表按設定檔的 1 和 0 分別解讀為開和關，括號內為檔案行號。兩版的來源分別是 `profiles/楓星/settings_MS.INI` 和 `profiles/經典版/settings_MS.INI`。

| 設定 | 楓星 | 經典版 |
| --- | --- | --- |
| 測謊警報 `polygraphalert` | 開（174） | 開（174） |
| 提示音 `alertbeep` | 開（178） | 關（176） |
| AI 題目選項 `airiddle` | 關（176） | 開（175） |
| 疑似畫面比對信心值 `polygraphconf` | 有（184） | 有（179） |
| 題目相關重新登入選項 `airiddlerelogin` | 關（177） | 關（200） |
| 測謊相關換頻選項 `polygraphchannelchange` | 關（175） | 關（204） |

比對 `profiles/*/settings_MS.INI` 共 12 份設定，6 份有開測謊警報，其中只有 3 份同時開啟 AI 題目選項。警報與 AI 可以分開設定。無法從這些數值確認通知對象、是否等真人接手，或玩家執行時有沒有改過選項。

## 哪些證據和自動作答有關

**辨識提示視窗。** 兩版各自有 `img/ui/polygraph.png`，檔案內容不同。搭配各自的 `polygraphconf` 欄位，合理推測其中一項用途是辨識測謊提示。這只能解釋程式如何知道有提示，仍無法確認它如何讀題或選出正確答案。

**經典版有獨立服務商欄位。** `AI_KEY.json` 第 3–5 行分開保存一般服務商與 `ClassicTProvider`、`ClassicTProviders`。這份檔案中經典版相關的單一選擇記為 `huoyan`，清單另列 Gemini 和 OpenAI。12 版之中只有經典版含有 `img/captcha/polygraph_classic_t.png` 和 `img/captcha/confirm_classic_t.png`。兩處名稱相符，支持經典版某類題目有獨立處理選項。這些名稱不能證明曾經上傳圖片、服務的實際身分、使用次序、是否由真人答題或最終答案如何送出。也沒有理由把經典版的選擇直接套到楓星。

**本機附有辨識模型。** `KING/rapidocr/config.yaml` 第 4–6 行與 `KING/rapidocr/models/` 可確認套件附有文字偵測、方向分類、文字辨識元件。`models/best.onnx` 的可讀中繼資料將任務標為 `detect`，唯一類別為 `item`。這些材料沒有將某個模型與測謊解題直接連起來。另有 `DNN/models/` 下兩個含 `char` 的模型檔，僅從名稱無法判定用途。

## 三個容易誤判的地方

- **題庫圖檔有大量共用。** 逐檔計算 12 版 `img/captcha/` 下 PNG 的 SHA-256，楓星 23 個檔案有 22 個可在其他版本找到完全相同的內容。其中 `profiles/楓星/img/captcha/RONA_Q/` 下 14 個檔案的相對路徑和內容都和 C 服相同。經典版 10 個檔案也有 8 個與其他版本共用。這些是檔案數，無法當作可解的題數。
- **文字出現「題庫」不代表有題庫。** `KING/opencc/dictionary/STPhrases.txt` 第 47933 行只是「题库系统」與「題庫系統」的繁簡轉換。
- **聊天回覆不等於驗證答案。** `AutoReply.txt` 第 1、16、59–63 行把「測謊」和「測蔬」等可能誤讀列為聊天關鍵字，對應的是聊天短句。「手動」「人工操作」也只是聊天關鍵字。

## 檢查範圍與安全紀錄

查閱了 240 份文字類檔案，另只核對 AI 設定的欄位名稱與服務商選項。檢查可讀字串、模型中繼資料與圖檔雜湊時沒有載入或執行套件，也沒有還原隔離檔、讀取被標記檔案的內容、聯絡服務商或傳送任何遊戲畫面。報告不含金鑰、服務位址或個人資料。缺少可驗證的執行紀錄，因此無法確認實際的資料流向、答題方式與成功率。

**建議先別執行這個下載包。** 本機 Windows Defender 作業記錄顯示，2027 年 1 月 1 日 22:02 和 22:10 兩度將此下載目錄的 `KING/win64.exe` 標記為 `Trojan:Win32/Wacatac.A!ml`，兩次隔離都回報成功。22:12 有同一路徑的暫時排除設定新增紀錄。查核時同一路徑仍有檔案，無法確認是否為原檔、誰變更設定或電腦是否遭入侵。可在 [Windows 安全性保護歷程記錄](https://support.microsoft.com/zh-tw/windows/security/windows-security/protection-history-in-the-windows-security-app) 檢查處置，事件編號 1116、1117、5007 的定義見 [Microsoft Defender 事件說明](https://learn.microsoft.com/en-us/defender-endpoint/troubleshoot-microsoft-defender-antivirus)。

2027 年 1 月 2 日 02:11（台灣時間）以本機程序路徑核對時，下載目錄下的 `Charlie/Charlie.exe` 仍在執行，開始時間為前一天 22:05。上述兩筆隔離針對 `KING/win64.exe`。這些紀錄不足以判定 Charlie 是否有害，也無法證明它負責測謊。查核期間沒有關閉任何程式或修改防護設定。
