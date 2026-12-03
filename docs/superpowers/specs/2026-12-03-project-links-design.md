# Zulip 貼文附上 Project Page 與 Source Code 連結

日期：2026-12-03　狀態：已核准

## 目的

目前 Zulip 貼文只附 `[huggingface]` 與 `[pdf]`。很多論文有 project page（常在 github.io）與 GitHub 原始碼，
團隊想直接從貼文點過去，不必自己找。

## 目標 / 非目標

- 目標：有登錄 project page 或 GitHub repo 的論文，貼文連結列一併顯示；兩種入口（`read_daily_papers.py`、`read_paper.py`）都支援。
- 非目標：不從 PDF / arXiv 摘要 / 網頁 HTML 另外挖連結；不驗證或過濾 HF 回傳的網址；不改資料庫 schema。
- 反目標：連結取得失敗不可讓論文處理失敗或增加 retry_count。

## 資料來源

`https://huggingface.co/api/papers/{id}` 已回傳 `projectPage` 與 `githubRepo`（2026-12-03 抽查 30 篇：25 篇有 project page、17 篇有 GitHub）。
`fetch_paper_metadata()` 已在呼叫這支 API，每日模式無需額外請求。

## 做法比較

| 做法 | 取捨 | 結論 |
|---|---|---|
| 只用 HF API 欄位 | 零額外請求、資料乾淨；約 1/6 篇無連結 | **採用**（使用者決定） |
| 另從 PDF / 摘要 regex 找 github.com | 涵蓋率較高，但會誤抓論文引用的他人 repo | 不採用 |
| 爬 HF 網頁 HTML | 欄位由 client hydration 產生，靜態 HTML 不可靠 | 不採用（CLAUDE.md 已禁止） |

## 設計

1. **`grab_huggingface.py`**：`parse_html_to_json()` 套用 metadata 時新增 `paper['project_page'] = metadata.get('projectPage')`、
   `paper['github_repo'] = metadata.get('githubRepo')`；API 失敗時 `setdefault` 為 `None`。每日 JSON 快取一併記錄。
2. **`formatting.py`**：`json_to_md(json_content, pdf_link, link=None, project_page=None, github_repo=None)`。
   連結列順序固定為 `[huggingface]`、`[pdf]`、`[project page]`、`[github]`，以 `, ` 連接，空值（`None` / `''`）略過。
3. **`read_daily_papers.py`**：呼叫 `json_to_md()` 時傳入 `paper.get('project_page')`、`paper.get('github_repo')`。
4. **`read_paper.py`**：使用新 helper `resolve_project_links(paper, paper_id)`（放在 `grab_huggingface.py`，
   因 `read_paper.py` import 時會載入需要 OpenAI 金鑰的模組，放這裡才能離線測試）：
   - JSON 條目已有 `project_page` 或 `github_repo` 鍵 → 直接使用，不查 API。
   - 否則呼叫 `fetch_paper_metadata(paper_id)` 補查；回傳 `None` 或任何例外 → 兩者皆 `None`，記 warning，不走失敗流程。
   - 在 PDF 下載前（或 `json_to_md` 前）呼叫，結果傳入 `json_to_md()`。
   - 注意：`read_paper.py` 不傳 `link`，維持現狀（JSON 來源不一定是 HF）。

## 測試（離線）

- `json_to_md`：兩者皆有、只有其一、皆無、空字串 → 連結列正確。
- `parse_html_to_json`：API 回傳含 `projectPage`/`githubRepo` 時對應正確；API 不可用時兩欄為 `None`。
- `resolve_project_links`：JSON 已帶欄位時不呼叫 API；API 回 `None` 或丟例外時回傳 `(None, None)`。

## 留給實作者

- 連結文字暫定 `project page` / `github`，使用者可再調整。
- 更新 CLAUDE.md 的 `grab_huggingface.py` / `formatting.py` 描述。
