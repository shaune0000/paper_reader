# gpt-6-luna 遷移與 Docker Compose Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** LLM 改用 gpt-6-luna 並以真實 API 實測；新增 Dockerfile 與 docker-compose.yml，以容器取代 screen 執行服務。

**Architecture:**
- 換模型只改設定：`pricing.py` 的單價表與 `LLM_MODEL`，以及 `ChatOpenAI` 的參數。是否要升級 `langchain-openai` 由實測決定。
- Docker 只負責跑程式，資料留在主機原位置，用 volumes 逐一對應進容器。

**Tech Stack:** Python 3.12、langchain-openai、Docker / Docker Compose

**Spec:**
- `docs/superpowers/specs/2026-12-03-gpt-6-luna-migration-design.md`
- `docs/superpowers/specs/2026-12-03-docker-compose-design.md`

## Global Constraints

- gpt-6-luna 單價（USD / 1M tokens，2026-12-03）：input 0.10、cached input 0.01、output 0.50。gpt-4o-mini 的單價保留。
- `reasoning_effort='low'`；不送 `temperature`。
- 不換 embedding 模型；不改 `MAX_CONTEXT_TOKENS`；不改程式碼的路徑寫法與資料位置。
- 離線測試維持不連網；只有 Task 2 的實測會呼叫真實 API，預估花費數美分。
- image 內不可有 `.env`、`.zuliprc` 或任何資料檔。
- 驗證 Docker 時不可在本機跑真正的服務迴圈（會花錢，也會寫入本機 `papers.db`）。

## Review Focus

1. **`langchain-openai` 0.2.14 的 `temperature` 預設為 0.7，可能每次呼叫都送出** → 推理模型拒絕請求，摘要與問答全部失敗。（Task 1 離線測試檢查參數；Task 2 實測確認）
2. **推理 token 讓費用失控**：`low` 仍可能產生大量推理 token。（Task 2 回報實測數字；明顯偏高時停下來與使用者討論）
3. **舊的 usage_log 紀錄模型是 gpt-4o-mini** → 計價仍要正確，不可變成「費用未知」。（Task 1 測試）
4. **主機上缺少 `.zuliprc` 或 `papers.db` 時，Docker 會建出同名資料夾**，程式啟動後才出錯。（Task 4 在 CLAUDE.md 寫明前置條件）
5. **容器內 tiktoken 第一次使用時連網下載編碼檔**，網路受限的 server 會卡住。（Task 4 用 `--network none` 驗證）

---

### Task 1: 設定改為 gpt-6-luna

**Files:**
- Modify: `pricing.py`、`gpt4o_technical_analyst.py`（`ChatOpenAI(...)`）、`tests/test_analyst_usage.py`
- Test: `tests/test_pricing.py`、`tests/test_llm_config.py`

**Interfaces:**
- Produces: `pricing.LLM_MODEL == 'gpt-6-luna'`；`PRICES['gpt-6-luna']`

- [ ] **Step 1: 寫失敗測試**

```python
# tests/test_pricing.py
def test_gpt_6_luna_cost():
    assert compute_cost('gpt-6-luna', 1_000_000, 400_000, 1_000_000) == pytest.approx(
        0.6 * 0.10 + 0.4 * 0.01 + 0.50)

def test_legacy_gpt_4o_mini_still_priced():
    """usage_log 裡的舊紀錄仍要能計價。"""
    assert compute_cost('gpt-4o-mini', 1_000_000) == pytest.approx(0.15)

# tests/test_llm_config.py
import gpt4o_technical_analyst as analyst
from pricing import LLM_MODEL

def test_llm_uses_gpt_6_luna_with_low_reasoning():
    assert LLM_MODEL == 'gpt-6-luna'
    assert analyst.llm.model_name == 'gpt-6-luna'
    assert analyst.llm.reasoning_effort == 'low'

def test_llm_request_omits_temperature():
    """推理模型可能拒絕 temperature；請求參數中不可出現。"""
    assert 'temperature' not in analyst.llm._default_params
```

- [ ] **Step 2:** `pytest tests/test_pricing.py tests/test_llm_config.py -v` → 新測試 FAIL
- [ ] **Step 3:** 實作
  - `pricing.py`：新增單價、改 `LLM_MODEL`、更新牌價日期註解。
  - `ChatOpenAI` 拿掉 `temperature=0`，加上 `reasoning_effort='low'`。
  - 如果 0.2.14 的 `_default_params` 仍然帶有 `temperature`，就把 `requirements.txt` 升到 `langchain-openai>=0.3,<0.4`，裝進 venv 後重跑測試。
  - `tests/test_analyst_usage.py` 的 `ONE_CALL` 與預期 Usage 改用 `LLM_MODEL`，因為用量記錄的模型名稱跟著 `LLM_MODEL` 走。
