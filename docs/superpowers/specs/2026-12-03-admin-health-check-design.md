# Admin 私訊健康檢查

日期：2026-12-03　狀態：已核准

## 目的

管理者想透過 Zulip 私訊 bot，快速確認服務是否健康（HF API、OpenAI API、磁碟、服務本身），
不必登入 server。只有 `.env` 中設定的 admin 可以使用。

## 目標 / 非目標 / 反目標

- 目標：admin 以一對一私訊傳任何訊息給 bot，bot 回覆一份狀態報告。
- 非目標
  - 不做指令系統（任何訊息都回同一份報告）。
  - 不做主動告警或推播。
  - 不做 HTTP 健康檢查端點。
  - 一次性的 `read_paper.py` 不啟動私訊監聽，維持現狀。
- 反目標
  - 非 admin 不可得到任何回應或資訊（完全不理會）。
  - 狀態不可外洩到群組私訊。
  - 檢查本身不可花 OpenAI 的錢，也不可讓服務或監聽執行緒崩潰。

## 做法

只有一種合理做法：在同一個 process 內，由現有的 Zulip 訊息處理分出私訊路徑。
「已運行多久」與「上一輪更新時間」只存在這個 process 的記憶體中，獨立的檢測程式無從取得。
另寫狀態檔或開 HTTP 端點，會多一個要維護的介面，也不符合使用者用私訊查詢的需求。

## 設計

### 授權
- `.env` 新增 `ADMIN_EMAILS`：以逗號分隔，比對時去除空白、不分大小寫。未設定或為空時，所有私訊一律不理會。
- 只處理一對一私訊：`msg['type'] == 'private'`，且 `display_recipient` 剛好是 2 人（bot 與寄件者）。
- 非 admin、或者是群組私訊：不回覆，只記一行 info log，內容包含 bot 看到的 `sender_email`。
  Zulip 的「誰可以看到 email」設定受限時，bot 看到的是假 email；管理者可依 log 修正 `ADMIN_EMAILS`。

### 檢查項目（新模組 `health.py`）
每一項都有逾時；單項失敗只標 ❌ 並附錯誤摘要，不影響其他項目，也不會讓整份報告失敗。
- **Hugging Face**：GET `grab_huggingface.HF_PAPERS_URL`（服務實際抓取的頁面），逾時 10 秒，回報 HTTP 狀態與回應時間。非 200 視為 ❌。
- **OpenAI**：用 `openai` SDK 呼叫 models 列表端點（不花錢），逾時 10 秒；確認 key 有效，以及 `pricing.LLM_MODEL` 是否在可用清單中。不在清單中視為 ❌。
- **磁碟**：對 `paper_pdf/` 呼叫 `shutil.disk_usage`，回報剩餘與總容量，以及 `paper_pdf/`、`embedding_db/` 的大小。
  不能對 `.` 取 `disk_usage`：在容器中 `.` 是 `/app`，位於容器層，量到的不是主機的資料磁碟。
- **服務**
  - 啟動時間（模組載入時記錄）與已運行時間。
  - 上一輪 `update_paper` 成功完成的時間：由 `read_daily_papers.py` 在每輪成功後呼叫 `health.mark_cycle_done()`；尚無紀錄時顯示「尚未完成任何一輪」。
  - 資料庫 `papers` 表各 status 的篇數。
- **模型**（資訊項，ℹ️）：`pricing.LLM_MODEL` 與 `pricing.EMBEDDING_MODEL`。

### 回覆
- 透過一對一私訊回覆寄件者，格式為 Markdown 清單，每項前面標 ✅、❌ 或 ℹ️。開頭附當下時間（容器的 `TZ`）。
- `health.py` 不 import `gpt4o_technical_analyst`，避免連帶觸發 OpenAI 環境變數檢查與 client 初始化；OpenAI 的 key 直接讀環境變數。

## 測試（離線）

- 授權：admin、非 admin、大小寫與空白、未設定時、群組私訊、bot 自己的訊息。
- 每項檢查的成功與失敗：網路一律 mock；磁碟用 `tmp_path`；資料庫用 in-memory。
- 報告格式：某一項丟出例外時，其餘項目照常產出。
- Zulip 私訊路徑：admin 會收到私訊回覆；非 admin 沒有任何送出。

## 留給實作者

- 報告的確切排版，可在不違反上述規則下微調。
