"""
Admin 私訊健康檢查：授權判斷、各項檢查與狀態報告。

刻意不 import gpt4o_technical_analyst：那個模組在 import 時會檢查 OpenAI 環境變數並初始化 client，
健康檢查不應該依賴它，OpenAI 的 key 直接讀環境變數。
"""

import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime

import openai
import requests

from database import create_connection
from grab_huggingface import HF_PAPERS_URL
from pricing import EMBEDDING_MODEL, LLM_MODEL

# 對外部服務的檢查逾時（秒）：任一服務卡住時，報告不可無限期等待
CHECK_TIMEOUT = 10

ICONS = {'ok': '✅', 'fail': '❌', 'info': 'ℹ️'}

# 「已運行多久」與「上一輪更新」只存在本 process 的記憶體中
STARTED_AT = datetime.now()
_last_cycle_at = None


def parse_admin_emails(raw):
    """
    解析 .env 的 ADMIN_EMAILS（以逗號分隔）。

    Returns:
        frozenset[str]: 去除空白、轉小寫後的 email；未設定或為空時為空集合
    """
    if not raw:
        return frozenset()
    return frozenset(e.strip().lower() for e in raw.split(',') if e.strip())


def is_authorized_dm(msg, bot_email, admins):
    """
    判斷訊息是否為 admin 傳給 bot 的一對一私訊。

    群組私訊即使寄件者是 admin 也拒絕：回覆會被群組內的其他人看到。
    """
    if msg.get('type') != 'private':
        return False
    sender = (msg.get('sender_email') or '').lower()
    if not sender or sender == (bot_email or '').lower():
        return False
    recipients = msg.get('display_recipient') or []
    if len(recipients) != 2:
        return False
    return sender in admins


@dataclass
class CheckResult:
    name: str
    status: str  # 'ok' / 'fail' / 'info'
    detail: str


def mark_cycle_done(at=None):
    """read_daily_papers 每輪 update_paper 成功後呼叫，供「上一輪更新」顯示。"""
    global _last_cycle_at
    _last_cycle_at = at or datetime.now()


def format_size(n):
    if n < 1024:
        return f'{n} B'
    for unit in ('KB', 'MB', 'GB', 'TB'):
        n /= 1024
        if n < 1024 or unit == 'TB':
            return f'{n:.1f} {unit}'


def _error(e):
    return f'{type(e).__name__}: {e}'


def check_huggingface(http_get=requests.get):
    """檢查服務實際抓取的每日論文頁面。"""
    started = time.monotonic()
    try:
        response = http_get(HF_PAPERS_URL, timeout=CHECK_TIMEOUT)
    except Exception as e:
        return CheckResult('Hugging Face', 'fail', _error(e))
    elapsed = time.monotonic() - started
    status = 'ok' if response.status_code == 200 else 'fail'
    return CheckResult('Hugging Face', status, f'{response.status_code}，{elapsed:.1f}s')


def _default_openai_client():
    return openai.OpenAI(api_key=os.environ.get('OPENAI_API_KEY'),
                         organization=os.environ.get('OPENAI_ORG_ID'),
                         timeout=CHECK_TIMEOUT,
                         # SDK 預設重試 2 次，最壞情況會卡 30 秒以上，佔住 Zulip 監聽執行緒
                         max_retries=0)


def check_openai(client_factory=None):
    """以 models 列表端點確認 key 有效（不花錢），並確認目前設定的 LLM 可用。"""
    started = time.monotonic()
    try:
        client = (client_factory or _default_openai_client)()
        model_ids = {m.id for m in client.models.list()}
    except Exception as e:
        return CheckResult('OpenAI', 'fail', _error(e))
    elapsed = time.monotonic() - started
    if LLM_MODEL not in model_ids:
        return CheckResult('OpenAI', 'fail', f'key 有效，但 {LLM_MODEL} 不在可用模型清單中（{elapsed:.1f}s）')
    return CheckResult('OpenAI', 'ok', f'key 有效，{LLM_MODEL} 可用（{elapsed:.1f}s）')


def _dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def check_disk(base_dir='.'):
    """
    量 paper_pdf/ 所在磁碟，而不是 '.'：容器中 '.' 是 /app（容器層），
    paper_pdf/ 才是從主機掛載進來的資料磁碟。
    """
    pdf_dir = os.path.join(base_dir, 'paper_pdf')
    embedding_dir = os.path.join(base_dir, 'embedding_db')
    try:
        usage = shutil.disk_usage(pdf_dir)
    except Exception as e:
        return CheckResult('磁碟', 'fail', _error(e))
    detail = (f'剩 {format_size(usage.free)} / {format_size(usage.total)}；'
              f'paper_pdf {format_size(_dir_size(pdf_dir))}、'
              f'embedding_db {format_size(_dir_size(embedding_dir))}')
    return CheckResult('磁碟', 'ok', detail)


def _format_uptime(delta):
    hours = int(delta.total_seconds() // 3600)
    if hours < 1:
        return f'{int(delta.total_seconds() // 60)} 分鐘'
    days, hours = divmod(hours, 24)
    return f'{days} 天 {hours} 小時' if days else f'{hours} 小時'


def check_service(conn, now):
    last = (_last_cycle_at.strftime('%m-%d %H:%M') if _last_cycle_at
            else '尚未完成任何一輪')
    rows = conn.execute('SELECT status, COUNT(*) FROM papers GROUP BY status ORDER BY status').fetchall()
    counts = '、'.join(f'{status} {count}' for status, count in rows) or '無'
    detail = (f'已運行 {_format_uptime(now - STARTED_AT)}；上一輪更新 {last}\n'
              f'論文：{counts}')
    return CheckResult('服務', 'ok', detail)


def check_models():
    return CheckResult('模型', 'info', f'{LLM_MODEL} / {EMBEDDING_MODEL}')


def _safe(name, check):
    try:
        return check()
    except Exception as e:
        return CheckResult(name, 'fail', _error(e))


def _service_check(now):
    with create_connection() as conn:
        return check_service(conn, now)


def build_status_report(now=None):
    """依序執行各項檢查並組成報告；任一項拋出例外只會讓該項標為 ❌。"""
    now = now or datetime.now()
    results = [
        _safe('Hugging Face', lambda: check_huggingface()),
        _safe('OpenAI', lambda: check_openai()),
        _safe('磁碟', lambda: check_disk()),
        _safe('服務', lambda: _service_check(now)),
        _safe('模型', check_models),
    ]
    lines = [f'🩺 Paper Reader 狀態（{now:%Y-%m-%d %H:%M}）']
    for r in results:
        detail = r.detail.replace('\n', '\n   ')
        lines.append(f'{ICONS[r.status]} {r.name}：{detail}')
    return '\n'.join(lines)
