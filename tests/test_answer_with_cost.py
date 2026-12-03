import sqlite3
from contextlib import contextmanager

import pytest

import zulip_handler
from database import create_table, record_usage
from pricing import Usage
from zulip_handler import answer_with_cost

EMBEDDING = Usage('text-embedding-ada-002', 30000)
QA_LLM = Usage('gpt-4o-mini', 2000, 0, 100)


@pytest.fixture
def conn(monkeypatch):
    connection = sqlite3.connect(':memory:', check_same_thread=False)
    create_table(connection)

    @contextmanager
    def fake_connection():
        yield connection

    monkeypatch.setattr(zulip_handler, 'create_connection', fake_connection)
    yield connection
    connection.close()


def _fake_db_builder(new_embedding):
    def fake(paper_id, usage_sink=None):
        if new_embedding and usage_sink is not None:
            usage_sink.append(EMBEDDING)
        return 'DB', None
    return fake


def _fake_answer(db, question, title, usage_sink=None):
    usage_sink.append(QA_LLM)
    return 'ANSWER'


def _operations(conn):
    return [r[0] for r in conn.execute('SELECT operation FROM usage_log ORDER BY id')]


def test_first_question_shows_new_embedding_cost(conn, monkeypatch):
    """第一次提問才建 embedding：建庫費用要出現在同一則回覆的「本篇摘要」中。"""
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 1000, 0, 200))
    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', _fake_db_builder(True))
    monkeypatch.setattr(zulip_handler, 'answer_question', _fake_answer)

    out = answer_with_cost('p1', 't', 'q')

    assert out.startswith('ANSWER\n\n---\n')
    assert '31,200 tokens' in out and 'embedding $0.0030' in out
    assert '本次問答：2,100 tokens' in out
    assert _operations(conn) == ['summary', 'embedding', 'qa']


def test_existing_embedding_db_records_only_qa(conn, monkeypatch):
    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', _fake_db_builder(False))
    monkeypatch.setattr(zulip_handler, 'answer_question', _fake_answer)

    out = answer_with_cost('p1', 't', 'q')

    assert '💰 本篇摘要：無紀錄' in out
    assert _operations(conn) == ['qa']


def test_returns_none_without_db(conn, monkeypatch):
    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', lambda pid, usage_sink=None: (None, None))
    assert answer_with_cost('p1', 't', 'q') is None


def test_qa_usage_recorded_when_answer_raises(conn, monkeypatch):
    """LLM 已回應後才出錯：費用已經發生，仍要記錄；例外照常往外拋。"""
    def failing_answer(db, question, title, usage_sink=None):
        usage_sink.append(QA_LLM)
        raise RuntimeError('boom')

    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', _fake_db_builder(False))
    monkeypatch.setattr(zulip_handler, 'answer_question', failing_answer)

    with pytest.raises(RuntimeError):
        answer_with_cost('p1', 't', 'q')

    assert _operations(conn) == ['qa']


def test_footer_failure_still_returns_answer(conn, monkeypatch):
    def broken(*args):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', _fake_db_builder(False))
    monkeypatch.setattr(zulip_handler, 'answer_question', _fake_answer)
    monkeypatch.setattr(zulip_handler, 'get_paper_summary_usage', broken)

    assert answer_with_cost('p1', 't', 'q') == 'ANSWER'


def test_db_connect_failure_still_returns_answer(monkeypatch):
    """連不上資料庫（權限、磁碟等）只能少記紀錄，不可讓已付費的答案送不出去。"""
    @contextmanager
    def broken_connection():
        raise sqlite3.OperationalError('unable to open database file')
        yield

    monkeypatch.setattr(zulip_handler, 'create_connection', broken_connection)
    monkeypatch.setattr(zulip_handler, 'get_paper_embedding_db', _fake_db_builder(True))
    monkeypatch.setattr(zulip_handler, 'answer_question', _fake_answer)

    assert answer_with_cost('p1', 't', 'q') == 'ANSWER'
