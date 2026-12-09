# LifeTogether Discord 管理更新（歷史文件）

> 此檔記錄上一版更新。**本次產品版請改讀 [新版操作說明](Discord_Product_v1.md) 與 [部署說明](Product_Deployment.md)**；本次更新包使用 `update.patch`，不使用本文舊 Git bundle。

本次更新以 GitHub `3aa9448ea04b2d2ea091cb37e74774e4b55bda3e` 為基礎。這是主聊天室已部署的版本，使用 SQLite 儲存任務、庫存、食材與分帳，並保留 Google Sheets 整合。

## 已知部署進度

主聊天室已確認原程式上線、20 個工具載入、24 個全域指令同步，以及本機與學校環境原有 12 個測試通過。已提供的設定目標如下。

| 項目 | ID |
|---|---|
| 家庭伺服器 | 1578933571001909258 |
| 聊天頻道 | 1579442042566869022 |
| 操作者 Dzy | 633995822568177674 |

設定腳本的執行成功結果尚未在主聊天室確認。升級會處理既有成員與頻道已存在，以及兩者仍空白的情形。

## Discord 操作

| 指令 | 使用方式 |
|---|---|
| `/family setup` | 管理者指定聊天頻道並登記自己，檢查 Bot 的查看頻道、傳送訊息、讀取訊息歷史及嵌入連結權限。省略頻道時使用目前頻道。重複相同設定保留原資料。 |
| `/family add` | 在 `member` 選取伺服器成員，在 `name` 填寫助理稱呼。稱呼須非空白、80 字以內，且與有效成員稱呼不同。 |
| `/family rename` | 更新助理稱呼，保留 Discord 暱稱與身分組。 |
| `/family remove` | 檢查認領中的任務與涉及該成員的未結清款項，再按確認移除。成員紀錄改為停用，任務、款項和操作歷史保留。 |
| `/family channel` | 檢查新頻道權限，按確認後立即切換聊天頻道。 |
| `/family reminders` | 設定提醒開關、提醒文字頻道及安靜時段。更換既有提醒頻道需要確認。 |
| `/family guide` | 家庭伺服器使用者可閱讀新手教學。 |
| `/family status` | 管理者檢查成員設定、頻道權限、SQLite 完整性與 Discord 指令清單。`retry_sync True` 可重試同步。 |
| `/family history` | 管理者分頁查看成員與設定操作。每頁 8 筆，`page` 從 1 開始。 |
| `/life_dashboard` | 有效家庭成員查看待認領任務、本人認領、低庫存、三天內到期及已過期食材，以及本人應收與應付金額。 |

管理操作會在程式內確認「管理伺服器」權限或 Bot 擁有者身分。確認按鈕也會重新檢查發起者、當下權限和設定版本，120 秒後失效。權限會在資料庫提交成功後更新。私訊通知失敗只留下日誌，已成功登記的成員仍可使用。

自然語言請在聊天頻道 @Assistant Agent，例如「幫我建立明天倒垃圾的家事任務」。管理設定仍使用上述 Discord 指令。

## 提醒設定

開啟提醒時要提供家庭伺服器內的文字頻道，例如 `/family reminders enabled True channel #agent-chat quiet_start 22:00 quiet_end 08:00`。時間採台灣時間 UTC+8，支援跨午夜。起訖都填 `off` 可清除安靜時段，兩者相同會提示修正。

關閉提醒或處於安靜時段時，待發提醒保留，下一輪會再檢查。新設定在下一輪提醒判斷生效，正在發送一批提醒時也會在下一則之前重新讀取設定。每輪最多發送 20 則，其餘保留至後續輪次。管理提醒可使用不同於聊天頻道的家庭文字頻道。

## 資料保存與升級

