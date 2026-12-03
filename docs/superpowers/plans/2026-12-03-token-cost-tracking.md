# Token 用量與費用記錄 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每次 OpenAI 操作記錄 token 與費用到 `usage_log`，bot 回答時附上「本篇摘要」與「本次問答」的花費。

**Architecture:**
- LLM token 用 `get_openai_callback()` 取得；embedding token 用 tiktoken `cl100k_base` 計算；費用由新模組 `pricing.py` 的單價表算出。
- 分析函式透過可選參數 `usage_sink: list[Usage]` 交出用量，例外發生時也會交出。呼叫端用 `database.record_usages_safely()` 寫入，寫入失敗不影響主流程。
- Zulip 問答流程抽成 `zulip_handler.answer_with_cost()`，以便測試。

**Tech Stack:** Python、LangChain 0.3（`langchain_community.callbacks.get_openai_callback`）、tiktoken、SQLite、pytest

**Spec:** `docs/superpowers/specs/2026-12-03-token-cost-tracking-design.md`

## Global Constraints

- 單價（USD / 1M tokens，2026-12-03 牌價）：
  - `gpt-4o-mini`：input 0.15、cached input 0.075、output 0.60
  - `text-embedding-ada-002`：input 0.10
- 不認得的模型 → 費用為 `None`，紀錄照寫，`cost_usd` 為 NULL。
- `operation` 只有三種值：`summary` / `embedding` / `qa`。
- 記錄或計價失敗絕不可讓摘要或問答失敗。
- 沒有紀錄就顯示 `無紀錄`，不用猜的。
- 不做累計統計；摘要貼文本身不顯示費用；不改 embedding 的建立時機。
- 測試全部離線：不打網路、不打 OpenAI，tiktoken 編碼一律 monkeypatch，因為第一次使用時會下載。
- 既有契約不變：`get_paper_embedding_db()` 一律回傳 tuple；`sumarize_paper()` 回傳 dict；`answer_question()` 回傳 str。

## Review Focus

1. **舊的 `papers.db` 沒有 `usage_log` 表**，而且 Zulip 執行緒可能比主迴圈的 `create_table()` 更早寫入 → 寫入與查詢前都要自行建表，不可拋出 `no such table`。（Task 2 測試）
2. **主執行緒與 Zulip 執行緒同時寫 SQLite，遇到 `database is locked`** → `record_usages_safely` 吞掉例外並記 log，問答照常回覆。（Task 2 測試）
3. **LLM 已經回應、但 `output_parser.parse` 失敗** → summary 用量仍要交出並寫入，例外照常往外拋，讓既有的失敗流程處理。（Task 3 測試）
4. **同一篇論文的多筆紀錄中，有的 `cost_usd` 是 NULL** → 加總不可默默少算，要顯示 `費用未知`。（Task 2、Task 4 測試）
5. **`answer_question` 在 LLM 呼叫後才拋例外** → qa 用量仍寫入，例外往外拋，維持現行行為：不回覆，只記 log。（Task 5 測試）

---

### Task 1: 單價與用量模型（`pricing.py`）

**Files:**
- Create: `pricing.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_pricing.py`

**Interfaces:**
- Produces:
  - `PRICES: dict[str, dict[str, float]]`，鍵為 `input` / `cached_input` / `output`。embedding 模型只有 `input`。
  - `LLM_MODEL = 'gpt-4o-mini'`、`EMBEDDING_MODEL = 'text-embedding-ada-002'`
  - `compute_cost(model: str, input_tokens: int, cached_input_tokens: int = 0, output_tokens: int = 0) -> float | None`
  - `@dataclass Usage(model: str, input_tokens: int, cached_input_tokens: int = 0, output_tokens: int = 0)`
    - 屬性 `total_tokens -> int`（= input + output）
    - 屬性 `cost_usd -> float | None`

- [ ] **Step 1:** `tests/conftest.py` 加上 `os.environ.setdefault('OPENAI_API_KEY', 'test-key')` 與 `os.environ.setdefault('OPENAI_ORG_ID', 'test-org')`，讓沒有 `.env` 的環境也能 import 分析模組；並更新檔案中的註解。
- [ ] **Step 2: 寫失敗測試**

