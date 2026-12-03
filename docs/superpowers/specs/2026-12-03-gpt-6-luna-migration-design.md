# LLM 由 gpt-4o-mini 換成 gpt-6-luna

日期：2026-12-03　狀態：已核准

## 目的

OpenAI 將於 2027-01-14 從 API 下架 `gpt-4o-mini-2024-07-18`，官方建議的替代是 `gpt-6-luna`
（來源：https://developers.openai.com/api/docs/deprecations）。換模型也順便降低成本。

## 目標 / 非目標 / 反目標

- 目標：摘要（含 map-reduce）與問答都改用 `gpt-6-luna`；費用記錄正確計價。
- 非目標
  - 不換 embedding 模型：`text-embedding-ada-002` 沒有下架排程，換了需要重建全部向量庫。
  - 不調整 `MAX_CONTEXT_TOKENS`（10 萬）：絕大多數論文本來就沒超過。
  - 不為 `gpt4o_technical_analyst.py` 改名。
- 反目標：摘要的格式與台灣學術語氣不可退化；不可讓推理 token 使費用失控。

## 做法比較

| 做法 | 取捨 | 結論 |
|---|---|---|
| gpt-6-luna（官方建議） | $0.10 / cached $0.01 / $0.50；context 105 萬；是推理模型 | **採用** |
| gpt-5.6-luna / gpt-5.4-nano | 單價約為 gpt-6-luna 的兩倍 | 不採用 |
| gpt-5-mini / gpt-5-nano | 2026-12-11 下架 | 不採用 |

## 設計

- `pricing.py`
  - 新增 `'gpt-6-luna': {'input': 0.10, 'cached_input': 0.01, 'output': 0.50}`，並更新牌價日期。
  - `LLM_MODEL = 'gpt-6-luna'`。
  - 保留 gpt-4o-mini 的單價，舊紀錄的計價和顯示仍需要。
- `gpt4o_technical_analyst.py`
  - `ChatOpenAI` 設 `reasoning_effort='low'`（摘要與問答不需要深度推理，用來控制推理 token 的費用）。
  - 不送 `temperature`。如果 `langchain-openai` 0.2.14 無法不送 `temperature`，就升級到 0.3.x，並同步更新 `requirements.txt`。
- 推理 token 包含在 `completion_tokens` 內，按輸出單價計費，現有的費用記錄不需要修改。
- 更新 CLAUDE.md 中提到 GPT-4o-mini 的描述。

## 驗證（實測，需真實 API，預估花費數美分）

1. 實際送一次最小請求，確認參數被接受。若被拒絕，依錯誤訊息調整參數或升級套件。
2. 用一篇 `paper_pdf/` 裡已有的 PDF 跑 `sumarize_paper`，檢查：
   - 6 個欄位都能解析
   - 語氣是台灣用語
   - 實際的 input / cached / output token 與費用
3. 用同一篇論文跑一次 `answer_question`，記錄 token 與費用。
4. 把實測數字回報給使用者。如果推理 token 讓費用明顯高於 gpt-4o-mini，再和使用者討論改用 `none`。

## 留給實作者

- 實測腳本放在 scratchpad，不進版控。
