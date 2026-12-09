# LifeTogether 產品版：更新與部署

此版基於 main `2ace31f3b1949df3bf8b8a3d481dc45caef4c7c8`。日常操作見 [Discord_Product_v1.md](Discord_Product_v1.md)，測試範圍見 [Product_Test_Report.md](Product_Test_Report.md)。

## 更新包包含什麼

- `project/`：完整乾淨程式碼、測試與文件，沒有真實設定或資料庫。
- `update.patch`：相對上述 main 的完整差異，可接回你們原本的 Git 歷史。
- `Apply-Update.ps1`：Windows 套用輔助程式；檢查基準和本機修改，建立新分支並套用、暫存差異，不會自動 commit、push 或合併。
- `MANIFEST.json`：基準版本與 SHA-256 檔案校驗。
- 本說明、新版使用說明與測試紀錄。

保留你們原本的 Git 專案。不要把整個乾淨 `project/` 蓋過學校執行目錄，也不要把 `.env.example` 改成 `.env` 去取代現有設定。新版本不附帶你們的 token、Google 金鑰、SQLite 或 Notebook。

## 一、在 Windows 套用到 Git

1. 下載、解壓縮 `LifeTogether-Discord-Product-v1.zip`。
2. 進入解壓後的 `LifeTogether-Discord-Product-v1` 資料夾，在這裡開啟 PowerShell。
3. 你的原專案若仍在先前路徑，執行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Apply-Update.ps1 -Repository "$env:USERPROFILE\Downloads\Agentic-AI-Integration"
```

此命令只對這次 PowerShell 程序允許執行本地更新腳本。腳本會找 `git`，找不到時使用你先前的 `C:\Program Files\Git\cmd\git.exe`。

腳本會先確認已追蹤檔案沒有未保存修改，fetch origin，核對 main 的基準，再建立 `fix/lifetogether-product-v1` 分支，檢查 patch 並套用到暫存區。未追蹤的 `Untitled.ipynb` 不會被加入。若基準已被隊友更新、目標分支已存在、或有檔案衝突，會停止並顯示原因；保留輸出交給協作者核對即可，不需要重設／強制覆蓋工作區。

4. 成功後，回原 Git 專案查看變更摘要：

```powershell
cd "$env:USERPROFILE\Downloads\Agentic-AI-Integration"
& "C:\Program Files\Git\cmd\git.exe" diff --cached --stat
& "C:\Program Files\Git\cmd\git.exe" status --short --branch
```

5. 確認後提交並上傳新分支：

```powershell
& "C:\Program Files\Git\cmd\git.exe" commit -m "Improve LifeTogether Discord forms and reliable household workflows"
& "C:\Program Files\Git\cmd\git.exe" push -u origin fix/lifetogether-product-v1
```

若 Git 尚未設定作者，使用你自己的姓名和 GitHub email 設定 `git config user.name`、`git config user.email` 後再 commit。不要改用別人的身分。

6. 到 [原專案](https://github.com/cs114062108/Agentic-AI-Final-Project) 建立 Pull Request：base `main`，compare `fix/lifetogether-product-v1`。標題可填「完善 Discord 表單操作與家庭生活流程」。說明可直接使用 `project/docs/PR_Description.md`。確認差異後合併，再更新學校。

熟悉 Git 的維護者也可自行在對應 main 建立分支，執行 `git apply --check --index update.patch`、`git apply --index update.patch`。patch 不包含重建的 Git 歷史。

## 二、停止學校舊 Bot，先做新備份

在執行 Bot 的 Terminal 7 按 **Ctrl+C**。不要在舊 Bot 還運作時另外啟動第二份。接著逐段執行：

```bash
cd /var/lib/private/group02/Final_Project
pwd
git status --short --branch
git rev-parse HEAD
runtime_python=$(cat saves/runtime_python.txt)
"$runtime_python" --version
```

你先前的 Python 位於 `/var/tmp/group02-lifetogether-venv.b9VQCd/bin/python`。`saves/runtime_python.txt` 會沿用這個指標，不需要再用可能未定義的 `$bot_runtime_dir` 寫一次。

建立**現在這次**的備份。之前 `Final_Project-before-discord-management.UjECpL` 的備份早於家庭設定和新增成員，不能替代這次備份。

```bash
product_backup_dir=$(mktemp -d ../Final_Project-before-product-v1.XXXXXX)
chmod 700 "$product_backup_dir"
git rev-parse HEAD > "$product_backup_dir/PRE_DEPLOY_COMMIT.txt"
tar --exclude='./.venv' --exclude='./.git' --exclude='*/__pycache__' --exclude='./.pytest_cache' -czf "$product_backup_dir/project-before.tar.gz" .
chmod 600 "$product_backup_dir/project-before.tar.gz"
ls -lh "$product_backup_dir/project-before.tar.gz"
```

這份備份含私人設定，留在伺服器，不要傳 Git。上面會保留專案內 SQLite、設定與 Notebook；如果 `LIFE_DB_PATH` 指向專案外，還需要下節的新備份工具取得該資料庫的一致快照。

## 三、合併後更新程式與依賴

確認 GitHub PR 已合併後：

```bash
git pull --ff-only origin main
"$runtime_python" scripts/backup_lifetogether.py
"$runtime_python" -m pip install -r requirements.txt
"$runtime_python" -m pytest -q
```

第二行使用新備份工具，在首次啟動新版前保存一致 SQLite 快照，也能處理專案外的 `LIFE_DB_PATH`；請記下它回報的備份目錄。此時程式已拉新版本，但資料還沒經新版啟動修改；上一節 tar 則保留舊程式。

若 Git 顯示有追蹤檔案修改或不能 fast-forward，先停在這裡核對，不強制覆蓋。原本未追蹤的 Notebook 可保留。若依賴安裝或測試失敗，保留輸出並先不要啟動新版。

**必須更新 requirements**：此版的表單內選人需要 `discord.py>=2.7,<3`。只拉程式、沿用較舊 SDK 會無法載入元件。學校專案磁碟先前有 noexec 限制，因此持續使用 `/var/tmp` 的既有 Python，使用 `bash` 呼叫啟動腳本。

## 四、啟動並檢查

```bash
bash scripts/run_lifetogether.sh
```

正常情況應看到 3/3 工具模組、25 個工具、5/5 Discord 功能模組，並同步 27 個全域頂層指令。完整展開後有 35 個斜線操作入口。依現有設定仍連到學校 `qwen3-14b` 和原本 Google Sheets。

若指令暫未出現，可在桌面 Discord 按 Ctrl+R 重載客戶端，再輸入 `/life`；管理者也可使用 `/family status retry_sync:True` 檢查同步。不需重邀 Bot 或重新建立家庭。

先保持前景執行以核對結果。啟動器會阻擋同一專案重複啟動；它不是開機自動服務。本版沒有替學校設定 systemd 或改動校方服務。

## 五、第一次開啟新版

1. 在原家庭伺服器執行 `/life`。
2. Dzy 按「家庭設定 → 狀態檢查」，核對原本兩位成員、聊天頻道和資料儲存。**不要重新初始化或刪資料庫**。
3. 按「建立／更新共用面板」，在原聊天頻道準備固定入口，再手動釘選。
4. 檢查「共同任務 → 已完成紀錄」和「庫存與食材」，原來掃地、測試雞蛋與四筆舊庫存應依實際部署前狀態保留。
5. 提醒原本關閉就保持關閉；要測試時再從設定開啟。

## 六、部署後的短驗收

本機自動測試已驗證資料規則與元件，但這幾步仍需要你們在真實 Discord／學校 Qwen 上確認：

| 步驟 | 在 Discord 做什麼 | 預期結果 |
|---|---|---|
| 1 | 新增採買：品項「驗收_雞蛋」、2 盒，期限留空 | 中文待認領卡；庫存還不增加 |
| 2 | 按「我來處理」再「完成」，查看庫存 | 增加 2 盒；重複完成不再增加 |
| 3 | 已完成紀錄選該採買，按「登記這筆採買支出」；100 元、Dzy+SkyTree | 確認前無帳單，確認後兩人各 50 元；不用輸入成員 ID |
| 4 | 付款者選 SkyTree，確認已收到款項 | 這筆應收應付歸零；不會真實轉帳 |
| 5 | 批次採買填「驗收_牛奶1瓶、驗收_衛生紙2包」，先取消再重新確認 | 取消不建立；確認後兩筆一起出現 |
| 6 | 常用範本開「掃地」；再建立週期家事並暫停／恢復 | 表單可改內容；排程保留台灣時間與下次建立時間 |
| 7 | 設「驗收_雞蛋」最低庫存 5 盒，從低庫存按採買草稿 | 目前 2 盒時預填差額 3 盒，仍可修改 |
| 8 | @Assistant Agent 請建立「明天下午六點倒垃圾」 | 先有私人草稿；確認後期限為台灣時間的明天 18:00 |
| 9 | Ctrl+C 停 Bot，再使用啟動腳本啟動；按原共用面板／任務卡 | 資料與共用按鈕仍可用；私人列表用 `/life` 重開 |

測試支出請清楚使用「驗收」名稱。撤銷誤登功能只適用尚未確認收款的帳單；已完成收款的帳單保留紀錄。

## 回復舊版時

先停止 Bot 並再次備份目前狀態。若新版尚未產生任何正式變更，可用部署前的舊程式封存與同時間資料庫備份復原。若已產生新的任務、收款或撤銷紀錄，**不可直接只退回舊程式**：舊版不理解撤銷帳單與新排程語意；還原舊資料庫也會丟失部署後變更。此時需保留目前資料，核對變更後再處理回復或向前修正。

一般錯誤不需要清空 `saves/`，也不需要重新初始化家庭。先保留完整輸出、目前 commit、備份路徑與 `/family status` 結果。
