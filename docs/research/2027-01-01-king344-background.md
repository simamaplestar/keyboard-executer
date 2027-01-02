# KING344 為什麼切走視窗後還能掛機？

[查閱 12 版功能總覽、地圖與欄位對照](2027-01-01-king344-features.html) · [用 Excel 開啟 196 欄字典](2027-01-01-king344-settings.csv)

這份下載包把「看見遊戲畫面」和「讓遊戲收到操作」分開處理。以楓星為例，使用者切到瀏覽器後，只要遊戲仍在更新畫面、也接受指定給它的按鍵訊息，就有條件繼續自動操作。**能被別的視窗蓋住、能最小化、完全不影響前景打字，是三種不同的能力。**

> **安全提醒**　Microsoft Defender 兩度記錄成功隔離 `KING/win64.exe`，後來原路徑又出現同名檔案，並有一筆暫時排除的設定變更。請先停用這包程式，檢查防護紀錄。詳見下方的安全紀錄。

## 不同版本的設定

`profile_config.ini` 第 2 行選的是「經典版」。以下是各版本 `profiles/<版本>/settings_MS.INI` 的實際內容。行號可用來比對同一份下載包。

| 版本 | 畫面擷取 `capturemode` | 方向鍵 `directionkeymode` |
|---|---|---|
| 楓星 | 背景（第 93 行） | BG Extended（第 51 行） |
| 經典版 | 隔離（第 63 行） | DRV Interception（第 52 行） |
| 國際版 | 前景（第 81 行） | DRV Interception（第 52 行） |