- 保持現有 `.env`、`creds.json`、`saves/`、`dat/` 與原本 `LIFE_DB_PATH`。本更新包內的 `.env.example` 只有範例。
- 首次啟動會將 Google Sheets 的 `family-members-data`、目前家庭伺服器的 `agent_channel_map`，以及既有提醒環境變數匯入同一份 SQLite 資料庫的 `family` 設定。任務、庫存、食材和款項維持原紀錄。
- 匯入後，以 SQLite 中的家庭設定為準。Discord 的新增、改名、停用、頻道和提醒操作會即時持久保存。後續重啟保留設定，舊 Sheets 成員列不會重新啟用已停用成員。直接修改 Sheets 的管理設定需要另外設計匯入流程，本次管理入口以 Discord 指令為主。
- 家庭資料綁定原 `.env` 的 `DEVELOPMENT_SERVER_ID`。其他伺服器的斜線指令、自動完成、互動按鈕及自然語言訊息均有範圍檢查。請先確認該值為上表家庭伺服器 ID。
- 移除成員時逐筆檢查款項，應收應付淨額剛好抵銷也須先完成結清確認。
- 提醒時間和稱呼是家庭助理設定。程式會保留 Discord 原本的暱稱與身分組。

## 自動同步

3 個工具模組和 5 個 Discord 功能模組均載入成功後，才向 Discord 同步完整指令。任一模組載入失敗會取消啟動，避免發布缺少功能的指令清單。

更新後預期為 26 個頂層指令，展開 `/family` 子指令後共 34 個操作入口。同步失敗後會在連線完成後自動重試，間隔從 30 秒逐步增加至最多 300 秒。管理者可在已可用的 `/family status retry_sync True` 手動重試，原 Bot 擁有者的 `!sync Assistant` 也保留。

## 更新 GitHub

更新包包含完整乾淨程式碼 `project/`，及只含本次新 commit 的 Git bundle。推薦使用 bundle 將完整更新接回原本的 Git 歷史。

在 Windows 解壓縮更新包。回到原本 `Agentic-AI-Integration` 資料夾的 PowerShell，以下指令分別執行。輸入 bundle 路徑時填寫解壓縮後 `LifeTogether-Discord-Management.bundle` 的完整路徑。

```powershell
cd "$env:USERPROFILE\Downloads\Agentic-AI-Integration"
$managementBundle = Read-Host "請貼上 bundle 檔案的完整路徑"
& "C:\Program Files\Git\cmd\git.exe" status --short --branch
& "C:\Program Files\Git\cmd\git.exe" fetch origin
& "C:\Program Files\Git\cmd\git.exe" fetch "$managementBundle" refs/heads/feature/discord-family-management:family-discord-management
& "C:\Program Files\Git\cmd\git.exe" switch family-discord-management
& "C:\Program Files\Git\cmd\git.exe" push -u origin family-discord-management
```

如果 Git 提示有尚未保存的本機修改，先保留輸出讓協作者檢查。上傳後在原 GitHub 專案建立 PR，`base` 選 `main`、`compare` 選 `family-discord-management`，確認差異後合併。

## 更新學校伺服器

建議逐步與協作者核對輸出，先完成 GitHub PR 合併，再進行本節。

### 備份

在 Terminal 7 按 Ctrl+C 停止舊 Bot，再確認目前位於 `/var/lib/private/group02/Final_Project`。先記錄狀態。

```bash
pwd
git status --short --branch
git rev-parse HEAD
```

建立這次升級前的備份。Bot 停止後再執行封存，確保 SQLite 與附屬資料一致。

```bash
management_backup_dir=$(mktemp -d ../Final_Project-before-discord-management.XXXXXX)
chmod 700 "$management_backup_dir"
git rev-parse HEAD > "$management_backup_dir/PRE_DEPLOY_COMMIT.txt"
tar --exclude='./.venv' --exclude='./.git' --exclude='*/__pycache__' --exclude='./.pytest_cache' -czf "$management_backup_dir/project-before.tar.gz" .
ls -lh "$management_backup_dir/project-before.tar.gz"
```

