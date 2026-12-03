import sqlite3
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
import requests

import health
from database import create_table, insert_paper, record_paper_failure
from grab_huggingface import HF_PAPERS_URL
from health import (CheckResult, build_status_report, check_disk, check_huggingface,
                    check_openai, check_service, format_size)


def test_hf_ok_reports_status_and_latency():
    calls = {}

    def fake_get(url, timeout):
        calls.update(url=url, timeout=timeout)
        return SimpleNamespace(status_code=200)

    r = check_huggingface(fake_get)

    assert r.status == 'ok' and '200' in r.detail
    assert calls == {'url': HF_PAPERS_URL, 'timeout': 10}


def test_hf_non_200_fails():
    assert check_huggingface(lambda url, timeout: SimpleNamespace(status_code=503)).status == 'fail'


def test_hf_exception_fails_with_error_name():
    def boom(url, timeout):
        raise requests.exceptions.ConnectTimeout('slow')

    r = check_huggingface(boom)

    assert r.status == 'fail' and 'ConnectTimeout' in r.detail


def _client(ids=None, error=None):
    def list_models():
        if error:
            raise error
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


def test_openai_default_client_has_timeout(monkeypatch):
    """預設 client 必須帶逾時，否則 OpenAI 卡住時報告會無限期等待。"""
    captured = {}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.models = SimpleNamespace(list=lambda: [SimpleNamespace(id='gpt-6-luna')])

    monkeypatch.setattr(health.openai, 'OpenAI', FakeOpenAI)
    assert check_openai().status == 'ok'
    assert captured['timeout'] == 10
    # SDK 預設重試 2 次，最壞情況會卡 30 秒以上，佔住 Zulip 監聽執行緒
    assert captured['max_retries'] == 0


def test_disk_reports_free_and_dir_sizes(tmp_path):
    (tmp_path / 'paper_pdf').mkdir()
    (tmp_path / 'paper_pdf' / 'a.pdf').write_bytes(b'x' * 2048)
    (tmp_path / 'embedding_db').mkdir()

    r = check_disk(str(tmp_path))

    assert r.status == 'ok'
    assert 'paper_pdf 2.0 KB' in r.detail and 'embedding_db 0 B' in r.detail and '剩' in r.detail


def test_disk_fails_when_data_dir_missing(tmp_path):
    assert check_disk(str(tmp_path)).status == 'fail'


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    create_table(connection)
    yield connection
    connection.close()


def test_service_reports_uptime_last_cycle_and_counts(conn, monkeypatch):
    insert_paper(conn, {'id': 'p1', 'title': 't'})
    record_paper_failure(conn, {'id': 'p2', 'title': 't'}, 'err')
    monkeypatch.setattr(health, 'STARTED_AT', datetime(2026, 12, 1, 11, 0))
    monkeypatch.setattr(health, '_last_cycle_at', None)
    health.mark_cycle_done(datetime(2026, 12, 3, 15, 12))

    r = check_service(conn, now=datetime(2026, 12, 3, 15, 40))

    assert '2 天 4 小時' in r.detail and '15:12' in r.detail
    assert 'completed 1' in r.detail and 'failed 1' in r.detail


def test_service_uptime_under_an_hour(conn, monkeypatch):
    monkeypatch.setattr(health, 'STARTED_AT', datetime(2026, 12, 3, 15, 0))
    assert '12 分鐘' in check_service(conn, now=datetime(2026, 12, 3, 15, 12)).detail


def test_service_before_first_cycle(conn, monkeypatch):
    monkeypatch.setattr(health, '_last_cycle_at', None)
    assert '尚未完成任何一輪' in check_service(conn, now=datetime.now()).detail


def test_report_survives_a_crashing_check(conn, monkeypatch):
    def crash():
        raise RuntimeError('boom')

    @contextmanager
    def fake_connection():
        yield conn

    monkeypatch.setattr(health, 'create_connection', fake_connection)
    monkeypatch.setattr(health, 'check_huggingface', crash)
    monkeypatch.setattr(health, 'check_openai', lambda: CheckResult('OpenAI', 'ok', 'fine'))
    monkeypatch.setattr(health, 'check_disk', lambda: CheckResult('磁碟', 'ok', 'fine'))
    monkeypatch.setattr(health, 'check_service', lambda c, now: CheckResult('服務', 'ok', 'a\nb'))

    report = build_status_report(now=datetime(2026, 12, 3, 15, 40))

    assert report.startswith('🩺 Paper Reader 狀態（2026-12-03 15:40）')
    assert '❌ Hugging Face：RuntimeError: boom' in report
    assert '✅ OpenAI：fine' in report
    assert '✅ 服務：a\n   b' in report
    assert 'ℹ️ 模型：gpt-6-luna / text-embedding-ada-002' in report


def test_format_size():
    assert format_size(512) == '512 B'
    assert format_size(2048) == '2.0 KB'
    assert format_size(int(85 * 1024 ** 2)) == '85.0 MB'
    assert format_size(int(1.2 * 1024 ** 3)) == '1.2 GB'
