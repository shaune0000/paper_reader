import json

import pytest
from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import gpt4o_technical_analyst as analyst
from gpt4o_technical_analyst import (answer_question, get_paper_embedding_db,
                                     sumarize_paper)
from pricing import Usage

VALID_SUMMARY = '```json\n' + json.dumps({
    "標題": "t", "短標題": "s", "主題": "m", "摘要": ["a"], "分析": "x", "結論": "y",
}, ensure_ascii=False) + '\n```'

# 每次假 LLM 呼叫的用量：input 10（其中 cached 4）、output 5
ONE_CALL = Usage('gpt-4o-mini', 10, 4, 5)


def _message(content):
    return AIMessage(
        content=content,
        usage_metadata={'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 15,
                        'input_token_details': {'cache_read': 4}},
        response_metadata={'model_name': 'gpt-4o-mini'},
    )


def _fake_llm(contents):
    return GenericFakeChatModel(messages=iter([_message(c) for c in contents]))


class _WhitespaceEncoding:
    """以空白切詞的假編碼器，避免測試觸發 tiktoken 下載編碼檔。"""
    def encode(self, text):
        return text.split()


@pytest.fixture(autouse=True)
def fake_encoding(monkeypatch):
    # 兩種 tiktoken 編碼第一次使用時都會連網下載，測試一律替換
    monkeypatch.setattr(analyst, '_embedding_encoding', lambda: _WhitespaceEncoding())
    monkeypatch.setattr(analyst, 'count_tokens', lambda text: len(text.split()))


def test_summary_usage_reported(monkeypatch):
    monkeypatch.setattr(analyst, 'llm', _fake_llm([VALID_SUMMARY]))
    sink = []

    result = sumarize_paper([Document(page_content='short')], 't', usage_sink=sink)

    assert result['短標題'] == 's'
    assert sink == [ONE_CALL]


def test_summary_usage_includes_map_phase_batch(monkeypatch):
    """長論文走 map-reduce：batch() 在執行緒池中的 3 次 map 呼叫也要算進去。"""
    class ThreeChunkSplitter:
        def __init__(self, **kwargs):
            pass

        def split_text(self, text):
            return ['c1', 'c2', 'c3']

    monkeypatch.setattr(analyst, 'count_tokens', lambda text: analyst.MAX_CONTEXT_TOKENS + 1)
    monkeypatch.setattr(analyst, 'TokenTextSplitter', ThreeChunkSplitter)
    monkeypatch.setattr(analyst, 'llm', _fake_llm(['m1', 'm2', 'm3', VALID_SUMMARY]))
    sink = []

    sumarize_paper([Document(page_content='long')], 't', usage_sink=sink)

    assert sink == [Usage('gpt-4o-mini', 40, 16, 20)]


def test_summary_usage_reported_when_parse_fails(monkeypatch):
    """LLM 已回應但解析失敗：錢已經花掉，用量仍要交出，例外照常往外拋。"""
    monkeypatch.setattr(analyst, 'llm', _fake_llm(['not json at all']))
    sink = []

    with pytest.raises(Exception):
        sumarize_paper([Document(page_content='x')], 't', usage_sink=sink)

    assert sink == [ONE_CALL]


def test_summary_without_sink_still_works(monkeypatch):
    monkeypatch.setattr(analyst, 'llm', _fake_llm([VALID_SUMMARY]))
    assert sumarize_paper([Document(page_content='x')], 't')['標題'] == 't'


class _FakeDb:
    def similarity_search(self, question):
        return [Document(page_content='ctx')]


def test_answer_question_reports_llm_and_query_embedding(monkeypatch):
    monkeypatch.setattr(analyst, 'llm', _fake_llm(['ANSWER']))
    sink = []

    answer = answer_question(_FakeDb(), 'what is it', 't', usage_sink=sink)

    assert answer == 'ANSWER'
    assert ONE_CALL in sink
    assert Usage('text-embedding-ada-002', 3) in sink
    assert len(sink) == 2


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'paper_pdf').mkdir()
    (tmp_path / 'embedding_db').mkdir()
    return tmp_path


def test_new_embedding_db_reports_usage(monkeypatch, workdir):
    (workdir / 'paper_pdf' / 'x.pdf').write_bytes(b'%PDF')
    texts = [Document(page_content='a b'), Document(page_content='c')]
    monkeypatch.setattr(analyst, 'load_paper', lambda path: (texts, []))
    monkeypatch.setattr(analyst, 'create_embeddings_and_db', lambda t: 'DB')
    monkeypatch.setattr(analyst, 'save_db', lambda db, path: None)
    sink = []

    db, returned = get_paper_embedding_db('x', usage_sink=sink)

    assert db == 'DB' and returned == texts
    assert sink == [Usage('text-embedding-ada-002', 3)]


def test_existing_embedding_db_reports_nothing(monkeypatch, workdir):
    (workdir / 'embedding_db' / 'x.db').mkdir()
    monkeypatch.setattr(analyst, 'load_db', lambda path: 'DB')
    sink = []

    assert get_paper_embedding_db('x', usage_sink=sink) == ('DB', None)
    assert sink == []


def test_missing_pdf_reports_nothing(workdir):
    sink = []
    assert get_paper_embedding_db('x', usage_sink=sink) == (None, None)
    assert sink == []
