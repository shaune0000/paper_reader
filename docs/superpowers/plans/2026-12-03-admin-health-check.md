# Admin 私訊健康檢查 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** admin 以一對一私訊傳訊息給 bot，bot 回覆 HF / OpenAI / 磁碟 / 服務 / 模型的狀態報告；非 admin 完全不理會。

**Architecture:**
- 新模組 `health.py` 負責授權判斷、各項檢查與報告組裝。
- `zulip_handler.on_message` 在 stream 路徑之前分出私訊路徑，交給 `handle_private_message()`。
- `read_daily_papers.py` 每輪成功後呼叫 `health.mark_cycle_done()`。

**Tech Stack:** Python、requests、openai SDK、shutil、SQLite、pytest

**Spec:** `docs/superpowers/specs/2026-12-03-admin-health-check-design.md`

## Global Constraints

- `ADMIN_EMAILS`：以逗號分隔，比對時去除空白、不分大小寫；未設定或為空時，所有私訊一律不理會。
- 只處理一對一私訊（`display_recipient` 剛好 2 人）；群組私訊、非 admin 一律不回覆，只記 info log（含 bot 看到的 `sender_email`）。
- HF 與 OpenAI 的檢查逾時都是 10 秒；OpenAI 只呼叫 models 列表端點（不花錢）。
- 磁碟用量對 `paper_pdf/` 取，不對 `.` 取（容器中 `.` 在容器層）。
- `health.py` 不可 import `gpt4o_technical_analyst`。
- 任何檢查失敗都不可讓報告失敗，也不可讓監聽執行緒崩潰。
- 測試全部離線。

## Review Focus

1. **Zulip 給 bot 的是假 email**（組織限制了誰可以看到 email）→ admin 會被當成非 admin、沒有任何回應；log 必須記下 bot 看到的 email，管理者才查得出原因。（Task 3 測試 log 內容）
2. **群組私訊中有 admin 也有其他人** → 不可回覆，以免狀態外洩。（Task 1 測試）
3. **OpenAI 或 HF 卡住不回應** → 每項檢查有 10 秒逾時，報告不可無限期等待。（Task 2 測試逾時參數有傳入）
4. **`paper_pdf/` 不存在**（例如新環境）→ 磁碟檢查標 ❌，報告其餘部分照常產出。（Task 2 測試）
5. **`build_status_report` 本身拋出例外，或送出回覆失敗** → 只記 error log，監聽執行緒不可崩潰。（Task 3 測試）

---

### Task 1: 授權判斷（`health.py`）

**Files:**
- Create: `health.py`
- Test: `tests/test_health_auth.py`

**Interfaces:**
- Produces:
  - `parse_admin_emails(raw: str | None) -> frozenset[str]`：去除空白、轉小寫，略過空項目。
  - `is_authorized_dm(msg: dict, bot_email: str, admins: frozenset[str]) -> bool`

- [ ] **Step 1: 寫失敗測試**

```python
def _dm(sender='Admin@Example.com', others=1):
    recipients = [{'email': 'bot@x'}, {'email': sender}] + [{'email': f'o{i}@x'} for i in range(others - 1)]
    return {'type': 'private', 'sender_email': sender, 'display_recipient': recipients}

def test_parse_admin_emails():
    assert parse_admin_emails(' A@x.com , b@Y.com,, ') == frozenset({'a@x.com', 'b@y.com'})
    assert parse_admin_emails(None) == frozenset()
    assert parse_admin_emails('') == frozenset()

def test_admin_one_to_one_dm_is_authorized():
    assert is_authorized_dm(_dm(), 'bot@x', parse_admin_emails('admin@example.com'))

def test_non_admin_is_rejected():
    assert not is_authorized_dm(_dm('someone@x'), 'bot@x', parse_admin_emails('admin@example.com'))

def test_no_admins_configured_rejects_everyone():
    assert not is_authorized_dm(_dm(), 'bot@x', frozenset())

def test_group_dm_with_admin_is_rejected():
    """群組私訊中有其他人，不可回覆以免狀態外洩。"""
    assert not is_authorized_dm(_dm(others=2), 'bot@x', parse_admin_emails('admin@example.com'))

def test_stream_message_is_not_a_dm():
    msg = dict(_dm(), type='stream', display_recipient='Paper_Reader')
    assert not is_authorized_dm(msg, 'bot@x', parse_admin_emails('admin@example.com'))

def test_bot_own_message_is_rejected():
    assert not is_authorized_dm(_dm('bot@x'), 'bot@x', parse_admin_emails('bot@x'))
```

- [ ] **Step 2:** `pytest tests/test_health_auth.py -v` → FAIL：`ModuleNotFoundError: health`
- [ ] **Step 3:** 實作上述兩個函式。
- [ ] **Step 4:** `pytest tests/test_health_auth.py -v` → PASS
- [ ] **Step 5:** Commit `feat(health): admin 私訊授權判斷`

### Task 2: 檢查項目與報告（`health.py`）

**Files:**
- Modify: `health.py`
- Test: `tests/test_health_checks.py`

