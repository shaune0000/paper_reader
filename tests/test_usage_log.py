import sqlite3

import pytest

from database import (create_table, get_paper_summary_usage, record_usage,
                      record_usages_safely)
from pricing import Usage


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    create_table(connection)
    yield connection
    connection.close()


def test_summary_usage_sums_all_attempts_and_embedding(conn):
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 1000, 0, 200))
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 1000, 0, 200))  # 失敗後重試
    record_usage(conn, 'p1', 'embedding', Usage('text-embedding-ada-002', 30000))
    record_usage(conn, 'p1', 'qa', Usage('gpt-4o-mini', 500, 0, 100))        # 不計入摘要
    record_usage(conn, 'p2', 'summary', Usage('gpt-4o-mini', 9999, 0, 9999))  # 別篇論文

    s = get_paper_summary_usage(conn, 'p1')

    assert s['llm']['tokens'] == 2400
    assert s['llm']['cost_usd'] == pytest.approx(2 * (1000 * 0.15 + 200 * 0.60) / 1e6)
    assert s['embedding']['tokens'] == 30000
    assert s['embedding']['cost_usd'] == pytest.approx(0.003)


def test_summary_usage_none_without_records(conn):
    assert get_paper_summary_usage(conn, 'nope') is None


def test_only_qa_records_means_no_summary(conn):
    record_usage(conn, 'p1', 'qa', Usage('gpt-4o-mini', 1, 0, 1))
    assert get_paper_summary_usage(conn, 'p1') is None


def test_only_embedding_recorded(conn):
    record_usage(conn, 'p1', 'embedding', Usage('text-embedding-ada-002', 10))

    s = get_paper_summary_usage(conn, 'p1')

    assert s['llm'] is None
    assert s['embedding']['tokens'] == 10


def test_null_cost_makes_total_unknown(conn):
    """SQL 的 SUM 會略過 NULL；不可因此默默少算。"""
    record_usage(conn, 'p1', 'summary', Usage('gpt-4o-mini', 10, 0, 10))
    record_usage(conn, 'p1', 'summary', Usage('unknown-model', 10, 0, 10))

    s = get_paper_summary_usage(conn, 'p1')

    assert s['llm']['tokens'] == 40
    assert s['llm']['cost_usd'] is None


def test_record_stores_all_fields(conn):
    record_usage(conn, 'p1', 'qa', Usage('gpt-4o-mini', 100, 40, 20))

    row = conn.execute('SELECT paper_id, operation, model, input_tokens, cached_input_tokens, '
                       'output_tokens, cost_usd, created_at FROM usage_log').fetchone()

    assert row[:6] == ('p1', 'qa', 'gpt-4o-mini', 100, 40, 20)
    assert row[6] == pytest.approx((60 * 0.15 + 40 * 0.075 + 20 * 0.60) / 1e6)
    assert row[7].endswith('+00:00')  # UTC


def test_works_on_db_without_create_table():
    """Zulip 執行緒可能比主迴圈的 create_table() 更早寫入舊資料庫。"""
    c = sqlite3.connect(':memory:')

    record_usage(c, 'p1', 'qa', Usage('gpt-4o-mini', 1, 0, 1))

    assert get_paper_summary_usage(sqlite3.connect(':memory:'), 'p1') is None
    assert c.execute('SELECT COUNT(*) FROM usage_log').fetchone()[0] == 1


def test_create_table_creates_usage_log(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'usage_log' in names


def test_record_usages_safely_writes_all(conn):
    record_usages_safely(conn, 'p1', 'qa', [Usage('gpt-4o-mini', 1, 0, 1),
                                           Usage('text-embedding-ada-002', 3)])
    assert conn.execute('SELECT COUNT(*) FROM usage_log').fetchone()[0] == 2


def test_record_usages_safely_swallows_errors():
    """寫入失敗（例如 database is locked）不可讓問答或摘要跟著失敗。"""
    class Broken:
        def cursor(self):
            raise sqlite3.OperationalError('database is locked')

        def execute(self, *args):
            raise sqlite3.OperationalError('database is locked')

    record_usages_safely(Broken(), 'p1', 'qa', [Usage('gpt-4o-mini', 1)])