```python
from pricing import Usage, compute_cost

def test_llm_cost_with_cached_input():
    # 1M input（其中 400k cached）+ 1M output
    assert compute_cost('gpt-4o-mini', 1_000_000, 400_000, 1_000_000) == pytest.approx(
        0.6 * 0.15 + 0.4 * 0.075 + 0.60)

def test_embedding_cost():
    assert compute_cost('text-embedding-ada-002', 30_000) == pytest.approx(0.003)

def test_unknown_model_cost_is_none():
    assert compute_cost('gpt-9', 100, 0, 100) is None

def test_usage_totals_exclude_double_counting_cached():
    u = Usage('gpt-4o-mini', input_tokens=100, cached_input_tokens=40, output_tokens=20)
    assert u.total_tokens == 120
    assert u.cost_usd == pytest.approx((60 * 0.15 + 40 * 0.075 + 20 * 0.60) / 1e6)
```

- [ ] **Step 3:** `pytest tests/test_pricing.py -v` → FAIL：`ModuleNotFoundError: pricing`
- [ ] **Step 4:** 實作 `pricing.py`
  - 公式：`((input - cached) * input_price + cached * cached_input_price + output * output_price) / 1e6`。
  - 單價表沒有 `cached_input` 時用 `input` 價；沒有 `output` 時視為 0。
  - 不認得的模型 → `logger.warning` 並回傳 `None`。
  - `PRICES` 上方註明牌價日期與 `https://openai.com/api/pricing/`。
- [ ] **Step 5:** `pytest tests/test_pricing.py -v` → PASS
- [ ] **Step 6:** Commit `feat(pricing): OpenAI 單價表與用量模型`

### Task 2: `usage_log` 紀錄（`database.py`）

**Files:**
- Modify: `database.py`
- Test: `tests/test_usage_log.py`

**Interfaces:**
- Consumes: Task 1 的 `Usage`
- Produces:
  - `record_usage(conn, paper_id: str, operation: str, usage: Usage) -> None`
  - `record_usages_safely(conn, paper_id: str, operation: str, usages: list[Usage]) -> None`：逐筆呼叫 `record_usage`，任何例外都記 `logger.error` 後吞掉
  - `get_paper_summary_usage(conn, paper_id: str) -> dict | None`
    - 回傳 `{'llm': {'tokens': int, 'cost_usd': float | None} | None, 'embedding': {...} | None}`
    - `llm` 對應 `operation='summary'` 的紀錄，`embedding` 對應 `operation='embedding'` 的紀錄
    - 兩者都沒有紀錄時回傳 `None`
    - 有任何一筆 `cost_usd` 為 NULL 時，該項的 `cost_usd` 為 `None`

- [ ] **Step 1: 寫失敗測試**（沿用 `test_database.py` 的 in-memory `conn` fixture 寫法）

```python
def test_summary_usage_sums_all_attempts_and_embedding(conn):
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 1000, 0, 200))
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 1000, 0, 200))  # 失敗後重試
    record_usage(conn, 'p1', 'embedding', Usage('text-embedding-ada-002', 30000))
    record_usage(conn, 'p1', 'qa', Usage('gpt-4o-mini', 500, 0, 100))        # 不計入摘要
    s = get_paper_summary_usage(conn, 'p1')
    assert s['llm']['tokens'] == 2400
    assert s['llm']['cost_usd'] == pytest.approx(2 * (1000 * 0.15 + 200 * 0.60) / 1e6)
    assert s['embedding']['tokens'] == 30000

def test_summary_usage_none_without_records(conn):
    assert get_paper_summary_usage(conn, 'nope') is None

def test_only_embedding_recorded(conn):
    record_usage(conn, 'p1', 'embedding', Usage('text-embedding-ada-002', 10))
    s = get_paper_summary_usage(conn, 'p1')
    assert s['llm'] is None and s['embedding']['tokens'] == 10

def test_null_cost_makes_total_unknown(conn):
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 10, 0, 10))
    record_usage(conn, 'p1', 'summary', Usage('unknown-model', 10, 0, 10))
    assert get_paper_summary_usage(conn, 'p1')['llm']['cost_usd'] is None

def test_works_on_db_without_create_table():
    c = sqlite3.connect(':memory:')   # 模擬 Zulip 執行緒先於 create_table 寫入
    record_usage(c, 'p1', 'qa', Usage('gpt-4o-mini', 1, 0, 1))
    assert get_paper_summary_usage(c, 'p1') is None

def test_create_table_creates_usage_log(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'usage_log' in names

def test_record_usages_safely_swallows_errors():
    class Broken:
        def cursor(self): raise sqlite3.OperationalError('database is locked')
        def execute(self, *a): raise sqlite3.OperationalError('database is locked')
    record_usages_safely(Broken(), 'p1', 'qa', [Usage('gpt-4o-mini', 1)])  # 不可拋出
```

