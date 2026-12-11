# homekeeper

家中耗材更換提醒（例如濾水器濾芯）。透過 Telegram bot 推播提醒，並用 Telegram Mini App 表單新增項目。

## 架構

- `docs/index.html`：Mini App 表單，以 GitHub Pages 提供（Telegram 只接受 HTTPS）。送出時呼叫 `Telegram.WebApp.sendData`，把 JSON 傳給 bot。
- `src/homekeeper/`：bot 以 polling 方式執行，不需要對外開放的連接埠。資料存在 SQLite。
  - `core.py`：計算到期日、判斷哪些項目要提醒、驗證表單資料
  - `store.py`：SQLite 存取
  - `messages.py`：訊息文字、解析按鈕回傳的資料
  - `config.py`：讀取並驗證環境變數
  - `bot.py`：串接 Telegram

限制：`sendData` 只在 Mini App 是從「回覆鍵盤按鈕」開啟、並且在私人對話中時才有效。表單只負責新增項目，查看清單與標記「已更換」都在聊天中操作。

## 設定

1. 在 Telegram 對 @BotFather 輸入 `/newbot` 建立 bot，取得 token。
2. 開啟 GitHub Pages：Settings > Pages > Deploy from branch `main`，資料夾選 `/docs`。
   免費帳號的 Pages 只能用在 public repo。repo 裡不能放任何秘密資料（`.env` 和 `*.db` 已列入 `.gitignore`）。
3. `cp .env.example .env`，填入 `TELEGRAM_BOT_TOKEN` 和 `WEBAPP_URL`。
4. 先在 `ALLOWED_CHAT_IDS` 隨便填一個值啟動 bot，對它送出 `/id` 取得你的 chat id，填回 `.env` 後重新啟動。

## 執行

```bash
uv run --env-file .env homekeeper
```

長期執行時改用 systemd user service：在 Claude Code 中輸入 `/service`（可加參數 `start|stop|restart|status|logs`），會自動安裝並啟動 `homekeeper.service`。開機自動啟動需要 `loginctl enable-linger $USER`。

## 指令

- `/start`：顯示「新增項目」按鈕
- `/list`：列出所有項目及其狀態，每項附「已更換」和「刪除」按鈕（刪除需再次確認）
- `/km [車輛] 里程`：回報目前里程；只有一台車時可省略車名。`/km undo [車輛]` 刪除最後一筆
- `/history [名稱]`：最近 10 筆保養紀錄，可用名稱篩選
- `/help`：使用說明
- `/id`：顯示目前對話的 chat id

每天 `REMIND_HOUR`（預設 9 點，時區 `TZ_NAME`，預設 Asia/Taipei）會提醒已到期的項目，bot 啟動後也會檢查一次。逾期項目每天提醒一次，直到按下「已更換」為止。

## 車輛保養（里程）

表單勾選「車輛保養」後，可以填車輛名稱、每幾公里更換、上次更換時的里程。天數與公里可以同時設定，看哪個先到。

- 按「已更換」會新增一筆保養紀錄，並請你回覆 `里程 金額 備註`（不填的欄位用 `-`）。回覆的里程也算一次里程回報。
- bot 用最近 180 天的里程回報推算每日平均里程，以此預估公里數何時到期。需要至少兩筆、間隔 7 天以上的回報才能預估；在那之前，只有回報的里程達到門檻才會提醒。
- 里程只能遞增，輸入比之前小的數字會被拒絕；打錯可用 `/km undo` 刪除。
- 有里程項目的車輛超過 30 天沒回報里程時，bot 會提醒一次。

油電車（例如 PHEV）一樣照總里程與時間計算，建議每個項目都同時設天數，因為常用純電時引擎少運轉，往往時間先到。

## 測試

```bash
uv run pytest
```
