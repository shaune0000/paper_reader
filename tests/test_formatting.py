import pytest

from formatting import json_to_md


@pytest.fixture
def summary():
    return {
        "標題": "測試論文",
        "短標題": "測試",
        "主題": "自然語言處理",
        "摘要": ["第一點", "第二點"],
        "分析": "這是分析",
        "結論": "這是結論",
    }


def test_includes_huggingface_link_when_provided(summary):
    md = json_to_md(summary, 'https://arxiv.org/pdf/x.pdf', link='https://huggingface.co/papers/x')

    assert '[huggingface](https://huggingface.co/papers/x)' in md
    assert '[pdf](https://arxiv.org/pdf/x.pdf)' in md


def test_omits_huggingface_link_when_absent(summary):
    md = json_to_md(summary, 'https://arxiv.org/pdf/x.pdf')

    assert 'huggingface' not in md
    assert '[pdf](https://arxiv.org/pdf/x.pdf)' in md


def test_all_sections_present(summary):
    md = json_to_md(summary, 'p')

    for expected in ('> ### 測試論文', '>#### 主題: 自然語言處理',
                     '> - 第一點', '> - 第二點', '> 這是分析', '> 這是結論'):
        assert expected in md


def test_string_summary_is_accepted(summary):
    """LLM 偶爾會把「摘要」回成單一字串而非陣列，不應該讓整篇論文處理失敗。"""
    summary["摘要"] = "只有一點"

    md = json_to_md(summary, 'p')

    assert '> - 只有一點' in md


def test_every_line_is_quoted(summary):
    """輸出會直接貼到 Zulip 的引用區塊，非空行都必須以 > 開頭。"""
    md = json_to_md(summary, 'p')

    assert all(line.startswith('>') for line in md.split('\n') if line.strip())
