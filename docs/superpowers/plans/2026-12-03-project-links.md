# Project Page / GitHub 連結 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Zulip 貼文的連結列在 HF API 有登錄時，附上 project page 與 GitHub repo 連結。

**Architecture:** 從既有的 `fetch_paper_metadata()`（HF `/api/papers/{id}`）取 `projectPage` / `githubRepo`，存成 paper dict 的 `project_page` / `github_repo`，再由 `json_to_md()` 輸出。`read_paper.py` 透過 `grab_huggingface.resolve_project_links()` 補查。

**Tech Stack:** Python、requests、pytest（離線，monkeypatch API）

**Spec:** `docs/superpowers/specs/2026-12-03-project-links-design.md`

## Global Constraints

- 只用 HF API 的 `projectPage` / `githubRepo`；不從 PDF、摘要、HTML 另外挖連結，不驗證網址。
- 連結列順序：`[huggingface]`、`[pdf]`、`[project page]`、`[github]`，以 `, ` 連接；空值（`None` / `''`）略過。
- 取不到連結絕不可讓論文處理失敗或增加 retry_count。
- 不改資料庫 schema。
- 測試全部離線，不可打網路或 OpenAI。

## Review Focus

1. API 回傳空字串 `""`（而非 `null`）→ 不顯示該連結，連結列不出現多餘的 `, `。（Task 1 測試）
2. API metadata 完全沒有這兩個鍵（舊論文）→ 兩欄為 `None`，不丟 KeyError。（Task 2 測試）
3. `read_paper` 的 JSON 條目只帶其中一個鍵（例如只有 `github_repo`）→ 直接使用，不呼叫 API，另一個為 `None`。（Task 2 測試）
4. `fetch_paper_metadata` 拋出非預期例外 → `resolve_project_links` 回傳 `(None, None)` 並記 warning，不往外拋。（Task 2 測試）
5. JSON 模式的論文不在 HF（API 404 → `None`）→ 照常發文，只有 pdf 連結。（Task 2 測試，以 `None` 模擬）

---

### Task 1: `json_to_md` 支援 project page / github 連結

**Files:**
- Modify: `formatting.py`（`json_to_md`）
- Test: `tests/test_formatting.py`

**Interfaces:**
- Produces: `json_to_md(json_content: dict, pdf_link: str, link: str | None = None, project_page: str | None = None, github_repo: str | None = None) -> str`

- [ ] **Step 1: 寫失敗測試**（沿用既有 `summary` fixture）

```python
def test_includes_project_and_github_links_in_order(summary):
    md = json_to_md(summary, 'P', link='H', project_page='https://a.github.io/x/', github_repo='https://github.com/a/x')
    assert '> [huggingface](H), [pdf](P), [project page](https://a.github.io/x/), [github](https://github.com/a/x)\n' in md

def test_only_github_link(summary):
    md = json_to_md(summary, 'P', github_repo='https://github.com/a/x')
    assert '> [pdf](P), [github](https://github.com/a/x)\n' in md
    assert 'project page' not in md

def test_only_project_page(summary):
    md = json_to_md(summary, 'P', project_page='https://a.github.io/x/')
    assert '> [pdf](P), [project page](https://a.github.io/x/)\n' in md
    assert '[github]' not in md

def test_empty_strings_are_omitted(summary):
    md = json_to_md(summary, 'P', link='H', project_page='', github_repo='')
    assert '> [huggingface](H), [pdf](P)\n' in md
```

- [ ] **Step 2:** `pytest tests/test_formatting.py -v` → 新測試 FAIL（`unexpected keyword argument 'project_page'`）
- [ ] **Step 3:** 實作：以 `(label, url)` 清單依固定順序過濾空值後 `', '.join(...)`；`pdf` 永遠存在。既有測試行為不變。
- [ ] **Step 4:** `pytest tests/test_formatting.py -v` → 全部 PASS
- [ ] **Step 5:** Commit

```bash
git add formatting.py tests/test_formatting.py
git commit -m "feat(formatting): 連結列加入 project page 與 github"
```

### Task 2: 從 HF API 取得連結

**Files:**
- Modify: `grab_huggingface.py`（`parse_html_to_json`、新增 `resolve_project_links`）
- Test: `tests/test_grab_huggingface.py`

**Interfaces:**
- Produces:
  - `parse_html_to_json()` 回傳的每篇 paper 皆有 `project_page` 與 `github_repo` 鍵（`str | None`）
  - `resolve_project_links(paper: dict, paper_id: str) -> tuple[str | None, str | None]`，回傳 `(project_page, github_repo)`

