# Token 用量與費用記錄

日期：2026-12-03　狀態：待核准

## 目的

團隊想掌握 OpenAI 帳單、評估這個 bot 值不值得繼續跑，也讓提問者意識到每個問題的成本。
因此每次呼叫 OpenAI 都要記錄 token 數與費用，並在 bot 回答問題時顯示「本篇摘要」與「本次問答」的花費。

## 目標 / 非目標 / 反目標

- 目標
  - 每一次 OpenAI 操作（摘要、建 embedding、問答）各記一筆：token 數與費用。
  - Bot 回答時，在答案後附一行顯示本篇摘要（LLM + embedding）與本次問答的 token 與費用。
- 非目標
  - 不做累計統計、報表、每月總額（使用者明確不需要）。
  - 摘要貼文本身不顯示費用（使用者只要求在 bot 回答時顯示）。
  - 不改 embedding 的建立時機（維持第一次提問時才建，因為不是每篇都會有人問）。
- 反目標
  - 記錄或計價失敗不可讓摘要或問答失敗；最壞情況是少一筆紀錄或少顯示一行。
  - 數字不可用猜的：沒有紀錄就顯示「無紀錄」。

## 做法比較

| 做法 | 取捨 | 結論 |
|---|---|---|
| `get_openai_callback()` 取 LLM token，費用用自己的單價表；embedding 用 tiktoken 計算 | chain 結構不改；LLM token 精確 | **採用**（使用者決定） |
| 每次回應讀 `usage_metadata` | 同樣精確，但每條 chain 要拿掉 `StrOutputParser`，`batch()` 要逐筆加總 | 不採用；僅在下方「驗證」失敗時，作為 map 階段的退路 |
| 全部用 tiktoken 估算 | 最簡單，但輸出 token 與 prompt 範本的額外開銷只能猜，對不上帳單 | 不採用 |

LangChain 內建的 `total_cost` 不採用：價格表跟著套件版本走，我們無法控制。

## 設計

### 1. 單價表（新模組 `pricing.py`）

- 以模型名稱為鍵，單位為 USD / 1M tokens：
  - `gpt-4o-mini`：input 0.15、cached input 0.075、output 0.60
  - `text-embedding-ada-002`：input 0.10
- 提供計價函式，輸入模型與 token 數（input / cached input / output），回傳 USD。
- 不認得的模型 → 回傳 `None`（不是 0），並記 warning。紀錄仍要寫，費用欄位為 NULL。
- 單價是 2026-12-03 的牌價，常數旁加註日期與官方價格頁網址，提醒人工更新。

### 2. 取得 token 數（`gpt4o_technical_analyst.py`）

- `sumarize_paper()`：用 `get_openai_callback()` 包住 map 階段（`_condense_long_paper`）與最終的結構化摘要呼叫，取得 `prompt_tokens`、`prompt_tokens_cached`、`completion_tokens`。
- `answer_question()`：
  - LLM 部分同樣用 callback 取得。
  - 問題本身的 embedding（`similarity_search` 內部會呼叫一次）用 tiktoken `cl100k_base` 計算問題字串。
- `get_paper_embedding_db()`：新建向量庫時，用 tiktoken `cl100k_base` 加總所有 chunk 的 token 數；載入既有向量庫則沒有用量。
- 各函式要把用量交給呼叫端，再由呼叫端寫入資料庫。確切的回傳形式交給實作者決定，但必須維持 CLAUDE.md 記載的既有契約（例如 `get_paper_embedding_db()` 一律回傳 tuple）。
- 摘要的用量要在**例外發生時也能取得**（例如 LLM 回了、但 `output_parser.parse` 失敗），因為錢已經花掉了。

### 3. 紀錄（`database.py`）

- 新表 `usage_log`：
  - `id`（自動遞增）、`paper_id`、`operation`（`summary` / `embedding` / `qa`）、`model`
  - `input_tokens`、`cached_input_tokens`、`output_tokens`、`cost_usd`（可為 NULL）
  - `created_at`（UTC ISO 8601）
- 一個問答會寫兩筆，都歸在 `operation = 'qa'`：LLM 一筆（`gpt-4o-mini`）、問題 embedding 一筆（`text-embedding-ada-002`）。
- 依循既有慣例：`create_table()` 一併建立這張表，舊資料庫可自動遷移。
- 查詢函式：給定 `paper_id`，回傳該篇 `summary` 與 `embedding` 紀錄的 token 與費用加總（含失敗重試的摘要），沒有紀錄時讓呼叫端分辨得出「無紀錄」。

### 4. 寫入時機

- `read_daily_papers.py` / `read_paper.py`：每次呼叫 `sumarize_paper()` 之後（成功或失敗都要）寫入 `summary` 紀錄。
- `zulip_handler.py`：
  - 新建向量庫時寫入 `embedding` 紀錄。
  - 每次回答寫入 `qa` 紀錄。

### 5. 顯示（`zulip_handler.py`）

答案後附加：

```
...（答案）

---
💰 本篇摘要：12,345 tokens · $0.0021（LLM $0.0018 + embedding $0.0003）
本次問答：2,104 tokens · $0.0004
```

- token 數 = input + output（cached 已包含在 input 內，不重複計算）。
- 費用顯示到小數點後 4 位。
- 本篇沒有 summary 紀錄時顯示 `本篇摘要：無紀錄`；只有 LLM 或只有 embedding 時，就只列出有的那一項。
- 費用為 NULL（模型不認得）時顯示 `費用未知`。

## 實作前要驗證

`get_openai_callback()` 是否能累計 map 階段 `map_chain.batch(...)` 在執行緒池中的呼叫。用 fake/mock LLM 寫測試驗證；如果累計不到，map 階段改讀各回應的 `usage_metadata` 再加總。

## 測試（離線）

- 計價：已知模型的費用正確（含 cached input 半價）；不認得的模型回傳 `None`。
- `usage_log`：寫入與按論文加總；包含多次摘要嘗試；無紀錄時的區分；舊資料庫自動遷移。
- 顯示格式：完整、無紀錄、只有其中一項、費用未知等情況。
- 寫入或查詢失敗時，問答仍正常回覆（不顯示費用行）。

## 已定的細節（執行者判斷，可推翻）

- `sumarize_paper()` 若在呼叫 API 之前就失敗（token 數為 0），不寫 summary 紀錄，與「沒有紀錄就顯示無紀錄」一致。
- 問答在 LLM 呼叫之後才出錯時，仍寫入 `qa` 紀錄（錢已經花掉了）。
- 第一次提問時，要先寫入 embedding 紀錄，再查詢「本篇摘要」的加總，讓剛建好的 embedding 費用出現在同一則回覆中。
- `usage_log.paper_id` 一律使用 arXiv ID（兩個入口與 `get_paper_by_zulip_topic` 用的都是同一個 `paper['id']`）。

## 留給實作者

- 用量物件的形狀與函式回傳形式（需維持既有契約）。
- 顯示行的確切排版，可在不違反上述規則下微調。
