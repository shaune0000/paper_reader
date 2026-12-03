import pytest

from formatting import format_cost_footer, json_to_md
from pricing import Usage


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


def test_includes_project_and_github_links_in_order(summary):
    md = json_to_md(summary, 'P', link='H', project_page='https://a.github.io/x/',
                    github_repo='https://github.com/a/x')

    assert ('> [huggingface](H), [pdf](P), [project page](https://a.github.io/x/), '
            '[github](https://github.com/a/x)\n') in md


def test_only_github_link(summary):
    md = json_to_md(summary, 'P', github_repo='https://github.com/a/x')

    assert '> [pdf](P), [github](https://github.com/a/x)\n' in md
    assert 'project page' not in md


def test_only_project_page(summary):
    md = json_to_md(summary, 'P', project_page='https://a.github.io/x/')

    assert '> [pdf](P), [project page](https://a.github.io/x/)\n' in md
    assert '[github]' not in md


def test_empty_strings_are_omitted(summary):
    """HF API 可能回傳空字串而非 null，不該產生空連結或多餘的逗號。"""
    md = json_to_md(summary, 'P', link='H', project_page='', github_repo='')

    assert '> [huggingface](H), [pdf](P)\n' in md


def test_cost_footer_full():
    s = {'llm': {'tokens': 2400, 'cost_usd': 0.0018},
         'embedding': {'tokens': 30000, 'cost_usd': 0.0003}}

    f = format_cost_footer(s, [Usage('gpt-4o-mini', 2000, 0, 104)])

    assert f.startswith('---\n')
    assert '💰 本篇摘要：32,400 tokens · $0.0021（LLM $0.0018 + embedding $0.0003）' in f
    # (2000*0.15 + 104*0.6) / 1e6 = 0.00036 → $0.0004
    assert '本次問答：2,104 tokens · $0.0004' in f


def test_cost_footer_qa_sums_llm_and_query_embedding():
    f = format_cost_footer(None, [Usage('gpt-4o-mini', 2000, 0, 100),
                                  Usage('text-embedding-ada-002', 4)])
    assert '本次問答：2,104 tokens' in f


def test_cost_footer_no_summary_record():
    assert '💰 本篇摘要：無紀錄' in format_cost_footer(None, [Usage('gpt-4o-mini', 1, 0, 1)])


def test_cost_footer_only_llm():
    s = {'llm': {'tokens': 2400, 'cost_usd': 0.0018}, 'embedding': None}
    assert '2,400 tokens · $0.0018（LLM $0.0018）' in format_cost_footer(s, [])


def test_cost_footer_only_embedding():
    s = {'llm': None, 'embedding': {'tokens': 30000, 'cost_usd': 0.003}}
    assert '30,000 tokens · $0.0030（embedding $0.0030）' in format_cost_footer(s, [])


def test_cost_footer_unknown_cost():
    s = {'llm': {'tokens': 10, 'cost_usd': None},
         'embedding': {'tokens': 5, 'cost_usd': 0.0001}}
    assert '15 tokens · 費用未知（LLM 費用未知 + embedding $0.0001）' in format_cost_footer(s, [])


def test_cost_footer_qa_unknown_model():
    assert '本次問答：2 tokens · 費用未知' in format_cost_footer(None, [Usage('gpt-9', 1, 0, 1)])


def test_cost_footer_no_qa_usage():
    assert '本次問答：0 tokens · $0.0000' in format_cost_footer(None, [])