「經典版」和「國際版」都選了同一種方向鍵輸入，擷取模式卻不同。[Interception 專案](https://github.com/oblitum/Interception)處理的是輸入裝置。單憑有安裝包或選到這個模式，無法推斷驅動已安裝、按鍵只會進入遊戲，或「隔離」代表獨立桌面。方向鍵的設定也不能代表所有按鍵及滑鼠。

## 元件實際具備哪些能力？

### 畫面擷取

- `KING/WgcCore.dll` 內有 Windows Graphics Capture 的視窗擷取物件和影格緩衝區，並提供 `wgc_create`、`wgc_grab`。Windows 支援[指定單一視窗作為擷取目標](https://learn.microsoft.com/en-us/windows/win32/api/windows.graphics.capture.interop/nf-windows-graphics-capture-interop-igraphicscaptureiteminterop-createforwindow)，即使目前工作的是瀏覽器，擷取目標仍可保持在遊戲。
- 這個元件會用 [`IsIconic`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-isiconic) 檢查視窗是否最小化，並有 `WGC target is unavailable or minimized` 的錯誤分支。若遊戲[暫停繪製](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/dxgi-status)，擷取端也可能收不到新畫面。不能從遮住視窗時可用推論最小化後也可用。
- `KING/Jiro.dll` 的 `cc_capture_window_bgra` 會呼叫 [`PrintWindow`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow)，還另有桌面擷取功能。未確認每個版本實際選了哪一種。

### 鍵盤輸入

一般鍵盤輸入跟著[鍵盤焦點](https://learn.microsoft.com/en-us/windows/win32/inputdev/about-keyboard-input#keyboard-focus-and-activation)走。檢查 `Charlie/Kevin.dll` 的函式呼叫，可以分辨兩種做法。

- `ic_post_key` 會用 [`PostMessageW`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew) 把按鍵訊息放進指定視窗所屬執行緒的佇列，也能標示[延伸鍵](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-keydown)。這和楓星的 `BG Extended` 設定吻合。程式還會在特定條件下嘗試 [`SetFocus`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setfocus)，因此無法承諾前景打字完全不受影響。訊息成功排入佇列，[遊戲仍可能忽略它](https://devblogs.microsoft.com/oldnewthing/20250319-00/?p=110979)。
- `ic_send_key` 和 `ic_send_mouse` 會用 [`SendInput`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput) 送進 Windows 的一般輸入系統。這個 API 沒有指定目標視窗的參數。包內另有 `Charlie/interception/_interception.pyd` 和驅動安裝包。

## 和 Keyboard Executor 的差異

專案原本的 Windows 背景模式已使用 [PrintWindow](../../src/keyboard_executor/platforms/win32/capture.py#L169) 和 [PostMessageW](../../src/keyboard_executor/platforms/win32/input.py)，也會處理[方向鍵的延伸鍵標記](../../src/keyboard_executor/platforms/win32/input.py)。背景模式取得視窗時會[檢查最小化狀態並略過前景切換](../../src/keyboard_executor/core/player.py)。

KING 另有 WGC 擷取元件，按鍵訊息函式也可能調整焦點。若畫面更新停住，就要區分遊戲有沒有繼續繪製，以及擷取端有沒有拿到新影格。若畫面持續更新但角色不動，才比較像是遊戲沒有處理輸入。單獨更換擷取方式無法保證遊戲接受按鍵。

## Keyboard Executor 實機驗證

2027 年 1 月 1 日，在 Windows 上使用 Keyboard Executor 現有背景模式（程式碼版本 `2e718c7`）驗證「瀏覽器保持前景時，楓星角色能不能移動」。全程沒有載入 KING 的元件。下列結果只適用於這次測試。

### 先用一般視窗確認輸入有送達

74 項相關自動測試通過。另用兩個 Windows 程序實測，讓原生文字欄位被另一個視窗完全蓋住。輸入 `AC`、按左方向鍵、插入 `B` 後，欄位顯示 `ABC`，兩次背景截圖均有像素變化。這驗證了文字欄位有處理方向鍵，不能據此判定所有遊戲都會處理。

其中一次測試在文字游標左移後觀察了 71 次，接收執行緒的 [`GetKeyState`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getkeystate) 都沒有回報左方向鍵處於按下狀態。這說明「程式收到按鍵訊息」和「程式查到按鍵正按著」可能有不同結果。沒有直接證據顯示楓星採用哪一種機制。

### 原背景模式在楓星的結果

遊戲視窗維持還原狀態。瀏覽器和其他視窗共同遮住遊戲，測試前後各抽查 126 個畫面位置，都沒有露出遊戲。依使用者授權，僅送出一次左方向鍵，實測按下至放開約 151 毫秒。

| 要驗證的事 | 觀察結果 |
|---|---|
| 瀏覽器是否保持前景 | 140 次取樣均為同一個瀏覽器視窗。沒有讀取瀏覽器內容或驗證實際打字。 |
| 楓星是否持續更新 | `PrintWindow` 可讀取遊戲。按鍵後的 14 張畫面相對按鍵前最後一張，中央區域各有約 4.8% 到 8.0% 的像素出現明顯變化。 |
| 角色是否移動 | 使用專案的[小地圖定位](../../src/keyboard_executor/core/minimap.py#L21)，按鍵前 5 張與之後 14 張的黃點位置完全相同。最後一張距按下約 2.06 秒。 |

**原背景模式結論**　在這次測試裡，背景畫面能更新，單次方向鍵沒有造成可測得的位移。對只包含按鍵與延遲的腳本，優先問題是確認目標對背景輸入的反應。此結果沒有證明遊戲永遠不接受背景按鍵，也沒有驗證 KING 在相同條件下的表現。若要保持瀏覽器可打字，任何會將焦點轉給遊戲的方案都不符合需求。

### 新版背景相容模式

一般背景輸入延長到 300 毫秒仍沒有位移。加入目標輸入佇列的鍵盤焦點後，同一按鍵能帶動角色。這是在 Keyboard Executor 中獨立實驗得到的結果，無法由此推斷 KING 每個版本的實作。

初版遇到 [SetFocus](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setfocus) 啟用整個視窗的情形，實測兩次在按下方向鍵之前楓星就變成前景。送鍵前再檢查只能讓腳本停止，無法防止這個切換。以單一焦點通知做對照，前景保持不變，卻沒有位移。

修正版以 [GetGUIThreadInfo](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getguithreadinfo) 驗證狀態，僅在必要時將工作執行緒與目標執行緒[短暫連接](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-attachthreadinput)。設定焦點前先請求 [LockSetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-locksetforegroundwindow) 保護前景，設定完成後立刻解除。Windows 可能拒絕，實測曾在背景啟動時遭拒，此時不會設定焦點或送按鍵。按鍵期間不持有保護。沒有變更系統前景鎖定逾時。

以同一份 JSON 由 RunController 載入，再由 Player 執行。每輪右、右、左、左，設定每次 270 毫秒，固定 3 輪。只觀察遊戲及視窗、焦點代號，不讀取前景文字。以下為加上前景保護後各一次完整執行的結果。

| 地點 | 起始 X | 第 1 輪後 | 第 2 輪後 | 第 3 輪後 | 楓星成為前景的取樣 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 冰原雪域市集 | 147.7 | 156.5 | 160.6 | 167.3 | 0 / 860 |
| 大和區・墓地前 | 117.7 | 117.5 | 117.4 | 117.5 | 0 / 880 |

X 以各張小地圖的角色黃點位置量測，單位為遊戲視窗內的像素。第一、二輪以次輪起跑前的位置計算，第三輪取停止後的穩定位置。雪地放鍵後角色仍會滑行，該次偏移 19.6 像素。墓地前三輪最終差 0.2 像素。不同地圖應各自量測，不能直接套用同一種補償。

雪地一輪完整回放中，860 次取樣的前景和打字焦點維持原狀。墓地前測試時前景曾換成其他視窗，楓星仍留在背景。未驗證瀏覽器實際收到的字元。這些測試均為短按與停頓，沒有在遊戲內執行原本的長按、攻擊或聊天腳本。

### 交付版本與重現範圍

本機 [Keyboard Executor 使用說明](../../packaging/dist/background-compat-20270101/使用說明.txt)與[兩地往返的取樣圖](../../packaging/dist/background-compat-20270101/往返實測.html)存放於獨立的打包資料夾。本機可用捷徑，[Windows x64 可攜 ZIP](../../packaging/dist/background-compat-20270101/KeyboardExecutor-Windows-x64-Background-20270101.zip) 解壓後則雙擊 `啟動背景相容版.cmd`。這兩種方式都會選用獨立的測試資料夾，開啟後須自行按「執行」。目標可被蓋住，請保持展開。原始測試圖片只留在本機，沒有打進 ZIP。

實機往返測試後，版本 `5fcec25` 再補足子腳本的模式檢查、逐字檢查接收欄位、Enter 放鍵失敗時重試，以及焦點操作失敗後的視窗順序復原。更新後的程式碼以自建 Windows 視窗重新測試，收到的文字為 `ABC`，前景視窗 264 次取樣均相同。最終封裝檔通過自我檢查，12 個相關模組的程式邏輯也與來源相符。沒有再向遊戲送鍵，未在遊戲實測最終封裝檔或長時間執行。

本機測試版沿用程式內的基礎版號 1.1.0。ZIP 已在含中文、括號與空格的新路徑解壓，兩份腳本均可解析，啟動檔的自我檢查成功。測試資料夾缺少時，啟動檔會中止。專案整套測試曾兩次中途停止，後來分組核對 2,587 個收集到的案例，2,577 個通過，10 個略過。分組執行沒有驗證所有測試在同一個行程中依序執行時的影響。

## 安全紀錄與查證範圍

- `KING/ARCHITECTURE.md` 與 `Charlie/ARCHITECTURE.md` 內容相同，描述名為 Process Hider 的程序隱藏專案。這段文字無法證明哪個檔案實作了該功能，或此功能曾經執行。另有一份 `profiles/C服/img/cv2/utils/imgsys.exe` 位於圖片資料夾，尚未確認用途。
- 啟動器、`KING.exe` 與 `Charlie.exe` 的程式資訊清單均要求系統管理員權限，Windows 的 [Authenticode 簽章檢查](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature)均顯示 `NotSigned`。啟動器內有 `Protect64.bat` 相關錯誤訊息。該批次檔第 9–12 行會嘗試透過排程，以[高權限的 SYSTEM 帳戶](https://learn.microsoft.com/en-us/windows/win32/services/localsystem-account)執行 `KING/win64.exe`。
- 本機 Defender 的[事件 1116、1117、5007](https://learn.microsoft.com/en-us/defender-endpoint/troubleshoot-microsoft-defender-antivirus)顯示，`KING/win64.exe` 兩度被判為 `Trojan:Win32/Wacatac.A!ml`，兩次隔離處置都回報成功。隨後同一路徑出現在 `TemporaryPaths` 的新增紀錄，Windows 也再次回報檔案存在。無法確認誰改動設定、後來的檔案是否與原檔完全相同，或該檔案曾成功執行。這些紀錄無法證明整台電腦已受感染，也無法證明該檔案是背景操作所必需。
- 建議先關閉這包程式，在 [Windows 安全性保護歷程記錄](https://support.microsoft.com/zh-tw/windows/security/windows-security/protection-history-in-the-windows-security-app)核對處置狀態，檢查有無仍生效的相關排除項目，並執行[完整掃描](https://support.microsoft.com/zh-tw/windows/security/threat-malware-protection/virus-and-threat-protection-in-the-windows-security-app)。
- 對 KING 的研究以設定檔、Windows 執行檔與 DLL 的靜態檢查、既有程序路徑及 Defender 紀錄為依據。我沒有啟動下載的程式、變更防護設定、還原隔離檔或安裝驅動。對再次出現的 `win64.exe` 只查了檔案資訊，未讀取內容。未取得 KING 主程式執行時的模式選擇紀錄，無法確認每項設定和函式的一對一關係，也未驗證經典版「隔離」的實作。上述遊戲測試只使用本機開發的 Keyboard Executor 或其測試程式。