此備份保存本機設定、憑證和資料。主聊天室原有 Google Sheets 儲存格快照另行保留。新家庭管理只會首次讀取 Sheets 設定，後續寫入既有 SQLite。

### 取得更新與驗證

```bash
git pull --ff-only origin main
"$bot_runtime_dir/bin/python" -m pytest tests -v
```

`bot_runtime_dir` 是原 Terminal 7 建立的 `/var/tmp/group02-lifetogether-venv.*` 路徑。如果換過終端機，可用先前備份裡的 `RUNTIME_PYTHON.txt` 找回完整 Python 路徑，再設定 `LIFE_RUNTIME_PYTHON`。請勿把原憑證換成包內的範例。

測試通過後記錄執行環境，並啟動。

```bash
mkdir -p saves
printf '%s\n' "$bot_runtime_dir/bin/python" > saves/runtime_python.txt
bash scripts/run_lifetogether.sh
```

學校專案磁碟有 `noexec`，請使用 `bash scripts/run_lifetogether.sh`。執行環境維持在允許載入原生函式庫的 `/var/tmp`。該位置可能受學校清理政策影響，需要確認長期保存位置。

### Discord 驗收

1. 在家庭伺服器執行 `/family status`，確認頻道、資料儲存和指令清單。
2. 有「管理伺服器」權限者或 Bot 擁有者執行 `/family setup channel #agent-chat name Dzy`。既有操作者的稱呼以既有設定為準，修改請用 `/family rename`。
3. 用 `/family add` 選取隊友，填寫稱呼，再用 `/life_members` 檢查。
4. 用 `/life_dashboard`、`/life_task`、認領按鈕和自然語言測試原有功能。
5. 更換聊天頻道，先按取消驗證設定保留，再重新操作並確認切換。
6. 設定提醒頻道、開關和安靜時段。測試低庫存提醒。
7. 用一般家庭成員帳號測試管理指令被拒絕。
8. 對有認領任務或未結款的測試成員執行移除，確認被阻擋；清除義務後再確認移除。
9. 重新啟動，確認成員、稱呼、頻道和提醒仍保留。

### 背景執行

前景驗收完成後先 Ctrl+C 停止該程序，再執行。

```bash
nohup bash scripts/run_lifetogether.sh > saves/bot-runtime.log 2>&1 < /dev/null &
tail -n 60 saves/bot-runtime.log
```

啟動器會以檔案鎖維持同專案單一程序，並保存 PID 至 `saves/bot-runtime.pid`。學校 Jupyter 使用者服務若被關閉或伺服器重啟，仍需重新啟動 Bot。此方式處理終端機中斷，不包含系統開機自動啟動。

## 回復原版

停止新版 Bot，保留這次 SQLite 和憑證的備份。程式可以透過 GitHub revert 本次 PR，再由伺服器 pull。資料需要恢復時，先核對備份中的 `PRE_DEPLOY_COMMIT.txt` 和封存內容，再選擇要恢復的檔案，避免覆蓋升級後新產生的任務與款項。

舊程式以 Google Sheets 中的舊成員與頻道設定為準。新版 Discord 管理設定仍保存在 SQLite，重新升級會繼續讀取。回退資料應與程式版本一起核對。

## 測試範圍

本更新包含原有 12 個測試，以及管理設定、資料升級、儲存失敗、權限、確認按鈕、同步重試、提醒與自然語言工具撤權的新增測試。

測試以真實 Discord.py 指令、Group、成員選項和按鈕 callback 執行，替代外部 HTTP 與互動傳送。Google、Discord 真實權限、學校模型回覆和伺服器 Python 3.14 的最終行為仍需依本文件在學校環境驗收。

最後驗證結果為 Python 3.12 環境下 **77 個測試通過**。啟動器另通過 Bash 語法檢查與單一程序鎖測試。完整程式碼也通過 Python 編譯檢查。
