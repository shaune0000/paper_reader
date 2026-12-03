import grab_huggingface
from grab_huggingface import extract_papers_from_html, parse_html_to_json, resolve_project_links


HTML = '''
<html><head><title>Daily Papers - Hugging Face</title></head><body>
  <article>
    <h3><a href="/papers/2608.14290">Intern-S2-Mobius</a></h3>
    <ul class="flex items-center text-gray-600">
      <li title="Lixin Gu"></li>
    </ul>
    <a href="/papers/2608.14290#community">3</a>
  </article>
  <article>
    <h3><a href="/papers/2608.14391">Another Paper</a></h3>
  </article>
  <article><div>no link here</div></article>
</body></html>
'''


def test_extracts_id_title_and_links():
    papers = extract_papers_from_html(HTML)

    assert [p['id'] for p in papers] == ['2608.14290', '2608.14391']
    assert papers[0]['title'] == 'Intern-S2-Mobius'
    assert papers[0]['link'] == 'https://huggingface.co/papers/2608.14290'
    assert papers[0]['pdf_link'] == 'https://arxiv.org/pdf/2608.14290.pdf'


def test_skips_articles_without_paper_link():
    """頁面上並非每個 <article> 都是論文，缺連結的不該產生半成品記錄。"""
    assert len(extract_papers_from_html(HTML)) == 2


def test_comment_count_comes_from_html():
    """單篇 API 不提供留言數，只能從頁面取得。"""
    papers = extract_papers_from_html(HTML)

    assert papers[0]['comments'] == 3
    assert papers[1]['comments'] == 0


def test_metadata_is_filled_from_api(monkeypatch):
    def fake_api(paper_id):
        return {
            'title': f'API title {paper_id}',
            'authors': [{'name': 'Alice'}, {'name': 'Bob'}, {'no_name': 1}],
            'submittedOnDailyAt': '2026-08-17T00:00:00.000Z',
            'summary': 'api summary',
            'upvotes': 21,
        }

    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', fake_api)
    result = parse_html_to_json(HTML)

    paper = result['papers'][0]
    assert paper['title'] == 'API title 2608.14290'
    assert paper['authors'] == ['Alice', 'Bob']
    assert paper['upvotes'] == 21
    assert paper['summary'] == 'api summary'
    assert result['date'] == '2026-08-17'


def test_falls_back_to_html_when_api_unavailable(monkeypatch):
    """API 掛掉時仍要能產生主流程所需的最小欄位集，而不是整輪失敗。"""
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)

    result = parse_html_to_json(HTML)

    paper = result['papers'][0]
    assert paper['id'] == '2608.14290'
    assert paper['title'] == 'Intern-S2-Mobius'
    assert paper['pdf_link'] == 'https://arxiv.org/pdf/2608.14290.pdf'
    assert paper['authors'] == []
    assert paper['upvotes'] == 0
    assert paper['comments'] == 3


def test_empty_page_yields_no_papers(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)

    result = parse_html_to_json('<html><body></body></html>')

    assert result['papers'] == []


def test_project_links_are_filled_from_api(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata',
                        lambda pid: {'projectPage': 'https://a.github.io/x/',
                                     'githubRepo': 'https://github.com/a/x'})

    paper = parse_html_to_json(HTML)['papers'][0]

    assert paper['project_page'] == 'https://a.github.io/x/'
    assert paper['github_repo'] == 'https://github.com/a/x'


def test_project_links_none_when_api_lacks_keys(monkeypatch):
    """舊論文的 API 回應可能完全沒有這兩個鍵。"""
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda pid: {'title': 't'})

    paper = parse_html_to_json(HTML)['papers'][0]

    assert paper['project_page'] is None
    assert paper['github_repo'] is None


def test_project_links_none_when_api_unavailable(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)

    paper = parse_html_to_json(HTML)['papers'][0]

    assert paper['project_page'] is None
    assert paper['github_repo'] is None


def test_resolve_uses_json_fields_without_api(monkeypatch):
    def boom(_):
        raise AssertionError('API should not be called')
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', boom)

    assert resolve_project_links({'github_repo': 'https://github.com/a/x'}, '1') == \
        (None, 'https://github.com/a/x')


def test_resolve_queries_api_when_json_lacks_fields(monkeypatch):
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata',
                        lambda pid: {'projectPage': 'PP', 'githubRepo': 'GH'})

    assert resolve_project_links({}, '1') == ('PP', 'GH')


def test_resolve_returns_none_when_api_unavailable(monkeypatch):
    """JSON 模式的論文不一定在 HF 上，查不到只是不顯示連結。"""
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: None)

    assert resolve_project_links({}, '1') == (None, None)


def test_resolve_swallows_unexpected_errors(monkeypatch):
    """取連結失敗絕不可讓論文處理失敗。"""
    def boom(_):
        raise RuntimeError('x')
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', boom)

    assert resolve_project_links({}, '1') == (None, None)


def test_resolve_tolerates_non_dict_metadata(monkeypatch):
    """API 若回傳非 dict 的 JSON（例如 list），也不可讓論文處理失敗。"""
    monkeypatch.setattr(grab_huggingface, 'fetch_paper_metadata', lambda _: ['unexpected'])

    assert resolve_project_links({}, '1') == (None, None)