- [ ] **Step 2:** `pytest tests/test_usage_log.py -v` → FAIL：`ImportError`
- [ ] **Step 3:** 實作
  - 欄位依 spec：`id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id, operation, model, input_tokens, cached_input_tokens, output_tokens, cost_usd REAL, created_at`。`created_at` 用 `datetime.now(timezone.utc).isoformat()`。
  - 再加上 `paper_id` 的索引。
  - 私有函式 `_ensure_usage_table(conn)` 執行 `CREATE TABLE/INDEX IF NOT EXISTS`；`create_table()`、`record_usage()`、`get_paper_summary_usage()` 都要先呼叫它。
  - NULL 判斷：用 `COUNT(cost_usd) < COUNT(*)`。
- [ ] **Step 4:** `pytest tests/test_usage_log.py tests/test_database.py -v` → PASS
- [ ] **Step 5:** Commit `feat(database): usage_log 記錄每次 OpenAI 用量`

### Task 3: 分析函式交出用量（`gpt4o_technical_analyst.py`）

**Files:**
- Modify: `gpt4o_technical_analyst.py`
- Test: `tests/test_analyst_usage.py`

**Interfaces:**
- Consumes: Task 1 的 `Usage`、`LLM_MODEL`、`EMBEDDING_MODEL`
- Produces:
  - `sumarize_paper(docs, paper_title, usage_sink: list | None = None) -> dict`
  - `answer_question(db, question, paper_title, usage_sink: list | None = None) -> str`
  - `get_paper_embedding_db(paper_id, usage_sink: list | None = None) -> tuple`
  - `count_embedding_tokens(texts: list[str]) -> int`：使用 `_embedding_encoding()`，即 tiktoken `cl100k_base`
- 規則：
  - LLM 用量 = `Usage(LLM_MODEL, cb.prompt_tokens, cb.prompt_tokens_cached, cb.completion_tokens)`，在 `finally` 中且 `cb.prompt_tokens + cb.completion_tokens > 0` 時才 append。
  - 問答另外 append `Usage(EMBEDDING_MODEL, count_embedding_tokens([question]))`，時機在 `similarity_search` 之後。
  - 新建向量庫成功後 append `Usage(EMBEDDING_MODEL, count_embedding_tokens([t.page_content for t in texts]))`；載入既有向量庫時不 append。

- [ ] **Step 1: 寫失敗測試**
  - 測試 helper `fake_llm(n)`：回傳 `GenericFakeChatModel(messages=iter([...]))`，共 n 則 AIMessage。
    - 每則 `usage_metadata={'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 15, 'input_token_details': {'cache_read': 4}}`、`response_metadata={'model_name': 'gpt-4o-mini'}`。
    - content 為 `sumarize_paper` 的 parser 能解析的 ```` ```json {...6 欄位...} ``` ````。
  - 用 monkeypatch 替換 `gpt4o_technical_analyst.llm`，並把 `_embedding_encoding` 換成以空白切詞的假編碼器。

