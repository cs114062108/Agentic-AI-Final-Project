# LifeTogether · Discord 家庭生活助理

在 Discord 用按鈕和表單管理家事、採買、共同庫存、食材與分帳。先把單一家庭／伺服器的流程做好，隊友不需另開網站。

**日常從 `/life` 開始**；`/help` 也能開啟生活面板。新增家事與採買用表單，認領／完成直接點卡片，分帳用選人元件與私人確認。AI 先填草稿，確認後才變更核心資料。

- [新版操作說明](docs/Discord_Product_v1.md)：按鈕、表單、常用範本、批次採買、週期家事、低庫存採買、隱私與權限。
- [驗證紀錄](docs/Product_Test_Report.md)：自動測試與仍需學校實機驗收的範圍。
- [部署與更新](docs/Product_Deployment.md)：Windows Git 更新、學校 Python、備份與升級步驟。

執行環境：Python 3.12 以上，`discord.py>=2.7,<3`。維持現有 `.env`、`creds.json` 與 `LIFE_DB_PATH`。安裝 `requirements.txt` 後執行 `python -m pytest -q`；Linux 依部署說明使用 `bash scripts/run_lifetogether.sh`。

核心資料使用 SQLite 原子交易持久保存；保留既有 Google Sheets 整合。此版擴充欄位，不清空原本家庭資料。分帳只記錄應收應付與收款確認，不會轉帳。

---

# 原始專案結構與協作說明
## Python Code Structure
### Code Sturcture
```
dat/
  |_ instructions.txt       # Instructions for the LLM Agent

src/
  |_ agent/
       |_ agent_service.py     # Handles OpenAI Client
       |_ agent_toolbox.py     # Collects tools and generates schemas & handles tool calls & tool restores
  |_ data
       |_ api.py               # Collects environment variables
  |_ chats/
       |_ chat_session.py      # Handles continuous chats & tool calls & tool restores
  |_ extension/
       |_ errors.py            # Don't Change
       |_ extension_engine.py  # Don't Change if not necessary: Collects Tool Cogs
       |_ tool_cog.py          # Tool Cog and Tool() object
  |_ core/
       |_ managers/
            |_ family_manager.py     # Handles notes and groceries (Temp)
            |_ history_manager.py    # Don't Change: Converts chat histories to rows for databases
            |_ resource_manager.py   # Handles resources
            |_ spread_manager.py     # Don't Change: Upload & downloads data to and from Google Spreadsheets
        
        |_ bot_engine.py   # Don't Change if not necessary: Discord bot engine
        |_ bot_service.py  # Don't Change if not necessary: Instantiate the bot engine and some commands
        |_ services.py     # Instantiate managers
        
  |_ utils/
       |_ data_utils.py     # Load some datas
       |_ definition.py     # Some data structures and Typed Dicts
       |_ helper.py         # Helper for Discord Bot handling
       |_ loader.py         # Load files
       |_ logger.py         # The Logger
       |_ tool_utils.py     # Auto-generates schemas for tool 
       functions
       |_ weather_utils.py  # Weather
  |_ cogs/
       ** Cog files for Bot Interface **
  |_ tools/
       ** Tool files that contains tools, some of which may have snapshotter and restorer**

mainbot.py          # Run the Bot
requirements.txt
```

### Private or Sensitive Confidential Files
```
.env        # Environment Variables
creds.json  # Google Credentilals
```

## 多人協作：和組員共編同一個 Repo

當組員建好了 Repository，邀請你一起開發時的標準協作流程。

### 1. 前置準備：組員加你為協作者 (Collaborator)

1. 組員進入該 Repo 的網頁 -> 點擊 **Settings** -> 左側選單 **Collaborators**。

2. 點擊 **Add people**，輸入你的 GitHub 帳號或 Email 送出邀請。

3. 你會收到 Email（或在 GitHub 右上角通知鈴鐺看到），點擊 **Accept invitation** 接受邀請，這樣你才有 `push` 的寫入權限。

### 2. 把專案下載到你的電腦

直接在你想存放專案的資料夾打開終端機，使用 `clone`（網址是**組員帳號**底下的 Repo）：

```bash
git clone https://github.com/組員的帳號/專案名稱.git
cd 專案名稱
```

(小提醒：如果你是在共用電腦上，記得在專案資料夾內設定 `git config user.name` 與 `git config user.email` 確認作者身份)

### 3. 怎麼知道組員有沒有推新 Commit？（不動到本機檔案的檢查法）

在不動用額外 Branch 的情況下，直接 `git pull` 有時候會怕跟自己寫到一半的程式碼打架。你可以用 `git fetch` 先只更新「遠端情報」，而不改動你眼前的任何程式碼：

```bash
# 1. 向 GitHub 查詢最新狀態（只下載情報，完全不會動到你正在寫的檔案）
git fetch origin

# 2. 檢查你跟遠端的進度差異
git status
```

#### 判讀 `git status` 的結果：

- 顯示 `Your branch is up to date with 'origin/main'`：組員沒有推新東西，你可以安心繼續寫！

- 顯示 `Your branch is behind 'origin/main' by X commits`：組員推了 X 筆新的 Commit 上去！

### 想偷看組員到底改了什麼再決定要不要 `pull`？

```bash
# 查看遠端多出來的那幾筆 commit 訊息與作者
git log HEAD..origin/main --oneline

# 查看遠端具體修改了哪些檔案
git diff --stat HEAD..origin/main
```

### 4. 日常共編黃金口訣：「先拉 (Pull)、再改、再推 (Push)」

多人一起改同一份專案，最容易發生版本衝突。養成每次寫扣前的固定習慣：

```bash
# 1. 開始寫程式前，先把組員剛推上去的最新進度拉下來
git pull origin main

# 2. 寫完你的部分後，儲存並提交
git add <file1> <file2> <folder1>/ <folder2>/
git commit -m "完成某某功能"

# 或
git commit
# 此時應該會進入 vim 介面
# 按「i」進入 -- INSERT -- 模式
# 輸入 commit 訊息，可換行
# 輸入完後按「ESC」退出 -- INSERT -- 模式
# 輸入「:wq」儲存退出，或「:q!」不儲存退出

# 3. (Optional) Push 前反悔編輯 commit
git add <file1> <file2> <folder1>/ <folder2>/
git commit --amend -m "完成某某功能"
# 或
git commit --amend

# 4. 推上 GitHub 分享給組員
git push origin main
```

### 5. 進階建議：開自己的分支 (Branch) 避免互相干擾

如果你們同時都在改同一個檔案，建議各自在自己的分支開發，測完沒問題再合併回 `main`：

```bash
# 建立並切換到你的專屬分支 (例如 feature/cs114062108)
git checkout -b feature/你的名字

# 開發完畢後，推到遠端的這個分支
git push -u origin feature/你的名字
```

(推上去後，可以在 *GitHub* 網頁上點擊 ***Compare & pull request*** 發起 *PR* 合併進 `main`，順便讓組員 *Review* 程式碼)
