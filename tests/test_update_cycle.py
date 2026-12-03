import sqlite3
from contextlib import contextmanager

import pytest

import read_daily_papers


@pytest.fixture
def offline(monkeypatch):
    conn = sqlite3.connect(':memory:')

    @contextmanager
    def fake_connection():
        yield conn

    monkeypatch.setattr(read_daily_papers, 'create_connection', fake_connection)
    return monkeypatch


def test_fetch_failure_is_not_a_successful_cycle(offline):
    """抓不到 HF 時不可回報成功，否則健康檢查的「上一輪更新」會掩蓋停擺。"""
    offline.setattr(read_daily_papers, 'fetch_huggingface_dailypapers', lambda: (None, None, None))
    assert read_daily_papers.update_paper(False) is False


def test_parse_failure_is_not_a_successful_cycle(offline):
    offline.setattr(read_daily_papers, 'fetch_huggingface_dailypapers', lambda: ('<html>', 'f', 'h'))

    def broken(raw, h):
        raise ValueError('bad html')
    offline.setattr(read_daily_papers, 'parse_data_to_json', broken)

    assert read_daily_papers.update_paper(False) is False


def test_no_papers_key_is_not_a_successful_cycle(offline):
    offline.setattr(read_daily_papers, 'fetch_huggingface_dailypapers', lambda: ('<html>', 'f', 'h'))
    offline.setattr(read_daily_papers, 'parse_data_to_json', lambda raw, h: ({}, 'f'))
    assert read_daily_papers.update_paper(False) is False


def test_completed_cycle_is_successful(offline):
    offline.setattr(read_daily_papers, 'fetch_huggingface_dailypapers', lambda: ('<html>', 'f', 'h'))
    offline.setattr(read_daily_papers, 'parse_data_to_json',
                    lambda raw, h: ({'date': '2026-12-03', 'papers': []}, 'f'))
    assert read_daily_papers.update_paper(False) is True