```python
def test_summary_usage_reported(monkeypatch):
    sink = []
    sumarize_paper([Document(page_content='short')], 't', usage_sink=sink)
    assert sink == [Usage('gpt-4o-mini', 10, 4, 5)]

def test_summary_usage_includes_map_phase_batch(monkeypatch):
    # count_tokens 回傳超過 MAX_CONTEXT_TOKENS 的值；TokenTextSplitter 換成會切出 3 段的假類別
    # → 共 4 次呼叫（3 次 map + 1 次最終摘要）
    ...
    assert sink == [Usage('gpt-4o-mini', 40, 16, 20)]

def test_summary_usage_reported_when_parse_fails(monkeypatch):
    # 假 LLM 回傳無法解析的 content → OutputParserException 仍往外拋
    with pytest.raises(Exception):
        sumarize_paper([Document(page_content='x')], 't', usage_sink=sink)
    assert sink == [Usage('gpt-4o-mini', 10, 4, 5)]

def test_answer_question_reports_llm_and_query_embedding(monkeypatch):
    # db 為假物件，similarity_search 回傳 [Document('ctx')]
    answer_question(fake_db, 'what is it', 't', usage_sink=sink)
    assert Usage('gpt-4o-mini', 10, 4, 5) in sink
    assert Usage('text-embedding-ada-002', 3) in sink

def test_new_embedding_db_reports_usage(monkeypatch, tmp_path):
    # chdir 到 tmp_path，建立 paper_pdf/x.pdf 與 embedding_db/
    # load_paper 回傳兩個 Document（'a b'、'c'），create_embeddings_and_db 與 save_db 換成假函式
    db, texts = get_paper_embedding_db('x', usage_sink=sink)
    assert sink == [Usage('text-embedding-ada-002', 3)]

def test_existing_embedding_db_reports_nothing(monkeypatch, tmp_path):
    # embedding_db/x.db 已存在，load_db 換成假函式
    assert sink == []
```

- [ ] **Step 2:** `pytest tests/test_analyst_usage.py -v` → FAIL：`unexpected keyword argument 'usage_sink'`
- [ ] **Step 3:** 實作
  - 用 `get_openai_callback()` 同時包住 `_condense_long_paper` 與最終的 `chain.invoke`。
  - 用量的 append 放在 `finally`。
  - `similarity_search` 之後的 LLM 呼叫一樣用 callback 包住。
- [ ] **Step 4:** `pytest tests/ -q` → 全部 PASS
- [ ] **Step 5:** Commit `feat(analyst): 摘要、問答與 embedding 回報 token 用量`

### Task 4: 費用顯示行（`formatting.py`）

**Files:**
- Modify: `formatting.py`
- Test: `tests/test_formatting.py`

**Interfaces:**
- Consumes: Task 1 的 `Usage`；Task 2 的 `get_paper_summary_usage` 回傳格式
- Produces: `format_cost_footer(summary_usage: dict | None, qa_usages: list[Usage]) -> str`
- 格式（token 加千分位，費用顯示到小數點後 4 位；只要任一部分費用為 `None`，總額就顯示 `費用未知`）：

```
---
💰 本篇摘要：32,400 tokens · $0.0021（LLM $0.0018 + embedding $0.0003）
本次問答：2,104 tokens · $0.0004
```

- [ ] **Step 1: 寫失敗測試**

```python
def test_cost_footer_full():
    s = {'llm': {'tokens': 2400, 'cost_usd': 0.0018}, 'embedding': {'tokens': 30000, 'cost_usd': 0.0003}}
    f = format_cost_footer(s, [Usage('gpt-4o-mini', 2000, 0, 104)])
    assert f.startswith('---\n')
    assert '💰 本篇摘要：32,400 tokens · $0.0021（LLM $0.0018 + embedding $0.0003）' in f
    assert '本次問答：2,104 tokens · $0.0004' in f  # (2000*0.15+104*0.6)/1e6 = 0.00036 → $0.0004

def test_cost_footer_no_summary_record():
    assert '💰 本篇摘要：無紀錄' in format_cost_footer(None, [Usage('gpt-4o-mini', 1, 0, 1)])

def test_cost_footer_only_llm():
    s = {'llm': {'tokens': 2400, 'cost_usd': 0.0018}, 'embedding': None}
    assert '2,400 tokens · $0.0018（LLM $0.0018）' in format_cost_footer(s, [])

def test_cost_footer_unknown_cost():
    s = {'llm': {'tokens': 10, 'cost_usd': None}, 'embedding': {'tokens': 5, 'cost_usd': 0.0001}}
    assert '15 tokens · 費用未知（LLM 費用未知 + embedding $0.0001）' in format_cost_footer(s, [])

def test_cost_footer_qa_unknown_model():
    assert '本次問答：2 tokens · 費用未知' in format_cost_footer(None, [Usage('gpt-9', 1, 0, 1)])
```