**Interfaces:**
- Consumes: `grab_huggingface.HF_PAPERS_URL`、`pricing.LLM_MODEL` / `EMBEDDING_MODEL`、`database.create_connection`
- Produces:
  - `@dataclass CheckResult(name: str, status: str, detail: str)`；`status` 只有三種值：`'ok'` / `'fail'` / `'info'`，分別對應 ✅ / ❌ / ℹ️。
  - `STARTED_AT: datetime`（模組載入時記錄）；`mark_cycle_done(at: datetime | None = None) -> None`
  - `check_huggingface(http_get=requests.get) -> CheckResult`：呼叫 `http_get(HF_PAPERS_URL, timeout=10)`。
  - `check_openai(client_factory=None) -> CheckResult`：預設的 factory 為 `openai.OpenAI(api_key=os.environ.get('OPENAI_API_KEY'), organization=os.environ.get('OPENAI_ORG_ID'), timeout=10)`；取 `client.models.list()` 中所有模型的 `.id`。
  - `check_disk(base_dir: str = '.') -> CheckResult`
  - `check_service(conn, now: datetime) -> CheckResult`
  - `check_models() -> CheckResult`（`status='info'`）
  - `build_status_report(now: datetime | None = None) -> str`：依序執行各項檢查；任一項拋出例外時，轉成 `CheckResult(name, 'fail', f'{type(e).__name__}: {e}')`。
  - `format_size(n: int) -> str`：例如 `1.2 GB`、`85.0 MB`、`512 B`。

- [ ] **Step 1: 寫失敗測試**

```python
def test_hf_ok_reports_status_and_latency():
    calls = {}
    def fake_get(url, timeout):
        calls.update(url=url, timeout=timeout)
        return SimpleNamespace(status_code=200)
    r = check_huggingface(fake_get)
    assert r.status == 'ok' and '200' in r.detail
    assert calls == {'url': HF_PAPERS_URL, 'timeout': 10}

def test_hf_non_200_and_exception_fail():
    assert check_huggingface(lambda url, timeout: SimpleNamespace(status_code=503)).status == 'fail'
    def boom(url, timeout): raise requests.exceptions.ConnectTimeout('slow')
    r = check_huggingface(boom)
    assert r.status == 'fail' and 'ConnectTimeout' in r.detail

def _client(ids=None, error=None):
    def list_models():
        if error: raise error
        return [SimpleNamespace(id=i) for i in ids]
    return lambda: SimpleNamespace(models=SimpleNamespace(list=list_models))

def test_openai_ok_when_model_available():
    r = check_openai(_client(ids=['gpt-6-luna', 'x']))
    assert r.status == 'ok' and 'gpt-6-luna' in r.detail

def test_openai_fail_when_model_missing():
    assert check_openai(_client(ids=['x'])).status == 'fail'

def test_openai_fail_on_auth_error():
    r = check_openai(_client(error=RuntimeError('401 invalid key')))
    assert r.status == 'fail' and '401' in r.detail

def test_disk_reports_free_and_dir_sizes(tmp_path):
    (tmp_path / 'paper_pdf').mkdir(); (tmp_path / 'paper_pdf' / 'a.pdf').write_bytes(b'x' * 2048)
    (tmp_path / 'embedding_db').mkdir()
    r = check_disk(str(tmp_path))
    assert r.status == 'ok' and 'paper_pdf 2.0 KB' in r.detail and '剩' in r.detail

def test_disk_fails_when_data_dir_missing(tmp_path):
    assert check_disk(str(tmp_path)).status == 'fail'

def test_service_reports_uptime_last_cycle_and_counts(monkeypatch):
    conn = sqlite3.connect(':memory:'); create_table(conn)
    insert_paper(conn, {'id': 'p1', 'title': 't'})
    record_paper_failure(conn, {'id': 'p2', 'title': 't'}, 'err')
    monkeypatch.setattr(health, 'STARTED_AT', datetime(2026, 12, 1, 11, 0))
    health.mark_cycle_done(datetime(2026, 12, 3, 15, 12))
    r = check_service(conn, now=datetime(2026, 12, 3, 15, 40))
    assert '2 天 4 小時' in r.detail and '15:12' in r.detail
    assert 'completed 1' in r.detail and 'failed 1' in r.detail

def test_service_before_first_cycle(monkeypatch):
    monkeypatch.setattr(health, '_last_cycle_at', None)
    conn = sqlite3.connect(':memory:'); create_table(conn)
    assert '尚未完成任何一輪' in check_service(conn, now=datetime.now()).detail

def test_report_survives_a_crashing_check(monkeypatch):
    monkeypatch.setattr(health, 'check_huggingface', lambda: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(health, 'check_openai', lambda: CheckResult('OpenAI', 'ok', 'fine'))
    monkeypatch.setattr(health, 'check_disk', lambda: CheckResult('磁碟', 'ok', 'fine'))
    monkeypatch.setattr(health, 'check_service', lambda conn, now: CheckResult('服務', 'ok', 'fine'))
    # create_connection 換成 in-memory
    report = build_status_report(now=datetime(2026, 12, 3, 15, 40))
    assert report.startswith('🩺 Paper Reader 狀態（2026-12-03 15:40）')
    assert '❌ Hugging Face：RuntimeError: boom' in report
    assert '✅ OpenAI：fine' in report and 'ℹ️ 模型：gpt-6-luna / text-embedding-ada-002' in report

def test_format_size():
    assert format_size(512) == '512 B'
    assert format_size(2048) == '2.0 KB'
    assert format_size(int(1.2 * 1024**3)) == '1.2 GB'
```