- [ ] **Step 4:** `pytest tests/ -q` → 全部 PASS
- [ ] **Step 5:** Commit `feat: LLM 改用 gpt-6-luna（reasoning_effort=low）`

### Task 2: 真實 API 實測

**Files:**
- Create（scratchpad，不進版控）：實測腳本
- Modify: 無，除非實測發現參數問題；有修改就回到 Task 1 的測試循環。

- [ ] **Step 1:** 腳本以 `.env` 的金鑰做三件事，每個階段印出 `pricing.Usage` 的 token 與費用：
  1. 送一個極短的 `llm.invoke`，確認參數被接受。
  2. 用 `paper_pdf/` 中一篇已存在的 PDF 跑 `load_paper` → `sumarize_paper(..., usage_sink=...)`。
  3. 用同一篇論文建立暫存的向量庫，寫在 scratchpad，不寫進 `embedding_db/`，再跑一次 `answer_question(..., usage_sink=...)`。
- [ ] **Step 2:** 執行腳本。Expected：
  - 沒有參數錯誤
  - 摘要 6 個欄位都能解析，內容是繁體中文台灣用語
  - token 與費用都有數字
- [ ] **Step 3:** 把實測數字記入 ledger，並與同一篇論文用 gpt-4o-mini 單價推估的費用並列。如果 gpt-6-luna 的費用超過 gpt-4o-mini 推估值的 2 倍，停下來與使用者討論是否改用 `reasoning_effort='none'`。
- [ ] **Step 4:** 更新 CLAUDE.md 中提到 GPT-4o-mini 的描述，然後 commit `docs: CLAUDE.md 改為 gpt-6-luna`

### Task 3: Dockerfile、.dockerignore、docker-compose.yml

**Files:**
- Create: `Dockerfile`、`.dockerignore`、`docker-compose.yml`

**Interfaces:**
- Produces: compose 的 service 名稱 `paper-reader`；image 內的 `TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache`

- [ ] **Step 1:** 依 spec 撰寫三個檔案。
  - Dockerfile 在安裝套件之後執行 `python -c "import tiktoken; tiktoken.get_encoding('cl100k_base'); tiktoken.get_encoding('o200k_base')"`，並設好 `ENV TIKTOKEN_CACHE_DIR`。
  - compose 加上 `PYTHONUNBUFFERED=1` 與 `TZ=Asia/Taipei`。
- [ ] **Step 2:** `docker compose config` → 解析成功，列出 7 個 volumes
- [ ] **Step 3:** `docker compose build` → 成功
- [ ] **Step 4:** `docker run --rm --entrypoint sh <image> -c 'ls -a /app'` → 沒有 `.env`、`.zuliprc`、`*.db`，也沒有資料夾 `paper_pdf`、`embedding_db`、`md`、`log`、`huggingface_dailypaper`
- [ ] **Step 5:** Commit `feat: 新增 Dockerfile 與 docker-compose.yml`

### Task 4: 容器驗證 + 文件

**Files:**
- Modify: `CLAUDE.md`
- Create（scratchpad）：專案副本與檢查腳本

- [ ] **Step 1:** 在 scratchpad 建立專案副本，只放程式碼和 Docker 相關檔案。
  - 加入假的 `.env`：`OPENAI_API_KEY=test`、`OPENAI_ORG_ID=test`。
  - 加入假的 `.zuliprc`（內容合法但指向不存在的伺服器）、空的 `papers.db`，以及 5 個空的資料夾。
- [ ] **Step 2:** 在副本中執行 `docker compose run --rm --network none paper-reader python -c "<檢查>"`。檢查內容：
  - import `read_daily_papers`、`read_paper`、`zulip_handler`
  - 載入兩種 tiktoken 編碼
  - 呼叫 `database.create_table` 並寫入一筆 `usage_log`
  - 用 `logging_config` 寫一行 log

  Expected：exit 0。
- [ ] **Step 3:** 在主機上檢查副本：`sqlite3 papers.db "select count(*) from usage_log"` → 1；`log/` 內有 log 檔
- [ ] **Step 4:** 更新 CLAUDE.md，新增 Docker 一節：
  - 前置條件：主機上須已有 `papers.db` 與 `.zuliprc`，否則 Docker 會建成資料夾。
  - 常用指令：`docker compose up -d --build`、`docker compose logs -f`、`docker compose down`、更新程式（`git pull && docker compose up -d --build`）。
  - 一次性執行 `read_paper.py`：JSON 檔要放在掛載的目錄中。
  - 從 screen 遷移的步驟：先停掉 screen 裡的 process，再 `up -d`，避免兩個實例同時寫入資料庫。
- [ ] **Step 5:** `pytest tests/ -q` → 全部 PASS；commit `docs: CLAUDE.md 加入 Docker 執行方式`