- [ ] **Step 2:** `pytest tests/test_formatting.py -v` → FAIL：`ImportError`
- [ ] **Step 3:** 實作 `format_cost_footer`。沒有任何問答用量時，「本次問答」顯示 `0 tokens · $0.0000`。
- [ ] **Step 4:** `pytest tests/test_formatting.py -v` → PASS
- [ ] **Step 5:** Commit `feat(formatting): 問答回覆的費用顯示行`

### Task 5: 接上入口 + 文件

**Files:**
- Modify: `zulip_handler.py`、`read_daily_papers.py`（約第 104 行）、`read_paper.py`（約第 155 行）、`CLAUDE.md`
- Test: `tests/test_answer_with_cost.py`

**Interfaces:**
- Consumes:
  - Task 2 的 `record_usages_safely`、`get_paper_summary_usage`
  - Task 3 的 `usage_sink` 參數
  - Task 4 的 `format_cost_footer`
- Produces: `zulip_handler.answer_with_cost(paper_id: str, paper_title: str, question: str) -> str | None`
  - 找不到 embedding db 時回傳 `None`
  - 成功時回傳答案；能算出費用時，後面接 `\n\n` + 費用行
- 步驟順序（固定）：
  1. `get_paper_embedding_db(paper_id, usage_sink=emb)`
  2. `record_usages_safely(conn, paper_id, 'embedding', emb)`
  3. `answer_question(..., usage_sink=qa)`，並在 `finally` 中執行 `record_usages_safely(conn, paper_id, 'qa', qa)`
  4. `get_paper_summary_usage` → `format_cost_footer`。這一步用 `try/except` 包住，失敗時只回答案並記 log。
- 每次存取資料庫都用 `with create_connection() as conn`。

- [ ] **Step 1: 寫失敗測試**（用 monkeypatch 把 `zulip_handler.create_connection` 換成會 yield 共用 in-memory conn 的 contextmanager，並替換 `get_paper_embedding_db`、`answer_question`，由假函式往 sink 塞入已知的 Usage）

```python
def test_first_question_shows_new_embedding_cost(...):
    # summary 紀錄已存在；假 get_paper_embedding_db 往 sink 塞入 embedding Usage
    out = answer_with_cost('p1', 't', 'q')
    assert out.startswith('ANSWER\n\n---\n')
    assert 'embedding $' in out
    rows = conn.execute("SELECT operation FROM usage_log WHERE paper_id='p1'").fetchall()
    assert ('embedding',) in rows and ('qa',) in rows

def test_returns_none_without_db(...):
    assert answer_with_cost('p1', 't', 'q') is None

def test_qa_usage_recorded_when_answer_raises(...):
    # 假 answer_question 先塞入 Usage 再 raise RuntimeError
    with pytest.raises(RuntimeError):
        answer_with_cost('p1', 't', 'q')
    assert conn.execute("SELECT COUNT(*) FROM usage_log WHERE operation='qa'").fetchone()[0] == 1

def test_footer_failure_still_returns_answer(...):
    # get_paper_summary_usage 換成會 raise 的函式
    assert answer_with_cost('p1', 't', 'q') == 'ANSWER'
```

- [ ] **Step 2:** `pytest tests/test_answer_with_cost.py -v` → FAIL：`ImportError`
- [ ] **Step 3:** 實作 `answer_with_cost`；`on_message` 的「步驟 2、3」改成呼叫它，回傳 `None` 時照舊記 warning 後 return。
- [ ] **Step 4:** `read_daily_papers.py` 與 `read_paper.py` 中的 `sumarize_paper` 改成：

```python
summary_usage = []
try:
    llm_res = sumarize_paper(docs, paper['title'], usage_sink=summary_usage)
finally:
    record_usages_safely(conn, paper_id, 'summary', summary_usage)
```

- [ ] **Step 5:** 更新 `CLAUDE.md`：
  - 新增 `pricing.py` 的說明（單價需人工更新）。
  - 寫明 `usage_log` 表與三種 operation。
  - 註明 `usage_sink` 參數的慣例、`answer_with_cost()`、embedding 費用算在「本篇摘要」。
- [ ] **Step 6:** `python -m py_compile read_daily_papers.py read_paper.py zulip_handler.py && pytest tests/ -q` → 無錯誤、全部 PASS
- [ ] **Step 7:** Commit `feat: bot 回答時顯示摘要與問答的 token 與費用`