- [ ] **Step 1: 寫失敗測試**

```python
def test_project_links_are_filled_from_api(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata',
                        lambda pid: {'projectPage': 'https://a.github.io/x/', 'githubRepo': 'https://github.com/a/x'})
    paper = parse_html_to_json(HTML)['papers'][0]
    assert paper['project_page'] == 'https://a.github.io/x/'
    assert paper['github_repo'] == 'https://github.com/a/x'

def test_project_links_none_when_api_lacks_keys(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda pid: {'title': 't'})
    paper = parse_html_to_json(HTML)['papers'][0]
    assert paper['project_page'] is None and paper['github_repo'] is None

def test_project_links_none_when_api_unavailable(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)
    paper = parse_html_to_json(HTML)['papers'][0]
    assert paper['project_page'] is None and paper['github_repo'] is None

def test_resolve_uses_json_fields_without_api(monkeypatch):
    def boom(_): raise AssertionError('API should not be called')
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', boom)
    assert resolve_project_links({'github_repo': 'https://github.com/a/x'}, '1') == (None, 'https://github.com/a/x')

def test_resolve_queries_api_when_json_lacks_fields(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata',
                        lambda pid: {'projectPage': 'PP', 'githubRepo': 'GH'})
    assert resolve_project_links({}, '1') == ('PP', 'GH')

def test_resolve_returns_none_when_api_unavailable(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)
    assert resolve_project_links({}, '1') == (None, None)

def test_resolve_swallows_unexpected_errors(monkeypatch):
    def boom(_): raise RuntimeError('x')
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', boom)
    assert resolve_project_links({}, '1') == (None, None)
```

（`resolve_project_links` 加進檔案頂端的 import。）

- [ ] **Step 2:** `pytest tests/test_grab_huggingface.py -v` → 新測試 FAIL
- [ ] **Step 3:** 實作
  - `parse_html_to_json`：metadata 分支設 `paper['project_page'] = metadata.get('projectPage')`、`paper['github_repo'] = metadata.get('githubRepo')`；fallback 分支 `setdefault` 兩者為 `None`。
  - `resolve_project_links`：若 `'project_page' in paper or 'github_repo' in paper` → 回傳 `(paper.get('project_page'), paper.get('github_repo'))`；否則 `try` 呼叫 `fetch_paper_metadata(paper_id)`，取兩鍵；`None` 或任何 `Exception` → `logger.warning(...)` 並回傳 `(None, None)`。
- [ ] **Step 4:** `pytest tests/test_grab_huggingface.py -v` → 全部 PASS
- [ ] **Step 5:** Commit

```bash
git add grab_huggingface.py tests/test_grab_huggingface.py
git commit -m "feat(grab_huggingface): 從 HF API 取得 project page 與 github 連結"
```

### Task 3: 接上兩個入口 + 文件

**Files:**
- Modify: `read_daily_papers.py`（`json_to_md` 呼叫處，約第 106 行）
- Modify: `read_paper.py`（import、`json_to_md` 呼叫處，約第 157 行）
- Modify: `CLAUDE.md`

**Interfaces:**
- Consumes: Task 1 的 `json_to_md(...)`、Task 2 的 `resolve_project_links(paper, paper_id)` 與 paper 的 `project_page` / `github_repo` 鍵

- [ ] **Step 1:** `read_daily_papers.py`：`json_to_md(llm_res, paper['pdf_link'], link=paper['link'], project_page=paper.get('project_page'), github_repo=paper.get('github_repo'))`。
- [ ] **Step 2:** `read_paper.py`：從 `grab_huggingface` 一併 import `resolve_project_links`；在 `try` 區塊內、`json_to_md` 之前呼叫 `project_page, github_repo = resolve_project_links(paper, paper_id)` 並傳入 `json_to_md`（不傳 `link`）。
- [ ] **Step 3:** `CLAUDE.md`：`grab_huggingface.py` 段落補上 `projectPage`/`githubRepo` 與 `resolve_project_links()`；`formatting.py` 註明連結列順序與空值略過。
- [ ] **Step 4:** 驗證：`python -m py_compile read_daily_papers.py read_paper.py && pytest tests/ -q` → 無錯誤、全部 PASS
- [ ] **Step 5:** Commit

```bash
git add read_daily_papers.py read_paper.py CLAUDE.md
git commit -m "feat: Zulip 貼文附上 project page 與 github 連結"
```
