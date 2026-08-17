import sqlite3

import pytest

from database import (create_table, insert_paper, get_paper, get_failed_papers,
                      get_paper_by_zulip_topic, record_paper_failure,
                      should_skip_paper, update_paper_status)


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    create_table(connection)
    yield connection
    connection.close()


def _paper(paper_id='2401.00001', **extra):
    paper = {
        'id': paper_id,
        'title': 'A Test Paper',
        'link': f'https://huggingface.co/papers/{paper_id}',
        'pdf_link': f'https://arxiv.org/pdf/{paper_id}.pdf',
    }
    paper.update(extra)
    return paper


def test_get_paper_returns_dict_with_status_fields(conn):
    insert_paper(conn, _paper())

    result = get_paper(conn, '2401.00001')

    assert isinstance(result, dict)
    assert result['title'] == 'A Test Paper'
    assert result['status'] == 'completed'
    assert result['retry_count'] == 0


def test_get_paper_returns_none_when_missing(conn):
    assert get_paper(conn, 'does-not-exist') is None


def test_record_failure_creates_row_on_first_failure(conn):
    """首次失敗時論文尚未進資料庫，仍必須留下記錄，否則重試上限永遠不會生效。"""
    record_paper_failure(conn, _paper(), 'PDF download failed')

    row = get_paper(conn, '2401.00001')
    assert row['status'] == 'failed'
    assert row['retry_count'] == 1
    assert row['error_message'] == 'PDF download failed'


def test_record_failure_increments_retry_count(conn):
    for _ in range(3):
        record_paper_failure(conn, _paper(), 'boom')

    assert get_paper(conn, '2401.00001')['retry_count'] == 3


def test_successful_insert_after_failure_resets_status(conn):
    record_paper_failure(conn, _paper(), 'boom')

    insert_paper(conn, _paper(summary='{}', zulip_topic='t', status='completed'))

    row = get_paper(conn, '2401.00001')
    assert row['status'] == 'completed'
    assert row['retry_count'] == 0


def test_insert_preserves_original_created_at(conn):
    insert_paper(conn, _paper())
    created_at = get_paper(conn, '2401.00001')['created_at']

    insert_paper(conn, _paper(title='Updated'))

    row = get_paper(conn, '2401.00001')
    assert row['created_at'] == created_at
    assert row['title'] == 'Updated'


def test_failed_papers_respect_retry_limit(conn):
    record_paper_failure(conn, _paper('2401.00001'), 'boom')
    for _ in range(3):
        record_paper_failure(conn, _paper('2401.00002'), 'boom')

    failed_ids = [p['id'] for p in get_failed_papers(conn, max_retry=3)]

    assert failed_ids == ['2401.00001']


def test_update_paper_status_marks_completed(conn):
    record_paper_failure(conn, _paper(), 'boom')

    update_paper_status(conn, '2401.00001', 'completed')

    assert get_paper(conn, '2401.00001')['status'] == 'completed'


def test_get_paper_by_zulip_topic(conn):
    insert_paper(conn, _paper(zulip_topic='2024-07-30 測試論文'))

    assert get_paper_by_zulip_topic(conn, '2024-07-30 測試論文')['id'] == '2401.00001'
    assert get_paper_by_zulip_topic(conn, '不存在的主題') is None


class TestShouldSkipPaper:
    def test_new_paper_is_processed(self):
        assert should_skip_paper(None, 'x') is False

    def test_completed_paper_is_skipped(self):
        assert should_skip_paper({'status': 'completed', 'retry_count': 0}, 'x') is True

    def test_failed_paper_under_limit_is_retried(self):
        assert should_skip_paper({'status': 'failed', 'retry_count': 2}, 'x', max_retry=3) is False

    def test_failed_paper_at_limit_is_skipped(self):
        assert should_skip_paper({'status': 'failed', 'retry_count': 3}, 'x', max_retry=3) is True

    def test_null_retry_count_is_treated_as_zero(self):
        assert should_skip_paper({'status': 'failed', 'retry_count': None}, 'x') is False


def test_migration_adds_missing_columns():
    """舊版資料庫沒有 status/error_message/retry_count，create_table 需能自動補上。"""
    connection = sqlite3.connect(':memory:')
    connection.execute('''
        CREATE TABLE papers (
            id TEXT PRIMARY KEY, title TEXT, summary TEXT, link TEXT,
            pdf_link TEXT, local_pdf TEXT, zulip_topic TEXT,
            created_at TEXT, updated_at TEXT
        )
    ''')
    connection.commit()

    create_table(connection)

    columns = {row[1] for row in connection.execute('PRAGMA table_info(papers)')}
    assert {'status', 'error_message', 'retry_count'} <= columns
    connection.close()