- [ ] **Step 2:** `pytest tests/test_health_checks.py -v` → FAIL：`ImportError`
- [ ] **Step 3:** 實作。
  - 已運行時間的格式：`X 天 Y 小時`，不滿 1 小時則為 `N 分鐘`。
  - 時間顯示 `%Y-%m-%d %H:%M`；上一輪更新只顯示 `%m-%d %H:%M`。
  - 報告每項一行：`{icon} {name}：{detail}`；detail 可以有多行，續行縮排 3 格。
  - `build_status_report` 以 `create_connection()` 取得資料庫連線，交給 `check_service` 使用。
- [ ] **Step 4:** `pytest tests/ -q` → 全部 PASS
- [ ] **Step 5:** Commit `feat(health): 健康檢查項目與狀態報告`

### Task 3: 接上 Zulip 私訊、每輪標記、文件

**Files:**
- Modify: `zulip_handler.py`、`read_daily_papers.py`、`.env.example`、`CLAUDE.md`
- Test: `tests/test_private_message.py`

**Interfaces:**
- Consumes: Task 1 的 `parse_admin_emails`、`is_authorized_dm`；Task 2 的 `build_status_report`、`mark_cycle_done`
- Produces: `zulip_handler.handle_private_message(msg: dict, bot_email: str, admins: frozenset[str]) -> bool`
  - 回傳值代表是否已回覆。
  - 授權通過時，以 `zulip_client.send_message({'type': 'private', 'to': [msg['sender_email']], 'content': build_status_report()})` 回覆。
  - 未授權時記 info log，內容含 `sender_email`，回傳 `False`。
  - 產生報告或送出失敗時記 error log，回傳 `False`，不往外拋。

- [ ] **Step 1: 寫失敗測試**（`zulip_handler.zulip_client` 換成會記錄 `send_message` 呼叫的假物件，`zulip_handler.build_status_report` 換成回傳 `'REPORT'`）

```python
ADMINS = frozenset({'admin@example.com'})

def test_admin_gets_report_by_dm(fake_client):
    assert handle_private_message(_dm('Admin@Example.com'), 'bot@x', ADMINS) is True
    assert fake_client.sent == [{'type': 'private', 'to': ['Admin@Example.com'], 'content': 'REPORT'}]

def test_non_admin_gets_nothing_and_email_is_logged(fake_client, caplog):
    caplog.set_level(logging.INFO)
    assert handle_private_message(_dm('stranger@x'), 'bot@x', ADMINS) is False
    assert fake_client.sent == []
    assert 'stranger@x' in caplog.text

def test_report_failure_does_not_raise(fake_client, monkeypatch):
    monkeypatch.setattr(zulip_handler, 'build_status_report', lambda: (_ for _ in ()).throw(RuntimeError('x')))
    assert handle_private_message(_dm('admin@example.com'), 'bot@x', ADMINS) is False

def test_send_failure_does_not_raise(fake_client):
    fake_client.fail = True
    assert handle_private_message(_dm('admin@example.com'), 'bot@x', ADMINS) is False
```

- [ ] **Step 2:** `pytest tests/test_private_message.py -v` → FAIL：`ImportError`
- [ ] **Step 3:** 實作
  - `handle_private_message`。
  - `handle_zulip_messages` 啟動時讀入 `admins = parse_admin_emails(os.getenv('ADMIN_EMAILS'))`，並在 log 記下 admin 人數（不記 email）。
  - `on_message` 在 `if msg['type'] == 'stream':` 之前加上：`if msg['type'] == 'private': handle_private_message(msg, bot_email, admins); return`。
- [ ] **Step 4:** `read_daily_papers.py`：主迴圈中 `update_paper(args.zulip)` 成功後呼叫 `health.mark_cycle_done()`。
- [ ] **Step 5:** `.env.example` 新增 `ADMIN_EMAILS=`，附註解：以逗號分隔；若 Zulip 限制 email 可見度，請依 log 中 bot 看到的 email 填寫。CLAUDE.md 新增 `health.py` 一節、Configuration 補上 `ADMIN_EMAILS`，並註明私訊路徑只在 `read_daily_papers.py` 中運作。
- [ ] **Step 6:** `python -m py_compile zulip_handler.py read_daily_papers.py health.py && pytest tests/ -q` → 無錯誤、全部 PASS
- [ ] **Step 7:** Commit `feat: admin 以私訊查詢 bot 健康狀態`
